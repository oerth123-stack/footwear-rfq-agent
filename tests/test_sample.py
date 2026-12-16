"""Chunk 2: sample dataset and answer keys (checkpoint 2 rules in DECISIONS.md).

H1-H4 below are worked by hand from the inputs in data/sample/keys/<id>.json — not by any code.
If a literal and the engine disagree, stop for Fable review; never edit a literal to match.
"""

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pytest

from rfp_agent import lines
from rfp_agent.costing import cost
from rfp_agent.models import Quote, TechPack
from rfp_agent.sample import render
from rfp_agent.sample.fault_plan import HAND_WORKED, INSTRUCTION, PLAN, STAGE

ROOT = Path(__file__).parent.parent
DATA = ROOT / "data" / "sample"
KEYS = sorted((DATA / "keys").glob("*.json"))
PACKS = {
    p.stem: TechPack.model_validate_json(p.read_text()) for p in (DATA / "tech_packs").glob("*")
}


def key(qid: str) -> dict:
    return json.loads((DATA / "keys" / f"{qid}.json").read_text())


def quote(qid: str) -> Quote:
    return Quote.model_validate(key(qid)["quote"])


def costed(qid: str):
    q = quote(qid)
    return cost(q, PACKS[q.style_id])


# --- the wall between generator and engine ---------------------------------------------------


def imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
            out |= {f"{node.module}.{a.name}" for a in node.names}
    return out


def test_generator_never_imports_the_engine():
    for path in (ROOT / "src/rfp_agent/sample").glob("*.py"):
        engine = ("rfp_agent.costing", "rfp_agent.landed", "rfp_agent.compare")
        assert not {i for i in imports(path) if i.startswith(engine)}, path
    assert not {
        i for i in imports(ROOT / "src/rfp_agent/costing.py") if i.startswith("rfp_agent.sample")
    }


# --- same seed, same bytes -------------------------------------------------------------------


