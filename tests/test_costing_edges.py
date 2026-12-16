"""Edge cases from the Fable chunk-1 review. Base quote and hand sheet: tests/test_costing.py.

Base numbers reused below: upper 6.54, bottom 3.80, packaging 0.75, labor 2.30,
overhead 1.264, profit 1.17232, mold 0.30, testing 0.10, FOB 16.22632.
"""

import os
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest
from conftest import NA, NQ, Q, block, make_breakdown, make_conditions, make_quote, mat
from pydantic import ValidationError

from rfp_agent import lines
from rfp_agent.costing import FlagCode, cents, cost
from rfp_agent.models import (
    CellState,
    Component,
    CurrencyBasis,
    Incoterm,
    LaborLine,
    MaterialLine,
    MoldLine,
    Quote,
    RateLine,
    SizeRun,
    TechPack,
    TestingLine,
    Unit,
)

C = Component
PROFIT_BASE = frozenset({C.UPPER, C.BOTTOM, C.PACKAGING, C.LABOR, C.OVERHEAD})
OH_BASE = frozenset({C.UPPER, C.BOTTOM, C.LABOR})


def codes(c):
    return [f.code for f in c.flags]


def lining_not_quoted():
    return block(
        lines.UPPER,
        {
            "Upper material 1": mat("Upper material 1", "1.8", "0.08", "2.50", Unit.SQFT),
            "Lining": MaterialLine(
                name="Lining",
                unit=Unit.SQFT,
                consumption=Q("1.6"),
                waste=Q("0.05"),
                unit_price=NQ(),
            ),
            "Laces": mat("Laces", "1", "0", "0", Unit.PAIR),
        },
    )


# --- per dozen -------------------------------------------------------------------------------


def test_per_dozen_mold_is_per_dozen_like_every_other_line():
    # Mold 3000 / 10000 = 0.30 per pair = 3.60 per dozen. FOB 16.22632 - 0.30 + 3.60 = 19.52632.
    c = cost(make_quote(make_breakdown(pairs_per_price_unit=12)))
    assert c.line(lines.MOLD).quoted == D("3.60")
    assert c.fob.quoted == D("19.52632")


# --- % lines ---------------------------------------------------------------------------------


def test_double_dip_without_amount_says_so():
    b = make_breakdown(
        profit=RateLine(name=lines.PROFIT, rate=Q("0.08"), stated_base=PROFIT_BASE | {C.PROFIT})
    )
    c = cost(make_quote(b))
    dd = next(f for f in c.flags if f.code is FlagCode.DOUBLE_DIP)
    assert "amount not stated" in dd.detail
    assert c.line(lines.PROFIT).quoted == D("1.17232")


def test_rounded_printed_amount_is_the_factory_own_formula():
    # 10% x 12.64 = 1.264, printed 1.26 -> quoted 1.264 (rounding only).
    b = make_breakdown(
        overhead=RateLine(
            name=lines.OVERHEAD, rate=Q("0.10"), stated_base=OH_BASE, quoted_amount=D("1.26")
        )
    )
    assert cost(make_quote(b)).line(lines.OVERHEAD).quoted == D("1.264")


def test_printed_amount_off_formula_is_taken_and_flows_into_profit_base():
    # Printed 1.30 is not 1.264 rounded -> quoted 1.30.
    # Quoted profit 8% x (12.64 + 0.75 + 1.30 = 14.69) = 1.1752; validated stays 1.17232.
    b = make_breakdown(
        overhead=RateLine(
            name=lines.OVERHEAD, rate=Q("0.10"), stated_base=OH_BASE, quoted_amount=D("1.30")
        )
    )
    c = cost(make_quote(b))
    assert c.line(lines.OVERHEAD).quoted == D("1.30")
    assert c.line(lines.OVERHEAD).validated == D("1.264")
    assert c.line(lines.PROFIT).quoted == D("1.1752")
    assert c.line(lines.PROFIT).validated == D("1.17232")


def test_amount_without_rate_is_quoted_and_flagged():
    # Overhead 1.20 with no %. Profit 8% x (12.64 + 0.75 + 1.20 = 14.59) = 1.1672 in both columns.
    b = make_breakdown(overhead=RateLine(name=lines.OVERHEAD, rate=NQ(), quoted_amount=D("1.20")))
    c = cost(make_quote(b))
    oh = c.line(lines.OVERHEAD)
    assert (oh.state, oh.quoted, oh.validated) == (CellState.QUOTED, D("1.20"), D("1.20"))
    assert FlagCode.RATE_NOT_STATED in codes(c)
    assert c.line(lines.PROFIT).quoted == c.line(lines.PROFIT).validated == D("1.1672")
    assert c.fob.is_final


