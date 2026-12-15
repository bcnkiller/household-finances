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


# Some bank statements (HSBC UK current account) start a line with a payment-type code: "BP" bank payment,
# "DD" direct debit, "CR" credit, ")))" contactless... These say how money moved, not who to,
# so a rule must not match on the code alone: "BP Jane Doe" is not fuel from BP. Codes that do
# say what a line is (ATM, INT, CHG) are left out and still match rules.
PAYMENT_TYPE_CODES = {"BP", "OBP", "IBP", "DD", "SO", "CR", "DR", "TFR", "FPI", "FPO", "BGC",
                      "VIS", ")))", "PIM", "DEP", "SBT", "PAY", "MAE", "CPT", "VRP", "CHQ", "C/L"}


def _type_code_len(d: str) -> int:
    """Length of a leading payment-type code plus its space in a normalised description, else 0."""
    head, sep, rest = d.partition(" ")
    return len(head) + 1 if sep and rest and head in PAYMENT_TYPE_CODES else 0


def _rule_matches(pattern: str, d: str, code_len: int) -> bool:
    start = d.find(pattern)
    while start != -1:
        if start + len(pattern) > code_len:   # reaches past the type code into the payee
            return True
        start = d.find(pattern, start + 1)
    return False


def _has_type_codes(importer: str | None) -> bool:
    imp = BY_NAME.get(importer or "")
    return bool(imp and imp.type_codes)


def categorise(description: str, amount_minor: int, rules, type_codes: bool = False) -> int | None:
    """`type_codes`: the description starts with a payment-type code (see PAYMENT_TYPE_CODES).
    Only statements that write one set it: on a card statement "BP ..." is the petrol brand."""
    d = _normalise(description)
    code_len = _type_code_len(d) + 1 if type_codes and _type_code_len(d) else 0
    d = f" {d} "  # so a rule can mark a word edge with a space: " ISA " is not "ENVISAGE"
    for r in rules:
        if _rule_matches(r["pattern"].upper(), d, code_len):
            return r["category_id"]
    return None


def recategorise_all(conn: sqlite3.Connection) -> int:
    """Re-apply rules to every transaction a person hasn't categorised by hand."""
    rules = load_rules(conn)
    n = 0
    for t in conn.execute("SELECT t.id, t.description, t.amount_minor, t.category_id, i.importer "
                          "FROM transactions t LEFT JOIN imports i ON i.id = t.import_id "
                          "WHERE t.category_locked = 0").fetchall():
        cat = categorise(t["description"], t["amount_minor"], rules, _has_type_codes(t["importer"]))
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
    type_codes = _has_type_codes(importer)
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
             t.description, categorise(t.description, minor, rules, type_codes), import_id,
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


# ---------------------------------------------------------------- trends

_REF = re.compile(r"[*#/\\.,'\-]+")


def merchant_key(desc: str) -> str:
    """Group a bank description by merchant: upper case, drop reference numbers and
    card/location noise, keep the first two words ("TESCO STORES 3245 LONDON" -> "TESCO STORES")."""
    words = [w for w in _REF.sub(" ", desc.upper()).split() if not any(ch.isdigit() for ch in w)]
    return " ".join(words[:2]) or desc.strip().upper()[:24]


def _month_add(month: str, n: int) -> str:
    y, m = int(month[:4]), int(month[5:7]) - 1 + n
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}"


def _days_in(month: str) -> int:
    nxt = _month_add(month, 1)
    from datetime import date as _d
    return (_d(int(nxt[:4]), int(nxt[5:]), 1) - _d(int(month[:4]), int(month[5:]), 1)).days


def _spending_rows(conn, owner: str | None = None):
    """Expense transactions in the base currency (positive = money spent, refunds negative)."""
    fx = FX(conn)
    q = ("SELECT t.date, t.amount_minor, t.currency, t.description, t.account_id, "
         "COALESCE(c.name, 'Uncategorised') AS cat, c.kind FROM transactions t "
         "JOIN accounts a ON a.id = t.account_id LEFT JOIN categories c ON c.id = t.category_id "
         "WHERE (c.kind IS NULL OR c.kind = 'expense')")
    args: list = []
    if owner:
        q += " AND a.owner = ?"
        args.append(owner)
    rows = []
    for r in conn.execute(q, args):
        v = fx.convert(r["amount_minor"], r["currency"], r["date"])
        if v is None or (r["kind"] is None and v >= 0):
            continue
        rows.append({"date": r["date"], "month": r["date"][:7], "day": int(r["date"][8:10]),
                     "value": -v, "cat": r["cat"], "desc": r["description"]})
    return rows, fx


def account_coverage(conn):
    """Last transaction date per active account that has transactions."""
    return conn.execute(
        "SELECT a.name, MAX(t.date) AS last FROM accounts a JOIN transactions t ON t.account_id = a.id "
        "WHERE a.active = 1 GROUP BY a.id ORDER BY last").fetchall()


