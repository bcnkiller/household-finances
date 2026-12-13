"""OFX / QFX / QBO files (offered by HSBC, RBC and many others)."""
import io

import ofxparse

from .base import Importer, ImportError_, ParsedTxn


class OFX(Importer):
    name = "ofx"
    label = "OFX / QFX / QBO (Quicken / Money format)"

    def detect(self, data, filename):
        head = data[:2048].upper()
        return b"OFXHEADER" in head or b"<OFX>" in head

    def parse(self, data, filename):
        try:
            ofx = ofxparse.OfxParser.parse(io.BytesIO(data))
        except Exception as e:  # ofxparse raises many types
            raise ImportError_(f"Not a readable OFX file: {e}") from e
        out = []
        for acct in ofx.accounts:
            cur = (getattr(acct, "curdef", None) or "").upper() or None
            for t in acct.statement.transactions:
                desc = " ".join(x for x in (t.payee, t.memo) if x and x != t.payee) or t.payee or ""
                out.append(ParsedTxn(t.date.date(), t.amount, desc.strip(), cur))
        return out
