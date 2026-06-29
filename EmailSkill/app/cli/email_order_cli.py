from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Sequence

from app.core.paths import (
    DEFAULT_EMAILS_DB_PATH,
    DEFAULT_INPUT_DIR,
    DEFAULT_MAIL_AUTH_STATE_PATH,
    DEFAULT_OUTPUT_ROOT,
    DEFAULT_ORDERS_DB_PATH,
    DEFAULT_GUEST_MESSAGE_PATH,
    DEFAULT_SALES_LIST_PATH,
)
from app.services.email_order_service import EmailOrderOptions, EmailOrderService


def log(message: str) -> None:
    print(message, flush=True)


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="报价流程自动化 Skill")

    parser.add_argument("--email", default=os.getenv("ALIYUN_EMAIL"), required=False, help="阿里邮箱账号")
    parser.add_argument("--password", default=os.getenv("ALIYUN_EMAIL_PASSWORD"), required=False, help="邮箱授权码")
    parser.add_argument(
        "--mail-login-account",
        default=os.getenv("ALIYUN_WEBMAIL_ACCOUNT"),
        required=False,
        help="邮箱网页版登录账号（未提供时默认使用 --email）",
    )
    parser.add_argument(
        "--mail-login-password",
        default=os.getenv("ALIYUN_WEBMAIL_PASSWORD"),
        required=False,
        help="邮箱网页版登录密码（未提供时默认使用 --password）",
    )
    parser.add_argument(
        "--mail-auth-state-path",
        default=os.getenv("ALIYUN_WEBMAIL_AUTH_STATE", str(DEFAULT_MAIL_AUTH_STATE_PATH)),
        required=False,
        help="邮箱网页版登录态文件（首次登录后自动保存，后续自动复用）",
    )
    parser.add_argument("--imap-host", default=os.getenv("ALIYUN_IMAP_HOST", "imap.qiye.aliyun.com"))
    parser.add_argument("--imap-port", type=int, default=int(os.getenv("ALIYUN_IMAP_PORT", "993")))
    parser.add_argument("--smtp-host", default=os.getenv("ALIYUN_SMTP_HOST", "smtp.qiye.aliyun.com"))
    parser.add_argument("--smtp-port", type=int, default=int(os.getenv("ALIYUN_SMTP_PORT", "465")))
    parser.add_argument(
        "--mail-web-url",
        default=os.getenv("ALIYUN_WEBMAIL_URL", "https://qiye.aliyun.com/alimail/"),
        help="企业邮箱网页版地址（保留参数兼容性）",
    )
    parser.add_argument("--folder", default=os.getenv("ALIYUN_EMAIL_FOLDER", "INBOX"))
    parser.add_argument("--todo-folder", default=os.getenv("ALIYUN_TODO_FOLDER", "待办邮件"), help="导入失败时移动目标文件夹")
    parser.add_argument(
        "--attachment-name-contains",
        default=os.getenv("SKILL_ATTACHMENT_NAME_CONTAINS"),
        help="附件名包含关键词（可选）",
    )
    parser.add_argument(
        "--attachment-filter-primer-order-only",
        action="store_true",
        default=_env_flag("SKILL_ATTACHMENT_FILTER_PRIMER_ORDER_ONLY"),
        help="只处理附件结构看起来像引物订购单的邮件",
    )
    parser.add_argument("--download-dir", default=os.getenv("SKILL_DOWNLOAD_DIR", str(DEFAULT_INPUT_DIR)))
    parser.add_argument("--export-dir", default=os.getenv("SKILL_EXPORT_DIR", str(DEFAULT_OUTPUT_ROOT)))
    parser.add_argument(
        "--guest-message-path",
        default=os.getenv("SKILL_GUEST_MESSAGE_PATH", str(DEFAULT_GUEST_MESSAGE_PATH)),
        help="客户主数据Excel（用于匹配默认业务员）",
    )
    parser.add_argument(
        "--sales-list-path",
        default=os.getenv("SKILL_SALES_LIST_PATH", str(DEFAULT_SALES_LIST_PATH)),
        help="客户是否需邮件确认Excel（客户单位/是否直接合成）",
    )
    parser.add_argument(
        "--emails-store-path",
        default=os.getenv("SKILL_EMAILS_STORE_PATH", str(DEFAULT_EMAILS_DB_PATH)),
        help="邮件表存储路径（SQLite 或旧 JSON 兼容路径）",
    )
    parser.add_argument(
        "--orders-store-path",
        default=os.getenv("SKILL_ORDERS_STORE_PATH", str(DEFAULT_ORDERS_DB_PATH)),
        help="订单表存储路径（SQLite 或旧 JSON 兼容路径）",
    )
    parser.add_argument("--web-url", default=os.getenv("DY_WEB_URL", ""))
    parser.add_argument("--web-user", default=os.getenv("DY_WEB_USER"))
    parser.add_argument("--web-password", default=os.getenv("DY_WEB_PASSWORD"))
    parser.add_argument("--show-browser", action="store_true", help="已废弃，保留参数兼容性")
    parser.add_argument("--eta-days", type=int, default=4, help="预计完成自然日（用于邮件文案）")
    parser.add_argument(
        "--poll_interval_minutes",
        type=float,
        default=float(os.getenv("SKILL_POLL_INTERVAL_MINUTES", "0")),
        help="轮询间隔（分钟）；>0 时循环执行",
    )
    parser.add_argument(
        "--poll_interval_seconds",
        type=int,
        default=int(os.getenv("SKILL_POLL_INTERVAL_SECONDS", "0")),
        help="轮询间隔（秒）；默认0为单次执行，>0 时循环执行，优先级高于分钟参数",
    )
    return parser


