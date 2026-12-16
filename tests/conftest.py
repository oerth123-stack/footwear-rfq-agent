"""A hand-built quote whose every number is worked out on paper in tests/test_costing.py."""

from datetime import date

from rfp_agent import lines
from rfp_agent.models import (
    Cell,
    Component,
    CostBreakdown,
    CurrencyBasis,
    Incoterm,
    LaborLine,
    MaterialLine,
    MoldLine,
    Quote,
    QuoteConditions,
    RateLine,
    SizeRun,
    TestingLine,
    Unit,
)

Q, NQ, NA = Cell.q, Cell.nq, Cell.na
C = Component


def mat(name, consumption, waste, price, unit=Unit.PIECE, **kw):
    return MaterialLine(
        name=name, unit=unit, consumption=Q(consumption), waste=Q(waste), unit_price=Q(price), **kw
    )


def na_mat(name):
    return MaterialLine(name=name, consumption=NA(), waste=NA(), unit_price=NA())


def block(names, given):
    return [given.get(n) or na_mat(n) for n in names]


def make_breakdown(**override) -> CostBreakdown:
    upper = {
        "Upper material 1": mat("Upper material 1", "1.8", "0.08", "2.50", Unit.SQFT),
        "Lining": mat("Lining", "1.6", "0.05", "1.00", Unit.SQFT),
        "Laces": mat("Laces", "1", "0", "0", Unit.PAIR),  # a real quoted zero
    }
    bottom = {
        "Outsole": mat("Outsole", "1", "0.02", "3.00", Unit.PAIR),
        "Insole board": mat("Insole board", "0.5", "0.10", "0.80", Unit.SQFT),
        "Adhesives / primers": mat("Adhesives / primers", "30", "0", "0.01", Unit.GRAM),
    }
    packaging = {
        "Inner box": mat("Inner box", "1", "0", "0.60"),
        "Master carton (amortized / pair)": mat(
            "Master carton (amortized / pair)", "0.1", "0", "1.50"
        ),
    }
    labor_minutes = dict(zip(lines.LABOR, ("6", "20", "15", "5"), strict=True))
    fields = dict(
        upper=block(lines.UPPER, upper),
        bottom=block(lines.BOTTOM, bottom),
        packaging=block(lines.PACKAGING, packaging),
        labor=[
            LaborLine(name=n, minutes=Q(m), rate_per_minute=Q("0.05"))
            for n, m in labor_minutes.items()
        ],
        overhead=RateLine(
            name=lines.OVERHEAD,
            rate=Q("0.10"),
            stated_base=frozenset({C.UPPER, C.BOTTOM, C.LABOR}),
        ),
        profit=RateLine(
            name=lines.PROFIT,
            rate=Q("0.08"),
            stated_base=frozenset({C.UPPER, C.BOTTOM, C.PACKAGING, C.LABOR, C.OVERHEAD}),
        ),
        mold=MoldLine(mold_cost=Q("3000"), amortization_volume=Q("10000")),
        testing=TestingLine(amount=Q("0.10"), basis="per test plan"),
        commissions=RateLine(name=lines.COMMISSIONS, rate=NA()),
    )
    fields.update(override)
    return CostBreakdown(**fields)


def make_conditions(**override) -> QuoteConditions:
    fields = dict(
        currency=CurrencyBasis(currency="USD", exchange_basis="quoted in USD"),
        quantity_pairs=1200,
        size_run=SizeRun(scale="US women", pairs={6: 200, 7: 400, 8: 400, 9: 200}),
        validity_date=date(2027, 3, 31),
        payment_terms="30% deposit, 70% against B/L copy",
        incoterm=Incoterm(term="FOB", port="Ho Chi Minh City"),
        tooling_amortization_volume=10000,
        mold_ownership="buyer owns molds once amortized, confirmed in writing",
    )
    fields.update(override)
    return QuoteConditions(**fields)


def make_quote(breakdown=None, conditions=None) -> Quote:
    return Quote(
        quote_id="Q-TEST",
        factory_id="F-TEST",
        style_id="S-TEST",
        received=date(2027, 1, 10),
        conditions=conditions or make_conditions(),
        breakdown=breakdown or make_breakdown(),
    )
