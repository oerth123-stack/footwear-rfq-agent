"""Chunk 3: intake -> RFQ packages. Nothing sends; factories get the same package but for their
own name, address and delivery term."""

import ast
import base64
import json
import re
import zipfile
import zlib
from pathlib import Path

import openpyxl
import pytest

from rfp_agent import lines
from rfp_agent.intake import (
    ISSUER,
    LANDED_INPUTS,
    PER_STYLE,
    SUMMARY,
    build_packages,
    dates,
    incoterm,
    load_event,
    read_order_sheet,
)
from rfp_agent.models import FactoryStatus
from rfp_agent.sample import catalog

ROOT = Path(__file__).parent.parent
DATA = ROOT / "data" / "sample"
RID = "RFQ-2027-FW-01"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("rfp")
    event = load_event(DATA)
    build_packages(event, out)
    return event, out


def pdf_text(path: Path) -> str:
    """Text shown in a reportlab PDF: ASCII85 + Flate content streams, one Tj per line."""
    raw = path.read_bytes()
    shown = []
    for m in re.finditer(rb"/Filter \[ /ASCII85Decode /FlateDecode \].*?stream\n(.*?)endstream",
                         raw, re.S):  # fmt: skip
        data = zlib.decompress(base64.a85decode(m.group(1).strip().removesuffix(b"~>")))
        shown += re.findall(rb"\(((?:\\.|[^\\)])*)\) Tj", data)

    def unescape(t: bytes) -> str:
        t = re.sub(rb"\\([0-7]{1,3})", lambda m: bytes([int(m[1], 8)]), t)
        return re.sub(rb"\\(.)", rb"\1", t).decode("cp1252")

    text = " ".join(unescape(t) for t in shown)
    return " ".join(text.split())


def pk(out, fid, kind, ext="pdf", part=None):
    return out / "bid_packages" / fid / f"{RID}_{part or fid}_{kind}_v1.{ext}"


def test_order_sheet_round_trips():
    assert read_order_sheet(DATA / "order_sheet.xlsx") == catalog.order()


def test_one_package_per_factory_and_status_updated(built):
    event, out = built
    folders = sorted(p.name for p in (out / "bid_packages").iterdir())
    assert folders == sorted(f.factory_id for f in event.factories)
    for f in folders:
        kinds = (("CoverLetter", "pdf"), ("CostingWorkbook", "xlsx"), ("Index", "pdf"))
        docs = [f"{RID}_{f}_{k}_v1.{e}" for k, e in kinds]
        docs += [f"{RID}_{t.style_id}_StyleSpec_v1.pdf" for t in event.tech_packs]
        bundle = f"{RID}_{f}_Package_v1.zip"
        assert sorted(p.name for p in (out / "bid_packages" / f).iterdir()) == sorted(
            [*docs, bundle]
        )
        assert sorted(zipfile.ZipFile(out / "bid_packages" / f / bundle).namelist()) == sorted(docs)
        assert not list((out / "bid_packages" / f).glob("*.md"))  # factories never get markdown
    saved = json.loads((out / "event.json").read_text())
    assert set(saved["status"].values()) == {FactoryStatus.PACKAGE_BUILT.value}


def test_packages_differ_only_in_the_factory_and_its_delivery_term(built):
    event, out = built

    def own(f, s: str) -> str:
        for x, ph in ((incoterm(f), "<TERM>"), (f.name, "<FACTORY>"), (f.address, "<ADDR>"),
                      (f.origin_port, "<PORT>"), (f"_{f.factory_id}_", "_<FID>_")):  # fmt: skip
            s = s.replace(x, ph)
        return s

    letters = {own(f, pdf_text(pk(out, f.factory_id, "CoverLetter"))) for f in event.factories}
    assert len(letters) == 1
    specs = {pk(out, f.factory_id, "StyleSpec", part="S01").read_bytes() for f in event.factories}
    assert len(specs) == 1

    def cells(f):
        wb = openpyxl.load_workbook(pk(out, f.factory_id, "CostingWorkbook", "xlsx"))
        return [[own(f, c.value) if isinstance(c.value, str) else c.value for c in row]
                for ws in wb.worksheets for row in ws.iter_rows()]  # fmt: skip

    first, *rest = event.factories
    assert all(cells(f) == cells(first) for f in rest)


def test_letter_is_an_rfq_from_a_named_issuer_with_dates_terms_and_samples(built):
    event, out = built
    d = dates(event)
    assert d["questions"] < d["answers"] < d["due"] < d["samples"] < d["decision"]
    assert (d["due"] - d["questions"]).days == 7
    for f in event.factories:
        letter = pdf_text(pk(out, f.factory_id, "CoverLetter"))
        assert "Request for Quotation" in letter and RID in letter and "RFP" not in letter
        assert ISSUER["contact"] in letter and ISSUER["email"] in letter
        assert "C-1" not in letter and "sourcing team" not in letter
        assert f.address and f.address in letter  # the factory's own address, not its port
        assert f"Port of loading: {f.origin_port}" in letter
        term = incoterm(f)
        assert f"Delivery term for your factory: {term}" in letter
        assert term.startswith("FCA" if f.country == "MX" else f"FOB {f.origin_port}")
        assert f"by {d['questions']}" in letter and f"by {d['answers']}" in letter
        assert "Answers sent to every invited factory" in letter
        assert "minimum 90 days from the quote due date" in letter
        for label in LANDED_INPUTS:
            assert label in letter
        assert "Do not include any commission" in letter
        assert "Sample request" in letter and f"Due at our office by {d['samples']}" in letter
        assert "You pay the sample cost" in letter and "We pay the courier" in letter


