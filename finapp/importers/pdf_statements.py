"""PDF statement readers for HSBC UK (current account and credit card), American Express UK,
and Caixa Geral de Depósitos (current account export and credit card statement).

Each reader also reconciles what it read against the totals printed on the statement and
reports the result, so a layout change at the bank shows up as a warning instead of
silently wrong numbers.
"""
import io
import re
from datetime import date, datetime
from decimal import Decimal

from .base import Importer, ImportError_, ParsedTxn, parse_amount

try:
    import pdfplumber
except ImportError:  # optional dependency
    pdfplumber = None

MONEY = re.compile(r"^-?[\d.,]*\d[.,]\d{2}$")


def _open(data: bytes):
    if pdfplumber is None:
        raise ImportError_("PDF import needs pdfplumber: pip install pdfplumber")
    try:
        return pdfplumber.open(io.BytesIO(data))
    except Exception as e:
        raise ImportError_(f"Not a readable PDF: {e}") from e


def pdf_text(data: bytes) -> str:
    with _open(data) as pdf:
        return "\n".join((p.extract_text(x_tolerance=1.5) or "") for p in pdf.pages)


def pdf_lines(data: bytes):
    """Yield (page_no, [words]) per visual line; each word has text, x0, x1, top."""
    with _open(data) as pdf:
        for pno, page in enumerate(pdf.pages):
            words = page.extract_words(x_tolerance=1.5, y_tolerance=2)
            words.sort(key=lambda w: (round(w["top"]), w["x0"]))
            lines: list[list[dict]] = []
            for w in words:
                if lines and abs(lines[-1][0]["top"] - w["top"]) < 2.5:
                    lines[-1].append(w)
                else:
                    lines.append([w])
            for ln in lines:
                yield pno, sorted(ln, key=lambda w: w["x0"])


def _squash(text: str) -> str:
    """HSBC PDFs have odd letter spacing ('Paym e nts'); compare with spaces removed."""
    return re.sub(r"\s+", "", text).lower()


def _first_page_text(data: bytes) -> str:
    try:
        with _open(data) as pdf:
            return "\n".join((p.extract_text(x_tolerance=1.5) or "") for p in pdf.pages[:3])
    except ImportError_:
        return ""


class PDFImporter(Importer):
    markers: tuple[str, ...] = ()

    def detect(self, data, filename):
        if not data.startswith(b"%PDF"):
            return False
        s = _squash(_first_page_text(data))
        return all(m in s for m in self.markers)

    def parse(self, data, filename):
        return self.parse_checked(data, filename)[0]

    def parse_checked(self, data, filename):
        raise NotImplementedError


def _check(expected: Decimal | None, got: Decimal, what: str):
    if expected is None:
        return {"ok": None, "message": f"No {what} found on the statement to check against."}
    ok = expected == got
    return {"ok": ok, "message": (f"Matches the statement: {what} {expected:,.2f}." if ok else
                                  f"Does NOT match the statement: {what} {expected:,.2f}, read {got:,.2f}.")}


# --------------------------------------------------------------------------- HSBC current account

HSBC_TYPES = {"BP", "DD", "SO", "CR", "DR", "ATM", "OBP", "VIS", "TFR", "CHQ", ")))", "PIM", "DEP",
              "BGC", "FPI", "FPO", "SBT", "IBP", "C/L", "CHG", "INT", "PAY", "MAE", "CPT", "VRP"}
TYPE_CODE = re.compile(r"^(?:[A-Z/]{2,4}|\)\)\))$")  # any short code in the type column
DMY_SHORT = re.compile(r"^\d{2}$")


