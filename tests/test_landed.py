"""Chunk 4: re-basing, duty, landed cost and comparison flags (DECISIONS.md checkpoint 3).

Hand literals come from Fable's checkpoint-3 table under the frozen FIXTURE below (test values,
never read from config/landed.toml). Where the chunk-2 fixes moved a quote, the docstring shows
the re-derivation. If a literal and the engine disagree, stop for Fable; never edit to match.
"""

import json
import re
import tomllib
from collections import Counter
from datetime import date
from decimal import Decimal as D
from fractions import Fraction as F
from pathlib import Path

import pytest

from rfp_agent.costing import cents, cost
from rfp_agent.intake import load_event
from rfp_agent.landed import (
    Config,
    RateTextError,
    land,
    load_config,
    load_hts,
    mpf_per_pair,
    parse_rate,
    rebase,
)
from rfp_agent.models import Quote
from rfp_agent.sample import worksheet

ROOT = Path(__file__).parent.parent
DATA = ROOT / "data" / "sample"
EVENT = load_event(DATA)
PACKS = {t.style_id: t for t in EVENT.tech_packs}
ORDERS = {o.style_id: o for o in EVENT.order}
FACS = {f.factory_id: f for f in EVENT.factories}
HTS = load_hts(ROOT / "data/hts/ch64.json")
KEYS = sorted((DATA / "keys").glob("*.json"))
DECISION = EVENT.decision_date

TRANSIT = {"VN": 32, "CN": 28, "KH": 36, "INA": 40, "INB": 44, "PT": 22, "MX": 6}
FREIGHT = {"VN": "0.55", "CN": "0.50", "KH": "0.60", "INA": "0.70", "INB": "0.75", "PT": "0.60"}
FREIGHT["MX"] = "0.45"
HTS_ROWS = [
    ("S01", "6403.99.75", None, "2.50"),
    ("S01", "6403.99.90", "2.50", None),
    ("S02", "6403.91.90", None, None),
    ("S03", "6403.99.60", None, None),
    ("S04", "6403.59.30", None, None),
    ("S05", "6404.11.59", None, "3.00"),
    ("S05", "6404.11.79", "3.00", "6.50"),
    ("S05", "6404.11.89", "6.50", "12.00"),
    ("S05", "6404.11.90", "12.00", None),
    ("S06", "6402.99.31", None, None),
]
# Typed from the schedule by hand for the worksheet (ad valorem, specific USD/pair).
DUTY_BY_HAND = {
    "6403.99.75": (F(7, 100), F(0)),
    "6403.99.90": (F(10, 100), F(0)),
    "6403.91.90": (F(10, 100), F(0)),
    "6403.99.60": (F(85, 1000), F(0)),
    "6403.59.30": (F(5, 100), F(0)),
    "6404.11.59": (F(48, 100), F(0)),
    "6404.11.79": (F(375, 1000), F(90, 100)),
    "6404.11.89": (F(20, 100), F(90, 100)),
    "6404.11.90": (F(20, 100), F(0)),
    "6402.99.31": (F(6, 100), F(0)),
}
TARIFFS = {  # country -> [(kind, rate, applies_when)]
    "VN": [("additive", "0.20", "always")],
    "IN": [("additive", "0.25", "always"), ("additive", "0.25", "always")],
    "PT": [("top_up_to", "0.15", "always")],
    "MX": [("additive", "0.25", "not_usmca")],
    "CN": [("additive", "0.10", "always")],
    "KH": [("additive", "0.10", "always")],
}


