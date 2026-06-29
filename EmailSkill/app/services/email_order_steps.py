from __future__ import annotations

import json
import imaplib
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING, Callable, Iterator

from openpyxl.utils.cell import column_index_from_string

from app.adapters.excel.order_metadata import extract_customer_unit_and_name, extract_sales_name
from app.adapters.excel.quote_export import cleanup_quote_excel, extract_quote_total_amount
from app.adapters.excel.workbook import fill_default_od_when_quantity_missing, is_primer_order_excel, read_excel_context
from app.adapters.mail.imap_download import (
    download_unread_excel_attachments,
    encode_imap_mailbox,
    fetch_unread_raw_messages,
    mark_mail_as_seen,
    move_mail_to_folder,
    move_mail_to_todo,
    parse_raw_mail_attachment,
)
from app.adapters.mail.reply_sender import send_reply_with_attachment
from app.adapters.mes.api_client import MesApiClient, MesApiValidationError
from app.adapters.mes.page_actions import log as default_logger
from app.adapters.mes.page_actions import run_mes_excel_autofix
from app.domain.models.autofix import StructuredError
from app.domain.models.mail import ImportResult, MailAttachment
from app.domain.models.quote import CleanupResult
from app.domain.models.quote import QuoteExportResult
from app.repositories.runtime_store import (
    is_email_processed,
    load_rows,
    mark_email_moved_to_todo,
    update_email_processed,
    update_order_status,
    upsert_email_row,
    upsert_order_row,
)
from app.services.delivery_eta_service import DeliveryEtaResult, calculate_delivery_eta
from app.services.customer_revision_service import (
    Patch,
    apply_customer_patches_to_excel,
    handle_customer_revision_loop,
    patch_payloads_to_patches,
)
from app.services.customer_review_artifacts import build_customer_review_summary_lines
from app.services.customer_policy import resolve_internal_cc_emails
from app.services.followup_confirmation_service import FollowupConfirmationOptions, process_followup_confirmations
from app.services.intent_classifier import classify_new_order_intent
from app.utils.normalizers import norm_email

if TYPE_CHECKING:
    from app.services.email_order_service import EmailOrderOptions


Logger = Callable[[str], None]


ATTACHMENT_REVIEW_ACTIVE_STATUSES = {"waiting_confirmation", "awaiting_customer_revision"}
ATTACHMENT_REVIEW_DONE_STATUS = "已确认已回复"
ATTACHMENT_REVIEW_TRACKING_FLAG = "attachment_review_tracking"
NON_PRIMER_ATTACHMENT_FOLDER = "待办邮件"
PRIMER_PROCESSING_FAILURE_FOLDER = "引探待处理"


@dataclass
class MesSession:
    client: MesApiClient


@dataclass
class QuoteArtifacts:
    quote_result: QuoteExportResult
    cleanup_result: CleanupResult
    total_amount: str


@dataclass
class IntentResolution:
    label: str
    confidence: float
    reason: str
    action: str
    source: str
    normalized_state: str
    reply_mode: str
    customer_unit: str
    customer_name: str


def _extract_salesperson_name_from_attachment(path: Path | None) -> str:
    if not path or not path.exists():
        return ""
    try:
        return str(extract_sales_name(path) or "").strip()
    except Exception:
        return ""


def _resolve_confirmed_order_cc_emails(*, reply_mode: str, order_path: Path | None = None, salesperson_name: str = "") -> list[str]:
    if reply_mode not in {"direct_synthesis", "confirm_started"}:
        return []
    resolved_salesperson = str(salesperson_name or "").strip() or _extract_salesperson_name_from_attachment(order_path)
    return resolve_internal_cc_emails(resolved_salesperson)


def _require_confirmed_order_cc_emails(*, reply_mode: str, order_path: Path | None = None, salesperson_name: str = "") -> list[str]:
    cc_emails = _resolve_confirmed_order_cc_emails(
        reply_mode=reply_mode,
        order_path=order_path,
        salesperson_name=salesperson_name,
    )
    if reply_mode in {"direct_synthesis", "confirm_started"} and not cc_emails:
        resolved_salesperson = str(salesperson_name or "").strip() or _extract_salesperson_name_from_attachment(order_path)
        raise RuntimeError(
            "未找到有效销售姓名映射，无法生成内部抄送: "
            f"salesperson_name={resolved_salesperson or ''}"
        )
    return cc_emails


def _record_last_sent_reply_for_order(
    *,
    order_no: str,
    source_mail: MailAttachment,
    total_amount: str,
    eta_days: int,
    customer_unit: str,
    customer_name: str,
    status: str,
    options: "EmailOrderOptions",
    salesperson_name: str = "",
    quote_snapshot_path: Path | None = None,
    sent_record: object | None = None,
) -> None:
    if not order_no or sent_record is None or not getattr(options, "orders_store_path", None):
        return
    resolved_salesperson = str(salesperson_name or "").strip() or _extract_salesperson_name_from_attachment(source_mail.local_path)
    upsert_order_row(
        options.orders_store_path,
        order_no=order_no,
        price=total_amount,
        customer_email=source_mail.sender_email,
        source_message_id=source_mail.message_id,
        status=status,
        eta_days=eta_days,
        customer_unit=customer_unit,
        customer_name=customer_name,
        salesperson_name=resolved_salesperson,
        quote_snapshot_path=str(quote_snapshot_path or ""),
        last_sent_subject=str(getattr(sent_record, "subject", "") or ""),
        last_sent_at=str(getattr(sent_record, "sent_at", "") or ""),
        last_sent_body_text=str(getattr(sent_record, "body_text", "") or ""),
        last_sent_body_html=str(getattr(sent_record, "html_body", "") or ""),
        last_sender_email=str(getattr(sent_record, "from_email", "") or ""),
    )


def resolve_delivery_eta_step(
    source_mail: MailAttachment,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
) -> DeliveryEtaResult:
    result = calculate_delivery_eta(
        excel_path=source_mail.local_path,
        rag_corpus_dir=options.rag_corpus_dir or Path(__file__).resolve().parents[2] / "data" / "rag",
        default_eta_days=options.eta_days,
    )
    logger(
        "交期计算结果: "
        f"category={result.category or '未知'} "
        f"orders={result.total_order_count} "
        f"bases={result.total_bases} "
        f"od={result.total_od_amount:.2f} "
        f"eta={result.eta_text} "
        f"upper_days={result.eta_days}"
    )
    return result


def resolve_delivery_eta_days_step(
    source_mail: MailAttachment,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
) -> int:
    return resolve_delivery_eta_step(source_mail, options, logger).eta_days