class HSBCUKCurrentPDF(PDFImporter):
    name = "hsbc_uk_current_pdf"
    label = "HSBC UK current account (PDF statement)"
    type_codes = True
    markers = ("hsbc", "paidout", "paidin", "balancebroughtforward")

    def parse_checked(self, data, filename):
        out: list[ParsedTxn] = []
        cols = None              # (split out|in, split in|balance, left edge of amounts)
        in_table = False
        cur_date: date | None = None
        pending: dict | None = None
        opening: Decimal | None = None
        last_balance: Decimal | None = None
        for _, ws in pdf_lines(data):
            texts = [w["text"] for w in ws]
            joined = " ".join(texts)
            if "Balance" in texts and "paidout" in _squash(joined) and "paidin" in _squash(joined):
                # header row; "Paid out" may come out as one word or two
                out_x = next(w["x1"] for w in ws if w["text"].lower().endswith("out"))
                in_x = next(w["x1"] for w in ws if w["text"].lower() in ("in", "paidin"))
                bal_x = next(w["x1"] for w in ws if w["text"] == "Balance")
                cols = ((out_x + in_x) / 2, (in_x + bal_x) / 2, out_x - 60)
                in_table = True
                continue
            if not in_table or cols is None:
                continue
            amounts = [w for w in ws if w["x0"] > cols[2] and MONEY.match(w["text"])]
            body = [w for w in ws if w not in amounts and w["text"] != "."]
            if "BROUGHT" in joined and "FORWARD" in joined:
                if opening is None and amounts:
                    opening = parse_amount(amounts[-1]["text"])
                continue
            if "CARRIED" in joined and "FORWARD" in joined:
                in_table = False
                continue
            # date at the left margin: "01 Mar 25"
            if len(body) >= 3 and body[0]["x1"] < 100 and DMY_SHORT.match(body[0]["text"]):
                try:
                    cur_date = datetime.strptime(" ".join(t["text"] for t in body[:3]), "%d %b %y").date()
                    body = body[3:]
                except ValueError:
                    pass
            if body and body[0]["x0"] < 135 and (body[0]["text"] in HSBC_TYPES or (
                    TYPE_CODE.match(body[0]["text"]) and body[0]["x0"] > 100 and len(body) > 1)):
                pending = {"type": body[0]["text"], "desc": [w["text"] for w in body[1:]], "date": cur_date}
            elif pending is not None:
                pending["desc"].extend(w["text"] for w in body)
            elif not amounts:
                # text outside a transaction (end of table on the last page)
                continue
            for a in amounts:
                val = parse_amount(a["text"])
                if a["x1"] > cols[1]:
                    last_balance = val
                    continue
                if pending is None or pending["date"] is None:
                    raise ImportError_(f"Amount without a transaction near: {joined!r}")
                signed = -val if a["x1"] <= cols[0] else val
                desc = f'{pending["type"]} ' + " ".join(pending["desc"])
                out.append(ParsedTxn(pending["date"], signed, desc.strip()))
                pending = None
        if not out:
            raise ImportError_("No transactions found in this HSBC statement.")
        got = (opening or Decimal(0)) + sum(t.amount for t in out)
        check = _check(last_balance, got, "closing balance") if opening is not None else \
            {"ok": None, "message": "No opening balance found to check against."}
        return out, check


# --------------------------------------------------------------------------- HSBC credit card

HSBC_CC_LINE = re.compile(
    r"^(\d{2} \w{3} \d{2}) (\d{2} \w{3} \d{2}) (.+?) ([\d,]+\.\d{2})(CR)?$")


class HSBCUKCardPDF(PDFImporter):
    name = "hsbc_uk_card_pdf"
    label = "HSBC UK credit card (PDF statement)"
    markers = ("hsbc", "creditcardstatement", "transactiondate")

    def parse_checked(self, data, filename):
        text = pdf_text(data)
        out = []
        for line in text.splitlines():
            m = HSBC_CC_LINE.match(line.strip())
            if not m:
                continue
            d = datetime.strptime(m.group(2), "%d %b %y").date()
            amt = Decimal(m.group(4).replace(",", ""))
            # On the card a purchase increases what you owe: it is money out.
            out.append(ParsedTxn(d, amt if m.group(5) else -amt, m.group(3).strip()))
        interest = re.search(r"TOTAL INTEREST CHARGED ON THIS STATEMENT ([\d,]+\.\d{2})", text)
        when = re.search(r"Statement Date (\d{2} \w+ \d{4})", text)
        if interest and when and Decimal(interest.group(1).replace(",", "")):
            out.append(ParsedTxn(datetime.strptime(when.group(1), "%d %B %Y").date(),
                                 -Decimal(interest.group(1).replace(",", "")), "INTEREST CHARGED"))
        if not out:
            raise ImportError_("No transactions found in this HSBC card statement.")
        debits = re.search(r"^Debits\s+([\d,]+\.\d{2})", text, re.M)
        exp = Decimal(debits.group(1).replace(",", "")) if debits else None
        return out, _check(exp, -sum(t.amount for t in out if t.amount < 0), "debits")


# --------------------------------------------------------------------------- American Express UK

AMEX_LINE = re.compile(r"^([A-Z][a-z]{2} \d{1,2}) ([A-Z][a-z]{2} \d{1,2}) (.+?) ([\d,]+\.\d{2})$")


class AmexUKPDF(PDFImporter):
    name = "amex_uk_pdf"
    label = "American Express UK (PDF statement)"
    markers = ("americanexpress", "statementofaccount")

    def parse_checked(self, data, filename):
        text = pdf_text(data)
        hdr = re.search(r"Membership Number Date\s*\n.*?(\d{2}/\d{2}/\d{2})\s*$", text, re.M)
        if not hdr:
            raise ImportError_("Couldn't find the statement date.")
        stmt = datetime.strptime(hdr.group(1), "%d/%m/%y").date()
        lines = [ln.strip() for ln in text.splitlines()]
        out = []
        for i, line in enumerate(lines):
            m = AMEX_LINE.match(line)
            if not m:
                continue
            d = datetime.strptime(f"{m.group(1)} {stmt.year}", "%b %d %Y").date()
            if d > stmt:  # December transactions on a January statement
                d = d.replace(year=stmt.year - 1)
            amt = Decimal(m.group(4).replace(",", ""))
            credit = i + 1 < len(lines) and lines[i + 1] == "CR"
            out.append(ParsedTxn(d, amt if credit else -amt, m.group(3).strip()))
        summ = re.search(r"£([\d,]+\.\d{2}) - £([\d,]+\.\d{2}) \+ £([\d,]+\.\d{2}) = £([\d,]+\.\d{2})", text)
        exp = Decimal(summ.group(3).replace(",", "")) if summ else None
        return out, _check(exp, -sum(t.amount for t in out if t.amount < 0), "new debits")


