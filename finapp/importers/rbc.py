"""RBC (Royal Bank of Canada) CSV export.
Header: Account Type, Account Number, Transaction Date, Cheque Number, Description 1,
Description 2, CAD$, USD$. Dates are M/D/YYYY. (Confirm against a real file.)"""
from .base import Importer, ParsedTxn, decode, parse_amount, parse_date, read_rows


class RBC(Importer):
    name = "rbc"
    label = "RBC Royal Bank (CSV)"

    def detect(self, data, filename):
        try:
            rows = read_rows(decode(data))
        except Exception:
            return False
        return bool(rows) and "CAD$" in rows[0] and "Description 1" in rows[0]

    def parse(self, data, filename):
        rows = read_rows(decode(data))
        h = {name: i for i, name in enumerate(rows[0])}
        out = []
        for r in rows[1:]:
            def cell(k):
                i = h.get(k)
                return r[i] if i is not None and i < len(r) else ""
            if not cell("Transaction Date"):
                continue
            d = parse_date(cell("Transaction Date"), "%m/%d/%Y")
            desc = " ".join(x for x in (cell("Description 1"), cell("Description 2")) if x)
            cad, usd = parse_amount(cell("CAD$")), parse_amount(cell("USD$"))
            if cad is not None:
                out.append(ParsedTxn(d, cad, desc, "CAD"))
            elif usd is not None:
                out.append(ParsedTxn(d, usd, desc, "USD"))
        return out