def _format_amount(value: object) -> str:
    if value is None:
        return "0.00"
    try:
        return f"{float(str(value).replace(',', '')):.2f}"
    except Exception:
        return str(value).strip() or "0.00"


def _extract_total_amount_from_quote_pipeline(session: MesSession, quote_pipeline: dict) -> str:
    candidates = [
        ((quote_pipeline.get("priced") or {}).get("persisted")),
        ((quote_pipeline.get("priced") or {}).get("calculated")),
        quote_pipeline.get("created"),
    ]
    for payload in candidates:
        if not isinstance(payload, dict):
            continue
        try:
            data = session.client._extract_data(payload)
        except Exception:
            continue
        for key in ("discountPrice", "totalPrice"):
            if data.get(key) is not None:
                return _format_amount(data.get(key))
    return "0.00"


def _quote_pipeline_debug_summary(quote_pipeline: dict | None) -> str:
    if not isinstance(quote_pipeline, dict):
        return "pipeline=<none>"
    try:
        summary = {
            "created": quote_pipeline.get("created"),
            "priced_error": quote_pipeline.get("priced_error"),
            "freight": quote_pipeline.get("freight"),
        }
        priced = quote_pipeline.get("priced")
        if priced is not None:
            summary["priced"] = priced
        return json.dumps(summary, ensure_ascii=False, default=str)
    except Exception:
        return str(quote_pipeline)


def _mes_validation_error_to_structured_errors(
    exc: MesApiValidationError,
    *,
    excel_path: Path,
) -> list[StructuredError]:
    try:
        _, headers, _, _, _ = read_excel_context(excel_path)
    except Exception:
        headers = {}
    column_by_index = {column_index: column_name for column_name, column_index in headers.items()}

    structured_errors: list[StructuredError] = []
    for item in exc.details:
        if not isinstance(item, dict):
            continue
        full_cell_ref = str(item.get("fullCellRef") or item.get("cellAddress") or "").strip()
        row_number = None
        column_name = None
        match = re.search(r"!([A-Z]+)(\d+)$", full_cell_ref)
        if match:
            try:
                row_number = int(match.group(2))
            except Exception:
                row_number = None
            try:
                column_name = column_by_index.get(column_index_from_string(match.group(1)))
            except Exception:
                column_name = None
        structured_errors.append(
            StructuredError(
                row_number=row_number,
                column_name=column_name,
                error_type="mes_validation",
                raw_message=str(item.get("message") or exc).strip(),
            )
        )
    return structured_errors


def unset_proxy_env() -> None:
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        os.environ.pop(key, None)


def build_processed_message_ids(rows: list[dict]) -> set[str]:
    return {
        str(row.get("message_id", "")).strip()
        for row in rows
        if bool(row.get("is_processed", False)) and str(row.get("message_id", "")).strip()
    }


def collect_confirmable_order_numbers(rows: list[dict], status: str = "已下单") -> list[str]:
    return list(
        dict.fromkeys(
            [
                str(row.get("order_no", "")).strip()
                for row in rows
                if str(row.get("status", "")).strip() == status and str(row.get("order_no", "")).strip()
            ]
        )
    )


def ensure_runtime_dirs(options: "EmailOrderOptions") -> None:
    options.export_dir.mkdir(parents=True, exist_ok=True)


def run_followup_confirmation_step(options: "EmailOrderOptions", logger: Logger = default_logger) -> list[str]:
    return process_followup_confirmations(
        FollowupConfirmationOptions(
            email_addr=options.email,
            email_password=options.password,
            imap_host=options.imap_host,
            imap_port=options.imap_port,
            folder=options.folder,
            smtp_host=options.smtp_host,
            smtp_port=options.smtp_port,
            orders_store_path=options.orders_store_path,
            emails_store_path=options.emails_store_path,
            eta_days=options.eta_days,
            todo_folder=options.todo_folder,
        ),
        logger=logger,
    )


def download_source_mails_step(options: "EmailOrderOptions", logger: Logger = default_logger) -> list[MailAttachment]:
    processed_message_ids = build_processed_message_ids(load_rows(options.emails_store_path))
    source_mails = download_unread_excel_attachments(
        email_addr=options.email,
        email_password=options.password,
        imap_host=options.imap_host,
        imap_port=options.imap_port,
        folder=options.folder,
        download_dir=options.download_dir,
        attachment_name_contains=options.attachment_name_contains,
        skip_message_ids=processed_message_ids,
        logger=logger,
    )
    if not getattr(options, "attachment_filter_primer_order_only", False):
        return source_mails

    filtered_source_mails: list[MailAttachment] = []
    for mail_item in source_mails:
        if is_primer_order_excel(mail_item.local_path):
            filtered_source_mails.append(mail_item)
            continue
        move_source_mail_to_non_primer_unread(
            source_mail=mail_item,
            options=options,
            logger=logger,
            reason="附件不符合引物订单模板",
        )
    return filtered_source_mails


def persist_source_mail_records(source_mails: list[MailAttachment], options: "EmailOrderOptions") -> None:
    for mail_item in source_mails:
        upsert_email_row(
            options.emails_store_path,
            {
                "message_id": mail_item.message_id,
                "from_email": mail_item.sender_email,
                "subject": mail_item.subject,
                "body_content": mail_item.body_text,
                "quoted_history": "",
                "attachments": [str(mail_item.local_path)],
                "cc": [],
                "in_reply_to": mail_item.in_reply_to,
                "references": mail_item.references,
                "related_order_no": "",
                "is_processed": False,
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            },
        )


def collect_unified_confirmation_candidates(options: "EmailOrderOptions") -> list[str]:
    latest_orders = load_rows(options.orders_store_path)
    return collect_confirmable_order_numbers(latest_orders, status="已下单")


def has_no_work(source_mails: list[MailAttachment], options: "EmailOrderOptions") -> bool:
    if source_mails:
        return False
    orders_snapshot = load_rows(options.orders_store_path)
    # 不处理已下单的文件
    return not any(
        str(row.get("status", "")).strip() == "已下单" and str(row.get("order_no", "")).strip()
        for row in orders_snapshot
    )


@contextmanager
def mes_session(options: "EmailOrderOptions", logger: Logger = default_logger) -> Iterator[MesSession]:
    client = MesApiClient(
        base_url=options.web_url,
        username=options.web_user,
        password=options.web_password,
    )
    try:
        client.login()
        logger("Dynegene API 登录成功")
        yield MesSession(client=client)
    finally:
        client.close()