def fixture(**over) -> Config:
    raw = {
        "as_of": date(2027, 2, 1),
        "hts_export": "data/hts/ch64.json",
        "fx": [
            {"currency": "INR", "rate": "84", "direction": "per_usd", "source": "test"},
            {"currency": "MXN", "rate": "17.5", "direction": "per_usd", "source": "test"},
            {"currency": "EUR", "rate": "1.087", "direction": "usd_per", "source": "test"},
        ],
        "hts": [
            {"style": s, "hts8": h, "value_over": o, "value_not_over": n} for s, h, o, n in HTS_ROWS
        ],
        "tariff": [
            {
                "name": f"t{i}",
                "country": c,
                "kind": k,
                "rate": r,
                "heading": "test",
                "effective_from": date(2026, 7, 24),
                "applies_when": w,
                "source": "test",
            }
            for c, rows in TARIFFS.items()
            for i, (k, r, w) in enumerate(rows)
        ],
        "fees": {
            "mpf_rate": "0.003464",
            "mpf_min_usd": "33.58",
            "mpf_max_usd": "651.50",
            "mpf_source": "test",
            "hmf_rate": "0.00125",
            "hmf_source": "test",
            "insurance_rate_of_fob": "0.003",
        },
        "usmca": {"MX": True},
        "lane": [
            {
                "factory": f,
                "mode": "truck" if f == "MX" else "ocean",
                "freight_usd_per_pair": FREIGHT[f],
                "transit_days": TRANSIT[f],
                "default": True,
            }
            for f in TRANSIT
        ]
        + [
            {"factory": f, "mode": "air", "freight_usd_per_pair": "4.00", "transit_days": 7}
            for f in TRANSIT
        ],
    }
    raw.update(over)
    return Config.model_validate(raw)


FIX = fixture()


def key(qid):
    return json.loads((DATA / "keys" / f"{qid}.json").read_text())


def run(qid, cfg=FIX, **kw):
    q = Quote.model_validate(key(qid)["quote"])
    c = cost(q, PACKS[q.style_id])
    return land(q, c, ORDERS[q.style_id], FACS[q.factory_id], cfg, HTS, DECISION, **kw)


# --- the USITC export and its rate texts --------------------------------------------------------


def test_every_general_rate_text_parses_into_three_forms():
    rows = json.loads((ROOT / "data/hts/ch64.json").read_text())
    texts = [r["general"].strip() for r in rows if r["general"].strip()]
    assert len(texts) == 125 == len(HTS)
    kinds = Counter(
        "free" if t == "Free" else "compound" if "/pr." in t else "ad_valorem" for t in texts
    )
    assert kinds == {"ad_valorem": 97, "free": 14, "compound": 14}
    for t in texts:
        parse_rate("test", t)
    assert parse_rate("x", "90¢/pr. + 20%") == (D("0.2"), D("0.9"))
    assert parse_rate("x", "$1.58/pr. + 5%") == (D("0.05"), D("1.58"))


@pytest.mark.parametrize("text", ["33 1/3%", "10% (minimum 5¢)", "", "about 10%", "48¢/pr."])
def test_unreadable_rate_text_is_refused(text):
    with pytest.raises(RateTextError):
        parse_rate("6404.99.99", text)


def test_configured_value_brackets_match_the_schedules_own_wording():
    for row in load_config(ROOT / "config/landed.toml").hts:
        path = " / ".join(HTS[row.hts8].description_path)
        valued = [p for p in HTS[row.hts8].description_path if p.startswith("Valued")]
        bounds = {b for b in (row.value_over, row.value_not_over) if b is not None}
        if not bounds:
            assert not valued, path
            continue
        stated = {D(x) for x in re.findall(r"\$(\d+(?:\.\d+)?)", valued[-1])}
        assert stated == bounds, (row.hts8, path)


def test_hts_picks_carry_their_source():
    r = HTS["6402.99.31"]
    assert (r.rate_text, r.ad_valorem, r.pulled) == ("6%", D("0.06"), date(2026, 12, 15))
    assert r.source_url.startswith("https://hts.usitc.gov/") and "S" in r.special_programs


def test_real_config_has_a_source_and_confirm_on_every_rate():
    text = (ROOT / "config/landed.toml").read_text()
    cfg = Config.model_validate(tomllib.loads(text))
    for t in cfg.tariff:
        assert t.source.startswith("https://"), t.name
    assert {t.country for t in cfg.tariff} >= {"VN", "IN", "PT", "CN", "KH", "MX"}
    cn_list = next(t for t in cfg.tariff if t.name == "Section 301 China List 4A")
    assert cn_list.rate == D("0.075") and "6402.99.31" not in cn_list.hts8  # S06 is on List 4B
    tariff_blocks = text.split("[[tariff]]")[1:]
    assert all("CONFIRM with owner" in b.split("\n[")[0] for b in tariff_blocks)
    assert all(ln.factory in FACS for ln in cfg.lane)
    assert {ln.factory for ln in cfg.lane if ln.mode == "air"} == set(FACS)


# --- re-basing: engine vs the worksheet's expected_usd in every key -------------------------------


