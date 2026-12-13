"""Import pipeline, categorisation, currency conversion and reports.

Everything that writes transactions goes through `ingest()`, whether the ParsedTxn came
from a file or (later) from a bank API, so dedupe and categorisation behave the same.
"""
import hashlib
import re
import sqlite3
from collections import Counter, defaultdict
from decimal import Decimal

from . import config
from .importers import BY_NAME, ImportError_, ParsedTxn, detect


def to_minor(amount: Decimal) -> int:
    return int((amount * 100).quantize(Decimal("1")))


def _normalise(desc: str) -> str:
    return re.sub(r"\s+", " ", desc.upper()).strip()


def fingerprint(t: ParsedTxn, occurrence: int) -> str:
    """Same date+amount+description = same transaction. `occurrence` keeps two genuinely
    identical purchases on one day (2 coffees) apart, while re-importing a file or an
    overlapping statement still dedupes."""
    key = f"{t.date.isoformat()}|{to_minor(t.amount)}|{_normalise(t.description)}|{occurrence}"
    return hashlib.sha256(key.encode()).hexdigest()[:32]


# ---------------------------------------------------------------- categorisation

def load_rules(conn: sqlite3.Connection):
    return conn.execute(
        "SELECT r.pattern, r.category_id FROM rules r ORDER BY r.priority, LENGTH(r.pattern) DESC"
    ).fetchall()


def categorise(description: str, amount_minor: int, rules) -> int | None:
    d = _normalise(description)
    for r in rules:
        if r["pattern"].upper() in d:
            return r["category_id"]
    return None


def recategorise_all(conn: sqlite3.Connection) -> int:
    """Re-apply rules to every transaction a person hasn't categorised by hand."""
    rules = load_rules(conn)
    n = 0
    for t in conn.execute("SELECT id, description, amount_minor, category_id FROM transactions "
                          "WHERE category_locked = 0").fetchall():
        cat = categorise(t["description"], t["amount_minor"], rules)
        if cat != t["category_id"]:
            conn.execute("UPDATE transactions SET category_id = ? WHERE id = ?", (cat, t["id"]))
            n += 1
    conn.commit()
    return n


# ---------------------------------------------------------------- import

def ingest(conn: sqlite3.Connection, account_id: int, txns: list[ParsedTxn],
           source: str, importer: str, file_sha256: str = "") -> dict:
    acct = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if not acct:
        raise ValueError(f"No account {account_id}")
    rules = load_rules(conn)
    cur = conn.execute(
        "INSERT INTO imports(account_id, filename, importer, file_sha256, rows_total, rows_new) "
        "VALUES (?,?,?,?,?,0)", (account_id, source, importer, file_sha256, len(txns)))
    import_id = cur.lastrowid
    seen: Counter = Counter()
    new = 0
    for t in txns:
        base = (t.date, to_minor(t.amount), _normalise(t.description))
        seen[base] += 1
        minor = to_minor(t.amount)
        res = conn.execute(
            "INSERT OR IGNORE INTO transactions(account_id, date, amount_minor, currency, description, "
            "category_id, import_id, fingerprint) VALUES (?,?,?,?,?,?,?,?)",
            (account_id, t.date.isoformat(), minor, (t.currency or acct["currency"]).upper(),
             t.description, categorise(t.description, minor, rules), import_id,
             fingerprint(t, seen[base])))
        new += res.rowcount
    conn.execute("UPDATE imports SET rows_new = ? WHERE id = ?", (new, import_id))
    conn.commit()
    return {"import_id": import_id, "total": len(txns), "new": new, "duplicates": len(txns) - new}


def import_file(conn, account_id: int, data: bytes, filename: str, importer_name: str | None = None):
    imp = BY_NAME.get(importer_name) if importer_name else detect(data, filename)
    if imp is None:
        raise ImportError_("Couldn't recognise this file. Try choosing the format by hand.")
    txns, check = imp.parse_checked(data, filename)
    if not txns and not (check and check.get("ok")):
        raise ImportError_(f"No transactions found ({imp.label}).")
    result = ingest(conn, account_id, txns, filename, imp.name, hashlib.sha256(data).hexdigest())
    result["importer"] = imp.label
    result["check"] = check
    return result


# ---------------------------------------------------------------- currency

class FX:
    """Converts into the base currency using the latest rate on or before a date."""

    def __init__(self, conn: sqlite3.Connection, base: str | None = None):
        self.base = (base or config.base_currency()).upper()
        self.rates = defaultdict(list)
        for r in conn.execute("SELECT date, currency, rate FROM fx_rates WHERE base = ? ORDER BY date",
                              (self.base,)):
            self.rates[r["currency"]].append((r["date"], r["rate"]))
        self.missing: set[str] = set()

    def rate(self, currency: str, on: str) -> float | None:
        if currency == self.base:
            return 1.0
        series = self.rates.get(currency)
        if not series:
            self.missing.add(currency)
            return None
        best = series[0][1]  # before the first known rate, use the earliest one
        for d, r in series:
            if d > on:
                break
            best = r
        return best

    def convert(self, minor: int, currency: str, on: str) -> int | None:
        r = self.rate(currency, on)
        return None if r is None else round(minor * r)


