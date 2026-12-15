"""Common pieces for statement importers.

An importer turns one file's bytes into a list of ParsedTxn. It never touches the database,
so a future bank-API source can produce the same ParsedTxn objects and reuse the same pipeline.
"""
import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


@dataclass
class ParsedTxn:
    date: date
    amount: Decimal              # negative = money out
    description: str
    currency: str | None = None  # None = use the account's currency


class ImportError_(ValueError):
    """Raised when a file can't be read by the chosen importer."""


class Importer:
    name: str = ""
    label: str = ""
    # True when descriptions start with the bank's payment-type code ("BP", "DD", "CR"...),
    # so categorisation must not mistake the code for a merchant name.
    type_codes: bool = False

    def detect(self, data: bytes, filename: str) -> bool:
        raise NotImplementedError

    def parse(self, data: bytes, filename: str) -> list[ParsedTxn]:
        raise NotImplementedError

    def parse_checked(self, data: bytes, filename: str):
        """Like parse(), plus a reconciliation against the statement's own totals:
        {"ok": True|False|None, "message": str}. None means nothing to check against."""
        return self.parse(data, filename), None


def decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ImportError_("Unknown text encoding")


def read_rows(text: str) -> list[list[str]]:
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ";" if sample.count(";") > sample.count(",") else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    return [[c.strip() for c in r] for r in rows if any(c.strip() for c in r)]


_CURRENCY_JUNK = re.compile(r"[£$€\sA-Za-z]")


def parse_amount(raw: str) -> Decimal | None:
    """Parse '1,234.56', '1.234,56', '-12.00', '(12.00)', '£12', '12.00 DR'. Empty -> None."""
    s = raw.strip()
    if not s or s in {"-", "--"}:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    if re.search(r"\s?DR$|\sD$", s.upper()):
        neg = True
    s = _CURRENCY_JUNK.sub("", s)
    if s.endswith("-"):  # trailing minus, e.g. '12.00-'
        neg, s = not neg, s[:-1]
    if s.startswith("-"):
        neg, s = not neg, s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if "," in s and "." in s:
        # whichever separator comes last is the decimal point
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = s.replace(",", ".") if len(tail) in (1, 2) else s.replace(",", "")
    try:
        val = Decimal(s)
    except InvalidOperation:
        return None
    return -val if neg else val


DATE_FORMATS_DAYFIRST = ["%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d %b %Y", "%d-%b-%Y", "%d %B %Y"]
DATE_FORMATS_MONTHFIRST = ["%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y"]
DATE_FORMATS_ISO = ["%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"]


def guess_date_format(values: list[str], prefer_monthfirst: bool = False) -> str | None:
    """Return the first format that parses every non-empty value."""
    order = DATE_FORMATS_ISO + (
        DATE_FORMATS_MONTHFIRST + DATE_FORMATS_DAYFIRST if prefer_monthfirst
        else DATE_FORMATS_DAYFIRST + DATE_FORMATS_MONTHFIRST
    )
    vals = [v.strip() for v in values if v.strip()]
    if not vals:
        return None
    for fmt in order:
        try:
            for v in vals:
                datetime.strptime(v, fmt)
            return fmt
        except ValueError:
            continue
    return None


def parse_date(raw: str, fmt: str) -> date:
    return datetime.strptime(raw.strip(), fmt).date()