@pytest.mark.parametrize("path", KEYS, ids=lambda p: p.stem)
def test_rebase_reproduces_the_keys_usd_values(path):
    k = json.loads(path.read_text())
    q = Quote.model_validate(k["quote"])
    order_qty = ORDERS[q.style_id].quantity_pairs
    rb = rebase(q, cost(q, PACKS[q.style_id]), order_qty, FACS[q.factory_id], FIX)
    e = k["expected"]["usd"]
    assert rb.values_usd == {f: D(v) for f, v in e["values"].items()}
    assert (rb.fob_usd, rb.fob_quoted_usd, rb.rounding) == (
        D(e["fob"]),
        D(e["fob_quoted"]),
        D(e["rounding"]),
    )


# --- landed: engine vs the worksheet on every quote -------------------------------------------


def worksheet_landed(qid: str) -> dict:
    q = key(qid)["quote"]
    fid, sid = q["factory_id"], q["style_id"]
    country = FACS[fid].country
    fob = F(key(qid)["expected"]["usd"]["fob"])
    usmca = fid == "MX"
    hts8 = next(
        h
        for s, h, o, n in HTS_ROWS
        if s == sid and (o is None or fob > F(o)) and (n is None or fob <= F(n))
    )
    return worksheet.landed(
        fob,
        ORDERS[sid].quantity_pairs,
        duty=None if usmca else DUTY_BY_HAND[hts8],
        tariffs=[
            (kind, F(r))
            for kind, r, when in TARIFFS[country]
            if not (when == "not_usmca" and usmca)
        ],
        freight=F(FREIGHT[fid]),
        insurance_rate=F(3, 1000),
        mpf=None if usmca else (F(3464, 1000000), F(3358, 100), F(65150, 100)),
        hmf_rate=None if fid == "MX" else F(125, 100000),
    )


@pytest.mark.parametrize("path", KEYS, ids=lambda p: p.stem)
def test_engine_landed_matches_the_worksheet(path):
    got = run(path.stem)
    want = worksheet_landed(path.stem)
    assert got.withheld == []
    assert got.duty == D(want["duty"])
    assert [t.amount for t in got.tariffs] == [D(x) for x in want["tariffs"]]
    assert (got.insurance, got.mpf, got.hmf) == (
        D(want["insurance"]),
        D(want["mpf"]),
        D(want["hmf"]),
    )
    assert got.landed_per_pair == D(want["per_pair"])
    assert got.landed_per_style == got.landed_per_pair * ORDERS[got.style_id].quantity_pairs


# --- hand-worked literals ------------------------------------------------------------------


