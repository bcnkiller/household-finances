"""Importer registry. Detection order matters: most specific first."""
from .base import ImportError_, Importer, ParsedTxn
from .generic_csv import GenericCSV
from .hsbc_uk import HSBCUK
from .ofx import OFX
from .pdf_statements import (AmexUKPDF, CGDAccountPDF, CGDCardPDF, HSBCUKCardPDF,
                             HSBCUKCurrentPDF)
from .rbc import RBC

IMPORTERS: list[Importer] = [
    HSBCUKCurrentPDF(), HSBCUKCardPDF(), AmexUKPDF(), CGDCardPDF(), CGDAccountPDF(),
    OFX(), RBC(), HSBCUK(), GenericCSV(),
]
BY_NAME = {i.name: i for i in IMPORTERS}


def detect(data: bytes, filename: str) -> Importer | None:
    for imp in IMPORTERS:
        if imp.detect(data, filename):
            return imp
    return None


__all__ = ["IMPORTERS", "BY_NAME", "detect", "Importer", "ParsedTxn", "ImportError_"]
