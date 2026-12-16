"""Typeset PDFs for the RFQ package: letterhead, ruled tables, Helvetica. Files only.

Content (what the letter says) lives in intake.py; this module only lays it out. Output is
byte-identical on reruns (reportlab's invariant mode fixes dates and document ids)."""

from __future__ import annotations

import io
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

rl_config.invariant = 1

INK = colors.HexColor("#1F2933")
NAVY = colors.HexColor("#1F3A5F")
RULE = colors.HexColor("#B8C2CC")
SHADE = colors.HexColor("#EEF2F6")
GREY = colors.HexColor("#52606D")

BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=9.5, leading=13, textColor=INK)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=8, leading=10.5, textColor=GREY)
CELL = ParagraphStyle("cell", parent=BODY, fontSize=8.5, leading=11)
CELLB = ParagraphStyle("cellb", parent=CELL, fontName="Helvetica-Bold")
H1 = ParagraphStyle(
    "h1",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=15,
    leading=19,
    textColor=NAVY,
    spaceAfter=2,
)
H2 = ParagraphStyle(
    "h2",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=10.5,
    leading=14,
    textColor=NAVY,
    spaceBefore=9,
    spaceAfter=3,
)
BULLET = ParagraphStyle("bullet", parent=BODY, leftIndent=10, bulletIndent=0, spaceAfter=1.5)

WIDTH = A4[0] - 36 * mm  # text width between 18 mm margins


def p(text: str, style=BODY) -> Paragraph:
    """A paragraph of plain text (escaped; **x** is not markup here)."""
    return Paragraph(escape(text), style)


def bullets(items) -> list[Paragraph]:
    return [Paragraph(escape(t), BULLET, bulletText="•") for t in items]


def table(rows, widths, head=True, label_col=False) -> Table:
    """Ruled table. Strings become wrapping cells; the first row is a shaded header."""
    data = [
        [c if not isinstance(c, str) else p(c, CELLB if (head and i == 0) else CELL) for c in row]
        for i, row in enumerate(rows)
    ]
    t = Table(data, colWidths=[w * WIDTH for w in widths], repeatRows=1 if head else 0)
    style = [
        ("GRID", (0, 0), (-1, -1), 0.5, RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    if head:
        style.append(("BACKGROUND", (0, 0), (-1, 0), SHADE))
    if label_col:
        style.append(("BACKGROUND", (0, 0), (0, -1), SHADE))
    t.setStyle(TableStyle(style))
    return t


def kv(pairs, split=0.3) -> Table:
    """Two-column label | value table with shaded labels."""
    return table([[k, v] for k, v in pairs], [split, 1 - split], head=False, label_col=True)


def image(path: Path, max_h=80 * mm) -> Image:
    w, h = ImageReader(str(path)).getSize()
    scale = min(WIDTH / w, max_h / h)
    return Image(str(path), width=w * scale, height=h * scale)


def keep(*flow) -> KeepTogether:
    return KeepTogether(list(flow))


def render(story, issuer: dict, footer: str) -> bytes:
    """A4 document with the issuer's letterhead on every page and a numbered footer."""

    def page(c, doc):
        c.saveState()
        top = A4[1] - 14 * mm
        # Mark: initials in a navy square (an invented sample issuer, not a real brand).
        c.setFillColor(NAVY)
        c.rect(18 * mm, top - 11 * mm, 11 * mm, 11 * mm, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 10)
        c.drawCentredString(23.5 * mm, top - 7.2 * mm, issuer["mark"])
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", 11)
        c.drawString(32 * mm, top - 4.5 * mm, issuer["entity"])
        c.setFont("Helvetica", 7.5)
        c.setFillColor(GREY)
        c.drawString(32 * mm, top - 9 * mm, issuer["address"])
        right = A4[0] - 18 * mm
        c.drawRightString(right, top - 4.5 * mm, f"{issuer['contact']}, {issuer['role']}")
        c.drawRightString(right, top - 9 * mm, f"{issuer['email']} · {issuer['phone']}")
        c.setStrokeColor(NAVY)
        c.setLineWidth(1)
        c.line(18 * mm, top - 14 * mm, right, top - 14 * mm)
        c.setStrokeColor(RULE)
        c.setLineWidth(0.5)
        c.line(18 * mm, 14 * mm, right, 14 * mm)
        c.setFont("Helvetica", 7.5)
        c.drawString(18 * mm, 10 * mm, footer)
        c.drawRightString(right, 10 * mm, f"Page {doc.page}")
        c.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=34 * mm,
        bottomMargin=20 * mm,
        title=footer,
        author=issuer["entity"],
        creator=issuer["entity"],
    )
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()


RIGHT = ParagraphStyle("right", parent=SMALL, alignment=TA_RIGHT)
__all__ = [
    "BODY",
    "H1",
    "H2",
    "SMALL",
    "RIGHT",
    "Spacer",
    "bullets",
    "image",
    "keep",
    "kv",
    "p",
    "render",
    "table",
    "mm",
]