def run_unified_order_confirmation_step(
    session: MesSession,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
) -> list[str]:
    to_confirm_unified = collect_unified_confirmation_candidates(options)
    if not to_confirm_unified:
        return []

    confirmed_order_numbers: list[str] = []
    for order_no in to_confirm_unified:
        try:
            session.client.confirm_production_order(
                production_order_number=order_no,
                signer=options.web_user,
            )
            confirmed_order_numbers.append(order_no)
        except Exception as exc:
            logger(f"订单[{order_no}]确认失败，已跳过: {exc}")

    for order_no in confirmed_order_numbers:
        update_order_status(options.orders_store_path, order_no=order_no, status="MES已确定")
    logger(
        f"Step5统一订单确认已执行，成功订单数: {len(confirmed_order_numbers)}，候选订单数: {len(to_confirm_unified)}"
    )
    return confirmed_order_numbers


def import_source_mail_step(
    source_mail: MailAttachment,
    session: MesSession,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
) -> ImportResult | None:
    initial_validation_error: MesApiValidationError | None = None
    try:
        import_result = _import_excel_via_api(session, source_mail.local_path, options)
        logger("MES导入完成，识别订单号: " + (import_result.production_order_number or "未识别到订单号，将按首行处理"))
        return import_result
    except MesApiValidationError as first_error:
        initial_validation_error = first_error
        logger(f"MES 导入失败，进入 LLM + RAG 修复流程: {first_error}")
    except Exception as first_error:
        move_source_mail_to_todo_unread(
            source_mail=source_mail,
            options=options,
            logger=logger,
            reason=f"MES 导入失败，且未返回结构化报错: {first_error}",
        )
        return None

    try:
        if initial_validation_error is None:
            raise RuntimeError("MES 未返回结构化报错，无法执行 LLM + RAG 修复")
        structured_errors = _mes_validation_error_to_structured_errors(initial_validation_error, excel_path=source_mail.local_path)
        fixed_excel = run_mes_excel_autofix(
            excel_path=source_mail.local_path,
            rag_corpus_dir=options.rag_corpus_dir,
            structured_errors=structured_errors,
        )
        logger(f"LLM + RAG 修复输出Excel: {fixed_excel}")
        return ImportResult(
            production_order_number=None,
            production_order_id=None,
            customer_review_required=True,
            reviewed_attachment_path=fixed_excel,
            review_summary_lines=build_customer_review_summary_lines(fixed_excel=fixed_excel),
        )
    except Exception as retry_error:
        move_source_mail_to_todo_unread(
            source_mail=source_mail,
            options=options,
            logger=logger,
            reason=f"LLM + RAG 修复失败: {retry_error}",
        )
        return None


def export_quote_artifacts_step(
    import_result: ImportResult,
    session: MesSession,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
) -> QuoteArtifacts | None:
    quote_pipeline: dict | None = None
    quote_order_number = ""
    try:
        if import_result.production_order_id is None:
            raise RuntimeError("生产订单 ID 缺失，无法继续生成报价单")

        quote_pipeline = session.client.create_and_price_quote_order(
            production_order_id=import_result.production_order_id,
            discount=1.0,
        )
        created_data = session.client._extract_data(quote_pipeline["created"])
        quote_order_number = str(created_data.get("quoteOrderNumber") or "").strip()
        if not quote_order_number:
            raise RuntimeError("MES 创建报价单成功但未返回报价单号")

        total_amount = _extract_total_amount_from_quote_pipeline(session, quote_pipeline)
        quote_path = session.client.export_quote_excel(
            quote_order_number=quote_order_number,
            output_dir=options.export_dir,
            english=False,
        )
        quote_result = QuoteExportResult(
            quote_path=quote_path,
            production_order_number=import_result.production_order_number,
        )
        logger(f"导出中文版报价单: {quote_result.quote_path}")
        cleanup_result = cleanup_quote_excel(quote_result.quote_path)
        total_amount = extract_quote_total_amount(cleanup_result.cleaned_path)
        logger(f"报价总金额: {total_amount}")
        return QuoteArtifacts(
            quote_result=quote_result,
            cleanup_result=cleanup_result,
            total_amount=total_amount,
        )
    except Exception as exc:
        logger(
            "报价/导出/清洗失败，终止该邮件流程: "
            f"production_order_id={import_result.production_order_id or ''} "
            f"production_order_number={import_result.production_order_number or ''} "
            f"quote_order_number={quote_order_number or ''} "
            f"error={exc}"
        )
        logger(f"报价导出诊断信息: {_quote_pipeline_debug_summary(quote_pipeline)}")
        return None


def move_source_mail_to_todo_unread(
    *,
    source_mail: MailAttachment,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
    reason: str,
    related_order_no: str = "",
) -> None:
    logger(f"{reason}，执行移待办并保留未读，目录: {PRIMER_PROCESSING_FAILURE_FOLDER}")
    move_mail_to_todo(
        email_addr=options.email,
        email_password=options.password,
        imap_host=options.imap_host,
        imap_port=options.imap_port,
        folder=options.folder,
        msg_uid=source_mail.msg_uid,
        todo_folder=PRIMER_PROCESSING_FAILURE_FOLDER,
        message_id=source_mail.message_id,
    )
    mark_email_moved_to_todo(
        options.emails_store_path,
        message_id=source_mail.message_id,
        reason=reason,
        todo_folder=PRIMER_PROCESSING_FAILURE_FOLDER,
        related_order_no=related_order_no,
    )
    update_email_processed(
        options.emails_store_path,
        message_id=source_mail.message_id,
        is_processed=False,
        related_order_no=related_order_no,
    )