def build_options(args: argparse.Namespace) -> EmailOrderOptions:
    project_root = Path(__file__).resolve().parents[2]
    return EmailOrderOptions(
        email=args.email,
        password=args.password,
        imap_host=args.imap_host,
        imap_port=args.imap_port,
        smtp_host=args.smtp_host,
        smtp_port=args.smtp_port,
        mail_web_url=args.mail_web_url,
        folder=args.folder,
        todo_folder=args.todo_folder,
        attachment_name_contains=args.attachment_name_contains,
        attachment_filter_primer_order_only=args.attachment_filter_primer_order_only,
        download_dir=Path(args.download_dir).expanduser().resolve(),
        export_dir=Path(args.export_dir).expanduser().resolve(),
        guest_message_path=Path(args.guest_message_path).expanduser().resolve(),
        sales_list_path=Path(args.sales_list_path).expanduser().resolve(),
        emails_store_path=Path(args.emails_store_path).expanduser().resolve(),
        orders_store_path=Path(args.orders_store_path).expanduser().resolve(),
        web_url=args.web_url,
        web_user=args.web_user,
        web_password=args.web_password,
        show_browser=args.show_browser,
        eta_days=args.eta_days,
        mail_login_account=args.mail_login_account,
        mail_login_password=args.mail_login_password,
        mail_auth_state_path=Path(args.mail_auth_state_path).expanduser().resolve(),
        rag_corpus_dir=project_root / "data" / "rag",
    )


def _poll_interval_seconds(args: argparse.Namespace) -> float:
    seconds = max(0, int(getattr(args, "poll_interval_seconds", 0) or 0))
    if seconds > 0:
        return float(seconds)
    minutes = max(0.0, float(getattr(args, "poll_interval_minutes", 0) or 0))
    return minutes * 60.0


def run_skill(args: argparse.Namespace) -> int:
    """
    启动邮件订单处理服务。
    """
    options = build_options(args)
    service = EmailOrderService()
    interval_seconds = _poll_interval_seconds(args)

    if interval_seconds <= 0:
        service.run(options, logger=log)
        return 0

    try:
        while True:
            service.run(options, logger=log)
            log(f"等待 {int(interval_seconds)} 秒后开始下一轮")
            time.sleep(interval_seconds)
    except KeyboardInterrupt:
        log("轮询已停止")
        return 130

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not args.email or not args.password:
        print("错误：请提供 --email 和 --password（或环境变量 ALIYUN_EMAIL/ALIYUN_EMAIL_PASSWORD）", file=sys.stderr)
        return 2
    if not args.web_url or not args.web_user or not args.web_password:
        print("错误：请提供 --web-url、--web-user 和 --web-password（或环境变量 DY_WEB_URL/DY_WEB_USER/DY_WEB_PASSWORD）", file=sys.stderr)
        return 2
    return run_skill(args)