@pytest.mark.parametrize(
    "qid, fob, rounding, freight, ins, duty, extra, mpf, hmf, per_pair, per_style",
    [
        # H1 VN_S06: 8.216143298125 -> 8.22; 6% duty 0.4932; VN 20% 1.644; MPF 102.5/3600.
        (
            "VN_S06",
            "8.22",
            "-0.02",
            "0.55",
            "0.02",
            "0.49",
            ["1.64"],
            "0.03",
            "0.01",
            "10.96",
            "39456.00",
        ),
        # H2 INA_S06: 6611.87366530143 / (84 x 12) = 6.5594 -> 6.56; India 25% + 25%.
        (
            "INA_S06",
            "6.56",
            "0",
            "0.70",
            "0.02",
            "0.39",
            ["1.64", "1.64"],
            "0.02",
            "0.01",
            "10.98",
            "39528.00",
        ),
        # H3 PT_S06: validated 9.1713312059 x 1.087 = 9.9692 -> 9.97; top-up 15%: 1.50 - 0.60.
        (
            "PT_S06",
            "9.97",
            "0.01",
            "0.60",
            "0.03",
            "0.60",
            ["0.90"],
            "0.03",
            "0.01",
            "12.14",
            "43704.00",
        ),
        # H4 INB_S06 (incomplete, landed shown muted): 519.73710908192 / 84 = 6.1873 -> 6.19.
        (
            "INB_S06",
            "6.19",
            "0",
            "0.75",
            "0.02",
            "0.37",
            ["1.55", "1.55"],
            "0.02",
            "0.01",
            "10.46",
            "37656.00",
        ),
        # VN_S05 compound bracket 6404.11.89: 0.90 + 20% x 8.68 = 2.636 -> 2.64.
        (
            "VN_S05",
            "8.68",
            None,
            "0.55",
            "0.03",
            "2.64",
            ["1.74"],
            "0.03",
            "0.01",
            "13.68",
            "65664.00",
        ),
        # PT_S05 over $12 -> 6404.11.90 20% = 2.88; top-up 15% = 2.16 - 2.88 -> 0.
        (
            "PT_S05",
            "14.40",
            None,
            "0.60",
            "0.04",
            "2.88",
            ["0"],
            "0.05",
            "0.02",
            "17.99",
            "86352.00",
        ),
        # INA_S01 re-based from 1,200 to 2,400 pairs: 17.35 x 1.00 / 1.08 -> 16.06.
        (
            "INA_S01",
            "16.06",
            None,
            "0.70",
            "0.05",
            "1.61",
            ["4.02", "4.02"],
            "0.06",
            "0.02",
            "26.54",
            "63696.00",
        ),
    ],
)
def test_hand_worked_landed(qid, fob, rounding, freight, ins, duty, extra, mpf, hmf, per_pair,
                            per_style):  # fmt: skip
    L = run(qid)
    assert L.rebased.fob_usd == D(fob)
    if rounding is not None:
        assert L.rebased.rounding == D(rounding)
    assert (L.freight, L.insurance, L.duty) == (D(freight), D(ins), D(duty))
    assert [t.amount for t in L.tariffs] == [D(x) for x in extra]
    assert (L.mpf, L.hmf) == (D(mpf), D(hmf))
    assert (L.landed_per_pair, L.landed_per_style) == (D(per_pair), D(per_style))


def test_h4_landed_is_muted_not_final():
    L = run("INB_S06")
    assert not L.final and L.landed_per_pair == D("10.46")


def test_mexico_usmca_on_and_off():
    """MX_S06 (re-derived after the labor-rate fix; Fable to recheck). FOB 7.05, truck.
    Qualifying : duty 0, tariff skipped, MPF 0, HMF 0; ins 0.02115 -> 0.02; 7.05 + 0.45 + 0.02.
    Not        : duty 6% 0.423 -> 0.42; 25% 1.7625 -> 1.76; MPF 87.9/3600 0.0244 -> 0.02.
    """
    on = run("MX_S06")
    assert (on.rebased.fob_usd, on.duty, on.mpf, on.hmf, on.landed_per_pair) == (
        D("7.05"), 0, 0, 0, D("7.52")
    )  # fmt: skip
    assert "assumes USMCA origin; certification required" in on.notes
    off = run("MX_S06", fixture(usmca={"MX": False}))
    assert (off.duty, [t.amount for t in off.tariffs], off.mpf, off.hmf) == (
        D("0.42"), [D("1.76")], D("0.02"), 0
    )  # fmt: skip
    assert off.landed_per_pair == D("9.72")


@pytest.mark.parametrize(
    "fob, hts8, duty",
    [("3.00", "6404.11.59", "1.44"), ("3.01", "6404.11.79", "2.03"),
     ("6.50", "6404.11.79", "3.34"), ("6.51", "6404.11.89", "2.20"),
     ("12.00", "6404.11.89", "3.30"), ("12.01", "6404.11.90", "2.40")],
)  # fmt: skip
def test_s05_value_bracket_edges(fob, hts8, duty):
    row = next(r for r in FIX.hts if r.style == "S05" and r.holds(D(fob)))
    rate = HTS[row.hts8]
    assert row.hts8 == hts8
    assert cents(rate.specific_usd_per_pair + rate.ad_valorem * D(fob)) == D(duty)


def test_mpf_bounds_per_entry():
    assert mpf_per_pair(FIX.fees, D("6.00"), 600) == D("0.06")  # 12.47 -> min 33.58
    assert mpf_per_pair(FIX.fees, D("43.82"), 4800) == D("0.14")  # 728.6 -> max 651.50


def test_arrival_dates():
    """Decision 2027-02-01 + lead + transit. Planted lead 180 -> ex-factory 2027-07-31."""
    assert run("INB_S04").arrival == date(2027, 9, 13)  # +44; S04 due 08-01: 43 days late
    assert run("INA_S03").arrival == date(2027, 9, 9)  # +40; S03 due 07-01: 70 days late
    assert run("INA_S06").arrival == date(2027, 6, 11)  # 90 + 40; due 07-01: 20 days early
    late = next(f for f in run("INB_S04").flags if f.code == "lead_time_misses_delivery")
    assert "43 days" in late.detail


