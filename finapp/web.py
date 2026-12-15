"""Local web UI. Binds to 127.0.0.1 only (see cli.py)."""
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import config, db, fx as fxmod, ledger
from .importers import IMPORTERS, ImportError_

HERE = Path(__file__).parent
app = FastAPI(title="Household finances", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


def money(minor, currency=""):
    if minor is None:
        return "–"
    sym = {"GBP": "£", "EUR": "€", "CAD": "C$", "USD": "US$"}.get(currency, currency + " " if currency else "")
    sign = "-" if minor < 0 else ""
    return f"{sign}{sym}{abs(minor) / 100:,.2f}"


templates.env.filters["money"] = money
KIND_LABELS = {"current": "Current", "savings": "Savings", "credit_card": "Credit card", "isa": "ISA",
               "investment": "Investment", "pension": "Pension", "loan": "Loan / mortgage"}
templates.env.filters["kind"] = lambda k: KIND_LABELS.get(k, k)


def conn():
    return db.connect()


def render(request, name, **ctx):
    ctx.setdefault("base", config.base_currency())
    return templates.TemplateResponse(request, name, ctx)


def back(url):
    return RedirectResponse(url, status_code=303)


def _owners(c):
    return [r[0] for r in c.execute("SELECT DISTINCT owner FROM accounts ORDER BY owner")]


# ---------------------------------------------------------------- dashboard

@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, owner: str = ""):
    c = conn()
    months, fx1 = ledger.monthly_summary(c, 12, owner or None)
    today = date.today()
    # spending breakdown covers the current month and the two before it
    y, m = today.year, today.month - 2
    if m <= 0:
        y, m = y - 1, m + 12
    start = date(y, m, 1)
    cats, fx2 = ledger.spending_by_category(c, start.isoformat(), "9999-12-31", owner or None)
    worth, fx3 = ledger.net_worth(c)
    history, fx4 = ledger.net_worth_history(c)
    total = sum(w["base"] or 0 for w in worth)
    last = months[-1] if months else None
    missing = sorted(fx1.missing | fx2.missing | fx3.missing | fx4.missing)
    chart = {
        "months": [m["month"] for m in months],
        "income": [m["income"] / 100 for m in months],
        "spending": [m["spending"] / 100 for m in months],
        "cats": [k for k, _ in cats[:10]],
        "catvals": [v / 100 for _, v in cats[:10]],
        "nwMonths": [h["month"] for h in history],
        "nw": [h["value"] / 100 for h in history],
    }
    trend, _ = ledger.spending_trends(c, owner or None)
    by_kind: dict[str, int] = {}
    for w in worth:
        by_kind[w["account"]["kind"]] = by_kind.get(w["account"]["kind"], 0) + (w["base"] or 0)
    return render(request, "dashboard.html", months=months, last=last, total=total,
                  cats=cats[:10], cat_start=start.isoformat(), by_kind=by_kind,
                  missing=missing, chart=json.dumps(chart), owner=owner, owners=_owners(c), trend=trend,
                  has_data=bool(months or worth))


# ---------------------------------------------------------------- trends

MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def month_label(m):
    return f"{MONTH_NAMES[int(m[5:7]) - 1]} {m[:4]}" if m else ""


templates.env.filters["monthname"] = month_label


def _stale_accounts(c, as_of):
    """Accounts whose statements stop more than a week before the newest data."""
    from datetime import date as d
    end = d.fromisoformat(as_of)
    return [r for r in ledger.account_coverage(c) if (end - d.fromisoformat(r["last"])).days > 7]


@app.get("/trends", response_class=HTMLResponse)
def trends(request: Request, owner: str = ""):
    c = conn()
    t, fx = ledger.spending_trends(c, owner or None)
    chart = {}
    if t:
        rows = [x for x in t["so_far"] if x["diff"]]
        chart = {"cats": [x["cat"] for x in rows], "diff": [x["diff"] / 100 for x in rows]}
    return render(request, "trends.html", t=t, owner=owner, owners=_owners(c), chart=json.dumps(chart),
                  stale=_stale_accounts(c, t["as_of"]) if t else [], missing=sorted(fx.missing))


