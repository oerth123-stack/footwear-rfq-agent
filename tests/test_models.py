from datetime import date
from decimal import Decimal as D

import pytest
from conftest import make_breakdown, make_quote
from pydantic import ValidationError

from rfp_agent.costing import cost
from rfp_agent.models import (
    FactoryProfile,
    FactoryStatus,
    MoqTier,
    OrderLine,
    Quote,
    RfpEvent,
    SizeRun,
    TechPack,
)

RUN = SizeRun(scale="US women", pairs={D("6"): 1, D("6.5"): 1, D("8"): 2})


def factory(fid="F1", tiers=((600, "0.08"), (1200, "0"))):
    return FactoryProfile(
        factory_id=fid,
        name="Invented Shoes",
        country="VN",
        origin_port="Ho Chi Minh City",
        currency="USD",
        labor_rate_per_minute=D("0.05"),
        moq_tiers=[MoqTier(min_pairs=m, fob_adjustment=D(a)) for m, a in tiers],
        monthly_capacity_pairs=20000,
        lead_time_days=75,
        new_factory=False,
    )


def pack(sid="S1"):
    return TechPack(
        style_id=sid,
        name="Test sneaker",
        gender="women",
        construction="cemented",
        upper="leather",
        lining="textile",
        bottom="rubber cupsole",
        size_scale="US women",
        sizes=[D(6), D(7)],
        colorways=["white"],
        hts_number="6403.99.60",
    )


def test_size_run_weighted_average():
    # (6 + 6.5 + 8 + 8) / 4 = 7.125
    assert RUN.total == 4 and RUN.weighted_avg == D("7.125")


def test_order_quantity_must_match_size_run():
    with pytest.raises(ValidationError):
        OrderLine(style_id="S1", quantity_pairs=5, size_run=RUN, delivery_date=date(2027, 6, 1))


def test_moq_is_lowest_tier_and_tiers_must_rise():
    assert factory().moq == 600
    with pytest.raises(ValidationError):
        factory(tiers=((1200, "0"), (600, "0.08")))


def test_rfp_event_defaults_status_and_rejects_unknown_factory():
    order = [
        OrderLine(style_id="S1", quantity_pairs=4, size_run=RUN, delivery_date=date(2027, 6, 1))
    ]
    kw = dict(
        rfp_id="R1",
        title="t",
        issued=date(2027, 1, 4),
        reply_deadline=date(2027, 1, 25),
        decision_date=date(2027, 2, 1),
        tech_packs=[pack()],
        order=order,
        factories=[factory()],
    )
    assert RfpEvent(**kw).status == {"F1": FactoryStatus.NOT_STARTED}
    with pytest.raises(ValidationError):
        RfpEvent(**kw, status={"F9": FactoryStatus.REPLIED})
    with pytest.raises(ValidationError):
        RfpEvent(**{**kw, "tech_packs": [pack(), pack("S2")]})  # no order line for S2


def test_per_dozen_flag_only_accepts_1_or_12():
    assert make_breakdown(pairs_per_price_unit=12).pairs_per_price_unit == 12
    with pytest.raises(ValidationError):
        make_breakdown(pairs_per_price_unit=6)


def test_quote_json_round_trip_keeps_cell_states_and_totals():
    q = make_quote()
    back = Quote.model_validate_json(q.model_dump_json())
    assert back == q
    assert cost(back).fob.quoted == D("16.22632")
