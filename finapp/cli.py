"""Command line: `finapp serve`, `finapp import FILE --account N`, `finapp fx-update`."""
import argparse
from pathlib import Path

from . import config, db, fx, ledger


def main(argv=None):
    p = argparse.ArgumentParser(prog="finapp", description="Local household finance tracker")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="start the web app on http://127.0.0.1:8765")
    s.add_argument("--port", type=int, default=8765)
    i = sub.add_parser("import", help="import a statement file")
    i.add_argument("file", type=Path)
    i.add_argument("--account", type=int, required=True, help="account id (see `finapp accounts`)")
    i.add_argument("--format", default=None, help="importer name; default: detect")
    sub.add_parser("accounts", help="list accounts and their ids")
    sub.add_parser("fx-update", help="download monthly ECB exchange rates")
    a = p.parse_args(argv)

    if a.cmd == "serve":
        import uvicorn
        print(f"Database: {config.db_path()}")
        print(f"Open http://127.0.0.1:{a.port}")
        # 127.0.0.1 only: the app has no login, so it must never listen on the network.
        uvicorn.run("finapp.web:app", host="127.0.0.1", port=a.port, log_level="warning")
    elif a.cmd == "import":
        r = ledger.import_file(db.connect(), a.account, a.file.read_bytes(), a.file.name, a.format)
        print(f"{r['importer']}: {r['new']} new, {r['duplicates']} duplicates skipped")
    elif a.cmd == "accounts":
        for r in db.connect().execute("SELECT * FROM accounts ORDER BY id"):
            print(f"{r['id']:>3}  {r['name']:<28} {r['institution']:<14} {r['currency']}  {r['kind']:<12} {r['owner']}")
    elif a.cmd == "fx-update":
        print(f"{fx.fetch_monthly(db.connect())} rates saved")


if __name__ == "__main__":
    main()