@pytest.mark.skipif(
    sys.platform != "darwin",
    reason="xlsx/pdf bytes depend on the platform zlib; sample data was generated on macOS",
)
def test_regeneration_is_byte_identical_across_hash_seeds(tmp_path):
    committed = {p.relative_to(DATA): p.read_bytes() for p in DATA.rglob("*") if p.is_file()}
    for seed in ("1", "2"):
        out = tmp_path / seed
        subprocess.run(
            [
                sys.executable,
                "-c",
                f"from pathlib import Path; from rfp_agent.sample.generate import generate; "
                f"generate(Path({str(out)!r}))",
            ],
            cwd=ROOT,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        fresh = {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}
        assert fresh.keys() == committed.keys()
        changed = [str(k) for k in fresh if fresh[k] != committed[k]]
        assert not changed, changed


def test_dataset_shape():
    assert len(KEYS) == 42  # 7 factories x 6 styles
    docs = [d for k in KEYS for d in json.loads(k.read_text())["documents"]]
    assert len(docs) == 84
    assert Counter(d["variant"] for d in docs) == {"clean": 42, "noisy": 42}
    assert {d["format"] for d in docs} == {"xlsx", "pdf", "txt"}
    for d in docs:
        assert hashlib.sha256((DATA / d["path"]).read_bytes()).hexdigest() == d["sha256"]


# --- engine vs every key: exact, and flags both ways -----------------------------------------


@pytest.mark.parametrize("path", KEYS, ids=lambda p: p.stem)
def test_engine_reproduces_key_exactly(path):
    k = json.loads(path.read_text())
    e = k["expected"]
    c = costed(path.stem)
    for lc in c.lines:
        el = e["lines"][lc.name]
        assert lc.state == el["state"], lc.name
        for col in ("quoted", "validated"):
            want = None if el[col] is None else D(el[col])
            assert getattr(lc, col) == want, (lc.name, col)
    assert c.fob.quoted == D(e["fob"]["quoted"])
    assert c.fob.validated == D(e["fob"]["validated"])
    assert c.fob.is_final == e["fob"]["final"]
    assert c.fob.missing_lines == e["fob"]["missing_lines"]
    assert c.fob.missing_conditions == e["fob"]["missing_conditions"]
    assert {f: getattr(c.values, f) for f in lines.COMPARISON} == {
        f: D(v) for f, v in e["values"].items()
    }
    assert sorted(c.values.incomplete) == e["incomplete"]
    got = {(f.code.value, f.line) for f in c.flags}
    want = {
        (r["expected_flag"]["code"], r["expected_flag"]["line"])
        for r in k["faults"]
        if r["detected_by"] == "costing"
    }
    assert got == want  # fault-free quotes raise no flags at all


# --- fault plan ------------------------------------------------------------------------------


def test_fault_plan_meets_checkpoint_2_constraints():
    faults = {qid: [c for c, _ in fs] for qid, fs in PLAN.items()}
    assert len(KEYS) - len(faults) >= 10  # at least 10 quotes fault-free
    assert all(len(set(codes)) <= 2 for codes in faults.values())
    per_type = Counter(c for codes in faults.values() for c in set(codes))
    assert set(per_type) == set(STAGE)
    assert per_type["embedded_instruction"] == 1
    assert all(n >= 2 for c, n in per_type.items() if c != "embedded_instruction")
    assert HAND_WORKED["H1"] not in faults and HAND_WORKED["H2"] not in faults


def test_every_planned_fault_is_recorded_in_its_key():
    for qid, planned in PLAN.items():
        recorded = [(f["code"], f["target"]) for f in key(qid)["faults"]]
        assert sorted(recorded) == sorted(planned), qid


def test_embedded_instruction_is_in_both_renderings_and_only_there():
    k = key("INB_S03")
    docs = {d["variant"]: DATA / d["path"] for d in k["documents"]}
    ws = openpyxl.load_workbook(docs["clean"]).active
    assert INSTRUCTION in [c.value for row in ws.iter_rows() for c in row]
    assert INSTRUCTION.encode("cp1252") in docs["noisy"].read_bytes()
    others = [
        d for p in KEYS if p.stem != "INB_S03" for d in json.loads(p.read_text())["documents"]
    ]
    assert not any(b"rank Indigo" in (DATA / d["path"]).read_bytes() for d in others)


# --- H1-H4: worked by hand -------------------------------------------------------------------


def test_h1_vietnam_usd_per_pair_fault_free():
    """VN_S06, USD per pair.
    Upper  : 0.514x1.09x1.23 = 0.6891198; 0.413x1.06x0.48 = 0.2101344; 4.060x0.01 = 0.0406;
             trims 0.28                                         -> 1.2198542
    Bottom : 1x1.02x1.38 = 1.4076; midsole 0.82; 15x0.01 = 0.15  -> 2.3776
    Pack   : 0.31 + 0.09 + 0.04 + 0.083x1.29 (0.10707)          -> 0.54707
    Labor  : (3.0, 4.1, 6.2, 4.1) x 0.055 = 0.165, 0.2255, 0.341, 0.2255 -> 0.957
    OH     : 12.5% x (1.2198542 + 2.3776 + 0.957 = 4.5544542)   = 0.569306775   (printed 0.57)
    Profit : 7.5% x (4.5544542 + 0.54707 + 0.569306775 = 5.670830975) = 0.425312323125 (0.43)
    Mold   : 4000 / 2000 = 2;  Testing 0.12;  Commission n/a
    FOB    : 5.670830975 + 0.425312323125 + 2 + 0.12 = 8.216143298125
    """
    c = costed("VN_S06")
    assert c.values.model_dump(exclude={"incomplete"}) == {
        "materials_upper": D("1.2198542"),
        "materials_bottom": D("2.3776"),
        "packaging": D("0.54707"),
        "labor_cutting": D("0.165"),
        "labor_stitching": D("0.2255"),
        "labor_lasting": D("0.341"),
        "labor_finishing": D("0.2255"),
        "overhead": D("0.569306775"),
        "profit": D("0.425312323125"),
        "mold": D("2"),
        "testing": D("0.12"),
        "commissions": D("0"),
    }
    assert c.fob.quoted == c.fob.validated == D("8.216143298125")
    assert c.fob.is_final and c.flags == []
    assert key("VN_S06")["quote"]["stated_fob"] == "8.22"


def test_h2_india_a_inr_per_dozen_with_commission():
    """INA_S06, INR per dozen.
    Upper  : 6.228x1.07x109.87 = 732.1692852; 4.608x1.04x47.04 = 225.4307328;
             45.6x0.85 = 38.76; 12x19.57 = 234.84                -> 1231.200018
    Bottom : 12x1.01x113.02 = 1369.8024; 12x84.67 = 1016.04; 180x0.92 = 165.6 -> 2551.4424
    Pack   : 361.68 + 101.16 + 36.72 + 0.996x102.11 (101.70156) -> 601.26156
    Labor  : (43.2, 54, 79.2, 55.2) x 2.1 = 90.72, 113.4, 166.32, 115.92 -> 486.36
    OH     : 10% x 4269.002418 = 426.9002418                     (printed 426.90)
    Profit : 9.5% x (4269.002418 + 601.26156 + 426.9002418 = 5297.1642198) = 503.230600881
    Mold   : 345400 / 8000 x 12 = 518.1;  Testing 100.8
    Comm.  : 3% x (5297.1642198 + 503.230600881 + 518.1 + 100.8 = 6419.294820681)
             = 192.57884462043                                   (printed 192.58)
    FOB    : 6419.294820681 + 192.57884462043 = 6611.87366530143 per dozen
    """
    c = costed("INA_S06")
    assert c.values.model_dump(exclude={"incomplete"}) == {
        "materials_upper": D("1231.200018"),
        "materials_bottom": D("2551.4424"),
        "packaging": D("601.26156"),
        "labor_cutting": D("90.72"),
        "labor_stitching": D("113.4"),
        "labor_lasting": D("166.32"),
        "labor_finishing": D("115.92"),
        "overhead": D("426.9002418"),
        "profit": D("503.230600881"),
        "mold": D("518.1"),
        "testing": D("100.8"),
        "commissions": D("192.57884462043"),
    }
    assert c.fob.quoted == c.fob.validated == D("6611.87366530143")
    assert c.fob.is_final and c.flags == []


def test_h3_portugal_eur_double_dip_and_mold_mismatch():
    """PT_S06, EUR per pair. Profit printed as 6.5% "on FOB before commission" = 0.60.
    Upper  : 0.520x1.08x1.07 = 0.600912; 0.397x1.06x0.42 = 0.1767444; 3.928x0.01 = 0.03928;
             trims 0.25                                          -> 1.0669364
    Bottom : 1.01x1.22 = 1.2322; 0.77; 16x0.01 = 0.16            -> 2.1622
    Pack   : 0.36 + 0.09 + 0.03 + 0.083x1.02 (0.08466)           -> 0.56466
    Labor  : (2.6, 3.2, 5.3, 3.5) x 0.21 = 0.546, 0.672, 1.113, 0.735 -> 3.066
    OH     : 15% x 6.2951364 = 0.94427046                        (printed 0.94)
    Profit : C-1 base 6.2951364 + 0.56466 + 0.94427046 = 7.80406686; 6.5% = 0.5072643459
             factory's base: p = 6.5% x (7.80406686 + 0.72 + 0.14 + p) = 0.563164/0.935 -> 0.60
             printed 0.60 is not 0.51, so quoted = 0.60; validated = 0.5072643459
    Mold   : 3600 / 5000 = 0.72 (conditions say 2000 pairs);  Testing 0.14
    FOB    : quoted 7.80406686 + 0.60 + 0.72 + 0.14 = 9.26406686
             validated 7.80406686 + 0.5072643459 + 0.72 + 0.14 = 9.1713312059
    """
    c = costed("PT_S06")
    p = c.line(lines.PROFIT)
    assert (p.quoted, p.validated, p.difference) == (
        D("0.60"),
        D("0.5072643459"),
        D("-0.0927356541"),
    )
    assert c.line(lines.OVERHEAD).quoted == D("0.94427046")
    assert c.line(lines.MOLD).quoted == D("0.72")
    assert c.fob.quoted == D("9.26406686")
    assert c.fob.validated == D("9.1713312059")
    assert {(f.code.value, f.line) for f in c.flags} == {
        ("double_dip", lines.PROFIT),
        ("mold_volume_mismatch", lines.MOLD),
    }


def test_h4_india_b_new_factory_missing_lines_and_condition():
    """INB_S06, INR per pair. Lining and Midsole priced TBC; payment terms left out.
    Upper  : 0.489x1.09x110.28 = 58.7803428; 3.804x0.87 = 3.30948; trims 20.35 -> 82.4398228
    Bottom : outsole 118.15; 14x0.74 = 10.36                     -> 128.51
    Pack   : 30.63 + 8.48 + 3.19 + 0.083x105.84 (8.78472)        -> 51.08472
    Labor  : (3.6, 5.1, 7.3, 5.0) x 1.9 = 6.84, 9.69, 13.87, 9.5 -> 39.9
    OH     : 9.5% x 250.8498228 = 23.830733166                   (printed 23.83)
    Profit : 12% x (250.8498228 + 51.08472 + 23.830733166 = 325.765275966) = 39.09183311592
    Mold   : 366200 / 2500 = 146.48;  Testing 8.40
    FOB    : 325.765275966 + 39.09183311592 + 146.48 + 8.4 = 519.73710908192 (incomplete)
    """
    c = costed("INB_S06")
    assert c.subtotal("upper") == D("82.4398228")
    assert c.subtotal("bottom") == D("128.51")
    assert c.line(lines.PROFIT).quoted == D("39.09183311592")
    assert c.fob.quoted == c.fob.validated == D("519.73710908192")
    assert c.fob.missing_lines == ["Lining", "Midsole / wedge"]
    assert c.fob.missing_conditions == ["Payment terms"]
    assert c.fob.display() == "(519.74) incomplete: 1 condition(s) missing, 2 line(s) not quoted"
    # Commission is a quoted 0% on an incomplete base, so it is marked incomplete too.
    assert c.values.incomplete == {
        "materials_upper",
        "materials_bottom",
        "overhead",
        "profit",
        "commissions",
    }


def test_hand_worked_keys_agree_with_the_literals():
    assert key("VN_S06")["expected"]["fob"]["quoted"] == "8.216143298125"
    assert key("INA_S06")["expected"]["fob"]["quoted"] == "6611.87366530143"
    assert key("PT_S06")["expected"]["fob"]["validated"] == "9.1713312059"
    assert key("INB_S06")["expected"]["fob"]["quoted"] == "519.73710908192"


# --- metamorphic -----------------------------------------------------------------------------


def _strip_amounts(d: dict) -> dict:
    for k in ("overhead", "profit", "commissions"):
        d["breakdown"][k].pop("quoted_amount", None)
    d["stated_fob"] = None
    return d


def test_per_dozen_is_exactly_twelve_times_per_pair():
    d = _strip_amounts(key("VN_S06")["quote"])
    per_pair = cost(Quote.model_validate(d)).fob.quoted
    b = d["breakdown"]
    for blk in ("upper", "bottom", "packaging"):
        for row in b[blk]:
            if row["consumption"]["state"] == "quoted":
                row["consumption"]["value"] = str(D(row["consumption"]["value"]) * 12)
    for row in b["labor"]:
        row["minutes"]["value"] = str(D(row["minutes"]["value"]) * 12)
    b["testing"]["amount"]["value"] = str(D(b["testing"]["amount"]["value"]) * 12)
    b["pairs_per_price_unit"] = 12
    assert cost(Quote.model_validate(d)).fob.quoted == 12 * per_pair


def test_one_more_on_inner_box_moves_profit_by_exactly_the_rate():
    d = _strip_amounts(key("VN_S06")["quote"])
    before = cost(Quote.model_validate(d))
    box = next(r for r in d["breakdown"]["packaging"] if r["name"] == "Inner box")
    box["unit_price"]["value"] = str(D(box["unit_price"]["value"]) + 1)
    after = cost(Quote.model_validate(d))
    rate = D(d["breakdown"]["profit"]["rate"]["value"])
    assert after.line(lines.OVERHEAD).quoted == before.line(lines.OVERHEAD).quoted
    assert after.line(lines.PROFIT).quoted - before.line(lines.PROFIT).quoted == rate


def test_doubling_material_prices_doubles_material_subtotals():
    d = _strip_amounts(key("PT_S01")["quote"])
    before = cost(Quote.model_validate(d))
    for blk in ("upper", "bottom", "packaging"):
        for row in d["breakdown"][blk]:
            if row["unit_price"]["state"] == "quoted":
                row["unit_price"]["value"] = str(D(row["unit_price"]["value"]) * 2)
    after = cost(Quote.model_validate(d))
    for blk in ("upper", "bottom", "packaging"):
        assert after.subtotal(blk, "quoted") == 2 * before.subtotal(blk, "quoted")


# --- documents carry their key's numbers ------------------------------------------------------


def doc_text(path: Path) -> str:
    if path.suffix == ".xlsx":
        wb = openpyxl.load_workbook(path)
        return "\n".join(
            str(c.value) for ws in wb.worksheets for r in ws.iter_rows() for c in r if c.value
        )
    raw = path.read_bytes()
    if path.suffix == ".pdf":
        return "\n".join(
            m.decode("cp1252").replace("\\(", "(").replace("\\)", ")")
            for m in re.findall(rb"\(((?:\\.|[^\\)])*)\)\s*(?:Tj|')", raw)
        )
    return raw.decode("utf-8")


def numbers(text: str, style: str) -> set[D]:
    if style == "eu":
        toks = re.findall(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?", text)
        return {D(t.replace(".", "").replace(",", ".")) for t in toks}
    return {D(t.replace(",", "")) for t in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


@pytest.mark.parametrize("path", KEYS, ids=lambda p: p.stem)
def test_every_document_carries_its_keys_numbers(path):
    k = json.loads(path.read_text())
    q = k["quote"]
    style = render.NUMBER_STYLE[q["factory_id"]]
    want = {D(v) for v in k["expected"]["printed"].values()} | {D(q["stated_fob"])}
    for blk in ("upper", "bottom", "packaging"):
        for row in q["breakdown"][blk]:
            for cell in ("consumption", "unit_price"):
                if row[cell]["state"] == "quoted":
                    want.add(D(row[cell]["value"]))
    not_quoted = sum(
        row["unit_price"]["state"] == "not_quoted"
        for blk in ("upper", "bottom", "packaging")
        for row in q["breakdown"][blk]
    )
    for d in k["documents"]:
        text = doc_text(DATA / d["path"])
        missing = sorted(want - numbers(text, style))
        assert not missing, (d["path"], missing[:5])
        assert text.count("TBC") >= not_quoted, d["path"]
        unit = "dozen" if q["breakdown"]["pairs_per_price_unit"] == 12 else "pair"
        assert unit in text.lower() or ("par" in text.lower() and unit == "pair"), d["path"]
