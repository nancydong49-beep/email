from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from app.core.paths import DEFAULT_EMAILS_DB_PATH, DEFAULT_ORDERS_DB_PATH
from app.adapters.mes.page_actions import log as default_logger
from app.repositories.runtime_store import describe_runtime_store, load_rows
from app.services.email_order_steps import (
    attachment_review_status_summary,
    load_active_attachment_review_rows,
    build_processed_message_ids,
    collect_confirmable_order_numbers,
    collect_unified_confirmation_candidates,
    download_source_mails_step,
    ensure_runtime_dirs,
    has_no_work,
    mes_session,
    persist_source_mail_records,
    process_attachment_review_confirmations,
    process_source_mail_step,
    run_followup_confirmation_step,
    run_unified_order_confirmation_step,
    unset_proxy_env,
)


Logger = Callable[[str], None]


def _todo_email_summary(emails: list[dict]) -> dict:
    todo_rows = [
        row
        for row in emails
        if bool(row.get("moved_to_todo")) or str(row.get("todo_reason", "")).strip()
    ]
    reason_counts = Counter(str(row.get("todo_reason", "")).strip() or "未记录原因" for row in todo_rows)
    subject_buckets: dict[str, list[dict]] = {}
    for row in todo_rows:
        subject = str(row.get("subject", "")).strip() or "无主题"
        subject_buckets.setdefault(subject, []).append(row)
    sorted_rows = sorted(
        todo_rows,
        key=lambda row: str(row.get("todo_moved_at") or row.get("updated_at") or ""),
        reverse=True,
    )
    return {
        "total": len(todo_rows),
        "by_reason": [
            {"reason": reason, "count": count}
            for reason, count in reason_counts.most_common()
        ],
        "by_subject": [
            {
                "subject": subject,
                "count": len(rows),
                "reasons": [
                    {"reason": reason, "count": count}
                    for reason, count in Counter(
                        str(row.get("todo_reason", "")).strip() or "未记录原因"
                        for row in rows
                    ).most_common()
                ],
            }
            for subject, rows in sorted(
                subject_buckets.items(),
                key=lambda item: (
                    -len(item[1]),
                    max(str(row.get("todo_moved_at") or row.get("updated_at") or "") for row in item[1]),
                ),
            )
        ],
        "recent": [
            {
                "message_id": str(row.get("message_id", "")).strip(),
                "from_email": str(row.get("from_email", "")).strip(),
                "subject": str(row.get("subject", "")).strip(),
                "reason": str(row.get("todo_reason", "")).strip() or "未记录原因",
                "todo_folder": str(row.get("todo_folder", "")).strip(),
                "related_order_no": str(row.get("related_order_no", "")).strip(),
                "moved_at": str(row.get("todo_moved_at") or row.get("updated_at") or "").strip() or None,
            }
            for row in sorted_rows[:20]
        ],
    }


def _primer_processing_summary(emails: list[dict]) -> dict:
    primer_rows = [
        row
        for row in emails
        if str(row.get("todo_folder", "")).strip() == "引探待处理"
        and (bool(row.get("moved_to_todo")) or str(row.get("todo_reason", "")).strip())
    ]
    subject_buckets: dict[str, list[dict]] = {}
    for row in primer_rows:
        subject = str(row.get("subject", "")).strip() or "无主题"
        subject_buckets.setdefault(subject, []).append(row)
    sorted_rows = sorted(
        primer_rows,
        key=lambda row: str(row.get("todo_moved_at") or row.get("updated_at") or ""),
        reverse=True,
    )
    return {
        "total": len(primer_rows),
        "by_subject": [
            {
                "subject": subject,
                "count": len(rows),
                "reasons": [
                    {"reason": reason, "count": count}
                    for reason, count in Counter(
                        str(row.get("todo_reason", "")).strip() or "未记录原因"
                        for row in rows
                    ).most_common()
                ],
            }
            for subject, rows in sorted(
                subject_buckets.items(),
                key=lambda item: (
                    -len(item[1]),
                    max(str(row.get("todo_moved_at") or row.get("updated_at") or "") for row in item[1]),
                ),
            )
        ],
        "recent": [
            {
                "message_id": str(row.get("message_id", "")).strip(),
                "from_email": str(row.get("from_email", "")).strip(),
                "subject": str(row.get("subject", "")).strip(),
                "reason": str(row.get("todo_reason", "")).strip() or "未记录原因",
                "todo_folder": str(row.get("todo_folder", "")).strip(),
                "related_order_no": str(row.get("related_order_no", "")).strip(),
                "moved_at": str(row.get("todo_moved_at") or row.get("updated_at") or "").strip() or None,
            }
            for row in sorted_rows[:20]
        ],
    }


