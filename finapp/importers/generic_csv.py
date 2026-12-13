"""Header-driven CSV importer. Finds the header row (skipping bank preambles) and maps
columns by name in English, Portuguese and French. Covers CGD and most other banks."""
import unicodedata

from .base import (Importer, ImportError_, ParsedTxn, decode, guess_date_format,
                   parse_amount, parse_date, read_rows)

DATE = {"date", "transaction date", "posting date", "booking date", "data", "data mov", "data mov.",
        "data movimento", "data lancamento", "data operacao", "data de lancamento", "date operation"}
DESC = {"description", "details", "narrative", "memo", "payee", "merchant", "reference",
        "descricao", "descritivo", "movimento", "libelle", "description 1"}
DESC_EXTRA = {"description 2", "additional details", "detalhes"}
AMOUNT = {"amount", "value", "montante", "valor", "importe", "montant", "transaction amount"}
DEBIT = {"debit", "debit amount", "paid out", "money out", "withdrawals", "debito", "debitos", "saida"}
CREDIT = {"credit", "credit amount", "paid in", "money in", "deposits", "credito", "creditos", "entrada"}
CURRENCY = {"currency", "moeda", "devise", "ccy"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip()
    return s.rstrip(":").replace("(eur)", "").replace("(gbp)", "").strip()


def _find(header: list[str], names: set[str]) -> int | None:
    for i, h in enumerate(header):
        if norm(h) in names:
            return i
    return None


class GenericCSV(Importer):
    name = "generic_csv"
    label = "CSV with a header row (most banks, incl. CGD)"

    def _locate(self, rows):
        for idx, row in enumerate(rows[:40]):
            d, ds = _find(row, DATE), _find(row, DESC)
            a, dr, cr = _find(row, AMOUNT), _find(row, DEBIT), _find(row, CREDIT)
            if d is not None and ds is not None and (a is not None or dr is not None or cr is not None):
                return idx, dict(date=d, desc=ds, extra=_find(row, DESC_EXTRA), amount=a,
                                 debit=dr, credit=cr, currency=_find(row, CURRENCY))
        return None

    def detect(self, data, filename):
        try:
            return self._locate(read_rows(decode(data))) is not None
        except Exception:
            return False

    def parse(self, data, filename):
        rows = read_rows(decode(data))
        found = self._locate(rows)
        if not found:
            raise ImportError_("Couldn't find a header row with date, description and amount columns")
        start, col = found
        body = [r for r in rows[start + 1:] if len(r) > col["date"] and r[col["date"]]]
        fmt = guess_date_format([r[col["date"]] for r in body])
        if not fmt:
            raise ImportError_("Couldn't work out the date format")
        out = []
        for r in body:
            def cell(i):
                return r[i] if i is not None and i < len(r) else ""
            try:
                d = parse_date(cell(col["date"]), fmt)
            except ValueError:
                continue  # footer / totals rows
            if col["amount"] is not None:
                amt = parse_amount(cell(col["amount"]))
            else:
                debit, credit = parse_amount(cell(col["debit"])), parse_amount(cell(col["credit"]))
                if debit is None and credit is None:
                    continue
                amt = (credit or 0) - abs(debit or 0)
            if amt is None:
                continue
            desc = " ".join(x for x in (cell(col["desc"]), cell(col["extra"])) if x)
            out.append(ParsedTxn(d, amt, desc, cell(col["currency"]).upper() or None))
        return out