# --- comparison flags: exactly the planted ones --------------------------------------------------


@pytest.mark.parametrize("path", KEYS, ids=lambda p: p.stem)
def test_comparison_flags_equal_the_fault_plan(path):
    k = json.loads(path.read_text())
    got = {(f.code.value, f.line) for f in run(path.stem).flags}
    want = {
        (r["expected_flag"]["code"], r["expected_flag"]["line"])
        for r in k["faults"]
        if r["detected_by"] == "comparison"
    }
    assert got == want  # and empty for every quote with no comparison-stage fault


# --- refusals: no number, a reason, never zero --------------------------------------------------


def test_missing_exchange_rate_refuses():
    L = run("INA_S06", fixture(fx=[]))
    assert L.rebased is None and L.landed_per_pair is None
    assert L.withheld == ["no exchange rate for INR in config"]


def test_no_value_bracket_refuses():
    rows = [r for r in FIX.hts if r.hts8 != "6404.11.90"]
    L = run("PT_S05", fixture(hts=[r.model_dump() for r in rows]))
    assert L.landed_per_pair is None and L.duty is None
    assert L.withheld == ["no HTS line configured for S05 at $14.40"]


def test_unsourced_tariff_withholds_landed():
    cfg = fixture(tariff=[t.model_dump() | {"rate": ""} if t.country == "VN" else t.model_dump()
                          for t in FIX.tariff])  # fmt: skip
    L = run("VN_S06", cfg)
    assert L.landed_per_pair is None and L.withheld == ["t0 (VN): rate not sourced"]


def test_real_config_charges_china_list_4a_only_on_its_lines():
    cfg = load_config(ROOT / "config/landed.toml")
    s06, s01 = run("CN_S06", cfg), run("CN_S01", cfg)
    assert [t.name for t in s06.tariffs] == ["Section 301 forced-labor additional duty"]  # 4B line
    assert [t.name for t in s01.tariffs] == [
        "Section 301 forced-labor additional duty",
        "Section 301 China List 4A",
    ]
    assert s01.withheld == [] and s01.landed_per_pair is not None


# --- metamorphic --------------------------------------------------------------------------------


def test_fx_move_moves_only_that_currency():
    moved = fixture(fx=[f.model_dump() | ({"rate": "76.3636"} if f.currency == "INR" else {})
                        for f in FIX.fx])  # fmt: skip
    assert run("VN_S06", moved).rebased.fob_usd == run("VN_S06").rebased.fob_usd
    before, after = run("INA_S06").rebased.fob_usd, run("INA_S06", moved).rebased.fob_usd
    assert abs(after - before * D("1.1")) <= D("0.01")


def test_tariff_points_move_landed_by_points_times_fob():
    base = run("VN_S03")
    bumped_cfg = fixture(tariff=[t.model_dump() | ({"rate": "0.25"} if t.country == "VN" else {})
                                 for t in FIX.tariff])  # fmt: skip
    bumped = run("VN_S03", bumped_cfg)
    expected = cents(D("0.05") * base.rebased.fob_usd)
    assert abs(bumped.landed_per_pair - base.landed_per_pair - expected) <= D("0.01")


def test_usmca_off_never_lowers_mexico():
    for s in ORDERS:
        on, off = run(f"MX_{s}"), run(f"MX_{s}", fixture(usmca={"MX": False}))
        assert off.landed_per_pair >= on.landed_per_pair


def test_doubling_quantity_keeps_per_pair_unless_mpf_binds():
    for path in KEYS:
        if path.stem.startswith("MX"):
            continue
        a, b = run(path.stem), run(path.stem, quantity=2 * ORDERS[path.stem[-3:]].quantity_pairs)
        fob, qty = a.rebased.fob_usd, ORDERS[path.stem[-3:]].quantity_pairs
        binds = any(
            not (FIX.fees.mpf_min_usd <= FIX.fees.mpf_rate * fob * n <= FIX.fees.mpf_max_usd)
            for n in (qty, 2 * qty)
        )
        from rfp_agent.landed import tier_adjustment

        same_tier = tier_adjustment(FACS[a.factory_id], qty) == tier_adjustment(
            FACS[a.factory_id], 2 * qty
        )
        if not binds and same_tier:
            assert a.landed_per_pair == b.landed_per_pair, path.stem