def _ordered_orders_summary(orders: list[dict]) -> dict:
    ordered_rows = [
        row
        for row in orders
        if str(row.get("status", "")).strip() == "MES已确定" and str(row.get("order_no", "")).strip()
    ]
    sorted_rows = sorted(
        ordered_rows,
        key=lambda row: str(row.get("updated_at") or row.get("created_at") or ""),
        reverse=True,
    )
    return {
        "total": len(ordered_rows),
        "recent": [
            {
                "order_no": str(row.get("order_no", "")).strip(),
                "customer_name": str(row.get("customer_name", "")).strip(),
                "customer_unit": str(row.get("customer_unit", "")).strip(),
                "price": str(row.get("price", "")).strip() or "0.00",
                "status": str(row.get("status", "")).strip() or "unknown",
                "updated_at": str(row.get("updated_at") or row.get("created_at") or "").strip() or None,
            }
            for row in sorted_rows[:20]
        ],
    }


def _waiting_confirmation_summary(orders: list[dict]) -> dict:
    waiting_rows = [
        row
        for row in orders
        if str(row.get("status", "")).strip() == "待确定" and str(row.get("order_no", "")).strip()
    ]
    sorted_rows = sorted(
        waiting_rows,
        key=lambda row: str(row.get("updated_at") or row.get("created_at") or ""),
        reverse=True,
    )
    return {
        "total": len(waiting_rows),
        "recent": [
            {
                "order_no": str(row.get("order_no", "")).strip(),
                "customer_name": str(row.get("customer_name", "")).strip(),
                "customer_unit": str(row.get("customer_unit", "")).strip(),
                "price": str(row.get("price", "")).strip() or "0.00",
                "status": str(row.get("status", "")).strip() or "unknown",
                "updated_at": str(row.get("updated_at") or row.get("created_at") or "").strip() or None,
            }
            for row in sorted_rows[:20]
        ],
    }


@dataclass
class EmailOrderOptions:
    email: str
    password: str
    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    mail_web_url: str
    folder: str
    todo_folder: str
    attachment_name_contains: Optional[str]
    attachment_filter_primer_order_only: bool
    download_dir: Path
    export_dir: Path
    guest_message_path: Path
    sales_list_path: Path
    emails_store_path: Path
    orders_store_path: Path
    web_url: str
    web_user: str
    web_password: str
    show_browser: bool
    eta_days: int
    mail_login_account: Optional[str] = None
    mail_login_password: Optional[str] = None
    mail_auth_state_path: Optional[Path] = None
    rag_corpus_dir: Optional[Path] = None


