"""Chunk 3: tech packs + order sheet + factory list in once -> one RFQ package per factory.

Templated, no model. Packages are files for the buyer's team to send; nothing is sent from here.
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import IO

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill, Protection
from openpyxl.worksheet.datavalidation import DataValidation
from pydantic import ValidationError

from rfp_agent import lines
from rfp_agent import rfq_pdf as P
from rfp_agent.models import (
    FactoryProfile,
    FactoryStatus,
    OrderLine,
    RfpEvent,
    SizeRun,
    TechPack,
    Unit,
)
from rfp_agent.sample.render import _save

GREY = PatternFill("solid", fgColor="DDDDDD")
INPUT = PatternFill("solid", fgColor="FFF4C2")  # cells the factory fills in
SHADE = PatternFill("solid", fgColor="EEF2F6")
BOLD = Font(bold=True)
HEAD = [
    "Line item",
    "Spec / article #",
    "Consumption / pair",
    "Unit",
    "Waste %",
    "Unit price",
    "Quoted cost / pair",
    "Notes / basis",
]


def read_order_sheet(path: Path | IO[bytes]) -> list[OrderLine]:
    ws = openpyxl.load_workbook(path, read_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    header = [str(h) for h in rows[0]]
    col = {name: header.index(name) for name in header}
    out = []
    for r in rows[1:]:
        if not r or r[0] is None:
            continue
        pairs = {}
        for part in str(r[col["Size run (size:pairs)"]]).split(","):
            size, n = part.strip().split(":")
            pairs[Decimal(size)] = int(n)
        out.append(
            OrderLine(
                style_id=str(r[col["Style"]]),
                quantity_pairs=int(r[col["Quantity (pairs)"]]),
                size_run=SizeRun(scale=str(r[col["Size scale"]]), pairs=pairs),
                delivery_date=str(r[col["Delivery (in US warehouse)"]]),
            )
        )
    return out


def load_event(src: Path) -> RfpEvent:
    """Inputs: rfp_header.json, tech_packs/*.json, order_sheet.xlsx, factories.json."""
    header = json.loads((src / "rfp_header.json").read_text())
    packs = [
        TechPack.model_validate_json(p.read_text())
        for p in sorted((src / "tech_packs").glob("*.json"))
    ]
    factories = [
        FactoryProfile.model_validate(f) for f in json.loads((src / "factories.json").read_text())
    ]
    return RfpEvent(
        **header,
        tech_packs=packs,
        order=read_order_sheet(src / "order_sheet.xlsx"),
        factories=factories,
    )


def run_text(run: SizeRun) -> str:
    return ", ".join(f"{s.normalize():f}:{n}" for s, n in sorted(run.pairs.items()))


# ponytail: invented sample issuer; a real RFQ takes its letterhead from the event. Add an issuer
# section to rfp_header.json when one is used for real.
ISSUER = {
    "entity": "Harbor & Pine Sourcing LLC (fictional)",
    "mark": "H&P",
    "address": "100 Sample Street, Suite 4, Portland, OR 97201, USA",
    "contact": "Jordan Avery",
    "role": "Sourcing Manager",
    "email": "jordan.avery@example.com",
    "phone": "+1 555 0100 (also WhatsApp)",
}
VERSION = 1
MIN_VALIDITY_DAYS = 90
QUESTIONS_DAYS = 7  # questions close this many days before quotes are due
ANSWERS_DAYS = 4  # answers go to every invited factory this many days before
SAMPLE_DAYS = 4  # samples arrive this many days after quotes are due
# ponytail: reference images live in the repo, one per style id; a style without one says so.
IMAGES = Path(__file__).resolve().parents[2] / "data" / "reference_images"


def doc_id(event: RfpEvent) -> str:
    """The ID factories see: a price-led award is an RFQ (docs/RFQ_PACKAGE_SPEC.md P0 #2).
    ponytail: the internal rfp_id, folders and quote refs keep RFP-; rename them in P1."""
    return event.rfp_id.replace("RFP-", "RFQ-", 1)


def incoterm(f: FactoryProfile) -> str:
    """One rule and a named place per factory (P0 #4)."""
    if f.country == "MX":  # overland: handed to the buyer's truck at the factory
        return f"FCA {f.address or f.name}, Incoterms® 2020"
    return f"FOB {f.origin_port}, Incoterms® 2020"


def base_size(t: TechPack) -> str:
    """The size the FOB is quoted at: women's 6, men's 9 where run, else the middle size."""
    pick = {"women": "6", "men": "9"}.get(t.gender)
    sizes = [str(s) for s in t.sizes]
    return pick if pick in sizes else sizes[len(sizes) // 2]


def dates(event: RfpEvent) -> dict[str, date]:
    due = event.reply_deadline
    return {
        "questions": due - timedelta(QUESTIONS_DAYS),
        "answers": due - timedelta(ANSWERS_DAYS),
        "due": due,
        "samples": due + timedelta(SAMPLE_DAYS),
        "decision": event.decision_date,
    }


def file_name(event: RfpEvent, part: str, kind: str, ext: str) -> str:
    return f"{doc_id(event)}_{part}_{kind}_v{VERSION}.{ext}"


# Quote Summary rows the factory fills in once (P0 #4, #5, #8); per-style answers are a table.
SUMMARY = (
    "Quote ref",
    "Quote date",
    lines.CONDITIONS["currency"],
    "FX rate & date (if not USD)",
    f"{lines.CONDITIONS['validity_date']} (minimum {MIN_VALIDITY_DAYS} days from the quote due "
    "date)",
    lines.CONDITIONS["payment_terms"],
    lines.CONDITIONS["tooling_amortization_volume"],
    lines.CONDITIONS["mold_ownership"],
    "Lead time, PO to ex-factory (days)",
    "Monthly capacity for these constructions (pairs)",
    "Country of origin",
)
PER_STYLE = (
    "FOB / pair at base size (from the Costing Sheet)",
    lines.CONDITIONS["quantity_pairs"],
    lines.CONDITIONS["size_run"],
    "MOQ (pairs)",
    "HTS code you assumed",
    "Pairs per carton",
    "Carton L x W x H (cm)",
    "Sample cost / pair",
)
LANDED_INPUTS = (
    "Country of origin",
    "HTS code you assumed",
    "Pairs per carton",
    "Carton L x W x H (cm)",
)


def _input(cell) -> None:
    cell.protection = Protection(locked=False)
    cell.fill = INPUT


def _lock(ws) -> None:
    """Formulas and the buyer's cells are locked; yellow cells are the factory's.
    ponytail: no password, so it stops accidents, not a determined editor."""
    ws.protection.sheet = True
    ws.protection.formatColumns = False  # still allowed: widen columns, resize rows
    ws.protection.formatRows = False


def response_workbook(event: RfpEvent, factory: FactoryProfile) -> openpyxl.Workbook:
    """Quote Summary tab plus one locked Costing Sheet per style. The buyer's reviewer, not
    the factory, sees the internal form number. Commissions are not on the factory's sheet."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    order = {o.style_id: o for o in event.order}
    fob_cells = {}
    for t in event.tech_packs:
        units = DataValidation(type="list", formula1='"' + ",".join(u.value for u in Unit) + '"')
        ws = wb.create_sheet(f"Costing Sheet - {t.style_id}")
        ws.add_data_validation(units)
        ws.append([f"Costing Sheet (FOB Cost Breakdown) — {t.style_id} {t.name}"])
        ws["A1"].font = Font(bold=True, size=13)
        o = order[t.style_id]
        for row in (
            ["RFQ", doc_id(event), "Factory", factory.name],
            ["Style #", t.style_id, "Construction", t.construction],
            ["Quantity (pairs)", o.quantity_pairs, "Size run", run_text(o.size_run)],
            [
                "Base size for this FOB",
                base_size(t),
                "HTS (buyer's classification)",
                t.hts_number,
            ],
            ["Incoterm & named place", incoterm(factory)],
            ["Last #", None, "Outsole / mold # (open or private)", None],
        ):
            ws.append(row)
            for c in (1, 3):
                ws.cell(ws.max_row, c).fill = SHADE
        _input(ws.cell(ws.max_row, 2))
        _input(ws.cell(ws.max_row, 4))
        ws.append(
            [
                "Fill in the yellow cells only. Every line itemized, every usage stated, every "
                "percentage named; no 'misc' lines. N/A = does not apply to this style. A real "
                "zero is 0."
            ]
        )
        ws.freeze_panes = "B2"

        def block(
            title: str, names: tuple[str, ...], labor: bool = False, ws=ws, t=t, units=units
        ) -> int:
            ws.append([])
            ws.append([title])
            ws.cell(ws.max_row, 1).font = BOLD
            ws.append(HEAD)
            for c in range(1, 9):
                ws.cell(ws.max_row, c).fill = SHADE
                ws.cell(ws.max_row, c).font = BOLD
            first = ws.max_row + 1
            for name in names:
                ws.append([name])
                r = ws.max_row
                if name in t.not_applicable_lines:
                    for c in (3, 4, 5, 6, 7):
                        ws.cell(r, c, "N/A").fill = GREY
                    continue
                if labor:
                    ws.cell(r, 4, "min")
                    ws.cell(r, 5, "N/A").fill = GREY
                    ws.cell(r, 7, f'=IF(C{r}="","",C{r}*F{r})')
                    cells = (2, 3, 6, 8)
                else:
                    units.add(f"D{r}")
                    ws.cell(r, 7, f'=IF(OR(C{r}="",E{r}="",F{r}=""),"",C{r}*(1+E{r})*F{r})')
                    cells = (2, 3, 4, 5, 6, 8)
                for c in cells:
                    _input(ws.cell(r, c))
            last = ws.max_row
            ws.append([f"Subtotal — {title.title()}", *[None] * 5, f"=SUM(G{first}:G{last})"])
            ws.cell(ws.max_row, 1).font = BOLD
            return ws.max_row

        up = block("MATERIALS — UPPER", lines.UPPER)
        bo = block("MATERIALS — BOTTOM", lines.BOTTOM)
        pk = block("PACKAGING (per pair)", lines.PACKAGING)
        lb = block(
            "DIRECT LABOR (consumption = minutes; unit price = rate/min)", lines.LABOR, labor=True
        )
        ws.append([])
        ws.append(["OVERHEAD, PROFIT AND TOOLING — each named, never 'misc'"])
        ws.cell(ws.max_row, 1).font = BOLD
        ws.append(
            [
                "Line item",
                "Basis (named)",
                "% or input",
                *[None] * 3,
                "Quoted cost / pair",
                "Notes / basis",
            ]
        )
        for c in range(1, 9):
            ws.cell(ws.max_row, c).fill = SHADE
            ws.cell(ws.max_row, c).font = BOLD
        basis = {
            lines.OVERHEAD: "% on materials + labor",
            lines.PROFIT: "% on cost incl. overhead",
            lines.MOLD: "mold cost ÷ amortization volume (state both), or billed below",
            lines.TESTING: "per test plan; state factory-paid or buyer-paid",
        }
        rows = {}
        for name in (lines.OVERHEAD, lines.PROFIT, lines.MOLD, lines.TESTING):
            ws.append([name, basis[name]])
            rows[name] = r = ws.max_row
            for c in (3, 8) if name in (lines.OVERHEAD, lines.PROFIT) else (3, 7, 8):
                _input(ws.cell(r, c))
        oh, pr = rows[lines.OVERHEAD], rows[lines.PROFIT]
        ws.cell(oh, 7, f'=IF(C{oh}="","",C{oh}*(G{up}+G{bo}+G{lb}))')
        ws.cell(pr, 7, f'=IF(C{pr}="","",C{pr}*(G{up}+G{bo}+G{pk}+G{lb}+G{oh}))')
        ws.append([])
        ws.append(["TOTALS (your stated currency, per pair)"])
        ws.cell(ws.max_row, 1).font = BOLD
        totals = [
            ("Materials (upper + bottom)", f"=G{up}+G{bo}"),
            ("Packaging", f"=G{pk}"),
            ("Labor", f"=G{lb}"),
            ("Overhead", f"=G{oh}"),
            ("Profit", f"=G{pr}"),
            ("Tooling amortized", f"=G{rows[lines.MOLD]}"),
            ("Testing", f"=G{rows[lines.TESTING]}"),
        ]
        first = ws.max_row + 1
        for label, formula in totals:
            ws.append([label, *[None] * 5, formula])
        ws.append(["FOB / PAIR AT BASE SIZE", *[None] * 5, f"=SUM(G{first}:G{ws.max_row})"])
        ws.cell(ws.max_row, 1).font = BOLD
        ws.cell(ws.max_row, 7).font = BOLD
        fob = ws.max_row
        fob_cells[t.style_id] = f"'{ws.title}'!G{fob}"
        for label, hint in (
            ("Upcharge for larger sizes", "state the sizes"),
            ("FOB / pair at your MOQ", "state the MOQ"),
        ):
            ws.append([label, hint])
            _input(ws.cell(ws.max_row, 2))
            _input(ws.cell(ws.max_row, 7))
        ws.append(["FOB / pair at the order quantity", None, *[None] * 4, f"=G{fob}"])
        ws.append([])
        ws.append(["BELOW THE FOB LINE (not included in FOB)"])
        ws.cell(ws.max_row, 1).font = BOLD
        for label in (
            "Sample charges (and whether refunded against bulk)",
            "Tooling billed directly instead of amortized (total, owner)",
            "Testing billed to the buyer (total)",
        ):
            ws.append([label])
            _input(ws.cell(ws.max_row, 2))
            _input(ws.cell(ws.max_row, 7))
        ws.append(
            [
                "Commissions: include none on this sheet. A buying commission is settled by the "
                "buyer separately and is not part of FOB."
            ]
        )
        for col, width in zip("ABCDEFGH", (36, 30, 14, 30, 10, 12, 16, 30), strict=True):
            ws.column_dimensions[col].width = width
        _lock(ws)

    ws = wb.create_sheet("Quote Summary", 0)
    ws.append([f"Quote Summary — {doc_id(event)} — {factory.name}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append(
        [
            "Answer once here; cost each style on its Costing Sheet tab. Fill in the yellow cells "
            "only. A quote without these statements is not a quote."
        ]
    )
    ws.append([])
    ws.append(["QUOTE DETAILS"])
    ws.cell(ws.max_row, 1).font = BOLD
    for label in SUMMARY[:6]:
        ws.append([label])
        ws.cell(ws.max_row, 1).fill = SHADE
        _input(ws.cell(ws.max_row, 2))
    ws.append(["Incoterm & named place (fixed by the buyer)", incoterm(factory)])
    ws.cell(ws.max_row, 1).fill = SHADE
    for label in SUMMARY[6:]:
        ws.append([label])
        ws.cell(ws.max_row, 1).fill = SHADE
        _input(ws.cell(ws.max_row, 2))
    ws.append([])
    ws.append(["PER STYLE"])
    ws.cell(ws.max_row, 1).font = BOLD
    ws.append(["Style", "Name", *PER_STYLE])
    for c in range(1, len(PER_STYLE) + 3):
        cell = ws.cell(ws.max_row, c)
        cell.fill, cell.font = SHADE, BOLD
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for t in event.tech_packs:
        ws.append([t.style_id, t.name, f"={fob_cells[t.style_id]}"])
        for c in range(4, len(PER_STYLE) + 3):
            _input(ws.cell(ws.max_row, c))
    ws.append([])
    ws.append(["SIGNED FOR THE FACTORY"])
    ws.cell(ws.max_row, 1).font = BOLD
    for label in ("Name and title", "Date"):
        ws.append([label])
        ws.cell(ws.max_row, 1).fill = SHADE
        _input(ws.cell(ws.max_row, 2))
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 34
    for col in "CDEFGHIJ":
        ws.column_dimensions[col].width = 16
    ws.freeze_panes = "A2"
    _lock(ws)
    return wb


def letter_pdf(event: RfpEvent, f: FactoryProfile, specs: dict[str, str], workbook: str) -> bytes:
    rid, d = doc_id(event), dates(event)
    names = {t.style_id: t for t in event.tech_packs}
    s = [
        P.p("Request for Quotation", P.H1),
        P.kv(
            [
                ("RFQ no.", f"{rid}, version {VERSION}"),
                ("Issued", str(event.issued)),
                ("Quote due", f"{d['due']}, 23:59 US Pacific"),
            ],
            split=0.22,
        ),
        P.Spacer(1, 4 * P.mm),
        P.kv(
            [
                ("To", f.name),
                ("Address", f.address or "on file"),
                ("From", f"{ISSUER['contact']}, {ISSUER['role']}, {ISSUER['entity']}"),
            ],
            split=0.22,
        ),
        P.p("1. Purpose and scope", P.H2),
        P.p(
            f"{event.title}. We invite you to quote {len(event.order)} styles for the US market "
            "at the quantities and dates below. Submitting a quote does not commit us to an "
            "order. This request and our specifications are confidential."
        ),
        P.p("2. Key dates", P.H2),
        P.table(
            [
                ["Step", "Date"],
                ["Questions to the contact above, in writing", f"by {d['questions']}"],
                ["Answers sent to every invited factory (asker not named)", f"by {d['answers']}"],
                ["Quote due", f"{d['due']}, 23:59 US Pacific"],
                ["Samples at our office (section 7)", f"by {d['samples']}"],
                ["Award decision", str(d["decision"])],
            ],
            [0.65, 0.35],
        ),
        P.p("3. Styles and quantities", P.H2),
        P.table(
            [["Style", "Name", "Pairs", "In our US warehouse by"]]
            + [
                [o.style_id, names[o.style_id].name, f"{o.quantity_pairs:,}", str(o.delivery_date)]
                for o in event.order
            ],
            [0.1, 0.5, 0.14, 0.26],
        ),
        P.p("Size runs are on each style specification and costing sheet.", P.SMALL),
        P.p("4. Attachments", P.H2),
        P.table(
            [["File", "What it is"]]
            + [[n, f"Style specification, {sid}"] for sid, n in specs.items()]
            + [[workbook, "Costing workbook: Quote Summary tab plus one Costing Sheet per style"]],
            [0.62, 0.38],
        ),
        P.p("5. How to quote", P.H2),
        *P.bullets(
            [
                "Use the attached costing workbook. Answer the Quote Summary tab once and cost "
                "each style on its Costing Sheet tab. Fill in the yellow cells; formulas are "
                "locked.",
                "Every line itemized, every usage stated, every percentage named. No 'misc' lines. "
                "Lines marked N/A do not apply to that style; leave them N/A. A real zero is 0.",
                "Quote per pair at the base size stated on each sheet, and give any upcharge for "
                "larger sizes.",
                "Do not include any commission. A buying commission is settled by us separately "
                "and is not part of FOB. Show sample charges, directly billed tooling and "
                "buyer-paid testing below the FOB line.",
                "State your currency and, if not USD, the exchange rate and its date.",
            ]
        ),
        P.p("6. Required statements", P.H2),
        P.p("On the Quote Summary tab. A quote without them is not a quote:"),
        *P.bullets([*SUMMARY[2:], *PER_STYLE[1:]]),
        P.keep(
            P.p("7. Sample request", P.H2),
            P.table(
                [["Style", "Size", "Colour", "Pairs"]]
                + [[t.style_id, base_size(t), t.colorways[0], "1"] for t in event.tech_packs],
                [0.2, 0.2, 0.4, 0.2],
            ),
            P.Spacer(1, 2 * P.mm),
            *P.bullets(
                [
                    f"Due at our office by {d['samples']}: the address in the letterhead, marked "
                    f"with {rid} and the style number.",
                    "You pay the sample cost and state it per pair on the Quote Summary; it is "
                    "credited against the first bulk order of that style if you are awarded it.",
                    "We pay the courier: ship on our courier account, number on request.",
                ]
            ),
        ),
        P.p("8. Terms", P.H2),
        *P.bullets(
            [
                f"Delivery term for your factory: {incoterm(f)}. Quote at this named place only. "
                f"Port of loading: {f.origin_port}.",
                "How we compare quotes: we compute landed cost in our US warehouse from your price "
                "at that place, adding freight, insurance, US duty on FOB at the HTS rate, "
                "additional tariffs and US entry fees (MPF, HMF) from our own rate table. Country "
                "of origin, the HTS code you assumed and your carton data are needed for that.",
                f"Validity: state your validity date; minimum {MIN_VALIDITY_DAYS} days from the "
                "quote due date.",
                "Molds and tooling: state the cost and either the amortization volume or that you "
                "bill it directly. Ownership once paid or amortized must be confirmed in writing.",
                "Award is made on landed cost, delivery, MOQ, capacity and completeness of the "
                "quote. We may reject any quote or split the award. You quote at your own cost.",
            ]
        ),
        P.keep(
            P.p("9. Acknowledgement", P.H2),
            P.p("Please confirm by email that you intend to quote, and sign the Quote Summary."),
            P.Spacer(1, 2 * P.mm),
            P.table(
                [["Signed for", "Name and title", "Signature", "Date"], [f.name, "", "", ""]],
                [0.34, 0.26, 0.24, 0.16],
            ),
        ),
        P.Spacer(1, 4 * P.mm),
        P.p(
            f"Draft for {ISSUER['entity']} to send. Nothing in this package has been sent.", P.SMALL
        ),
    ]
    return P.render(s, ISSUER, f"{rid} · Request for Quotation · Confidential")


def spec_pdf(event: RfpEvent, t: TechPack, o: OrderLine) -> bytes:
    rid = doc_id(event)
    img = IMAGES / f"{t.style_id}.jpg"
    rows = [
        ("Style #", t.style_id),
        ("Gender", t.gender),
        ("Construction", t.construction),
        ("HTS (our classification)", t.hts_number),
        ("Sizes", f"{t.size_scale}: {', '.join(str(x) for x in t.sizes)}"),
        ("Base size for the FOB", base_size(t)),
        ("Colorways", ", ".join(t.colorways)),
        ("Order", f"{o.quantity_pairs:,} pairs; size run {run_text(o.size_run)}"),
    ]
    if t.target_fob_usd is not None:
        rows.append(("Target FOB", f"USD {t.target_fob_usd}"))
    mats = [
        ("Upper", t.upper),
        ("Upper thickness", t.upper_thickness or "state what you quote"),
        ("Lining", t.lining),
        ("Bottom", t.bottom),
        (
            "Heel height",
            f"{t.heel_height_mm} mm at base size" if t.heel_height_mm else "state what you quote",
        ),
        ("Components", ", ".join(t.components) or "none"),
    ]
    s = [
        P.p(f"Style Specification — {t.style_id} {t.name}", P.H1),
        P.p(f"{rid} · version {VERSION} · for quotation", P.SMALL),
        P.Spacer(1, 3 * P.mm),
        P.image(img) if img.exists() else P.p("Reference image to follow.", P.SMALL),
        P.p(
            "Reference image: look and proportions only, not to scale; the written spec rules.",
            P.SMALL,
        ),
        P.p("Style", P.H2),
        P.kv(rows),
        P.p("Materials", P.H2),
        P.kv(mats),
        P.p("Costing sheet lines that do not apply (marked N/A)", P.H2),
        P.p("; ".join(sorted(t.not_applicable_lines)) or "none"),
    ]
    if t.notes:
        s += [P.p("Notes", P.H2), P.p(t.notes)]
    s += [
        P.Spacer(1, 3 * P.mm),
        P.p(
            "Full drawings, component BOM with suppliers, colour standards, measurements, labels "
            "and packaging follow at sampling. Quote from this specification and state any "
            "assumption on the Costing Sheet.",
            P.SMALL,
        ),
    ]
    return P.render(s, ISSUER, f"{rid} · {t.style_id} Style Specification · Confidential")


def index_pdf(event: RfpEvent, f: FactoryProfile, docs: list[str]) -> bytes:
    rid = doc_id(event)
    s = [
        P.p(f"{rid} — package for {f.name}", P.H1),
        P.p(f"Version {VERSION}. Open the cover letter first.", P.SMALL),
        P.Spacer(1, 3 * P.mm),
        P.table([["File"], *[[n] for n in docs]], [1.0]),
        P.Spacer(1, 3 * P.mm),
        P.p("Nothing in this package has been sent.", P.SMALL),
    ]
    return P.render(s, ISSUER, f"{rid} · Package index · Confidential")


def build_packages(event: RfpEvent, out: Path) -> list[Path]:
    """Write one package folder per factory and the event with updated status: a cover letter,
    one spec per style and an index (PDF), the costing workbook, and all of them in one zip for
    WhatsApp/WeChat. Files only; nothing is sent."""
    order = {o.style_id: o for o in event.order}
    specs = {t.style_id: spec_pdf(event, t, order[t.style_id]) for t in event.tech_packs}
    spec_names = {sid: file_name(event, sid, "StyleSpec", "pdf") for sid in specs}
    written = []
    for f in event.factories:
        folder = out / "bid_packages" / f.factory_id
        if folder.exists():
            for old in folder.iterdir():  # a rebuild replaces the whole package
                old.unlink()
        folder.mkdir(parents=True, exist_ok=True)
        book = file_name(event, f.factory_id, "CostingWorkbook", "xlsx")
        docs: dict[str, bytes] = {
            file_name(event, f.factory_id, "CoverLetter", "pdf"): letter_pdf(
                event, f, spec_names, book
            )
        }
        for sid, data in specs.items():
            docs[spec_names[sid]] = data
        # ponytail: reuses the sample generator's fixed-timestamp save so reruns are byte-identical
        docs[book] = _save(response_workbook(event, f))
        index = file_name(event, f.factory_id, "Index", "pdf")
        docs[index] = index_pdf(event, f, [*docs, index])
        for n, data in docs.items():
            (folder / n).write_bytes(data)
            written.append(folder / n)
        bundle = folder / file_name(event, f.factory_id, "Package", "zip")
        bundle.write_bytes(_zip(docs))
        written.append(bundle)
        event.status[f.factory_id] = FactoryStatus.PACKAGE_BUILT
    (out / "event.json").write_text(event.model_dump_json(indent=2) + "\n")
    written.append(out / "event.json")
    return written


def _zip(docs: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in docs.items():
            info = zipfile.ZipInfo(n, date_time=(2027, 1, 1, 0, 0, 0))  # fixed: byte-identical
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return buf.getvalue()


# --- factory info sheet: the factory fills it in, the buyer uploads it on the setup page --------

FACTORY_TIERS = 3
FACTORY_FIELDS = (  # (key, label the factory reads, hint)
    ("name", "Factory legal name", ""),
    ("country", "Country", "IN India, VN Vietnam, CN China, KH Cambodia, PT Portugal, MX Mexico"),
    ("address", "Factory address", "Street, city, state/province, postcode"),
    ("port", "Port of loading", "e.g. Nhava Sheva, Ho Chi Minh City (Cat Lai)"),
    ("currency", "Quote currency", "Pick from the list"),
    ("labor", "Labor cost per minute", "In your quote currency, e.g. 2.10"),
    ("capacity", "Monthly capacity (pairs)", "Whole pairs per month"),
    ("lead", "Lead time (days)", "From PO to ex-factory"),
)
TIER_HINT = "Price up/down vs. full-quantity price in %, e.g. 6 = 6 % higher; 0 = full price"


def factory_sheet() -> bytes:
    """Blank one-page factory info sheet (.xlsx), yellow cells for the factory, the rest locked."""
    from typing import get_args

    from rfp_agent.models import Country, Currency

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Factory info"
    ws.append(["Factory information"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append(["Fill in the yellow cells only and send this file back. Nothing else is needed."])
    ws.append([])
    lists = {
        "country": DataValidation(type="list", formula1='"' + ",".join(get_args(Country)) + '"'),
        "currency": DataValidation(type="list", formula1='"' + ",".join(get_args(Currency)) + '"'),
    }
    for dv in lists.values():
        ws.add_data_validation(dv)
    for key, label, hint in FACTORY_FIELDS:
        ws.append([label, None, hint])
        r = ws.max_row
        ws.cell(r, 1).fill = SHADE
        _input(ws.cell(r, 2))
        if key in lists:
            lists[key].add(f"B{r}")
    ws.append([])
    ws.append(["Minimum order (MOQ) tiers, per style", "Min. pairs", "Price adjustment %"])
    for c in (1, 2, 3):
        ws.cell(ws.max_row, c).font = BOLD
        ws.cell(ws.max_row, c).fill = SHADE
    for i in range(FACTORY_TIERS):
        ws.append([f"Tier {i + 1}" + (" (your MOQ)" if i == 0 else " (optional)")])
        _input(ws.cell(ws.max_row, 2))
        _input(ws.cell(ws.max_row, 3))
    ws.append([TIER_HINT])
    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["B"].width = 44
    ws.column_dimensions["C"].width = 46
    _lock(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def factory_from_sheet(data: bytes, factory_id: str, new_factory: bool) -> FactoryProfile:
    """A filled-in factory info sheet -> FactoryProfile. Raises ValueError naming what's wrong."""
    try:
        ws = openpyxl.load_workbook(io.BytesIO(data), data_only=True).active
    except Exception:
        raise ValueError("that file is not an .xlsx workbook") from None
    rows = {str(r[0]).strip(): r[1:] for r in ws.iter_rows(values_only=True) if r and r[0]}

    def cell(label: str):
        v = (rows.get(label) or (None,))[0]
        return str(v).strip() if v is not None else ""

    raw = {k: cell(label) for k, label, _ in FACTORY_FIELDS}
    missing = [label for k, label, _ in FACTORY_FIELDS if not raw[k]]
    if missing:
        raise ValueError("missing: " + ", ".join(missing))
    tiers = []
    for i in range(FACTORY_TIERS):
        row = next((v for k, v in rows.items() if k.startswith(f"Tier {i + 1}")), (None, None))
        mn, adj = row[0], row[1] if len(row) > 1 else None
        if mn in (None, ""):
            continue
        try:
            tiers.append(
                {
                    "min_pairs": int(Decimal(str(mn).replace(",", ""))),
                    "fob_adjustment": Decimal(str(adj or 0).rstrip("% ")) / 100,
                }
            )
        except Exception:
            raise ValueError(f"Tier {i + 1}: {mn!r} / {adj!r} are not numbers") from None
    try:
        return FactoryProfile(
            factory_id=factory_id,
            name=raw["name"],
            country=raw["country"],
            origin_port=raw["port"],
            address=raw["address"],
            currency=raw["currency"],
            labor_rate_per_minute=Decimal(raw["labor"].replace(",", "")),
            moq_tiers=tiers,
            monthly_capacity_pairs=int(Decimal(raw["capacity"].replace(",", ""))),
            lead_time_days=int(Decimal(raw["lead"].replace(",", ""))),
            new_factory=new_factory,
        )
    except ValidationError as e:
        err = e.errors()[0]
        raise ValueError(f"{'.'.join(map(str, err['loc'])) or 'sheet'}: {err['msg']}") from None
    except (InvalidOperation, ValueError):
        raise ValueError("labor cost, capacity and lead time must be numbers") from None
