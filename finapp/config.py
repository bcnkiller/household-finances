"""Settings come from environment variables only, so nothing personal lives in the repo.

FINAPP_DATA_DIR       where the SQLite database lives. Default: ~/FinancialAppData
                      (deliberately outside OneDrive/iCloud so it is not synced).
FINAPP_BASE_CURRENCY  currency all reports are converted into. Default: GBP.
"""
import os
from pathlib import Path


def data_dir() -> Path:
    d = Path(os.environ.get("FINAPP_DATA_DIR", Path.home() / "FinancialAppData")).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "finances.db"


def base_currency() -> str:
    return os.environ.get("FINAPP_BASE_CURRENCY", "GBP").upper()
