"""Ticket 80 mm : la page fait exactement la hauteur du contenu — sur une
imprimante thermique, toute hauteur en trop sort en papier blanc."""
import re
from decimal import Decimal

import pytest
from reportlab.lib.units import mm

from apps.sales import pdf as pdf_module
from apps.sales import services
from apps.sales.models import Invoice
from apps.sync.tests.factories import BoutiqueFactory

pytestmark = pytest.mark.django_db


def _invoice(n_lines):
    boutique = BoutiqueFactory()
    return services.build_invoice(
        boutique=boutique, client=None, type=Invoice.FACTURE, created_by=None,
        pdf_format=Invoice.PDF_FORMAT_80MM,
        lines_data=[{"product": None, "description": f"Article {i}", "quantity": Decimal("1"),
                     "unit_price_ht": Decimal("1000"), "tva_rate": Decimal("0")} for i in range(n_lines)],
    )


def _page_height(pdf_bytes):
    box = re.search(rb"/MediaBox \[\s*0 0 ([\d.]+) ([\d.]+)\s*\]", pdf_bytes)
    return float(box.group(2))


@pytest.mark.parametrize("n_lines", [1, 5, 30])
def test_ticket_height_matches_content(n_lines, monkeypatch):
    monkeypatch.setattr("reportlab.rl_config.pageCompression", 0)
    invoice = _invoice(n_lines)
    height = _page_height(pdf_module.render_invoice_pdf(invoice))
    lines = list(invoice.lines.all())
    estimate = pdf_module._estimate_height(
        invoice, lines, [], None, False, "", invoice.boutique.payment_methods,
    )
    assert height <= estimate + 0.5
    # Contenu entier visible : 2 lignes par article + en-tête et pied.
    minimum = (2 * n_lines + 8) * pdf_module.LINE_HEIGHT
    assert height >= minimum


def test_longer_invoice_gives_longer_ticket(monkeypatch):
    monkeypatch.setattr("reportlab.rl_config.pageCompression", 0)
    short = _page_height(pdf_module.render_invoice_pdf(_invoice(2)))
    long_ = _page_height(pdf_module.render_invoice_pdf(_invoice(12)))
    assert abs((long_ - short) - 20 * pdf_module.LINE_HEIGHT) < 1


def test_ticket_bottom_margin_is_small(monkeypatch):
    """Le dernier texte (nom de la boutique) est à ~4 mm du bas, pas plus."""
    monkeypatch.setattr("reportlab.rl_config.pageCompression", 0)
    invoice = _invoice(3)
    pdf_bytes = pdf_module.render_invoice_pdf(invoice)
    ys = [float(y) for y in re.findall(rb"BT /F\d+ [\d.]+ Tf [\d.]+ TL ET\s*BT 1 0 0 1 [\d.]+ ([\d.]+) Tm", pdf_bytes)]
    if not ys:
        ys = [float(y) for y in re.findall(rb"1 0 0 1 [\d.]+ ([\d.]+) Tm", pdf_bytes)]
    assert ys, "positions de texte introuvables"
    assert min(ys) < 8 * mm