def test_commission_validated_rate_is_used():
    # Quoted 5% x 16.22632 = 0.811316; reviewer rate 3% -> 0.4867896.
    b = make_breakdown(
        commissions=RateLine(
            name=lines.COMMISSIONS,
            rate=Q("0.05"),
            party="Agent X",
            stated_base=frozenset(set(C) - {C.COMMISSION}),
            validated_rate=D("0.03"),
        )
    )
    c = cost(make_quote(b))
    assert c.line(lines.COMMISSIONS).quoted == D("0.811316")
    assert c.line(lines.COMMISSIONS).validated == D("0.4867896")
    assert c.fob.quoted == D("17.037636")
    assert c.fob.validated == D("16.7131096")
    assert c.values.commissions == D("0.4867896")


def test_zero_commission_needs_no_basis_and_positive_commission_needs_a_party():
    zero = make_breakdown(commissions=RateLine(name=lines.COMMISSIONS, rate=Q(0)))
    assert cost(make_quote(zero)).flags == []
    no_party = make_breakdown(
        commissions=RateLine(
            name=lines.COMMISSIONS, rate=Q("0.05"), stated_base=frozenset(set(C) - {C.COMMISSION})
        )
    )
    assert codes(cost(make_quote(no_party))) == [FlagCode.COMMISSION_PARTY_MISSING]


# --- not-quoted lines everywhere -------------------------------------------------------------


def test_not_quoted_material_shows_partial_numbers_and_marks_values_incomplete():
    # Upper 4.86; overhead 10% x (4.86 + 3.80 + 2.30 = 10.96) = 1.096;
    # profit 8% x (10.96 + 0.75 + 1.096 = 12.806) = 1.02448;
    # FOB 4.86 + 3.80 + 0.75 + 2.30 + 1.096 + 1.02448 + 0.30 + 0.10 = 14.23048.
    c = cost(make_quote(make_breakdown(upper=lining_not_quoted())))
    assert c.line(lines.OVERHEAD).quoted == D("1.096")
    assert c.line(lines.PROFIT).quoted == D("1.02448")
    assert c.fob.quoted == D("14.23048")
    assert c.fob.display() == "(14.23) incomplete: 1 line(s) not quoted"
    assert c.values.incomplete == {"materials_upper", "overhead", "profit"}


@pytest.mark.parametrize(
    "override, missing, incomplete",
    [
        (
            {"overhead": RateLine(name=lines.OVERHEAD, rate=NQ())},
            lines.OVERHEAD,
            {"overhead", "profit"},
        ),
        ({"mold": MoldLine(mold_cost=NQ(), amortization_volume=NQ())}, lines.MOLD, {"mold"}),
        ({"testing": TestingLine(amount=NQ())}, lines.TESTING, {"testing"}),
        (
            {"commissions": RateLine(name=lines.COMMISSIONS, rate=NQ())},
            lines.COMMISSIONS,
            {"commissions"},
        ),
    ],
)
def test_not_quoted_other_lines_are_missing(override, missing, incomplete):
    c = cost(make_quote(make_breakdown(**override)))
    assert c.fob.missing_lines == [missing]
    assert c.line(missing).quoted is None
    assert c.values.incomplete == incomplete
    assert not c.fob.is_final


def test_overhead_not_quoted_profit_base_excludes_it():
    # 8% x (12.64 + 0.75) = 8% x 13.39 = 1.0712
    c = cost(make_quote(make_breakdown(overhead=RateLine(name=lines.OVERHEAD, rate=NQ()))))
    assert c.line(lines.PROFIT).quoted == D("1.0712")


def test_mold_and_testing_validated_costs_are_used():
    # Validated mold 0.25, testing 0.05: FOB 16.22632 - 0.05 - 0.05 = 16.12632; profit unchanged.
    b = make_breakdown(
        mold=MoldLine(mold_cost=Q(3000), amortization_volume=Q(10000), validated_cost=D("0.25")),
        testing=TestingLine(amount=Q("0.10"), validated_cost=D("0.05")),
    )
    c = cost(make_quote(b))
    assert c.fob.validated == D("16.12632")
    assert c.line(lines.PROFIT).validated == D("1.17232")
    assert (c.values.mold, c.values.testing) == (D("0.25"), D("0.05"))


# --- validated values only on quoted lines ---------------------------------------------------