def move_source_mail_to_non_primer_unread(
    *,
    source_mail: MailAttachment,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
    reason: str,
) -> None:
    logger(
        f"{reason}，移动到固定目录并保留未读: "
        f"{source_mail.subject} | 发件人: {source_mail.sender_email} | 目录: {NON_PRIMER_ATTACHMENT_FOLDER}"
    )
    upsert_email_row(
        options.emails_store_path,
        {
            "message_id": source_mail.message_id,
            "from_email": source_mail.sender_email,
            "subject": source_mail.subject,
            "body_content": source_mail.body_text,
            "quoted_history": "",
            "attachments": [str(source_mail.local_path)],
            "cc": [],
            "in_reply_to": source_mail.in_reply_to,
            "references": source_mail.references,
            "related_order_no": "",
            "is_processed": True,
            "status": "ignored_non_primer_attachment",
            "ignored_folder": NON_PRIMER_ATTACHMENT_FOLDER,
            "ignored_reason": reason,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
    )
    move_mail_to_folder(
        email_addr=options.email,
        email_password=options.password,
        imap_host=options.imap_host,
        imap_port=options.imap_port,
        folder=options.folder,
        msg_uid=source_mail.msg_uid,
        target_folder=NON_PRIMER_ATTACHMENT_FOLDER,
        message_id=source_mail.message_id,
    )


def resolve_intent_step(
    source_mail: MailAttachment,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
) -> IntentResolution:
    customer_unit, customer_name = extract_customer_unit_and_name(source_mail.local_path)
    intent = classify_new_order_intent(source_mail.subject, source_mail.body_text, logger=logger)
    label = str(intent.get("label", "unclear"))
    confidence = float(intent.get("confidence", 0))
    reason = str(intent.get("reason", "")).strip()
    action = str(intent.get("action", "")).strip()
    source = str(intent.get("source", "")).strip()
    logger(
        f"客户意图识别结果: label={label} confidence={confidence:.2f} source={source} action={action} reason={reason}"
    )
    normalized_state = "direct_order" if label == "direct_order" else "waiting_confirmation"
    reply_mode = "direct_synthesis" if normalized_state == "direct_order" else "inquiry_confirm"
    return IntentResolution(
        label=label,
        confidence=confidence,
        reason=reason,
        action=action,
        source=source,
        normalized_state=normalized_state,
        reply_mode=reply_mode,
        customer_unit=customer_unit,
        customer_name=customer_name,
    )


def _build_intent_resolution(
    *,
    label: str,
    confidence: float,
    reason: str,
    action: str,
    source: str,
    customer_unit: str,
    customer_name: str,
) -> IntentResolution:
    normalized_state = "direct_order" if label == "direct_order" else "waiting_confirmation"
    reply_mode = "direct_synthesis" if normalized_state == "direct_order" else "inquiry_confirm"
    return IntentResolution(
        label=label,
        confidence=confidence,
        reason=reason,
        action=action,
        source=source,
        normalized_state=normalized_state,
        reply_mode=reply_mode,
        customer_unit=customer_unit,
        customer_name=customer_name,
    )


def _find_email_record(options: "EmailOrderOptions", message_id: str) -> dict:
    target = str(message_id or "").strip()
    if not target:
        return {}
    for row in load_rows(options.emails_store_path):
        if str(row.get("message_id", "")).strip() == target:
            return row
    return {}


def resolve_attachment_review_intent_step(
    *,
    reviewed_mail: MailAttachment,
    matched_confirmation: dict,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
) -> IntentResolution:
    origin_record = _find_email_record(options, str(matched_confirmation.get("origin_message_id", "")))
    intent_subject = str(origin_record.get("subject") or reviewed_mail.subject or "")
    intent_body = str(origin_record.get("body_content") or reviewed_mail.body_text or "")
    intent = classify_new_order_intent(intent_subject, intent_body, logger=logger)
    label = str(intent.get("label", "unclear"))
    confidence = float(intent.get("confidence", 0))
    reason = str(intent.get("reason", "")).strip()
    action = str(intent.get("action", "")).strip()
    source = str(intent.get("source", "")).strip()

    customer_unit = str(matched_confirmation.get("customer_unit") or "").strip()
    customer_name = str(matched_confirmation.get("customer_name") or "").strip()
    if not customer_unit or not customer_name:
        extracted_unit, extracted_name = extract_customer_unit_and_name(reviewed_mail.local_path)
        customer_unit = customer_unit or extracted_unit
        customer_name = customer_name or extracted_name

    logger(
        f"附件修正确认后客户原始意图识别: label={label} confidence={confidence:.2f} "
        f"source={source} action={action} reason={reason}"
    )
    return _build_intent_resolution(
        label=label,
        confidence=confidence,
        reason=reason,
        action=action,
        source=source,
        customer_unit=customer_unit,
        customer_name=customer_name,
    )


def has_attachment_review_approval_intent(subject: str, body_text: str) -> bool:
    text = f"{subject or ''}\n{body_text or ''}".strip()
    lower_text = text.lower()
    negative_keywords = (
        "有问题",
        "不对",
        "不正确",
        "不行",
        "不好",
        "错误",
        "还要改",
        "需要修改",
        "重新修改",
        "暂不",
        "先不要",
        "取消",
    )
    if any(keyword in text for keyword in negative_keywords):
        return False

    positive_keywords = (
        "没问题",
        "无问题",
        "正确",
        "确认",
        "可以",
        "同意",
        "继续",
        "请继续",
        "按这个",
        "没错",
        "ok",
        "okay",
    )
    if any(keyword in lower_text for keyword in positive_keywords):
        return True
    return False


def finalize_negative_order_step(
    source_mail: MailAttachment,
    order_no: str,
    total_amount: str,
    eta_days: int,
    customer_unit: str,
    customer_name: str,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
) -> None:
    salesperson_name = _extract_salesperson_name_from_attachment(source_mail.local_path)
    upsert_order_row(
        options.orders_store_path,
        order_no=order_no,
        price=total_amount,
        customer_email=source_mail.sender_email,
        source_message_id=source_mail.message_id,
        status="NEW",
        eta_days=eta_days,
        customer_unit=customer_unit,
        customer_name=customer_name,
        salesperson_name=salesperson_name,
    )
    update_email_processed(
        options.emails_store_path,
        message_id=source_mail.message_id,
        is_processed=True,
        related_order_no=order_no,
    )
    logger(f"客户意图为暂不下单/取消，已跳过自动回复: {source_mail.subject}")


def persist_order_and_email_state_step(
    source_mail: MailAttachment,
    order_no: str,
    total_amount: str,
    eta_days: int,
    customer_unit: str,
    customer_name: str,
    normalized_state: str,
    options: "EmailOrderOptions",
    quote_snapshot_path: Path | None = None,
) -> None:
    target_order_status = "待确定" if normalized_state == "waiting_confirmation" else "已下单"
    salesperson_name = _extract_salesperson_name_from_attachment(source_mail.local_path)
    upsert_order_row(
        options.orders_store_path,
        order_no=order_no,
        price=total_amount,
        customer_email=source_mail.sender_email,
        source_message_id=source_mail.message_id,
        status=target_order_status,
        eta_days=eta_days,
        customer_unit=customer_unit,
        customer_name=customer_name,
        salesperson_name=salesperson_name,
        quote_snapshot_path=str(quote_snapshot_path or ""),
    )
    update_email_processed(
        options.emails_store_path,
        message_id=source_mail.message_id,
        is_processed=False,
        related_order_no=order_no,
    )


def send_reply_step(
    *,
    source_mail: MailAttachment,
    order_no: str,
    artifacts: QuoteArtifacts,
    intent_resolution: IntentResolution,
    eta_days: int,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
    order_attachment_path: Path | None = None,
    eta_display_text: str | None = None,
) -> None:
    attachment_path = order_attachment_path or source_mail.local_path
    if not attachment_path or not attachment_path.exists():
        raise RuntimeError(f"订单附件不存在，无法发送后续回复: {attachment_path}")
    cc_emails = _require_confirmed_order_cc_emails(
        reply_mode=intent_resolution.reply_mode,
        order_path=attachment_path,
    )
    sent_record = send_reply_with_attachment(
        email_addr=options.email,
        email_password=options.password,
        smtp_host=options.smtp_host,
        smtp_port=options.smtp_port,
        original=source_mail,
        original_attachment_path=attachment_path,
        order_no=order_no,
        customer_unit=intent_resolution.customer_unit,
        customer_name=intent_resolution.customer_name,
        total_amount=artifacts.total_amount,
        eta_days=eta_days,
        reply_mode=intent_resolution.reply_mode,
        eta_display_text=eta_display_text,
        quote_attachment_path=artifacts.cleanup_result.cleaned_path,
        quote_snapshot_path=getattr(artifacts.cleanup_result, "snapshot_path", None),
        cc_emails=cc_emails,
        logger=logger,
    )
    _record_last_sent_reply_for_order(
        order_no=order_no,
        source_mail=source_mail,
        total_amount=artifacts.total_amount,
        eta_days=eta_days,
        customer_unit=intent_resolution.customer_unit,
        customer_name=intent_resolution.customer_name,
        status="待确定" if getattr(intent_resolution, "normalized_state", "") == "waiting_confirmation" else "已下单",
        options=options,
        quote_snapshot_path=getattr(artifacts.cleanup_result, "snapshot_path", None),
        sent_record=sent_record,
    )


def _is_reply_like_subject(subject: str) -> bool:
    text = (subject or "").strip().lower()
    return text.startswith(("re:", "fw:", "fwd:", "回复:", "回复：", "答复:", "答复："))


def _find_email_record_index(rows: list[dict], message_id: str) -> int:
    target = str(message_id or "").strip()
    if not target:
        return -1
    for index, row in enumerate(rows):
        if str(row.get("message_id", "")).strip() == target:
            return index
    return -1


def _merge_email_runtime_record(
    emails_store_path: Path,
    *,
    message_id: str,
    patch: dict,
) -> dict:
    rows = load_rows(emails_store_path)
    index = _find_email_record_index(rows, message_id)
    existing = rows[index] if index >= 0 else {}
    merged = dict(existing)
    merged.update(patch)
    merged["message_id"] = str(message_id or "").strip()
    merged["updated_at"] = str(patch.get("updated_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    merged.setdefault("from_email", str(existing.get("from_email", "")).strip())
    merged.setdefault("subject", str(existing.get("subject", "")).strip())
    merged.setdefault("body_content", str(existing.get("body_content", "")).strip())
    merged.setdefault("quoted_history", str(existing.get("quoted_history", "")).strip())
    merged.setdefault("attachments", list(existing.get("attachments", []) or []))
    merged.setdefault("cc", list(existing.get("cc", []) or []))
    merged.setdefault("in_reply_to", str(existing.get("in_reply_to", "")).strip())
    merged.setdefault("references", str(existing.get("references", "")).strip())
    merged.setdefault("related_order_no", str(existing.get("related_order_no", "")).strip())
    merged.setdefault("is_processed", bool(existing.get("is_processed", False)))
    upsert_email_row(emails_store_path, merged)
    return merged


def load_active_attachment_review_rows(emails_store_path: Path) -> list[dict]:
    return [
        row
        for row in load_rows(emails_store_path)
        if bool(row.get(ATTACHMENT_REVIEW_TRACKING_FLAG))
        and str(row.get("status", "")).strip() in ATTACHMENT_REVIEW_ACTIVE_STATUSES
        and str(row.get("attachment_path", "")).strip()
    ]


def attachment_review_status_summary(emails: list[dict]) -> dict:
    rows = [row for row in emails if bool(row.get(ATTACHMENT_REVIEW_TRACKING_FLAG))]
    by_status: dict[str, int] = {}
    for row in rows:
        status = str(row.get("status", "")).strip() or "unknown"
        by_status[status] = by_status.get(status, 0) + 1
    latest_updated_at = max(
        (str(row.get("updated_at", "")).strip() for row in rows if str(row.get("updated_at", "")).strip()),
        default="",
    )
    return {
        "total": len(rows),
        "active": sum(1 for row in rows if str(row.get("status", "")).strip() in ATTACHMENT_REVIEW_ACTIVE_STATUSES),
        "by_status": by_status,
        "latest_updated_at": latest_updated_at or None,
    }


def _record_attachment_review_tracking(
    *,
    emails_store_path: Path,
    message_id: str,
    customer_unit: str,
    customer_name: str,
    sender_email: str,
    attachment_path: str,
    status: str,
    current_revision_number: int = 0,
    latest_customer_excel_path: str = "",
    revision_history_json: str = "[]",
    error_message: str = "",
    order_no: str = "",
) -> dict:
    return _merge_email_runtime_record(
        emails_store_path,
        message_id=message_id,
        patch={
            ATTACHMENT_REVIEW_TRACKING_FLAG: True,
            "customer_unit": customer_unit,
            "customer_name": customer_name,
            "sender_email": sender_email,
            "order_no": order_no,
            "thread_id": message_id,
            "origin_message_id": message_id,
            "attachment_path": attachment_path,
            "quote_path": "",
            "total_amount": "",
            "eta_days": 0,
            "status": status,
            "current_revision_number": int(current_revision_number or 0),
            "latest_customer_excel_path": latest_customer_excel_path or attachment_path,
            "revision_history_json": revision_history_json or "[]",
            "error_message": error_message,
        },
    )


def _update_attachment_review_tracking(
    *,
    emails_store_path: Path,
    matched_confirmation: dict,
    status: str,
    attachment_path: str,
    latest_customer_excel_path: str,
    current_revision_number: int,
    revision_history_json: str,
    error_message: str = "",
) -> dict:
    target_message_id = str(
        matched_confirmation.get("origin_message_id")
        or matched_confirmation.get("message_id")
        or ""
    ).strip()
    return _merge_email_runtime_record(
        emails_store_path,
        message_id=target_message_id,
        patch={
            ATTACHMENT_REVIEW_TRACKING_FLAG: True,
            "status": status,
            "attachment_path": attachment_path,
            "latest_customer_excel_path": latest_customer_excel_path,
            "current_revision_number": int(current_revision_number or 0),
            "revision_history_json": revision_history_json or "[]",
            "error_message": error_message,
        },
    )


def _match_attachment_review_row(
    rows: list[dict],
    sender_email: str,
    subject: str,
    in_reply_to: str,
    references: str,
) -> dict | None:
    if not rows:
        return None
    target_email = norm_email(sender_email)
    thread_text = f"{in_reply_to} {references}".strip()
    if thread_text:
        for row in rows:
            origin_message_id = str(row.get("origin_message_id", "")).strip()
            thread_id = str(row.get("thread_id", "")).strip()
            if (origin_message_id and origin_message_id in thread_text) or (thread_id and thread_id in thread_text):
                return row

    normalized_subject = (subject or "").strip()
    if normalized_subject:
        for row in rows:
            order_no = str(row.get("order_no", "")).strip()
            customer_unit = str(row.get("customer_unit", "")).strip()
            if order_no and order_no in normalized_subject:
                return row
            if customer_unit and customer_unit in normalized_subject:
                return row

    sender_matches = [
        row
        for row in rows
        if norm_email(str(row.get("sender_email", "") or row.get("from_email", ""))) == target_email
    ]
    if len(sender_matches) == 1 and (_is_reply_like_subject(normalized_subject) or bool(thread_text)):
        return sender_matches[0]
    return None


def _mark_attachment_review_done(emails_store_path: Path, matched_confirmation: dict) -> dict:
    current_path = str(
        matched_confirmation.get("latest_customer_excel_path")
        or matched_confirmation.get("attachment_path")
        or ""
    ).strip()
    return _update_attachment_review_tracking(
        emails_store_path=emails_store_path,
        matched_confirmation=matched_confirmation,
        status=ATTACHMENT_REVIEW_DONE_STATUS,
        attachment_path=current_path,
        latest_customer_excel_path=current_path,
        current_revision_number=int(matched_confirmation.get("current_revision_number") or 0),
        revision_history_json=str(matched_confirmation.get("revision_history_json") or "[]"),
        error_message="",
    )


def _revision_history(matched_confirmation: dict) -> list[dict]:
    try:
        value = json.loads(str(matched_confirmation.get("revision_history_json") or "[]"))
    except Exception:
        return []
    return value if isinstance(value, list) else []


def _next_revision_excel_path(base_excel_path: Path, revision_number: int) -> Path:
    return base_excel_path.parent / f"quote_rev_{revision_number}.xlsx"


def _record_revision_error(
    *,
    matched_confirmation: dict,
    options: "EmailOrderOptions",
    error_message: str,
) -> None:
    current_path = str(
        matched_confirmation.get("latest_customer_excel_path")
        or matched_confirmation.get("attachment_path")
        or ""
    ).strip()
    _update_attachment_review_tracking(
        emails_store_path=options.emails_store_path,
        matched_confirmation=matched_confirmation,
        status="manual_review",
        attachment_path=current_path,
        latest_customer_excel_path=current_path,
        current_revision_number=int(matched_confirmation.get("current_revision_number") or 0),
        revision_history_json=str(matched_confirmation.get("revision_history_json") or "[]"),
        error_message=error_message,
    )


def _send_revision_attachment_for_confirmation(
    *,
    reviewed_mail: MailAttachment,
    matched_confirmation: dict,
    revised_excel_path: Path,
    options: "EmailOrderOptions",
    logger: Logger,
) -> None:
    send_reply_with_attachment(
        email_addr=options.email,
        email_password=options.password,
        smtp_host=options.smtp_host,
        smtp_port=options.smtp_port,
        original=reviewed_mail,
        original_attachment_path=Path(""),
        order_no=None,
        customer_unit=str(matched_confirmation.get("customer_unit") or "").strip(),
        customer_name=str(matched_confirmation.get("customer_name") or "").strip(),
        total_amount="",
        eta_days=0,
        reply_mode="attachment_review",
        review_attachment_path=revised_excel_path,
        review_summary_lines=["已按您邮件中的修订指令更新附件，请再次确认修改是否正确"],
        logger=logger,
    )


def _handle_customer_revision_request(
    *,
    reviewed_mail: MailAttachment,
    matched_confirmation: dict,
    options: "EmailOrderOptions",
    logger: Logger,
    patches: list[Patch] | None = None,
) -> bool:
    patches = patches if patches is not None else []
    if not patches:
        raise RuntimeError("客户回复表达需要修订，但 LLM 未解析到可执行 patch")

    base_excel_path = Path(
        str(
            matched_confirmation.get("latest_customer_excel_path")
            or matched_confirmation.get("attachment_path")
            or ""
        ).strip()
    ).expanduser()
    next_revision_number = int(matched_confirmation.get("current_revision_number") or 0) + 1
    output_excel_path = _next_revision_excel_path(base_excel_path, next_revision_number)
    result = apply_customer_patches_to_excel(base_excel_path, patches, output_excel_path)

    history = _revision_history(matched_confirmation)
    history.append(
        {
            "revision_number": next_revision_number,
            "message_id": reviewed_mail.message_id,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            **result,
        }
    )
    history_json = json.dumps(history, ensure_ascii=False)
    _update_attachment_review_tracking(
        emails_store_path=options.emails_store_path,
        matched_confirmation=matched_confirmation,
        status="awaiting_customer_revision",
        attachment_path=str(output_excel_path),
        latest_customer_excel_path=str(output_excel_path),
        current_revision_number=next_revision_number,
        revision_history_json=history_json,
        error_message="",
    )
    _send_revision_attachment_for_confirmation(
        reviewed_mail=reviewed_mail,
        matched_confirmation=matched_confirmation,
        revised_excel_path=output_excel_path,
        options=options,
        logger=logger,
    )
    logger(f"客户修订已应用并回发确认: revision={next_revision_number} file={output_excel_path}")
    return True


def _process_confirmed_review_attachment(
    *,
    reviewed_mail: MailAttachment,
    matched_confirmation: dict,
    session: MesSession,
    options: "EmailOrderOptions",
    logger: Logger,
) -> str | None:
    reviewed_path = Path(
        str(
            matched_confirmation.get("latest_customer_excel_path")
            or matched_confirmation.get("attachment_path")
            or ""
        ).strip()
    ).expanduser()
    if not reviewed_path.exists():
        raise RuntimeError(f"修正后附件不存在: {reviewed_path}")

    reviewed_source_mail = MailAttachment(
        sender=reviewed_mail.sender,
        sender_email=reviewed_mail.sender_email,
        subject=reviewed_mail.subject,
        message_id=reviewed_mail.message_id,
        date=reviewed_mail.date,
        msg_uid=reviewed_mail.msg_uid,
        local_path=reviewed_path,
        body_text=reviewed_mail.body_text,
        body_html=reviewed_mail.body_html,
        inline_images=reviewed_mail.inline_images,
        in_reply_to=reviewed_mail.in_reply_to,
        references=reviewed_mail.references,
    )
    import_result = _import_excel_via_api(session, reviewed_path, options)
    logger("客户确认修正后 MES 导入完成，识别订单号: " + (import_result.production_order_number or "未识别到订单号"))
    artifacts = export_quote_artifacts_step(import_result, session, options, logger)
    if artifacts is None:
        raise RuntimeError("报价/导出/清洗失败")

    order_no = artifacts.quote_result.production_order_number or ""
    eta_result = resolve_delivery_eta_step(reviewed_source_mail, options, logger)
    eta_days = eta_result.eta_days
    intent_resolution = resolve_attachment_review_intent_step(
        reviewed_mail=reviewed_source_mail,
        matched_confirmation=matched_confirmation,
        options=options,
        logger=logger,
    )
    if intent_resolution.label == "negative_or_cancel":
        finalize_negative_order_step(
            reviewed_source_mail,
            order_no,
            artifacts.total_amount,
            eta_days,
            intent_resolution.customer_unit,
            intent_resolution.customer_name,
            options,
            logger,
        )
        return order_no

        persist_order_and_email_state_step(
            source_mail=reviewed_source_mail,
            order_no=order_no,
            total_amount=artifacts.total_amount,
            eta_days=eta_days,
            customer_unit=intent_resolution.customer_unit,
            customer_name=intent_resolution.customer_name,
            normalized_state=intent_resolution.normalized_state,
            options=options,
            quote_snapshot_path=getattr(artifacts.cleanup_result, "snapshot_path", None),
        )
    send_reply_step(
        source_mail=reviewed_source_mail,
        order_no=order_no,
        artifacts=artifacts,
        intent_resolution=intent_resolution,
        eta_days=eta_days,
        options=options,
        logger=logger,
        order_attachment_path=reviewed_path,
        eta_display_text=eta_result.eta_text,
    )
    if intent_resolution.normalized_state == "waiting_confirmation":
        logger(f"订单[{order_no or '未知'}]状态=待确定，后续邮件将直接按订单表追踪")
    return order_no


def process_attachment_review_confirmations(
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
    session: MesSession | None = None,
) -> list[str]:
    pending_rows = load_active_attachment_review_rows(options.emails_store_path)
    if not pending_rows:
        return []

    processed_order_numbers: list[str] = []
    with ExitStack() as stack:
        active_session = session
        with imaplib.IMAP4_SSL(options.imap_host, options.imap_port) as mail:
            mail.login(options.email, options.password)
            status, _ = mail.select(encode_imap_mailbox(options.folder))
            if status != "OK":
                return []
            unread_messages = fetch_unread_raw_messages(mail)
            logger(f"附件修正确认扫描未读邮件数: {len(unread_messages)}")

            for msg_id, raw in unread_messages:
                reviewed_mail = parse_raw_mail_attachment(raw, msg_id)
                if is_email_processed(options.emails_store_path, reviewed_mail.message_id):
                    mail.store(msg_id, "+FLAGS", "\\Seen")
                    continue

                matched = _match_attachment_review_row(
                    pending_rows,
                    reviewed_mail.sender_email,
                    reviewed_mail.subject,
                    reviewed_mail.in_reply_to,
                    reviewed_mail.references,
                )
                if not matched:
                    continue

                upsert_email_row(
                    options.emails_store_path,
                    {
                        "message_id": reviewed_mail.message_id,
                        "from_email": reviewed_mail.sender_email,
                        "subject": reviewed_mail.subject,
                        "body_content": reviewed_mail.body_text,
                        "quoted_history": "",
                        "attachments": [],
                        "cc": [],
                        "in_reply_to": reviewed_mail.in_reply_to,
                        "references": reviewed_mail.references,
                        "related_order_no": "",
                        "is_processed": False,
                        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    },
                )

                revision_decision = handle_customer_revision_loop(reviewed_mail, matched, logger=logger)
                revision_intent = str(revision_decision.get("intent") or "")
                if revision_intent == "revision_request":
                    try:
                        _handle_customer_revision_request(
                            reviewed_mail=reviewed_mail,
                            matched_confirmation=matched,
                            options=options,
                            logger=logger,
                            patches=patch_payloads_to_patches(revision_decision.get("patches")),
                        )
                    except Exception as exc:
                        error_message = str(exc)
                        logger(f"客户修订指令处理失败，移到待办并保留未读: {error_message}")
                        _record_revision_error(
                            matched_confirmation=matched,
                            options=options,
                            error_message=error_message,
                        )
                        move_source_mail_to_todo_unread(
                            source_mail=reviewed_mail,
                            options=options,
                            logger=logger,
                            reason=f"客户修订指令处理失败: {error_message}",
                        )
                        continue
                    mail.store(msg_id, "+FLAGS", "\\Seen")
                    update_email_processed(
                        options.emails_store_path,
                        message_id=reviewed_mail.message_id,
                        is_processed=True,
                        related_order_no="",
                    )
                    pending_rows = load_active_attachment_review_rows(options.emails_store_path)
                    continue

                if revision_intent != "confirmed_ok":
                    logger(f"命中附件修正确认记录但客户未明确确认或修订，移到待办: {reviewed_mail.sender_email} | {reviewed_mail.subject}")
                    move_source_mail_to_todo_unread(
                        source_mail=reviewed_mail,
                        options=options,
                        logger=logger,
                        reason="附件修正回复意图不明确",
                    )
                    continue

                if active_session is None:
                    active_session = stack.enter_context(mes_session(options, logger=logger))
                try:
                    order_no = _process_confirmed_review_attachment(
                        reviewed_mail=reviewed_mail,
                        matched_confirmation=matched,
                        session=active_session,
                        options=options,
                        logger=logger,
                    )
                except Exception as exc:
                    logger(f"客户确认修正后继续流程失败，移到待办并保留未读: {exc}")
                    move_source_mail_to_todo_unread(
                        source_mail=reviewed_mail,
                        options=options,
                        logger=logger,
                        reason=f"客户确认修正后继续流程失败: {exc}",
                    )
                    continue

                _mark_attachment_review_done(options.emails_store_path, matched)
                mail.store(msg_id, "+FLAGS", "\\Seen")
                update_email_processed(
                    options.emails_store_path,
                    message_id=reviewed_mail.message_id,
                    is_processed=True,
                    related_order_no=(order_no or ""),
                )
                processed_order_numbers.append(order_no or "")
                pending_rows = load_active_attachment_review_rows(options.emails_store_path)
                logger(f"附件修正确认已处理并继续报价流程: 发件人[{reviewed_mail.sender_email}] 订单[{order_no or '未知'}]")
    return processed_order_numbers


def process_source_mail_step(
    source_mail: MailAttachment,
    session: MesSession,
    options: "EmailOrderOptions",
    logger: Logger = default_logger,
) -> None:
    if getattr(options, "attachment_filter_primer_order_only", False) and not is_primer_order_excel(source_mail.local_path):
        move_source_mail_to_non_primer_unread(
            source_mail=source_mail,
            options=options,
            logger=logger,
            reason="入口模板校验未通过，跳过 MES 导入",
        )
        return
    logger(f"匹配邮件: {source_mail.subject} | 发件人: {source_mail.sender}")
    import_result = import_source_mail_step(source_mail, session, options, logger)
    if import_result is None:
        return
    if import_result.customer_review_required:
        try:
            customer_unit, customer_name = extract_customer_unit_and_name(source_mail.local_path)
            send_reply_with_attachment(
                email_addr=options.email,
                email_password=options.password,
                smtp_host=options.smtp_host,
                smtp_port=options.smtp_port,
                original=source_mail,
                original_attachment_path=source_mail.local_path,
                order_no=None,
                customer_unit=customer_unit,
                customer_name=customer_name,
                total_amount="",
                eta_days=0,
                reply_mode="attachment_review",
                review_attachment_path=import_result.reviewed_attachment_path,
                review_summary_lines=import_result.review_summary_lines,
                logger=logger,
            )
            _record_attachment_review_tracking(
                emails_store_path=options.emails_store_path,
                message_id=source_mail.message_id,
                customer_unit=customer_unit,
                customer_name=customer_name,
                sender_email=source_mail.sender_email,
                attachment_path=str(import_result.reviewed_attachment_path or ""),
                status="awaiting_customer_revision",
                current_revision_number=0,
                latest_customer_excel_path=str(import_result.reviewed_attachment_path or ""),
                revision_history_json="[]",
                order_no="",
            )
            update_email_processed(
                options.emails_store_path,
                message_id=source_mail.message_id,
                is_processed=True,
                related_order_no="",
            )
            mark_mail_as_seen(
                email_addr=options.email,
                email_password=options.password,
                imap_host=options.imap_host,
                imap_port=options.imap_port,
                folder=options.folder,
                msg_uid=source_mail.msg_uid,
                message_id=source_mail.message_id,
            )
            logger(f"附件格式修正确认邮件已发送: {source_mail.subject}")
        except Exception as exc:
            move_source_mail_to_todo_unread(
                source_mail=source_mail,
                options=options,
                logger=logger,
                reason=f"附件格式修正确认邮件发送失败: {exc}",
            )
        return

    artifacts = export_quote_artifacts_step(import_result, session, options, logger)
    if artifacts is None:
        move_source_mail_to_todo_unread(
            source_mail=source_mail,
            options=options,
            logger=logger,
            reason="报价/导出/清洗失败",
            related_order_no=(import_result.production_order_number or ""),
        )
        return
    try:
        order_no = artifacts.quote_result.production_order_number or ""
        eta_result = resolve_delivery_eta_step(source_mail, options, logger)
        eta_days = eta_result.eta_days
        intent_resolution = resolve_intent_step(source_mail, options, logger)
        if intent_resolution.label == "negative_or_cancel":
            finalize_negative_order_step(
                source_mail,
                order_no,
                artifacts.total_amount,
                eta_days,
                intent_resolution.customer_unit,
                intent_resolution.customer_name,
                options,
                logger,
            )
            mark_mail_as_seen(
                email_addr=options.email,
                email_password=options.password,
                imap_host=options.imap_host,
                imap_port=options.imap_port,
                folder=options.folder,
                msg_uid=source_mail.msg_uid,
                message_id=source_mail.message_id,
            )
            return

        persist_order_and_email_state_step(
            source_mail=source_mail,
            order_no=order_no,
            total_amount=artifacts.total_amount,
            eta_days=eta_days,
            customer_unit=intent_resolution.customer_unit,
            customer_name=intent_resolution.customer_name,
            normalized_state=intent_resolution.normalized_state,
            options=options,
            quote_snapshot_path=getattr(artifacts.cleanup_result, "snapshot_path", None),
        )
        send_reply_step(
            source_mail=source_mail,
            order_no=order_no,
            artifacts=artifacts,
            intent_resolution=intent_resolution,
            eta_days=eta_days,
            options=options,
            logger=logger,
            eta_display_text=eta_result.eta_text,
        )
        if intent_resolution.normalized_state == "waiting_confirmation":
            logger(f"订单[{order_no or '未知'}]状态=待确定，后续邮件将直接按订单表追踪")

        update_email_processed(
            options.emails_store_path,
            message_id=source_mail.message_id,
            is_processed=True,
            related_order_no=order_no,
        )
        mark_mail_as_seen(
            email_addr=options.email,
            email_password=options.password,
            imap_host=options.imap_host,
            imap_port=options.imap_port,
            folder=options.folder,
            msg_uid=source_mail.msg_uid,
            message_id=source_mail.message_id,
        )
        logger(f"该邮件处理完成: {source_mail.subject}")
    except Exception as exc:
        move_source_mail_to_todo_unread(
            source_mail=source_mail,
            options=options,
            logger=logger,
            reason=f"邮件后续处理失败: {exc}",
            related_order_no=(artifacts.quote_result.production_order_number or ""),
        )


def _import_excel_via_api(session: MesSession, excel_path: Path, options: "EmailOrderOptions") -> ImportResult:
    od_changes = fill_default_od_when_quantity_missing(excel_path)
    if od_changes:
        default_logger(f"Excel 默认OD补全完成: file={excel_path} rows={len(od_changes)}")
    data = session.client.import_production_order_data(
        production_type="SINGLE",
        creator=options.web_user,
        file_path=excel_path,
    )
    production_order_number = str(data.get("productionOrderNumber") or "").strip() or None
    production_order_id_raw = data.get("id")
    production_order_id = int(str(production_order_id_raw)) if production_order_id_raw is not None else None
    return ImportResult(
        production_order_number=production_order_number,
        production_order_id=production_order_id,
    )