class EmailOrderService:
    def run(self, options: EmailOrderOptions, logger: Logger = default_logger) -> dict:
        unset_proxy_env()
        ensure_runtime_dirs(options)
        run_followup_confirmation_step(options, logger=logger)
        ### 下载所有附件 ####
        source_mails = download_source_mails_step(options, logger=logger)
        pending_attachment_reviews = load_active_attachment_review_rows(options.emails_store_path)
        if has_no_work(source_mails, options) and not pending_attachment_reviews:
            logger("本轮无可处理的未读邮件")
            return {"status": "no_work", "processed_new_orders": 0, "confirmed_orders": 0}

        persist_source_mail_records(source_mails, options)

        review_confirmed_order_numbers: list[str] = []
        confirmed_order_numbers: list[str] = []
        should_open_mes = bool(source_mails or collect_unified_confirmation_candidates(options))
        if should_open_mes:
            with mes_session(options, logger=logger) as session:
                review_confirmed_order_numbers = process_attachment_review_confirmations(options, logger=logger, session=session)
                for source_mail in source_mails:
                    process_source_mail_step(source_mail, session, options, logger=logger)
                confirmed_order_numbers = run_unified_order_confirmation_step(session, options, logger=logger)
        else:
            review_confirmed_order_numbers = process_attachment_review_confirmations(options, logger=logger)
            if review_confirmed_order_numbers and collect_unified_confirmation_candidates(options):
                with mes_session(options, logger=logger) as session:
                    confirmed_order_numbers = run_unified_order_confirmation_step(session, options, logger=logger)

        logger("Skill 执行完成")
        if source_mails:
            logger(f"本轮处理新订单邮件数: {len(source_mails)}")
        if confirmed_order_numbers:
            logger(f"本轮执行订单确认数: {len(confirmed_order_numbers)}")
        if review_confirmed_order_numbers:
            logger(f"本轮附件修正确认继续处理数: {len(review_confirmed_order_numbers)}")
        return {
            "status": "ok",
            "processed_new_orders": len(source_mails),
            "confirmed_orders": len(confirmed_order_numbers) + len(review_confirmed_order_numbers),
        }

    def runtime_status(
        self,
        *,
        emails_store_path: Path | None = None,
        orders_store_path: Path | None = None,
    ) -> dict:
        resolved_emails = (emails_store_path or DEFAULT_EMAILS_DB_PATH).expanduser().resolve()
        resolved_orders = (orders_store_path or DEFAULT_ORDERS_DB_PATH).expanduser().resolve()
        email_store = describe_runtime_store(resolved_emails)
        order_store = describe_runtime_store(resolved_orders)

        emails = load_rows(resolved_emails)
        orders = load_rows(resolved_orders)
        attachment_reviews = attachment_review_status_summary(emails)
        todo_summary = _todo_email_summary(emails)
        primer_processing_summary = _primer_processing_summary(emails)
        ordered_summary = _ordered_orders_summary(orders)
        waiting_confirmation_summary = _waiting_confirmation_summary(orders)

        order_by_status: dict[str, int] = {}
        for row in orders:
            status = str(row.get("status", "")).strip() or "unknown"
            order_by_status[status] = order_by_status.get(status, 0) + 1

        latest_email_update = max(
            (str(row.get("updated_at", "")).strip() for row in emails if str(row.get("updated_at", "")).strip()),
            default="",
        )
        latest_order_update = max(
            (str(row.get("updated_at", "")).strip() for row in orders if str(row.get("updated_at", "")).strip()),
            default="",
        )

        return {
            "status": "ok",
            "stores": {
                "emails_store_path": email_store["requested_path"],
                "orders_store_path": order_store["requested_path"],
                "emails_db_path": email_store["db_path"],
                "orders_db_path": order_store["db_path"],
                "emails_store_backend": "sqlite",
                "orders_store_backend": "sqlite",
            },
            "emails": {
                "total": len(emails),
                "processed": sum(1 for row in emails if bool(row.get("is_processed", False))),
                "unprocessed": sum(1 for row in emails if not bool(row.get("is_processed", False))),
                "latest_updated_at": latest_email_update or None,
                "todo": todo_summary,
            },
            "workflow": {
                "total_emails": len(emails),
                "processed_emails": sum(1 for row in emails if bool(row.get("is_processed", False))),
                "todo_emails": todo_summary["total"],
                "primer_order_total": len([row for row in orders if str(row.get("order_no", "")).strip()]),
                "confirmed_order_total": ordered_summary["total"],
                "waiting_confirmation_total": waiting_confirmation_summary["total"],
                "todo_by_reason": todo_summary["by_reason"],
                "primer_processing_emails": primer_processing_summary["total"],
                "primer_processing_by_subject": primer_processing_summary["by_subject"],
                "recent_primer_processing_emails": primer_processing_summary["recent"],
                "ordered_orders": ordered_summary,
                "waiting_confirmation_orders": waiting_confirmation_summary,
            },
            "orders": {
                "total": len(orders),
                "by_status": order_by_status,
                "latest_updated_at": latest_order_update or None,
                "ordered_orders": ordered_summary,
                "waiting_confirmation_orders": waiting_confirmation_summary,
            },
            "attachment_reviews": {
                "source": "emails.db",
                "tracking": "email_payload",
                "total": attachment_reviews["total"],
                "active": attachment_reviews["active"],
                "by_status": attachment_reviews["by_status"],
                "latest_updated_at": attachment_reviews["latest_updated_at"],
            },
        }
