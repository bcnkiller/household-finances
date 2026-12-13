"""Generate the invented PDF fixtures in tests/fixtures/ that mimic each bank's layout.

    python tests/tools/make_pdf_fixtures.py

Every name, number and merchant here is made up.
"""
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parents[1] / "fixtures"
H = A4[1]


def pdf(name, pages):
    c = canvas.Canvas(str(OUT / name), pagesize=A4)
    c.setFont("Helvetica", 8)
    for page in pages:
        for item in page:
            x, top, text, *align = item
            y = H - top - 7
            (c.drawRightString if align else c.drawString)(x, y, text)
        c.showPage()
    c.save()


def hsbc_current():
    hdr = [(53, 441, "Date"), (117, 441, "Payment type and details"), (352, 441, "Paid"), (376, 441, "out"),
           (440, 441, "Paid"), (464, 441, "in"), (520, 441, "Balance")]
    rows = [
        (469, [(140, "BALANCE BROUGHT FORWARD"), (550, "1,000.00", "r")]),
        (480, [(53, "01 Mar 25"), (113, "DD"), (140, "EXAMPLE ENERGY"), (390, "80.00", "r")]),
        (491, [(113, "BP"), (140, "A N Other"), ]),
        (502, [(140, "Pocket money"), (390, "20.00", "r"), (550, "900.00", "r")]),
        (514, [(53, "03 Mar 25"), (113, "CR"), (140, "EXAMPLE EMPLOYER LTD"), (471, "2,500.00", "r"),
               (550, "3,400.00", "r")]),
        (526, [(53, "05 Mar 25"), (113, "ATM"), (140, "CASH SOMEBANK MAR05"), (390, "100.00", "r"),
               (550, "3,300.00", "r")]),
        (540, [(140, "BALANCE CARRIED FORWARD"), (550, "3,300.00", "r")]),
        (560, [(52, "1 Example Street Sometown")]),
    ]
    p1 = [(330, 20, "Your HSBC Premier Statement")] + hdr
    for top, cells in rows:
        p1 += [(x, top, t, *rest) for x, t, *rest in cells]
    p2 = [(330, 20, "Your HSBC Premier Statement")] + hdr + [
        (140, 469, "BALANCE BROUGHT FORWARD"), (550, 469, "3,300.00", "r"),
        (53, 480, "10 Mar 25"), (113, 480, "SO"), (140, 480, "EXAMPLE SCHOOL"), (390, 480, "40.00", "r"),
        (550, 480, "3,260.00", "r"),
        (53, 600, "Information about the Financial Services Compensation Scheme")]
    pdf("hsbc_current.pdf", [p1, p2])


def hsbc_card():
    lines = ["Your HSBC Premier Credit Card Statement", "Previous Balance 100.00", "Debits 145.31",
             "Credits 100.00", "New Balance 145.31", "Statement Date 09 March 2025",
             "Received By Us Transaction Date Details Amount",
             "10 Feb 25 08 Feb 25 ))) EXAMPLE GROCER SOMETOWN 45.20",
             "11 Feb 25 10 Feb 25 EXAMPLE CAFE PARIS 12.00", "10.00 EUR@1.2000", "MasterCard Exchange Rate",
             "18 Feb 25 18 Feb 25 PAYMENT - THANK YOU 100.00CR",
             "20 Feb 25 19 Feb 25 EXAMPLE STORE ONLINE 88.00",
             "TOTAL INTEREST CHARGED ON THIS STATEMENT 0.11"]
    pdf("hsbc_card.pdf", [[(50, 20 + 12 * i, ln) for i, ln in enumerate(lines)]])


def amex():
    lines = ["americanexpress", "Statement of Account", "Prepared for Membership Number Date",
             "A N OTHER xxxx-xxxxxx-00000 03/01/26",
             "Previous Closing Balance New Credits New Debits Closing Balance",
             "£50.00 - £50.00 + £87.40 = £87.40", "Transaction Process",
             "Date Date Transaction Details Foreign Spend Amount £",
             "Dec 20 Dec 20 PAYMENT RECEIVED - THANK YOU 50.00", "CR",
             "Dec 28 Dec 29 EXAMPLE FERRIES PORTSMOUTH 62.40",
             "Jan 2 Jan 2 EXAMPLE BAKERY LONDON 25.00",
             "Total new spend transactions for A N OTHER 87.40"]
    pdf("amex.pdf", [[(50, 20 + 12 * i, ln) for i, ln in enumerate(lines)]])


def cgd_card():
    lines = ["Extrato Cartão", "Movimentos Conta Cartão Moeda EUR",
             "Dt. Ord. Pag.* Data Valor Data Trans. Refº Descritivo do Movimento Débitos Créditos",
             "2025-07-28 2025-07-05 2025-07-25 0 PAGAMENTO AUTOMATICO 0,00 150,00",
             "Total de movimentos 0,00 150,00",
             "Movimentos - CARTAO CAIXA CLASSIC Moeda EUR",
             "Dt. Trans. Descritivo do Movimento Débitos Créditos",
             "2025-07-14 EXEMPLO TABERNA LISBOA PT 25,85 0,00",
             "Mont. orig. 25,85 Cód. Moeda EUR Tx. Câmbio 1,000000 País PT",
             "2025-07-17 EXEMPLO SUPERMERCADO FARO 1.050,73 0,00",
             "Total de movimentos 1.076,58 0,00"]
    pdf("cgd_card.pdf", [[(50, 20 + 12 * i, ln) for i, ln in enumerate(lines)]])


def cgd_account():
    p = [(85, 40, "Comprovativo de operação Serviço Caixadirecta"),
         (85, 60, "Consultar saldos e movimentos à ordem"),
         (87, 252, "Data"), (107, 252, "mov."), (143, 252, "Data"), (163, 252, "valor"),
         (199, 252, "Descrição"), (255, 252, "Débito"), (311, 252, "Crédito"), (367, 252, "Saldo"),
         (423, 252, "Saldo"), (479, 252, "Categoria"), (367, 262, "contabilístico"), (423, 262, "disponível")]
    rows = [("07-03-2026", ["MANUT", "CONTA"], "6,55", None, "1.493,45"),
            ("03-03-2026", ["TFI EXEMPLO"], None, "1.200,00", "1.500,00"),
            ("01-03-2026", ["EXEMPLO", "ENERGIA"], "300,00", None, "300,00")]
    top = 276
    for d, desc, deb, cred, bal in rows:
        p += [(87, top, d), (143, top, d), (199, top, desc[0])]
        if deb:
            p.append((280, top, deb, "r"))
        if cred:
            p.append((342, top, cred, "r"))
        p += [(419, top, bal, "r"), (454, top, bal, "r"), (479, top, "Diversos")]
        for extra in desc[1:]:
            top += 10
            p.append((199, top, extra))
        top += 14
    p += [(311, top + 10, "Saldo"), (367, top + 10, "1.493,45 EUR"), (85, top + 40, "Caso necessite de ajuda")]
    pdf("cgd_account.pdf", [p])


if __name__ == "__main__":
    hsbc_current(); hsbc_card(); amex(); cgd_card(); cgd_account()
    print("written to", OUT)
