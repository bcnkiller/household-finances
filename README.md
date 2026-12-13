# Household finances

A small web app that runs **only on your own computer** to track household money across
countries and currencies: where salaries go, savings, ISAs and pensions.

- Import bank statements (CSV or OFX) downloaded from online banking.
- Built-in formats: **HSBC UK** CSV, **RBC** CSV, **CGD** and most other banks' CSVs
  (header-based, English/Portuguese/French column names), and **OFX/QFX/QBO**.
- Re-importing the same or an overlapping statement is safe: known transactions are skipped.
- Rules put transactions into categories; fixing one by hand can create a rule for next time.
- Transfers between your own accounts and credit-card payments are excluded from spending.
- Multi-currency (GBP, CAD, EUR, USD ...), reported in one base currency using monthly ECB rates.
- Pensions, ISAs and investments are tracked as balance snapshots you enter (e.g. quarterly).

## Privacy

- The app listens on `127.0.0.1` only and has no login, so it must not be exposed to a network.
- All data lives in one SQLite file in `FINAPP_DATA_DIR` (default `~/FinancialAppData`).
  Keep that folder **outside** OneDrive/iCloud/Dropbox unless you are happy for it to sync.
- Statement files are read once and not stored.
- The only network call is the optional exchange-rate download (frankfurter.app, ECB data),
  which sends nothing but currency codes and dates. Chart.js is bundled, not loaded from a CDN.
- This repository must never contain personal data. `.gitignore` blocks databases, statements
  (`*.csv`, `*.ofx`, `*.pdf`, `*.xls*`), `data/`, `statements/`, `private/` and `.env` files.
  Test fixtures in `tests/fixtures/` are invented.

## Run it

Requires Python 3.11+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

finapp serve            # open http://127.0.0.1:8765
```

Try it with invented data first:

```bash
FINAPP_DATA_DIR=/tmp/finapp-demo python scripts/demo_data.py
FINAPP_DATA_DIR=/tmp/finapp-demo finapp serve
```

Settings (environment variables):

| Variable | Default | Meaning |
|---|---|---|
| `FINAPP_DATA_DIR` | `~/FinancialAppData` | where the database is kept |
| `FINAPP_BASE_CURRENCY` | `GBP` | currency all reports are shown in |

## First steps

1. **Accounts & pensions** → add each account with its country, currency, type and owner.
2. **Import** → choose the account and upload a statement. Format is detected automatically.
3. **Transactions** → fix categories; open "rule" to save the match for future imports.
4. **Currency** → "Fetch rates" once you have non-GBP accounts.
5. Each quarter, record pension and ISA values as balance snapshots.

Command line equivalents: `finapp accounts`, `finapp import FILE --account ID`, `finapp fx-update`.

## Adding a bank

Each importer in `finapp/importers/` turns a file into a list of `ParsedTxn(date, amount,
description, currency)` and never touches the database. Add a class with `detect()` and
`parse()`, register it in `importers/__init__.py`, and add an **invented** fixture and test.
A future bank-API connection (for example Open Banking via an aggregator) produces the same
`ParsedTxn` objects and goes through `ledger.ingest()`, so dedupe and rules work unchanged.

## Tests

```bash
pytest
```
