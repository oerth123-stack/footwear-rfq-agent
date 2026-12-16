"""Every expected number below is worked by hand from conftest.make_breakdown, not by the engine.

Hand sheet (USD per pair):
  Upper   : Upper material 1  1.8 x 1.08 x 2.50 = 4.86
            Lining            1.6 x 1.05 x 1.00 = 1.68
            Laces             1   x 1.00 x 0    = 0        (quoted zero)   -> upper 6.54
  Bottom  : Outsole           1   x 1.02 x 3.00 = 3.06
            Insole board      0.5 x 1.10 x 0.80 = 0.44
            Adhesives         30  x 1.00 x 0.01 = 0.30                     -> bottom 3.80
  Pack    : Inner box 0.60, Master carton 0.1 x 1.50 = 0.15                -> packaging 0.75
  Labor   : 6, 20, 15, 5 min x 0.05 = 0.30, 1.00, 0.75, 0.25               -> labor 2.30
  Overhead: 10% x (6.54 + 3.80 + 2.30 = 12.64)                    = 1.264
  Profit  : 8% x (12.64 + 0.75 + 1.264 = 14.654)                  = 1.17232
  Mold    : 3000 / 10000                                          = 0.30
  Testing : 0.10;  Commissions: not applicable                     = 0
  FOB     : 6.54 + 3.80 + 0.75 + 2.30 + 1.264 + 1.17232 + 0.30 + 0.10 = 16.22632 -> 16.23
"""

from decimal import Decimal as D

import pytest
from conftest import NA, NQ, Q, block, make_breakdown, make_conditions, make_quote, mat, na_mat
from pydantic import ValidationError

from rfp_agent import lines
from rfp_agent.costing import FlagCode, cost
from rfp_agent.models import (
    Cell,
    CellState,
    Component,
    CostBreakdown,
    LaborLine,
    MaterialLine,
    MoldLine,
    RateLine,
    Unit,
)

C = Component


def codes(costing):
    return [f.code for f in costing.flags]


# --- hand-worked totals ----------------------------------------------------------------------


def test_hand_worked_quote_totals():
    c = cost(make_quote())
    assert c.subtotal("upper") == D("6.54")
    assert c.subtotal("bottom") == D("3.80")
    assert c.subtotal("packaging") == D("0.75")
    assert c.subtotal("labor") == D("2.30")
    assert c.line(lines.OVERHEAD).quoted == D("1.264")
    assert c.line(lines.PROFIT).quoted == D("1.17232")
    assert c.line(lines.MOLD).quoted == D("0.30")
    assert c.fob.quoted == D("16.22632")
    assert c.fob.display() == "16.23"
    assert c.fob.is_final
    assert c.flags == []


def test_material_formula_is_consumption_times_one_plus_waste_times_price():
    c = cost(make_quote())
    assert c.line("Upper material 1").quoted == D("4.86")  # 1.8 x 1.08 x 2.50
    assert c.line("Insole board").quoted == D("0.44")  # 0.5 x 1.10 x 0.80


def test_labor_formula_is_minutes_times_rate_and_has_no_waste():
    c = cost(make_quote())
    assert c.line("Stitching / closing").quoted == D("1.00")  # 20 x 0.05
    line = make_breakdown().labor[0]
    assert line.waste.state is CellState.NOT_APPLICABLE
    assert "waste" not in LaborLine.model_fields


def test_overhead_base_excludes_packaging():
    pricier_box = make_breakdown(
        packaging=block(lines.PACKAGING, {"Inner box": mat("Inner box", "1", "0", "5.60")})
    )
    c = cost(make_quote(pricier_box))
    assert c.line(lines.OVERHEAD).quoted == D("1.264")  # unchanged
    # profit does include packaging: 8% x (12.64 + 5.60 + 1.264) = 8% x 19.504
    assert c.line(lines.PROFIT).quoted == D("1.56032")


def test_profit_base_excludes_mold_testing_commission():
    c = cost(
        make_quote(
            make_breakdown(mold=MoldLine(mold_cost=Q("90000"), amortization_volume=Q("10000")))
        )
    )
    assert c.line(lines.MOLD).quoted == D("9")
    assert c.line(lines.PROFIT).quoted == D("1.17232")  # unchanged


def test_commission_base_is_all_other_lines():
    # 5% x (16.22632 FOB without commission) = 0.811316
    b = make_breakdown(
        commissions=RateLine(
            name=lines.COMMISSIONS,
            rate=Q("0.05"),
            party="Agent X",
            stated_base=frozenset(set(C) - {C.COMMISSION}),
        )
    )
    c = cost(make_quote(b))
    assert c.line(lines.COMMISSIONS).quoted == D("0.811316")
    assert c.flags == []


# --- three cell states -----------------------------------------------------------------------