@app.get("/trends/category", response_class=HTMLResponse)
def trend_category(request: Request, name: str, owner: str = ""):
    c = conn()
    t, fx = ledger.category_trend(c, name, owner or None)
    chart = {}
    if t:
        chart = {"months": [month_label(x["month"]) for x in t["series"]],
                 "spent": [x["spent"] / 100 for x in t["series"]],
                 "avg": [None if x["avg12"] is None else x["avg12"] / 100 for x in t["series"]]}
    return render(request, "trend_category.html", t=t, category=name, owner=owner, chart=json.dumps(chart),
                  missing=sorted(fx.missing))


# ---------------------------------------------------------------- transactions

@app.get("/transactions", response_class=HTMLResponse)
def transactions(request: Request, account: int = 0, month: str = "", category: str = "", q: str = ""):
    c = conn()
    sql = ("SELECT t.*, a.name acct, c.name cat FROM transactions t JOIN accounts a ON a.id = t.account_id "
           "LEFT JOIN categories c ON c.id = t.category_id WHERE 1=1")
    args: list = []
    if account:
        sql += " AND t.account_id = ?"; args.append(account)
    if month:
        sql += " AND substr(t.date,1,7) = ?"; args.append(month)
    if category == "none":
        sql += " AND t.category_id IS NULL"
    elif category:
        sql += " AND t.category_id = ?"; args.append(int(category))
    if q:
        sql += " AND t.description LIKE ?"; args.append(f"%{q}%")
    rows = c.execute(sql + " ORDER BY t.date DESC, t.id DESC LIMIT 1000", args).fetchall()
    return render(request, "transactions.html", rows=rows,
                  accounts=c.execute("SELECT * FROM accounts ORDER BY name").fetchall(),
                  categories=c.execute("SELECT * FROM categories ORDER BY kind, name").fetchall(),
                  f={"account": account, "month": month, "category": category, "q": q})


@app.post("/transactions/{tid}/category")
def set_category(tid: int, request: Request, category_id: str = Form(""), rule: str = Form(""),
                 next: str = Form("/transactions")):
    c = conn()
    cat = int(category_id) if category_id else None
    c.execute("UPDATE transactions SET category_id = ?, category_locked = 1 WHERE id = ?", (cat, tid))
    if rule.strip() and cat:
        c.execute("INSERT OR IGNORE INTO rules(pattern, category_id, priority) VALUES (?,?,50)",
                  (rule.strip().upper(), cat))
        c.commit()
        ledger.recategorise_all(c)
    c.commit()
    return back(next if next.startswith("/") else "/transactions")


# ---------------------------------------------------------------- import

@app.get("/import", response_class=HTMLResponse)
def import_page(request: Request):
    c = conn()
    return render(request, "import.html", importers=IMPORTERS, result=None, error=None,
                  accounts=c.execute("SELECT * FROM accounts WHERE active=1 ORDER BY name").fetchall(),
                  history=c.execute("SELECT i.*, a.name acct FROM imports i JOIN accounts a "
                                    "ON a.id=i.account_id ORDER BY i.id DESC LIMIT 30").fetchall())


@app.post("/import", response_class=HTMLResponse)
async def import_upload(request: Request, account_id: int = Form(...), importer: str = Form(""),
                        file: UploadFile = File(...)):
    c = conn()
    data = await file.read()
    result, error = None, None
    try:
        result = ledger.import_file(c, account_id, data, file.filename or "upload", importer or None)
    except (ImportError_, ValueError) as e:
        error = str(e)
    return render(request, "import.html", importers=IMPORTERS, result=result, error=error,
                  accounts=c.execute("SELECT * FROM accounts WHERE active=1 ORDER BY name").fetchall(),
                  history=c.execute("SELECT i.*, a.name acct FROM imports i JOIN accounts a "
                                    "ON a.id=i.account_id ORDER BY i.id DESC LIMIT 30").fetchall())


@app.post("/imports/{iid}/undo")
def undo_import(iid: int):
    c = conn()
    c.execute("DELETE FROM transactions WHERE import_id = ?", (iid,))
    c.execute("DELETE FROM imports WHERE id = ?", (iid,))
    c.commit()
    return back("/import")


# ---------------------------------------------------------------- accounts & balances

