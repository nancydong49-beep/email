from __future__ import annotations

from datetime import datetime
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[2]
APP_DIR = BASE_DIR / "app"
DATA_DIR = BASE_DIR / "data"
TESTS_DIR = BASE_DIR / "tests"
SCRIPTS_DIR = BASE_DIR / "scripts"

DEFAULT_INPUT_DIR = DATA_DIR / "input"
DEFAULT_OUTPUT_ROOT = DATA_DIR / "output"
DEFAULT_LOG_DIR = DATA_DIR / "logs"
DEFAULT_RUNTIME_DIR = DATA_DIR / "runtime"
DEFAULT_RAG_DIR = DATA_DIR / "rag"
DEFAULT_EMAILS_DB_PATH = DEFAULT_RUNTIME_DIR / "emails.db"
DEFAULT_ORDERS_DB_PATH = DEFAULT_RUNTIME_DIR / "orders.db"
DEFAULT_MAIL_AUTH_STATE_PATH = DEFAULT_RUNTIME_DIR / "auth.json"
DEFAULT_GUEST_MESSAGE_PATH = DEFAULT_RUNTIME_DIR / "guest_message.xlsx"
DEFAULT_SALES_LIST_PATH = DEFAULT_RUNTIME_DIR / "SalesList.xlsx"


def timestamped_output_dir(root: Path | None = None) -> Path:
    target_root = root or DEFAULT_OUTPUT_ROOT
    return target_root / datetime.now().strftime("%Y%m%d_%H%M%S")
