"""HSBC UK CSV export: no header, three columns: DD/MM/YYYY, description, signed amount.
(Format based on HSBC UK's online-banking download; confirm against a real file.)"""
import re

from .base import Importer, ImportError_, ParsedTxn, decode, parse_amount, parse_date, read_rows

_DATE = re.compile(r"^\d{2}/\d{2}/\d{4}$")


class HSBCUK(Importer):
    name = "hsbc_uk"
    label = "HSBC UK (CSV, no header)"

    def detect(self, data, filename):
        try:
            rows = read_rows(decode(data))
        except Exception:
            return False
        return bool(rows) and len(rows[0]) == 3 and bool(_DATE.match(rows[0][0])) \
            and parse_amount(rows[0][2]) is not None

    def parse(self, data, filename):
        out = []
        for r in read_rows(decode(data)):
            if len(r) < 3 or not _DATE.match(r[0]):
                continue
            amt = parse_amount(r[2])
            if amt is None:
                raise ImportError_(f"Unreadable amount: {r[2]!r}")
            out.append(ParsedTxn(parse_date(r[0], "%d/%m/%Y"), amt, r[1]))
        return out
