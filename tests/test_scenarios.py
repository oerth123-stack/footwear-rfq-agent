"""Chunk 5: scenarios. Literals are Fable's checkpoint-4 hand-worked answers on the frozen fixture
(DECISIONS.md "Checkpoint 4"); if one disagrees with the engine, stop for Fable."""

from decimal import Decimal as D

import pytest
from test_landed import DATA, EVENT, FIX, HTS

from rfp_agent.compare import load_quotes
from rfp_agent.scenarios import (
    Inputs,
    fx_move,
    pull_forward,
    rank,
    split_award,
    tariff_change,
    volume_change,
)

INP = Inputs(EVENT, load_quotes(DATA), FIX, HTS)


def by_factory(outcomes):
    return {o.factory_id: o for o in outcomes}


# --- delivery pulled forward ---------------------------------------------------------------------


def test_pull_forward_s05_40_days_splits_india_b_between_ocean_and_air():
    """S05 due 07-15 -> 06-05, 124 days from decision. INB: L 85, P = ceil(30 x 4800 / 15000) = 10,
    start 75; ocean cut-off 124 - 44 = 80 -> 15000 x 5 / 30 = 2,500; air cut-off 117 -> the rest.
    Ocean 14.75 x 2,500 + air 17.99 x 2,300 = 78,252.00 (base 70,800.00)."""
    s = pull_forward(INP, "S05", 40)
    after = by_factory(s.after["S05"])
    inb = after["INB"]
    assert [(e.quantity_pairs, e.mode) for e in inb.entries] == [(2500, "ocean"), (2300, "air")]
    assert [e.landed_per_pair for e in inb.entries] == [D("14.75"), D("17.99")]
    assert (inb.per_style, inb.per_pair, inb.status) == (
        D("78252.00"),
        D("16.30"),
        "on_time_with_air",
    )
    ina = after["INA"]
    assert [(e.quantity_pairs, e.mode) for e in ina.entries] == [(4800, "air")]
    assert (ina.entries[0].landed_per_pair, ina.per_style) == (D("17.38"), D("83424.00"))
    air = {m["factory"]: m["air_cost_per_style"] for m in s.moved if "air_cost_per_style" in m}
    assert air == {"INB": D("7452.00"), "INA": D("15792.00")}
    for fid in ("CN", "VN", "KH", "PT", "MX"):
        assert after[fid].status == "on_time", fid
    r = rank(s.after["S05"])
    assert r["INB"] < r["INA"]  # INB overtakes INA
    assert rank(s.before["S05"])["INA"] < rank(s.before["S05"])["INB"]


def test_pull_forward_s03_30_days_india_a_cannot_make_it():
    """S03 due 07-01 -> 06-01, 120 days. INA quoted lead 180: nothing is made in time; earliest by
    air Feb 1 + 187 = 2027-08-07, 67 days late. INB: start 79, ocean cut-off 76 -> 0, all by air:
    42.59 - 0.75 - 0.03 + 4.00 = 45.81, per style 137,430.00, air cost 9,660.00."""
    s = pull_forward(INP, "S03", 30)
    after = by_factory(s.after["S03"])
    ina = after["INA"]
    assert (ina.status, ina.per_pair) == ("cannot_make", None)
    assert any("2027-08-07, 67 days after 2027-06-01" in n for n in ina.notes)
    inb = after["INB"]
    assert (inb.per_pair, inb.per_style) == (D("45.81"), D("137430.00"))
    air = {m["factory"]: m["air_cost_per_style"] for m in s.moved if "air_cost_per_style" in m}
    assert air["INB"] == D("9660.00")


# --- tariff change -------------------------------------------------------------------------------


def test_india_plus_5_points_moves_one_row_only():
    """INA_S06 row 1: 0.30 x 6.56 = 1.968 -> 1.97 (was 1.64), row 2 stays 1.64: 10.98 + 0.33."""
    s = tariff_change(INP, "IN", D("0.05"))
    after = by_factory(s.after["S06"])
    assert (after["INA"].per_pair, after["INA"].per_style) == (D("11.31"), D("40716.00"))
    assert (after["INB"].per_pair, after["INB"].status) == (D("10.77"), "muted")
    assert by_factory(s.after["S01"])["VN"].per_pair == by_factory(s.before["S01"])["VN"].per_pair