# --------------------------------------------------------------------------- CGD credit card

CGD_CARD_LINE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})(?: \d{4}-\d{2}-\d{2} (\d{4}-\d{2}-\d{2}) \S+)? (.+?) (-?[\d.]+,\d{2}) (-?[\d.]+,\d{2})$")
CGD_TOTAL = re.compile(r"Total de movimentos (-?[\d.]+,\d{2}) (-?[\d.]+,\d{2})")


class CGDCardPDF(PDFImporter):
    name = "cgd_card_pdf"
    label = "CGD credit card (PDF 'Extrato Cartão')"
    markers = ("extratocart", "movimentoscontacart")

    def parse_checked(self, data, filename):
        text = pdf_text(data)
        out = []
        for line in text.splitlines():
            m = CGD_CARD_LINE.match(line.strip())
            if not m:
                continue
            d = date.fromisoformat(m.group(2) or m.group(1))
            debit, credit = parse_amount(m.group(4)), parse_amount(m.group(5))
            out.append(ParsedTxn(d, credit - debit, m.group(3).strip(), "EUR"))
        if not out:
            raise ImportError_("No movements found in this CGD card statement.")
        totals = CGD_TOTAL.findall(text)
        exp = sum((parse_amount(d) - parse_amount(c) for d, c in totals), Decimal(0)) if totals else None
        return out, _check(exp, -sum(t.amount for t in out), "net of 'Total de movimentos'")


# --------------------------------------------------------------------------- CGD current account

DMY = re.compile(r"^\d{2}-\d{2}-\d{4}$")


class CGDAccountPDF(PDFImporter):
    name = "cgd_account_pdf"
    label = "CGD current account (PDF from Caixadirecta 'Consultar saldos e movimentos')"
    markers = ("caixadirecta", "datamov", "contabil")

    def parse_checked(self, data, filename):
        cols = None
        rows: list[dict] = []
        for _, ws in pdf_lines(data):
            texts = [w["text"] for w in ws]
            if "Débito" in texts and "Crédito" in texts:
                cols = {}
                for t, w in zip(texts, ws):  # first "Saldo" is the ledger balance column
                    if t in ("Descrição", "Débito", "Crédito", "Saldo"):
                        cols.setdefault(t, w)
                credit_x0 = cols["Crédito"]["x0"]
                saldo_x0 = cols["Saldo"]["x0"]
                desc_x0 = cols["Descrição"]["x0"]
                continue
            if cols is None:
                continue
            if len(ws) >= 2 and DMY.match(ws[0]["text"]) and DMY.match(ws[1]["text"]):
                # amounts are right-aligned, so classify them by their right edge
                amounts = [w for w in ws[2:] if MONEY.match(w["text"]) and w["x0"] >= desc_x0 + 40]
                money_out = [w for w in amounts if w["x1"] < credit_x0]
                money_in = [w for w in amounts if credit_x0 <= w["x1"] < saldo_x0]
                bal = [w for w in amounts if w["x1"] >= saldo_x0]
                desc = [w["text"] for w in ws[2:] if w not in amounts and w["x1"] < credit_x0]
                if money_in:
                    amt = parse_amount(money_in[0]["text"])
                elif money_out:
                    amt = -parse_amount(money_out[0]["text"])
                else:
                    raise ImportError_(f"Couldn't read the amount on: {' '.join(texts)!r}")
                rows.append({"date": datetime.strptime(ws[0]["text"], "%d-%m-%Y").date(), "amount": amt,
                             "desc": desc, "balance": parse_amount(bal[0]["text"]) if bal else None})
            elif rows and ws[0]["x0"] >= desc_x0 - 2 and ws[0]["x1"] < credit_x0 - 5 and len(ws) <= 4 \
                    and not MONEY.match(ws[0]["text"]):
                rows[-1]["desc"].extend(w["text"] for w in ws if w["x1"] < credit_x0 - 5)
        if not rows:
            raise ImportError_("No movements found in this CGD export.")
        # Newest first. Check each running balance against the one below it.
        bad = 0
        for newer, older in zip(rows, rows[1:]):
            if newer["balance"] is not None and older["balance"] is not None \
                    and older["balance"] + newer["amount"] != newer["balance"]:
                bad += 1
        check = {"ok": bad == 0, "message": "Every running balance matches." if bad == 0 else
                 f"{bad} running balances do NOT match what was read."}
        out = [ParsedTxn(r["date"], r["amount"], " ".join(r["desc"]), "EUR") for r in reversed(rows)]
        return out, check
