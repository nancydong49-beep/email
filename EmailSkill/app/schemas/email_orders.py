from __future__ import annotations

from pydantic import BaseModel


class EmailOrderRequest(BaseModel):
    folder: str | None = None
    todo_folder: str | None = None
    attachment_name_contains: str | None = None
    attachment_filter_primer_order_only: bool = False
    download_dir: str | None = None
    export_dir: str | None = None
    guest_message_path: str | None = None
    sales_list_path: str | None = None
    emails_store_path: str | None = None
    orders_store_path: str | None = None
    show_browser: bool = False
    eta_days: int = 4
    mail_auth_state_path: str | None = None
    rag_corpus_dir: str | None = None