def test_spec_has_image_thickness_heel_and_no_empty_target(built):
    event, out = built
    for t in event.tech_packs:
        path = pk(out, "VN", "StyleSpec", part=t.style_id)
        text = pdf_text(path)
        assert b"/Subtype /Image" in path.read_bytes(), t.style_id
        assert t.upper_thickness and t.upper_thickness in text
        assert f"{t.heel_height_mm} mm at base size" in text
        assert ("Target FOB" in text) == (t.target_fob_usd is not None)
        assert "none given" not in text


def test_workbook_has_a_locked_summary_tab_and_costing_sheets(built):
    event, out = built
    wb = openpyxl.load_workbook(pk(out, "VN", "CostingWorkbook", "xlsx"))
    assert wb.sheetnames == ["Quote Summary"] + [
        f"Costing Sheet - {t.style_id}" for t in event.tech_packs
    ]
    summary = wb["Quote Summary"]
    labels = [summary.cell(r, 1).value for r in range(1, summary.max_row + 1)]
    for label in SUMMARY:
        assert label in labels, label
    head = labels.index("Style")
    assert [summary.cell(head + 1, c).value for c in range(3, 3 + len(PER_STYLE))] == list(
        PER_STYLE
    )
    assert summary.cell(head + 2, 3).value.startswith("='Costing Sheet - S01'!G")
    for ws in wb.worksheets:
        assert ws.protection.sheet and ws.freeze_panes
        text = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
        assert "C-1" not in text and lines.COMMISSIONS not in text
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    assert c.protection.locked, (ws.title, c.coordinate)
    for t in event.tech_packs:
        ws = wb[f"Costing Sheet - {t.style_id}"]
        rows = {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1)}
        for name in lines.UPPER + lines.BOTTOM + lines.PACKAGING + lines.LABOR:
            assert name in rows, (t.style_id, name)
        for name in (lines.OVERHEAD, lines.PROFIT, lines.MOLD, lines.TESTING):
            assert name in rows, (t.style_id, name)
        for label in lines.CONDITIONS.values():  # once, on the summary, not per style
            assert label not in rows
        for name in lines.UPPER + lines.BOTTOM + lines.PACKAGING:
            na = ws.cell(rows[name], 3).value == "N/A"
            assert na == (name in t.not_applicable_lines), (t.style_id, name)
            assert ws.cell(rows[name], 3).protection.locked == na  # usage is the factory's
        for name in lines.LABOR:
            assert ws.cell(rows[name], 5).value == "N/A"  # waste does not apply to labor
        sub = {
            k: rows[v]
            for k, v in (
                ("up", "Subtotal — Materials — Upper"),
                ("bo", "Subtotal — Materials — Bottom"),
                ("pk", "Subtotal — Packaging (Per Pair)"),
                ("lb", "Subtotal — Direct Labor (Consumption = Minutes; Unit Price = Rate/Min)"),
            )
        }
        oh = ws.cell(rows[lines.OVERHEAD], 7).value
        pr = ws.cell(rows[lines.PROFIT], 7).value
        assert all(f"G{sub[k]}" in oh for k in ("up", "bo", "lb")) and f"G{sub['pk']}" not in oh
        assert all(f"G{sub[k]}" in pr for k in ("up", "bo", "pk", "lb"))
        fob = rows["FOB / PAIR AT BASE SIZE"]
        total_rows = range(rows["Materials (upper + bottom)"], fob)
        assert ws.cell(fob, 7).value == f"=SUM(G{total_rows[0]}:G{total_rows[-1]})"
        assert rows["BELOW THE FOB LINE (not included in FOB)"] > fob
        items = {str(ws.cell(r, 1).value).lower() for r in range(1, ws.max_row + 1)}
        assert not items & {"misc", "miscellaneous", "others", "sundries"}


def test_rebuild_is_byte_identical_and_replaces_old_files(built, tmp_path):
    event, out = built
    (out / "bid_packages" / "VN" / "cover_letter.md").write_text("old")
    build_packages(load_event(DATA), out)
    folder = out / "bid_packages" / "VN"
    assert not (folder / "cover_letter.md").exists()
    other = tmp_path / "again"
    build_packages(load_event(DATA), other)
    for p in folder.iterdir():
        assert p.read_bytes() == (other / "bid_packages" / "VN" / p.name).read_bytes(), p.name


NETWORK = {"smtplib", "socket", "http", "urllib", "requests", "httpx", "ftplib", "email"}
PARSE_ONLY = {"urllib.parse", "email.parser", "email.policy"}


def test_no_module_can_send_anything():
    for path in (ROOT / "src").rglob("*.py"):
        tree = ast.parse(path.read_text())
        mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        mods -= PARSE_ONLY  # the web app parses form posts with these; they cannot send
        assert not {m.split(".")[0] for m in mods} & NETWORK, path