def spending_trends(conn, owner: str | None = None, baseline_months: int = 12):
    """Compare spending with the household's own usual level.

    * Month so far: each category's spending up to day D of the latest month, against the
      average spent by day D in the previous `baseline_months` months, and a projection for the
      whole month (spent so far + what usually comes after day D).
    * Last full month: each category against its average over the months before it.
    Only months that have spending data count towards an average.
    """
    rows, fx = _spending_rows(conn, owner)
    if not rows:
        return None, fx
    as_of = max(r["date"] for r in rows)
    cur = as_of[:7]
    day = int(as_of[8:10])
    complete = day >= _days_in(cur)
    have = {r["month"] for r in rows}

    full: dict[tuple[str, str], int] = defaultdict(int)     # (cat, month) -> spent
    to_day: dict[tuple[str, str], int] = defaultdict(int)   # (cat, month) -> spent by day D
    for r in rows:
        full[r["cat"], r["month"]] += r["value"]
        if r["day"] <= day:
            to_day[r["cat"], r["month"]] += r["value"]
    cats = sorted({r["cat"] for r in rows})

    def window(end_month: str) -> list[str]:
        return [m for m in (_month_add(end_month, -i) for i in range(1, baseline_months + 1)) if m in have]

    base_cur = window(cur)
    n = len(base_cur) or 1
    so_far = []
    for c in cats:
        spent = full[c, cur]
        usual_by_day = sum(to_day[c, m] for m in base_cur) / n
        usual_month = sum(full[c, m] for m in base_cur) / n
        projected = spent if complete else spent + max(0.0, usual_month - usual_by_day)
        if not spent and not usual_month:
            continue
        so_far.append({"cat": c, "spent": spent, "usual_by_day": round(usual_by_day),
                       "usual_month": round(usual_month), "projected": round(projected),
                       "diff": round(spent - usual_by_day)})
    so_far.sort(key=lambda x: -x["diff"])

    last = cur if complete else _month_add(cur, -1)
    base_last = window(last)
    m_last = len(base_last) or 1
    movers = []
    if last in have:
        for c in cats:
            spent = full[c, last]
            usual = sum(full[c, m] for m in base_last) / m_last
            if not spent and not usual:
                continue
            movers.append({"cat": c, "spent": spent, "usual": round(usual), "diff": round(spent - usual),
                           "pct": round(100 * (spent - usual) / usual) if usual > 0 else None})
        movers.sort(key=lambda x: -abs(x["diff"]))

    tot = lambda key, items: sum(x[key] for x in items)
    return {
        "as_of": as_of, "month": cur, "day": day, "days_in_month": _days_in(cur), "complete": complete,
        "baseline": base_cur, "so_far": so_far,
        "so_far_total": {"spent": tot("spent", so_far), "usual_by_day": tot("usual_by_day", so_far),
                         "usual_month": tot("usual_month", so_far), "projected": tot("projected", so_far)},
        "last_month": last if last in have else None, "last_baseline": base_last, "movers": movers,
        "last_total": {"spent": tot("spent", movers), "usual": tot("usual", movers)},
    }, fx


def category_trend(conn, category: str, owner: str | None = None, months: int = 24):
    """Monthly spending in one category with a trailing 12-month average, plus the merchants
    behind the latest full month compared with their usual monthly spend."""
    rows, fx = _spending_rows(conn, owner)
    rows = [r for r in rows if r["cat"] == category]
    if not rows:
        return None, fx
    all_rows, _ = _spending_rows(conn, owner)
    have = sorted({r["month"] for r in all_rows})
    by_month: dict[str, int] = defaultdict(int)
    by_merchant: dict[tuple[str, str], int] = defaultdict(int)
    for r in rows:
        by_month[r["month"]] += r["value"]
        by_merchant[merchant_key(r["desc"]), r["month"]] += r["value"]
    series = []
    for i, m in enumerate(have):
        prev = have[max(0, i - 12):i]
        avg = round(sum(by_month[p] for p in prev) / len(prev)) if prev else None
        series.append({"month": m, "spent": by_month[m], "avg12": avg})
    series = series[-months:]

    as_of = max(r["date"] for r in all_rows)
    last = as_of[:7] if int(as_of[8:10]) >= _days_in(as_of[:7]) else _month_add(as_of[:7], -1)
    base = [m for m in have if m < last][-12:]
    merchants = []
    for name in {k for k, _ in by_merchant}:
        spent = by_merchant[name, last]
        usual = sum(by_merchant[name, m] for m in base) / (len(base) or 1)
        if spent or usual >= 100:  # skip merchants under £1/month on average that are absent now
            merchants.append({"name": name, "spent": spent, "usual": round(usual), "diff": round(spent - usual)})
    merchants.sort(key=lambda x: -abs(x["diff"]))
    return {"category": category, "series": series, "last_month": last, "baseline": base,
            "merchants": merchants[:15]}, fx