@pytest.mark.parametrize(
    "country, points, qid, landed",
    [
        ("VN", "0.15", ("S06", "VN"), "12.20"),  # 0.35 x 8.22 = 2.877 -> 2.88
        ("PT", "0.05", ("S06", "PT"), "12.63"),  # top-up 20%: 1.99 - 0.60 = 1.39
        ("PT", "0.05", ("S05", "PT"), "17.99"),  # 20% x 14.40 = 2.88 - duty 2.88 = 0: no change
    ],
)
def test_tariff_change_literals(country, points, qid, landed):
    s = tariff_change(INP, country, D(points))
    assert by_factory(s.after[qid[0]])[qid[1]].per_pair == D(landed)


def test_tariff_change_refuses_going_below_zero_and_skips_usmca():
    with pytest.raises(ValueError):
        tariff_change(INP, "VN", D("-0.30"))
    s = tariff_change(INP, "MX", D("0.10"))
    assert "no effect on factories assumed USMCA-exempt" in s.assumptions
    assert not [m for m in s.moved if m.get("factory") == "MX"]


# --- split award ---------------------------------------------------------------------------------


def test_split_s06_kh_mx_50_50():
    """KH 1,800 pairs falls to the +6% tier: 6.1994647 x 1.06 = 6.5714 -> 6.57, landed 8.27.
    MX 1,800 >= 1,200, tier 0: 7.52. Total 28,422.00; blended 7.895 -> 7.90."""
    s = split_award(INP, "S06", "KH", "MX", D("0.5"))
    after = by_factory(s.after["S06"])
    assert (after["KH"].per_pair, after["MX"].per_pair) == (D("8.27"), D("7.52"))
    m = s.moved[0]
    assert (m["per_style"], m["per_pair"], m["feasible"]) == (D("28422.00"), D("7.90"), True)
    assert m["vs_all"] == {"KH": D("198.00"), "MX": D("1350.00")}


def test_split_below_moq_is_infeasible():
    s = split_award(INP, "S04", "KH", "PT", D("0.5"))  # KH 600 < MOQ 1,200
    assert s.moved[0]["feasible"] is False
    assert by_factory(s.after["S04"])["KH"].status == "infeasible"


# --- volume change -------------------------------------------------------------------------------


def test_volume_s06_down_to_1800_crosses_tiers():
    s = volume_change(INP, "S06", 1800)
    after = {fid: o.per_pair for fid, o in by_factory(s.after["S06"]).items()}
    assert after == {
        "MX": D("7.52"),
        "KH": D("8.27"),
        "INB": D("10.95"),
        "INA": D("10.98"),
        "CN": D("11.22"),
        "VN": D("11.59"),
        "PT": D("12.14"),
    }
    assert by_factory(s.after["S06"])["VN"].per_style == D("20862.00")


# --- exchange rate -------------------------------------------------------------------------------


def test_inr_weakens_12_percent_flips_the_s05_duty_bracket():
    """INA_S05 7.30826 x 0.88 = 6.4313 -> 6.43, into 6404.11.79: 0.90 + 0.375 x 6.43 = 3.31."""
    s = fx_move(INP, "INR", D("-0.12"))
    after = by_factory(s.after["S05"])
    ina = after["INA"].entries[0]
    assert (ina.rebased.fob_usd, ina.hts8, ina.duty, ina.landed_per_pair) == (
        D("6.43"),
        "6404.11.79",
        D("3.31"),
        D("13.71"),
    )
    assert after["INB"].per_pair == D("13.18")
    assert by_factory(s.after["S05"])["VN"].per_pair == by_factory(s.before["S05"])["VN"].per_pair


def test_inr_strengthens_10_percent():
    s = fx_move(INP, "INR", D("0.10"))
    after = by_factory(s.after["S06"])
    assert (after["INA"].per_pair, after["INA"].per_style) == (D("12.03"), D("43308.00"))
    assert after["INB"].per_pair == D("11.42")


def test_split_rounds_the_first_share_half_up():
    s = split_award(INP, "S05", "VN", "CN", D("0.3333"))  # 4,800 x 0.3333 = 1,599.84 -> 1,600
    assert s.moved[0]["split"] == {"VN": 1600, "CN": 3200}


def test_tariff_change_moves_the_first_of_equally_dated_rows():
    s = tariff_change(INP, "IN", D("0.05"))
    ina = by_factory(s.after["S06"])["INA"].entries[0]
    assert [t.amount for t in ina.tariffs] == [D("1.97"), D("1.64")]