def test_comparison_table_lists_every_style_and_marks_withheld_and_muted():
    from rfp_agent.compare import compare_all, load_quotes, render_markdown

    cfg = load_config(ROOT / "config/landed.toml")
    table = compare_all(EVENT, load_quotes(DATA), cfg, HTS)
    assert {s: len(r) for s, r in table.items()} == {s: 7 for s in ORDERS}
    md = render_markdown(EVENT, table, cfg)
    for s in ORDERS:
        assert f"## {s} — " in md
    assert "(10.46)" not in md  # muted values use the real config, not the fixture
    inb_s06 = next(lnd for q, _, lnd in table["S06"] if q.factory_id == "INB")
    assert f"({inb_s06.landed_per_pair:,.2f})" in md  # incomplete quote: landed shown muted
    assert "Free, USMCA assumed" in md
    assert "| Landed / pair if not USMCA |" in md
    mx = next(lnd for q, _, lnd in table["S06"] if q.factory_id == "MX")
    assert mx.landed_if_not_usmca > mx.landed_per_pair


def test_tariff_row_limited_to_named_hts_lines():
    rows = [t.model_dump() for t in FIX.tariff if t.country != "VN"]
    only_s06 = dict(
        name="list",
        country="VN",
        kind="additive",
        rate="0.075",
        heading="test",
        effective_from=date(2026, 7, 24),
        applies_when="always",
        source="test",
    )
    cfg = fixture(tariff=[*rows, only_s06 | {"hts8": ["6402.99.31"]}])
    assert [t.amount for t in run("VN_S06", cfg).tariffs] == [D("0.62")]  # 7.5% x 8.22 = 0.6165
    assert run("VN_S03", cfg).tariffs == []


def test_a_smaller_entry_rebases_by_tier_and_pays_the_mpf_minimum():
    """VN_S06 as one 500-pair entry. Tier: adj(500) = +6% (below the lowest tier), adj(3,600) = 0.
    FOB 8.216143298125 x 1.06 = 8.7091 -> 8.71; duty 6% 0.5226 -> 0.52; VN 20% 1.742 -> 1.74;
    ins 0.0261 -> 0.03; MPF 0.003464 x 8.71 x 500 = 15.09 < 33.58 -> 33.58 / 500 = 0.0672 -> 0.07;
    HMF 0.0109 -> 0.01. 8.71 + 0.55 + 0.03 + 0.52 + 1.74 + 0.07 + 0.01 = 11.63 (Opus, by hand).
    """
    L = run("VN_S06", quantity=500)
    assert (L.quantity_pairs, L.rebased.fob_usd, L.mpf, L.landed_per_pair) == (
        500, D("8.71"), D("0.07"), D("11.63")
    )  # fmt: skip
    assert L.landed_per_style == D("11.63") * 500
    assert "moq_above_order" in {f.code for f in L.flags}  # VN's MOQ is 1,000
    with pytest.raises(ValueError):
        run("VN_S06", quantity=0)


def test_air_lane():
    """VN_S06 by air: 8.22 + 4.00 + 0.02 + 0.49 + 1.64 + 0.03, no HMF; arrives Feb 1 + 75 + 7."""
    L = run("VN_S06", mode="air")
    assert (L.mode, L.hmf, L.landed_per_pair, L.arrival) == (
        "air", 0, D("14.40"), date(2027, 4, 24)
    )  # fmt: skip


def test_tier_edges():
    from rfp_agent.landed import tier_adjustment

    kh = FACS["KH"]
    assert [tier_adjustment(kh, n) for n in (3600, 3599, 1200, 100)] == [0, D("0.06"), D("0.06"),
                                                                         D("0.06")]  # fmt: skip


def test_exactly_one_bracket_holds_at_every_edge():
    for fob in ("2.50", "2.51", "3.00", "3.01", "6.50", "6.51", "12.00", "12.01"):
        for style in ("S01", "S05"):
            assert sum(r.holds(D(fob)) for r in FIX.hts if r.style == style) == 1, (style, fob)
