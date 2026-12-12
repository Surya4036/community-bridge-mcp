"""Environment configuration (SPEC section 9)."""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "community_bridge.db"
DEMO_DB_PATH = PROJECT_ROOT / "data" / "demo.db"


def db_path() -> Path:
    value = os.environ.get("CB_DB_PATH")
    return Path(value) if value else DEFAULT_DB_PATH


def staff_id() -> str | None:
    return os.environ.get("CB_STAFF_ID")


def log_file() -> str | None:
    return os.environ.get("CB_LOG_FILE") or None