def test_three_cell_states_never_look_the_same():
    zero, nq, na = Q(0), NQ(), NA()
    assert len({zero, nq, na}) == 3
    assert len({str(zero), str(nq), str(na)}) == 3
    assert zero.value == 0 and nq.value is None and na.value is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"state": "quoted"},
        {"state": "not_quoted", "value": "0"},
        {"state": "not_applicable", "value": "1"},
    ],
)
def test_cell_value_exists_only_when_quoted(kwargs):
    with pytest.raises(ValidationError):
        Cell(**kwargs)


def test_zero_not_quoted_and_na_lines_behave_differently():
    b = make_breakdown(
        upper=block(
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
    )
    c = cost(make_quote(b))
    laces, lining, toe = c.line("Laces"), c.line("Lining"), c.line("Box toe")
    assert (laces.state, laces.quoted) == (CellState.QUOTED, D(0))
    assert (lining.state, lining.quoted) == (CellState.NOT_QUOTED, None)
    assert (toe.state, toe.quoted) == (CellState.NOT_APPLICABLE, D(0))
    assert c.fob.missing_lines == ["Lining"]
    assert not c.fob.is_final


def test_blank_waste_on_material_is_not_quoted_not_zero():
    line = MaterialLine(
        name="Lining", unit=Unit.SQFT, consumption=Q("1.6"), waste=NQ(), unit_price=Q("1")
    )
    assert line.state is CellState.NOT_QUOTED


def test_mixed_na_and_quoted_inputs_are_rejected():
    with pytest.raises(ValidationError):
        MaterialLine(
            name="Lining", unit=Unit.SQFT, consumption=Q("1.6"), waste=NA(), unit_price=Q("1")
        )


# --- fixed lines and units -------------------------------------------------------------------


def test_unit_enum_rejects_other_units():
    with pytest.raises(ValidationError):
        MaterialLine(name="Lining", unit="yard", consumption=Q(1), waste=Q(0), unit_price=Q(1))


def test_quoted_consumption_needs_a_unit():
    with pytest.raises(ValidationError):
        MaterialLine(name="Lining", consumption=Q(1), waste=Q(0), unit_price=Q(1))


@pytest.mark.parametrize(
    "upper",
    [
        block(lines.UPPER, {}) + [na_mat("Misc")],  # extra row
        block(lines.UPPER, {})[:-1],  # missing line
        block(lines.UPPER, {})[::-1],  # wrong order
        [na_mat("Misc")] + block(lines.UPPER, {})[1:],  # renamed line
    ],
)
def test_lines_are_fixed(upper):
    with pytest.raises(ValidationError):
        make_breakdown(upper=upper)


def test_no_free_text_fields_on_breakdown():
    with pytest.raises(ValidationError):
        CostBreakdown(**make_breakdown().model_dump(), misc=1)


# --- mold ------------------------------------------------------------------------------------


def test_mold_volume_mismatch_is_flagged_and_both_inputs_kept():
    q = make_quote(conditions=make_conditions(tooling_amortization_volume=5000))
    c = cost(q)
    assert FlagCode.MOLD_VOLUME_MISMATCH in codes(c)
    assert c.line(lines.MOLD).quoted == D("0.30")  # still the line's own 3000 / 10000
    assert q.breakdown.mold.mold_cost.value == 3000
    assert q.breakdown.mold.amortization_volume.value == 10000


def test_quoted_zero_mold_needs_no_volume():
    b = make_breakdown(mold=MoldLine(mold_cost=Q(0), amortization_volume=NQ()))
    c = cost(make_quote(b))
    assert (c.line(lines.MOLD).state, c.line(lines.MOLD).quoted) == (CellState.QUOTED, D(0))


@pytest.mark.parametrize("vol", ["0", "-5", "2500.5"])
def test_mold_volume_must_be_whole_and_positive(vol):
    with pytest.raises(ValidationError):
        MoldLine(mold_cost=Q(3000), amortization_volume=Q(vol))


# --- percentage bases ------------------------------------------------------------------------


def test_profit_on_fob_is_a_double_dip_and_validated_corrects_it():
    # Factory says 8% "on FOB" and gives 1.30. Validated recomputes on the C-1 base: 1.17232.
    b = make_breakdown(
        profit=RateLine(
            name=lines.PROFIT,
            rate=Q("0.08"),
            stated_base=frozenset({C.UPPER, C.BOTTOM, C.PACKAGING, C.LABOR, C.OVERHEAD, C.PROFIT}),
            quoted_amount=D("1.30"),
        )
    )
    c = cost(make_quote(b))
    assert FlagCode.DOUBLE_DIP in codes(c)
    p = c.line(lines.PROFIT)
    assert (p.quoted, p.validated) == (D("1.30"), D("1.17232"))
    assert p.difference == D("-0.12768")


def test_overhead_on_base_with_profit_is_a_double_dip():
    b = make_breakdown(
        overhead=RateLine(
            name=lines.OVERHEAD,
            rate=Q("0.10"),
            stated_base=frozenset({C.UPPER, C.BOTTOM, C.LABOR, C.PROFIT}),
        )
    )
    assert FlagCode.DOUBLE_DIP in codes(cost(make_quote(b)))


def test_overhead_on_packaging_differs_but_is_not_a_double_dip():
    b = make_breakdown(
        overhead=RateLine(
            name=lines.OVERHEAD,
            rate=Q("0.10"),
            stated_base=frozenset({C.UPPER, C.BOTTOM, C.LABOR, C.PACKAGING}),
        )
    )
    got = codes(cost(make_quote(b)))
    assert FlagCode.BASIS_DIFFERS in got and FlagCode.DOUBLE_DIP not in got


def test_unstated_basis_is_flagged():
    b = make_breakdown(overhead=RateLine(name=lines.OVERHEAD, rate=Q("0.10")))
    assert FlagCode.BASIS_NOT_STATED in codes(cost(make_quote(b)))


# --- quoted vs validated ---------------------------------------------------------------------


def test_validated_correction_moves_overhead_and_profit():
    # Reviewer corrects Upper material 1 from 4.86 to 4.36 (-0.50).
    # Overhead: 10% x 12.14 = 1.214. Profit: 8% x (12.14 + 0.75 + 1.214 = 14.104) = 1.12832.
    b = make_breakdown(
        upper=block(
            lines.UPPER,
            {
                "Upper material 1": mat(
                    "Upper material 1", "1.8", "0.08", "2.50", Unit.SQFT, validated_cost=D("4.36")
                ),
                "Lining": mat("Lining", "1.6", "0.05", "1.00", Unit.SQFT),
                "Laces": mat("Laces", "1", "0", "0", Unit.PAIR),
            },
        )
    )
    c = cost(make_quote(b))
    assert c.line("Upper material 1").difference == D("-0.50")
    assert c.line(lines.OVERHEAD).validated == D("1.214")
    assert c.line(lines.PROFIT).validated == D("1.12832")
    assert c.line(lines.OVERHEAD).quoted == D("1.264")  # quoted column untouched
    # 4.36 + 1.68 + 3.80 + 0.75 + 2.30 + 1.214 + 1.12832 + 0.30 + 0.10
    assert c.fob.validated == D("15.63232")


# --- incomplete FOB --------------------------------------------------------------------------


def test_missing_condition_makes_fob_incomplete_and_muted():
    c = cost(make_quote(conditions=make_conditions(validity_date=None, payment_terms=None)))
    assert not c.fob.is_final
    assert c.fob.missing_conditions == ["Validity date", "Payment terms"]
    assert c.fob.display() == "(16.23) incomplete: 2 condition(s) missing"
    assert codes(c).count(FlagCode.CONDITION_MISSING) == 2


def test_all_eight_conditions_are_required():
    assert len(lines.CONDITIONS) == 8
    from rfp_agent.models import QuoteConditions

    assert QuoteConditions().missing() == list(lines.CONDITIONS.values())


# --- the 12 comparison values ----------------------------------------------------------------


def test_twelve_comparison_values_come_from_validated_column():
    # Overrides make all 12 values distinct, so a swapped or misread field fails.
    #   Cutting validated 0.20; Inner box validated 0.61 -> packaging 0.76; mold validated 0.31.
    #   overhead 10% x (6.54 + 3.80 + 2.20 = 12.54) = 1.254
    #   profit   8% x (12.54 + 0.76 + 1.254 = 14.554) = 1.16432
    b = make_breakdown(
        labor=[
            LaborLine(
                name=n,
                minutes=Q(m),
                rate_per_minute=Q("0.05"),
                validated_cost=D("0.20") if n == "Cutting" else None,
            )
            for n, m in zip(lines.LABOR, ("6", "20", "15", "5"), strict=True)
        ],
        packaging=block(
            lines.PACKAGING,
            {
                "Inner box": mat("Inner box", "1", "0", "0.60", validated_cost=D("0.61")),
                "Master carton (amortized / pair)": mat(
                    "Master carton (amortized / pair)", "0.1", "0", "1.50"
                ),
            },
        ),
        mold=MoldLine(
            mold_cost=Q("3000"), amortization_volume=Q("10000"), validated_cost=D("0.31")
        ),
    )
    v = cost(make_quote(b)).values
    assert v.model_dump(exclude={"incomplete"}) == {
        "materials_upper": D("6.54"),
        "materials_bottom": D("3.80"),
        "packaging": D("0.76"),
        "labor_cutting": D("0.20"),
        "labor_stitching": D("1.00"),
        "labor_lasting": D("0.75"),
        "labor_finishing": D("0.25"),
        "overhead": D("1.254"),
        "profit": D("1.16432"),
        "mold": D("0.31"),
        "testing": D("0.10"),
        "commissions": D("0"),
    }
    assert v.incomplete == frozenset()
    # 6.54 + 3.80 + 0.76 + 0.20 + 1.00 + 0.75 + 0.25 + 1.254 + 1.16432 + 0.31 + 0.10
    assert v.total == D("16.12832")