# ---------------------------------------------------------------- reports

def monthly_summary(conn, months: int = 12, owner: str | None = None):
    """Income and spending per month in the base currency. Transfers are excluded."""
    fx = FX(conn)
    q = ("SELECT t.date, t.amount_minor, t.currency, c.kind FROM transactions t "
         "JOIN accounts a ON a.id = t.account_id LEFT JOIN categories c ON c.id = t.category_id "
         "WHERE (c.kind IS NULL OR c.kind != 'transfer')")
    args: list = []
    if owner:
        q += " AND a.owner = ?"
        args.append(owner)
    by_month: dict[str, dict[str, int]] = defaultdict(lambda: {"income": 0, "spending": 0})
    for r in conn.execute(q, args):
        v = fx.convert(r["amount_minor"], r["currency"], r["date"])
        if v is None:
            continue
        m = r["date"][:7]
        if r["kind"] == "income" or (r["kind"] is None and v > 0):
            by_month[m]["income"] += v
        else:
            by_month[m]["spending"] += -v
    keys = sorted(by_month)[-months:]
    return [{"month": k, **by_month[k], "net": by_month[k]["income"] - by_month[k]["spending"]}
            for k in keys], fx


def spending_by_category(conn, start: str, end: str, owner: str | None = None):
    fx = FX(conn)
    q = ("SELECT t.date, t.amount_minor, t.currency, COALESCE(c.name, 'Uncategorised') AS cat, "
         "c.kind FROM transactions t JOIN accounts a ON a.id = t.account_id "
         "LEFT JOIN categories c ON c.id = t.category_id "
         "WHERE t.date >= ? AND t.date < ? AND (c.kind IS NULL OR c.kind = 'expense')")
    args: list = [start, end]
    if owner:
        q += " AND a.owner = ?"
        args.append(owner)
    totals: Counter = Counter()
    for r in conn.execute(q, args):
        v = fx.convert(r["amount_minor"], r["currency"], r["date"])
        if v is not None and (r["kind"] == "expense" or v < 0):
            totals[r["cat"]] += -v
    return sorted(((k, v) for k, v in totals.items() if v > 0), key=lambda x: -x[1]), fx


def net_worth(conn):
    """Latest value of each account in the base currency.
    Accounts with balance snapshots use the newest snapshot; others use the sum of transactions."""
    fx = FX(conn)
    rows = []
    for a in conn.execute("SELECT * FROM accounts WHERE active = 1 ORDER BY kind, name"):
        snap = conn.execute("SELECT date, amount_minor FROM balances WHERE account_id = ? "
                            "ORDER BY date DESC LIMIT 1", (a["id"],)).fetchone()
        if snap:
            native, as_of, source = snap["amount_minor"], snap["date"], "snapshot"
        else:
            r = conn.execute("SELECT COALESCE(SUM(amount_minor),0) s, MAX(date) d FROM transactions "
                             "WHERE account_id = ?", (a["id"],)).fetchone()
            native, as_of, source = r["s"], r["d"] or "", "transactions"
        rows.append({"account": a, "native": native, "as_of": as_of, "source": source,
                     "base": fx.convert(native, a["currency"], as_of or "9999")})
    return rows, fx


def net_worth_history(conn):
    """Month-end net worth from balance snapshots (carried forward) plus running transaction sums."""
    fx = FX(conn)
    accounts = conn.execute("SELECT * FROM accounts WHERE active = 1").fetchall()
    months: set[str] = set()
    series = {}
    for a in accounts:
        snaps = conn.execute("SELECT date, amount_minor FROM balances WHERE account_id = ? ORDER BY date",
                             (a["id"],)).fetchall()
        if snaps:
            pts = [(s["date"][:7], s["amount_minor"]) for s in snaps]
        else:
            pts, run = [], 0
            for r in conn.execute("SELECT substr(date,1,7) m, SUM(amount_minor) s FROM transactions "
                                  "WHERE account_id = ? GROUP BY m ORDER BY m", (a["id"],)):
                run += r["s"]
                pts.append((r["m"], run))
        series[a["id"]] = (a["currency"], dict(pts))
        months.update(m for m, _ in pts)
    out = []
    last: dict[int, int] = {}
    for m in sorted(months):
        total = 0
        for aid, (cur, pts) in series.items():
            if m in pts:
                last[aid] = pts[m]
            if aid in last:
                total += fx.convert(last[aid], cur, f"{m}-28") or 0
        out.append({"month": m, "value": total})
    return out, fx