def test_air_is_never_used_when_it_is_slower_than_the_truck():
    """MX truck 6 days, air 7. S05 pulled 124 days -> 2027-03-13, 40 days from decision.
    MX: P = ceil(30 x 4800 / 10000) = 15, start 30; truck cut-off 34 -> 10000 x 4 / 30 = 1,333."""
    mx = by_factory(pull_forward(INP, "S05", 124).after["S05"])["MX"]
    assert mx.status == "cannot_make"
    assert mx.notes[0] == "1,333 by truck, 0 by air, 3,467 late"


# --- Fable chunk-5 review: literals are engine output on the frozen fixture ---------------------


def test_pull_forward_keeps_an_incomplete_quote_muted():
    kh = by_factory(pull_forward(INP, "S05", 40).after["S05"])["KH"]
    assert (kh.status, kh.final) == ("on_time", False)


def test_tariff_change_on_cambodia_changes_the_cheapest():
    s = tariff_change(INP, "KH", D("0.10"))
    assert {"style": "S01", "cheapest": ("KH", "MX")} in s.moved
    assert {"style": "S04", "cheapest": ("KH", "MX")} in s.moved
    kh01 = next(m for m in s.moved if m.get("factory") == "KH" and m["style"] == "S01")
    assert kh01["per_pair"] == (D("21.73"), D("23.48"))
    assert kh01["per_style"] == (D("52152.00"), D("56352.00"))
    assert kh01["cost_rank_all_quotes"] == (1, 3)
    kh04 = next(m for m in s.moved if m.get("factory") == "KH" and m["style"] == "S04")
    assert (kh04["per_pair"], kh04["cost_rank_all_quotes"]) == ((D("42.81"), D("46.45")), (1, 3))


def test_base_rank_s05():
    assert rank(INP.base()["S05"]) == {
        "MX": 1, "CN": 2, "KH": 3, "VN": 4, "INA": 5, "INB": 6, "PT": 7,
    }  # fmt: skip


def test_pull_forward_76_days_india_b_part_late():
    inb = by_factory(pull_forward(INP, "S05", 76).after["S05"])["INB"]
    assert inb.status == "cannot_make"
    assert inb.notes[0] == "0 by ocean, 3,000 by air, 1,800 late"
    assert "2027-05-04, 4 days after 2027-04-30" in inb.notes[1]


def test_pull_forward_capacity_cannot_fit_the_lead_time():
    after = by_factory(pull_forward(INP, "S05", 1, D("0.1")).after["S05"])
    assert {fid for fid, o in after.items() if o.status == "infeasible"} >= {"MX", "INB", "PT"}
    assert "capacity_short" in {f.code for f in after["MX"].flags}


def test_split_exact_half_rounds_up_and_capacity_short():
    assert split_award(INP, "S02", "KH", "MX", D("0.3325")).moved[0]["split"] == {
        "KH": 599, "MX": 1201,
    }  # fmt: skip
    s = split_award(INP, "S05", "PT", "MX", D("0.5"), D("0.1"))
    assert s.moved[0]["feasible"] is False
    assert all("capacity_short" in {f.code for f in o.flags} for o in s.after["S05"])


def test_new_country_tariff_and_refusals():
    s = tariff_change(INP, "BR", D("0.05"))
    assert (s.assumptions, s.moved) == (["new additive row at 5%"], [])
    with pytest.raises(ValueError):
        fx_move(INP, "USD", D("0.1"))
    with pytest.raises(ValueError):
        fx_move(INP, "INR", D("-1"))
    with pytest.raises(ValueError):
        split_award(INP, "S06", "KH", "KH", D("0.5"))
    with pytest.raises(ValueError):
        pull_forward(INP, "S05", 10, D("0"))


def test_tariff_change_picks_the_latest_dated_row():
    from datetime import date

    from test_landed import fixture

    rows = [t.model_dump() for t in FIX.tariff]
    first = next(i for i, t in enumerate(rows) if t["country"] == "IN")
    rows[first] = rows[first] | {"name": "older", "effective_from": date(2020, 1, 1)}
    inp = Inputs(EVENT, INP.quotes, fixture(tariff=rows), HTS)
    s = tariff_change(inp, "IN", D("0.05"))
    assert "older" not in s.assumptions[0]
