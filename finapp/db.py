"""SQLite storage. Money is stored as integer minor units (pence, cents) to avoid float errors."""
import sqlite3
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    institution TEXT NOT NULL,
    country     TEXT NOT NULL,              -- ISO code: GB, CA, PT ...
    currency    TEXT NOT NULL,              -- ISO code: GBP, CAD, EUR ...
    kind        TEXT NOT NULL CHECK (kind IN
                ('current','savings','credit_card','isa','investment','pension','loan')),
    owner       TEXT NOT NULL DEFAULT 'joint', -- free text label, e.g. 'me', 'partner', 'joint'
    importer    TEXT,                       -- preferred importer name, optional
    active      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS categories (
    id     INTEGER PRIMARY KEY,
    name   TEXT NOT NULL UNIQUE,
    kind   TEXT NOT NULL CHECK (kind IN ('income','expense','transfer'))
);

CREATE TABLE IF NOT EXISTS rules (
    id          INTEGER PRIMARY KEY,
    pattern     TEXT NOT NULL,              -- case-insensitive substring of the description
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    priority    INTEGER NOT NULL DEFAULT 100,
    UNIQUE (pattern, category_id)
);

CREATE TABLE IF NOT EXISTS imports (
    id          INTEGER PRIMARY KEY,
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    filename    TEXT NOT NULL,
    importer    TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    imported_at TEXT NOT NULL DEFAULT (datetime('now')),
    rows_total  INTEGER NOT NULL,
    rows_new    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id           INTEGER PRIMARY KEY,
    account_id   INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    date         TEXT NOT NULL,             -- YYYY-MM-DD
    amount_minor INTEGER NOT NULL,          -- negative = money out
    currency     TEXT NOT NULL,
    description  TEXT NOT NULL,
    category_id  INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    category_locked INTEGER NOT NULL DEFAULT 0, -- 1 once a person sets it by hand
    import_id    INTEGER REFERENCES imports(id) ON DELETE SET NULL,
    fingerprint  TEXT NOT NULL,
    notes        TEXT,
    UNIQUE (account_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS ix_txn_date ON transactions(date);

-- Point-in-time values for accounts without usable transactions (pensions, ISAs, investments)
CREATE TABLE IF NOT EXISTS balances (
    id           INTEGER PRIMARY KEY,
    account_id   INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    date         TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    note         TEXT,
    UNIQUE (account_id, date)
);

-- 1 unit of `currency` = `rate` units of the base currency, from `date` onwards
CREATE TABLE IF NOT EXISTS fx_rates (
    date     TEXT NOT NULL,
    currency TEXT NOT NULL,
    base     TEXT NOT NULL,
    rate     REAL NOT NULL,
    PRIMARY KEY (date, currency, base)
);
"""

DEFAULT_CATEGORIES = [
    ("Salary", "income"), ("Other income", "income"), ("Interest & dividends", "income"),
    ("Groceries", "expense"), ("Eating out", "expense"), ("Housing", "expense"),
    ("Utilities", "expense"), ("Transport", "expense"), ("Shopping", "expense"),
    ("Health", "expense"), ("Children", "expense"), ("Travel", "expense"),
    ("Subscriptions", "expense"), ("Insurance", "expense"), ("Taxes & fees", "expense"),
    ("Cash", "expense"), ("Other spending", "expense"),
    ("Transfer between own accounts", "transfer"), ("Savings & investments", "transfer"),
    ("Credit card payment", "transfer"),
]

# Generic merchant hints for the UK, Canada and Portugal. People refine these in the UI.
DEFAULT_RULES = [
    ("TESCO", "Groceries"), ("SAINSBURY", "Groceries"), ("ASDA", "Groceries"),
    ("WAITROSE", "Groceries"), ("LIDL", "Groceries"), ("ALDI", "Groceries"),
    ("M&S", "Groceries"), ("OCADO", "Groceries"), ("LOBLAWS", "Groceries"),
    ("METRO", "Groceries"), ("SOBEYS", "Groceries"), ("CONTINENTE", "Groceries"),
    ("PINGO DOCE", "Groceries"), ("INTERMARCHE", "Groceries"), ("MERCADONA", "Groceries"),
    ("DELIVEROO", "Eating out"), ("UBER EATS", "Eating out"), ("UBER *EATS", "Eating out"), ("JUST EAT", "Eating out"),
    ("TIM HORTONS", "Eating out"), ("STARBUCKS", "Eating out"), ("PRET", "Eating out"),
    ("TFL", "Transport"), ("TRAINLINE", "Transport"), ("UBER", "Transport"),
    ("SHELL", "Transport"), ("BP ", "Transport"), ("GALP", "Transport"), ("VIA VERDE", "Transport"),
    ("NETFLIX", "Subscriptions"), ("SPOTIFY", "Subscriptions"), ("DISNEY", "Subscriptions"),
    ("AMAZON PRIME", "Subscriptions"), ("APPLE.COM", "Subscriptions"),
    ("AMAZON", "Shopping"), ("AMZN", "Shopping"),
    ("COUNCIL TAX", "Housing"), ("MORTGAGE", "Housing"), (" RENT ", "Housing"),
    ("BRITISH GAS", "Utilities"), ("OCTOPUS", "Utilities"), ("THAMES WATER", "Utilities"),
    ("EDP", "Utilities"), ("HYDRO", "Utilities"),
    ("BOOTS", "Health"), ("FARMACIA", "Health"),
    ("HMRC", "Taxes & fees"), ("FINANCAS", "Taxes & fees"),
    ("SALARY", "Salary"), ("PAYROLL", "Salary"), ("ORDENADO", "Salary"),
    ("INTEREST CHARGED", "Taxes & fees"), ("INTEREST", "Interest & dividends"), ("DIVIDEND", "Interest & dividends"),
    ("ATM", "Cash"), ("CASH", "Cash"), ("LEVANTAMENTO", "Cash"),
    ("HSBC CREDIT CARD", "Credit card payment"), ("PAYMENT - THANK YOU", "Credit card payment"),
    ("PAYMENT RECEIVED - THANK YOU", "Credit card payment"), ("HSBC BNK VSA", "Credit card payment"), ("PAGAMENTO AUTOMATICO", "Credit card payment"), ("RBC VISA", "Credit card payment"),
    ("AJ BELL", "Savings & investments"), ("A J BELL", "Savings & investments"),
    (" ISA ", "Savings & investments"),
]


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or config.db_path()))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init(conn)
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0:
        conn.executemany("INSERT INTO categories(name, kind) VALUES (?, ?)", DEFAULT_CATEGORIES)
        ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM categories")}
        conn.executemany(
            "INSERT OR IGNORE INTO rules(pattern, category_id) VALUES (?, ?)",
            [(p, ids[c]) for p, c in DEFAULT_RULES],
        )
    conn.commit()