@pytest.mark.parametrize(
    "build",
    [
        lambda: MaterialLine(
            name="Lining",
            unit=Unit.SQFT,
            consumption=Q(1),
            waste=Q(0),
            unit_price=NQ(),
            validated_cost=D(1),
        ),
        lambda: MaterialLine(
            name="Box toe", consumption=NA(), waste=NA(), unit_price=NA(), validated_cost=D(1)
        ),
        lambda: LaborLine(name="Cutting", minutes=NQ(), rate_per_minute=Q(1), validated_cost=D(1)),
        lambda: LaborLine(name="Cutting", minutes=NA(), rate_per_minute=NA(), validated_cost=D(1)),
        lambda: MoldLine(mold_cost=NQ(), amortization_volume=NQ(), validated_cost=D(1)),
        lambda: MoldLine(mold_cost=NA(), amortization_volume=NA(), validated_cost=D(1)),
        lambda: TestingLine(amount=NQ(), validated_cost=D(1)),
        lambda: TestingLine(amount=NA(), validated_cost=D(1)),
        lambda: RateLine(name=lines.PROFIT, rate=NQ(), validated_rate=D("0.08")),
        lambda: RateLine(name=lines.PROFIT, rate=NA(), validated_rate=D("0.08")),
    ],
)
def test_validated_value_needs_a_quoted_line(build):
    with pytest.raises(ValidationError):
        build()


# --- bounds ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "build",
    [
        lambda: mat("Lining", "1.6", "8", "1.00"),  # 8 meant as 8 %
        lambda: mat("Lining", "1.6", "0.05", "-2.50"),
        lambda: mat("Lining", "-1", "0.05", "1"),
        lambda: mat("Lining", "1", "0", "1", validated_cost=D("-1")),
        lambda: LaborLine(name="Cutting", minutes=Q(-6), rate_per_minute=Q("0.05")),
        lambda: RateLine(name=lines.OVERHEAD, rate=Q(10)),  # 10 meant as 10 %
        lambda: RateLine(name=lines.OVERHEAD, rate=Q("0.1"), validated_rate=D("1.5")),
        lambda: RateLine(name=lines.OVERHEAD, rate=Q("0.1"), quoted_amount=D("-1")),
        lambda: MoldLine(mold_cost=Q(-100), amortization_volume=Q(1000)),
        lambda: TestingLine(amount=Q("-0.1")),
    ],
)
def test_out_of_range_values_are_rejected(build):
    with pytest.raises(ValidationError):
        build()


# --- conditions ------------------------------------------------------------------------------


def test_blank_and_half_stated_conditions_count_as_missing():
    cond = make_conditions(
        payment_terms="   ",
        mold_ownership="",
        currency=CurrencyBasis(currency="INR", exchange_basis=""),
        incoterm=Incoterm(term="FOB"),
    )
    assert cond.missing() == [
        "Currency & exchange basis",
        "Payment terms",
        "Incoterm (FOB port)",
        "Mold ownership when amortized (in writing)",
    ]


def test_zero_pair_size_is_rejected():
    with pytest.raises(ValidationError):
        SizeRun(scale="US women", pairs={D(6): 0, D(7): 4})


# --- stated total ----------------------------------------------------------------------------


def test_stated_total_is_checked_against_lines():
    ok = make_quote().model_copy(update={"stated_fob": D("16.23")})
    bad = make_quote().model_copy(update={"stated_fob": D("16.50")})
    assert cost(ok).flags == []
    assert codes(cost(bad)) == [FlagCode.TOTAL_MISMATCH]


# --- not applicable is the buyer's call ------------------------------------------------------


def tech_pack(na):
    return TechPack(
        style_id="S-TEST",
        name="t",
        gender="women",
        construction="cemented",
        upper="leather",
        lining="textile",
        bottom="rubber",
        size_scale="US women",
        sizes=[D(6)],
        colorways=["white"],
        hts_number="6403.99.60",
        not_applicable_lines=frozenset(na),
    )


def test_na_lines_are_checked_against_the_tech_pack():
    base = cost(make_quote())
    na = {
        lc.name for lc in base.lines if lc.state is CellState.NOT_APPLICABLE and lc.block != "other"
    }
    assert cost(make_quote(), tech_pack(na)).flags == []

    flags = cost(make_quote(), tech_pack(na - {"Box toe"} | {"Laces"})).flags
    assert {(f.code, f.line) for f in flags} == {
        (FlagCode.NA_ON_REQUIRED_LINE, "Box toe"),
        (FlagCode.QUOTED_ON_NA_LINE, "Laces"),
    }


def test_tech_pack_rejects_unknown_line_names():
    with pytest.raises(ValidationError):
        tech_pack({"Misc"})


# --- rounding and determinism ----------------------------------------------------------------


def test_cents_rounds_half_up():
    assert cents(D("0.125")) == D("0.13")
    assert cents(D("16.22632")) == D("16.23")


def test_json_is_identical_across_hash_seeds():
    script = (
        "import sys; sys.path.insert(0, 'tests'); from conftest import make_quote, make_breakdown;"
        "from rfp_agent.models import TechPack;"
        "print(make_quote().model_dump_json())"
    )
    root = Path(__file__).parent.parent
    outs = {
        subprocess.run(
            [sys.executable, "-c", script],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        ).stdout
        for seed in ("1", "2", "3")
    }
    assert len(outs) == 1
    assert Quote.model_validate_json(outs.pop()) == make_quote()
