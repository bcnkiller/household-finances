"""Optional exchange-rate download from the Frankfurter API (European Central Bank reference rates).

Only currency codes and dates are sent; no personal data leaves the machine.
Rates can also be typed in by hand on the Currency page.
"""
import json
import urllib.request
from datetime import date

from . import config

API = "https://api.frankfurter.app"


def fetch_monthly(conn, start: str = "2015-01-01") -> int:
    base = config.base_currency()
    currencies = {r[0] for r in conn.execute(
        "SELECT currency FROM accounts UNION SELECT currency FROM transactions")} - {base}
    if not currencies:
        return 0
    url = f"{API}/{start}..{date.today().isoformat()}?from={base}&to={','.join(sorted(currencies))}"
    with urllib.request.urlopen(url, timeout=20) as resp:
        data = json.load(resp)
    # Keep the first quoted day of each month; ample for household reporting.
    by_month: dict[str, tuple[str, dict]] = {}
    for day, quotes in sorted(data.get("rates", {}).items()):
        by_month.setdefault(day[:7], (day, quotes))
    n = 0
    for day, quotes in by_month.values():
        for cur, per_base in quotes.items():
            # API gives units of `cur` per 1 base; we store base per 1 `cur`.
            conn.execute("INSERT OR REPLACE INTO fx_rates(date, currency, base, rate) VALUES (?,?,?,?)",
                         (f"{day[:7]}-01", cur, base, 1 / per_base))
            n += 1
    conn.commit()
    return n