@app.get("/accounts", response_class=HTMLResponse)
def accounts(request: Request):
    c = conn()
    worth, fx = ledger.net_worth(c)
    snaps = c.execute("SELECT b.*, a.name acct, a.currency FROM balances b JOIN accounts a "
                      "ON a.id=b.account_id ORDER BY b.date DESC LIMIT 50").fetchall()
    return render(request, "accounts.html", worth=worth, snaps=snaps, missing=sorted(fx.missing),
                  importers=IMPORTERS)


@app.post("/accounts")
def add_account(name: str = Form(...), institution: str = Form(...), country: str = Form(...),
                currency: str = Form(...), kind: str = Form(...), owner: str = Form("joint")):
    c = conn()
    c.execute("INSERT INTO accounts(name, institution, country, currency, kind, owner) VALUES (?,?,?,?,?,?)",
              (name.strip(), institution.strip(), country.strip().upper(), currency.strip().upper(),
               kind, owner.strip() or "joint"))
    c.commit()
    return back("/accounts")


@app.post("/accounts/{aid}/archive")
def archive_account(aid: int):
    c = conn()
    c.execute("UPDATE accounts SET active = 1 - active WHERE id = ?", (aid,))
    c.commit()
    return back("/accounts")


@app.post("/balances")
def add_balance(account_id: int = Form(...), date_: str = Form(..., alias="date"),
                amount: str = Form(...), note: str = Form("")):
    c = conn()
    c.execute("INSERT OR REPLACE INTO balances(account_id, date, amount_minor, note) VALUES (?,?,?,?)",
              (account_id, date_, ledger.to_minor(Decimal(amount.replace(",", ""))), note))
    c.commit()
    return back("/accounts")


@app.post("/balances/{bid}/delete")
def delete_balance(bid: int):
    c = conn()
    c.execute("DELETE FROM balances WHERE id = ?", (bid,))
    c.commit()
    return back("/accounts")


# ---------------------------------------------------------------- rules & categories

@app.get("/rules", response_class=HTMLResponse)
def rules(request: Request):
    c = conn()
    return render(request, "rules.html",
                  rules=c.execute("SELECT r.*, c.name cat FROM rules r JOIN categories c "
                                  "ON c.id=r.category_id ORDER BY c.name, r.pattern").fetchall(),
                  categories=c.execute("SELECT * FROM categories ORDER BY kind, name").fetchall())


@app.post("/rules")
def add_rule(pattern: str = Form(...), category_id: int = Form(...)):
    c = conn()
    c.execute("INSERT OR IGNORE INTO rules(pattern, category_id, priority) VALUES (?,?,50)",
              (pattern.strip().upper(), category_id))
    c.commit()
    ledger.recategorise_all(c)
    return back("/rules")


@app.post("/rules/{rid}/delete")
def delete_rule(rid: int):
    c = conn()
    c.execute("DELETE FROM rules WHERE id = ?", (rid,))
    c.commit()
    ledger.recategorise_all(c)
    return back("/rules")


@app.post("/categories")
def add_category(name: str = Form(...), kind: str = Form(...)):
    c = conn()
    c.execute("INSERT OR IGNORE INTO categories(name, kind) VALUES (?,?)", (name.strip(), kind))
    c.commit()
    return back("/rules")


# ---------------------------------------------------------------- currency

@app.get("/currency", response_class=HTMLResponse)
def currency(request: Request, msg: str = ""):
    c = conn()
    used = [r[0] for r in c.execute("SELECT currency FROM accounts UNION SELECT currency FROM transactions")]
    rates = c.execute("SELECT * FROM fx_rates WHERE base = ? ORDER BY date DESC, currency LIMIT 100",
                      (config.base_currency(),)).fetchall()
    return render(request, "currency.html", rates=rates, used=sorted(set(used)), msg=msg)


@app.post("/currency")
def add_rate(date_: str = Form(..., alias="date"), currency: str = Form(...), rate: float = Form(...)):
    c = conn()
    c.execute("INSERT OR REPLACE INTO fx_rates(date, currency, base, rate) VALUES (?,?,?,?)",
              (date_, currency.strip().upper(), config.base_currency(), rate))
    c.commit()
    return back("/currency")


@app.post("/currency/fetch")
def fetch_rates():
    c = conn()
    try:
        n = fxmod.fetch_monthly(c)
        msg = f"Fetched {n} monthly rates from the ECB."
    except Exception as e:  # network off, etc.
        msg = f"Couldn't fetch rates: {e}"
    return back(f"/currency?msg={msg}")
