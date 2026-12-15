"""Fill a throwaway database with invented data so you can try the app.

    FINAPP_DATA_DIR=/tmp/finapp-demo python scripts/demo_data.py
    FINAPP_DATA_DIR=/tmp/finapp-demo finapp serve
"""
import random
from datetime import date
from decimal import Decimal

from finapp import db, ledger
from finapp.importers import ParsedTxn

random.seed(7)
c = db.connect()
if c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]:
    raise SystemExit("This database already has accounts; point FINAPP_DATA_DIR at an empty folder.")
accts = [("UK current", "HSBC", "GB", "GBP", "current", "joint"),
         ("Canada chequing", "RBC", "CA", "CAD", "current", "me"),
         ("Portugal à ordem", "CGD", "PT", "EUR", "current", "partner"),
         ("Stocks & Shares ISA", "HSBC", "GB", "GBP", "isa", "me"),
         ("Workplace pension", "Pension provider A", "GB", "GBP", "pension", "me"),
         ("SIPP", "Pension provider B", "GB", "GBP", "pension", "partner")]
for a in accts:
    c.execute("INSERT INTO accounts(name, institution, country, currency, kind, owner) VALUES (?,?,?,?,?,?)", a)
c.commit()
spend = [("TESCO STORES", 40, 90, 8), ("DELIVEROO", 15, 40, 3), ("TFL TRAVEL", 3, 9, 10),
         ("AMAZON MARKETPLACE", 10, 80, 3), ("NETFLIX.COM", 10.99, 10.99, 1), ("OCTOPUS ENERGY", 120, 160, 1),
         ("MORTGAGE PAYMENT", 1650, 1650, 1), ("COUNCIL TAX", 180, 180, 1), ("BOOTS", 5, 30, 1)]
months = [(2025, i) for i in range(1, 13)] + [(2026, i) for i in range(1, 13)]
for y, m in months:
    last_day = 12 if (y, m) == (2026, 12) else 28   # the latest statement stops mid-month
    late = (y, m) >= (2026, 10)                     # invented trend: more takeaways, pricier energy
    uk = [ParsedTxn(date(y, m, 25), Decimal("3900"), "EXAMPLE LTD SALARY"),
          ParsedTxn(date(y, m, 28), Decimal("2700"), "SAMPLE PLC PAYROLL")]
    for desc, lo, hi, n in spend:
        if late and desc == "DELIVEROO":
            n += 4
        if late and desc == "OCTOPUS ENERGY":
            lo, hi = lo + 45, hi + 45
        for _ in range(n):
            day = 1 + len(desc) % 20 if n == 1 else random.randint(1, 28)  # bills: same day each month
            uk.append(ParsedTxn(date(y, m, day),
                                -Decimal(str(round(random.uniform(lo, hi), 2))), desc))
    uk = [t for t in uk if t.date.day <= last_day]
    ledger.ingest(c, 1, uk, f"demo-{y}-{m}", "demo")
    if (y, m) < (2026, 9):  # this account's statements stop earlier, as happens in real life
        ledger.ingest(c, 2, [ParsedTxn(date(y, m, 5), Decimal("-35"), "ROGERS WIRELESS")], f"d{y}{m}", "demo")
    ledger.ingest(c, 3, [ParsedTxn(date(y, m, 10), Decimal("650"), "RENDA APARTAMENTO"),
                         ParsedTxn(date(y, m, 12), Decimal("-48.5"), "PAG SERV EDP COMERCIAL")],
                  f"p{y}{m}", "demo")
for q, (isa, p1, p2) in enumerate([(18000, 52000, 31000), (18900, 53800, 31900),
                                   (19300, 55100, 32400), (20200, 57000, 33500)]):
    d = date(2026, 3 * q + 3, 28).isoformat()
    for aid, v in [(4, isa), (5, p1), (6, p2)]:
        c.execute("INSERT INTO balances(account_id, date, amount_minor) VALUES (?,?,?)", (aid, d, v * 100))
for cur, rate in [("EUR", 0.86), ("CAD", 0.54), ("USD", 0.75)]:
    c.execute("INSERT INTO fx_rates VALUES ('2025-01-01', ?, 'GBP', ?)", (cur, rate))
c.commit()
print("Demo data written.")
