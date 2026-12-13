from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from finapp import db, ledger
from finapp.importers import BY_NAME, detect
from finapp.importers.base import parse_amount

FX = Path(__file__).parent / "fixtures"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAPP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINAPP_BASE_CURRENCY", "GBP")
    c = db.connect()
    for name, inst, ctry, cur, kind in [("HSBC current", "HSBC", "GB", "GBP", "current"),
                                        ("RBC chequing", "RBC", "CA", "CAD", "current"),
                                        ("CGD à ordem", "CGD", "PT", "EUR", "current"),
                                        ("Workplace pension", "Example", "GB", "GBP", "pension")]:
        c.execute("INSERT INTO accounts(name, institution, country, currency, kind) VALUES (?,?,?,?,?)",
                  (name, inst, ctry, cur, kind))
    c.commit()
    return c


@pytest.mark.parametrize("raw,expected", [
    ("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("-12.00", "-12.00"), ("(12.00)", "-12.00"),
    ("£12", "12"), ("45,30", "45.30"), ("12.00 DR", "-12.00"), ("12.00-", "-12.00"), ("", None),
    ("100 CAD", "100"), ("+5.00", "5.00"),
])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == (Decimal(expected) if expected else None)


@pytest.mark.parametrize("fixture,importer", [
    ("hsbc_uk.csv", "hsbc_uk"), ("rbc.csv", "rbc"), ("cgd.csv", "generic_csv"), ("sample.ofx", "ofx"),
])
def test_detect(fixture, importer):
    assert detect((FX / fixture).read_bytes(), fixture).name == importer


def test_hsbc_parse():
    t = BY_NAME["hsbc_uk"].parse((FX / "hsbc_uk.csv").read_bytes(), "x")
    assert len(t) == 5 and t[0].date == date(2026, 11, 1) and t[2].amount == Decimal("3250.00")


def test_rbc_parse_currency_per_row():
    t = BY_NAME["rbc"].parse((FX / "rbc.csv").read_bytes(), "x")
    assert [x.currency for x in t] == ["CAD", "CAD", "USD"]
    assert t[0].date == date(2026, 11, 2) and t[1].description == "PAYROLL DEPOSIT EXAMPLE CORP"


def test_cgd_debit_credit_and_preamble():
    t = BY_NAME["generic_csv"].parse((FX / "cgd.csv").read_bytes(), "x")
    assert [(x.date, x.amount) for x in t] == [
        (date(2026, 11, 2), Decimal("-45.30")), (date(2026, 11, 10), Decimal("1500.00")),
        (date(2026, 11, 15), Decimal("-62.10"))]
    assert t[0].description.startswith("COMPRA PINGO DOCE")


def test_ofx_parse():
    t = BY_NAME["ofx"].parse((FX / "sample.ofx").read_bytes(), "x")
    assert [x.amount for x in t] == [Decimal("-12.50"), Decimal("3250.00")] and t[0].currency == "GBP"


def test_reimport_dedupes_but_keeps_identical_same_day(conn):
    data = (FX / "hsbc_uk.csv").read_bytes()
    r1 = ledger.import_file(conn, 1, data, "a.csv")
    r2 = ledger.import_file(conn, 1, data, "a.csv")
    assert r1["new"] == 5  # two identical Tesco lines both kept
    assert r2["new"] == 0 and r2["duplicates"] == 5


def test_rules_categorise(conn):
    ledger.import_file(conn, 1, (FX / "hsbc_uk.csv").read_bytes(), "a.csv")
    cats = dict(conn.execute("SELECT t.description, c.name FROM transactions t "
                             "LEFT JOIN categories c ON c.id = t.category_id").fetchall())
    assert cats["TESCO STORES 1234 LONDON"] == "Groceries"
    assert cats["ACME LTD SALARY"] == "Salary"
    assert cats["TFL TRAVEL CH"] == "Transport"


def test_multi_currency_summary(conn):
    ledger.import_file(conn, 1, (FX / "hsbc_uk.csv").read_bytes(), "a.csv")
    ledger.import_file(conn, 3, (FX / "cgd.csv").read_bytes(), "c.csv")
    conn.execute("INSERT INTO fx_rates VALUES ('2026-01-01','EUR','GBP',0.5)")
    conn.commit()
    months, fx = ledger.monthly_summary(conn)
    nov = months[-1]
    assert nov["month"] == "2026-11"
    # income: 3250 GBP + 1500 EUR*0.5 ; spending: 54.20*2 + 7.80 + 500 + (45.30+62.10)*0.5
    assert nov["income"] == 325000 + 75000
    assert nov["spending"] == 5420 * 2 + 780 + 50000 + round(4530 * 0.5) + round(6210 * 0.5)
    assert fx.missing == set()


def test_transfer_excluded(conn):
    ledger.import_file(conn, 1, (FX / "hsbc_uk.csv").read_bytes(), "a.csv")
    tid = conn.execute("SELECT id FROM categories WHERE name='Transfer between own accounts'").fetchone()[0]
    conn.execute("INSERT INTO rules(pattern, category_id) VALUES ('TRANSFER TO SAVINGS', ?)", (tid,))
    conn.commit()
    ledger.recategorise_all(conn)
    assert ledger.monthly_summary(conn)[0][-1]["spending"] == 5420 * 2 + 780


def test_missing_rate_reported(conn):
    ledger.import_file(conn, 2, (FX / "rbc.csv").read_bytes(), "r.csv")
    _, fx = ledger.monthly_summary(conn)
    assert fx.missing == {"CAD", "USD"}


def test_pension_snapshot_in_net_worth(conn):
    conn.execute("INSERT INTO balances(account_id, date, amount_minor) VALUES (4,'2026-09-30',1000000)")
    conn.execute("INSERT INTO balances(account_id, date, amount_minor) VALUES (4,'2026-12-31',1050000)")
    conn.commit()
    rows, _ = ledger.net_worth(conn)
    pension = next(r for r in rows if r["account"]["kind"] == "pension")
    assert pension["base"] == 1050000 and pension["source"] == "snapshot"


def test_web_pages_render(conn):
    from finapp.web import app
    ledger.import_file(conn, 1, (FX / "hsbc_uk.csv").read_bytes(), "a.csv")
    client = TestClient(app)
    for path in ["/", "/transactions", "/import", "/accounts", "/rules", "/currency"]:
        r = client.get(path)
        assert r.status_code == 200, path
    r = client.post("/import", data={"account_id": "3"},
                    files={"file": ("cgd.csv", (FX / "cgd.csv").read_bytes())})
    assert "3 new transactions" in r.text


# ---------------------------------------------------------------- PDF statements (invented fixtures)

@pytest.mark.parametrize("fixture,importer,n,first", [
    ("hsbc_current.pdf", "hsbc_uk_current_pdf", 5, (date(2025, 3, 1), "-80.00", "DD EXAMPLE ENERGY")),
    ("hsbc_card.pdf", "hsbc_uk_card_pdf", 5, (date(2025, 2, 8), "-45.20", "))) EXAMPLE GROCER SOMETOWN")),
    ("amex.pdf", "amex_uk_pdf", 3, (date(2025, 12, 20), "50.00", "PAYMENT RECEIVED - THANK YOU")),
    ("cgd_card.pdf", "cgd_card_pdf", 3, (date(2025, 7, 25), "150.00", "PAGAMENTO AUTOMATICO")),
    ("cgd_account.pdf", "cgd_account_pdf", 3, (date(2026, 3, 1), "-300.00", "EXEMPLO ENERGIA")),
])
def test_pdf_statements(fixture, importer, n, first):
    data = (FX / fixture).read_bytes()
    imp = detect(data, fixture)
    assert imp.name == importer
    txns, check = imp.parse_checked(data, fixture)
    assert check["ok"] is True, check
    assert len(txns) == n
    t = txns[0]
    assert (t.date, t.amount, t.description) == (first[0], Decimal(first[1]), first[2])


def test_hsbc_current_multiline_and_pages():
    data = (FX / "hsbc_current.pdf").read_bytes()
    txns, _ = BY_NAME["hsbc_uk_current_pdf"].parse_checked(data, "x")
    assert txns[1].description == "BP A N Other Pocket money"
    assert txns[2].amount == Decimal("2500.00")          # paid-in column
    assert txns[-1].date == date(2025, 3, 10)            # second page


def test_amex_year_rollover():
    txns, _ = BY_NAME["amex_uk_pdf"].parse_checked((FX / "amex.pdf").read_bytes(), "x")
    assert [t.date.year for t in txns] == [2025, 2025, 2026]


def test_pdf_import_reports_check(conn):
    r = ledger.import_file(conn, 1, (FX / "hsbc_card.pdf").read_bytes(), "card.pdf")
    assert r["check"]["ok"] is True and r["new"] == 5
