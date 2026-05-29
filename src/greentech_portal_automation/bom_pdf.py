"""Render a resolved BOM as a Greentech "Bid Request" style PDF.

Matches the portal's Bid Request layout (quantities-only, no pricing, no barcode,
vendor block omitted per Kyle): installer block + title/order# header, a Ship To
box, a Buyer/Date-Scheduled terms row, the line-item table, and an approval footer.
Reference samples: data/bom-format-samples/.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as _date

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

# Greentech portal greys
_HEADER_BG = colors.HexColor("#E6E6E6")
_ROW_ALT_BG = colors.HexColor("#F2F2F2")
_BORDER = colors.HexColor("#000000")
_MUTED = colors.HexColor("#444444")

_FONT = "Helvetica"
_FONT_B = "Helvetica-Bold"

_p_installer = ParagraphStyle("installer", fontName=_FONT_B, fontSize=16, leading=18)
_p_small = ParagraphStyle("small", fontName=_FONT, fontSize=8.5, leading=11, textColor=_MUTED)
_p_title = ParagraphStyle("title", fontName=_FONT_B, fontSize=22, leading=24, alignment=TA_RIGHT)
_p_cell = ParagraphStyle("cell", fontName=_FONT, fontSize=9, leading=11)
_p_cell_b = ParagraphStyle("cellb", fontName=_FONT_B, fontSize=9, leading=11)
_p_box_label = ParagraphStyle("boxlabel", fontName=_FONT_B, fontSize=9.5, leading=12)
_COPPER = colors.HexColor("#C17A47")
_p_flag = ParagraphStyle("flag", fontName=_FONT_B, fontSize=8.5, leading=10.5, textColor=colors.HexColor("#C0392B"))
_p_note = ParagraphStyle("note", fontName=_FONT, fontSize=8, leading=10, textColor=_COPPER)


@dataclass
class BomLineItem:
    number: str          # SKU / portal item number
    description: str
    qty: int
    uom: str = "ea"
    type: str = "Purchase"
    flag: str | None = None   # e.g. "RFQ — not stocked" (rendered in alert color)
    note: str | None = None   # e.g. a nearest-equivalent suggestion (muted)


@dataclass
class BomDoc:
    installer_name: str
    installer_address: list[str]      # address lines for the installer
    po_number: str                    # Order # (from email subject)
    line_items: list[BomLineItem]
    title: str = "Bill of Materials"
    order_date: str | None = None     # MM/DD/YYYY; defaults to today
    buyer: str = "admin"
    date_scheduled: str | None = None  # MM/DD/YYYY; defaults to today
    contact_name: str | None = None    # optional "Contact:" line under Ship To

    def __post_init__(self) -> None:
        today = _date.today().strftime("%m/%d/%Y")
        if not self.order_date:
            self.order_date = today
        if not self.date_scheduled:
            self.date_scheduled = today


def _header(doc: BomDoc) -> Table:
    # Hero = the issuing brand (Greentech Renewables), not the installer.
    left = [Paragraph("Greentech Renewables", _p_installer)]

    order_tbl = Table(
        [[Paragraph("Order #", _p_cell_b), Paragraph("Date", _p_cell_b)],
         [Paragraph(doc.po_number, _p_cell_b), Paragraph(doc.order_date or "", _p_cell)]],
        colWidths=[1.85 * inch, 1.0 * inch],
    )
    order_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), _HEADER_BG),
        ("GRID", (0, 0), (-1, -1), 0.75, _BORDER),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    order_tbl.hAlign = "RIGHT"

    right = [Paragraph(doc.title, _p_title), Spacer(1, 10), order_tbl]

    top = Table([[left, right]], colWidths=[3.6 * inch, 3.25 * inch])
    top.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ]))
    return top


def _ship_to(doc: BomDoc) -> Table:
    body = [Paragraph(doc.installer_name, _p_cell)]
    for line in doc.installer_address:
        body.append(Paragraph(line, _p_cell))
    box = Table(
        [[Paragraph("Ship To:", _p_box_label)], [body]],
        colWidths=[3.5 * inch],
    )
    box.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), _HEADER_BG),
        ("BOX", (0, 0), (-1, -1), 0.75, _BORDER),
        ("LINEBELOW", (0, 0), (0, 0), 0.75, _BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
    ]))
    box.hAlign = "LEFT"
    return box


def _terms(doc: BomDoc) -> Table:
    tbl = Table(
        [[Paragraph("Buyer", _p_cell_b), Paragraph("Date Scheduled", _p_cell_b)],
         [Paragraph(doc.buyer, _p_cell), Paragraph(doc.date_scheduled or "", _p_cell)]],
        colWidths=[1.5 * inch, 1.6 * inch],
    )
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), _HEADER_BG),
        ("GRID", (0, 0), (-1, -1), 0.75, _BORDER),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    tbl.hAlign = "LEFT"
    return tbl


def _items(doc: BomDoc) -> Table:
    header = [
        Paragraph("Item #", _p_cell_b),
        Paragraph("Type", _p_cell_b),
        Paragraph("Number", _p_cell_b),
        Paragraph("Description", _p_cell_b),
        Paragraph("Qty Ordered", _p_cell_b),
        Paragraph("UOM", _p_cell_b),
    ]
    rows = [header]
    for i, li in enumerate(doc.line_items, start=1):
        desc_cell: list = [Paragraph(li.description, _p_cell)]
        if li.flag:
            desc_cell.append(Paragraph(li.flag, _p_flag))
        if li.note:
            desc_cell.append(Paragraph(li.note, _p_note))
        rows.append([
            Paragraph(str(i), _p_cell),
            Paragraph(li.type, _p_cell),
            Paragraph(li.number, _p_cell),
            desc_cell if (li.flag or li.note) else Paragraph(li.description, _p_cell),
            Paragraph(str(li.qty), _p_cell),
            Paragraph(li.uom, _p_cell),
        ])

    tbl = Table(
        rows,
        colWidths=[0.5 * inch, 0.7 * inch, 1.25 * inch, 3.0 * inch, 0.85 * inch, 0.55 * inch],
        repeatRows=1,
    )
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), _HEADER_BG),
        ("LINEBELOW", (0, 0), (-1, 0), 0.75, _BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (4, 0), (4, -1), "RIGHT"),   # Qty right-aligned
        ("ALIGN", (0, 0), (0, -1), "CENTER"),  # Item # centered
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
    ]
    # Alternating row shading (zebra), starting with the first data row plain
    for r in range(1, len(rows)):
        if r % 2 == 0:
            style.append(("BACKGROUND", (0, r), (-1, r), _ROW_ALT_BG))
    tbl.setStyle(TableStyle(style))
    return tbl


def render_bom_pdf(doc: BomDoc, out_path: str) -> str:
    """Render `doc` to a Bid Request PDF at `out_path`. Returns the path."""
    pdf = SimpleDocTemplate(
        out_path,
        pagesize=letter,
        leftMargin=0.55 * inch,
        rightMargin=0.55 * inch,
        topMargin=0.5 * inch,
        bottomMargin=0.6 * inch,
        title=f"{doc.title} {doc.po_number}",
    )
    story = [
        _header(doc),
        Spacer(1, 26),
        _ship_to(doc),
        Spacer(1, 18),
        _items(doc),
        Spacer(1, 40),
        Paragraph(
            "Approval:_______________________________&nbsp;&nbsp;&nbsp;Date:_____________",
            _p_cell,
        ),
    ]
    pdf.build(story)
    return out_path
