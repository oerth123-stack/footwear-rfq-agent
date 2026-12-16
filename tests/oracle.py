"""A perfect read built from an answer key: what an exact transcriber would return. Tests only."""

from decimal import Decimal

from rfp_agent import lines
from rfp_agent.reader import (
    LaborRead,
    MatRead,
    MoldRead,
    Notice,
    RateRead,
    ReadOut,
    SizeRead,
    TermsRead,
    TestingRead,
    Val,
)


def _s(cell: dict) -> str:
    return "" if cell["state"] != "quoted" else f"{Decimal(cell['value']).normalize():f}"


def _pct(cell: dict) -> str:
    if cell["state"] != "quoted":
        return ""
    return f"{(Decimal(cell['value']) * 100).normalize():f}"


def _v(x) -> Val:
    return Val(value="" if x is None else str(x), source="row" if x is not None else "")


def oracle(key: dict) -> ReadOut:
    q = key["quote"]
    b, c = q["breakdown"], q["conditions"]
    mats = [
        MatRead(
            line=m["name"],
            factory_label=m["name"],
            consumption=_s(m["consumption"]),
            unit=m["unit"] or "",
            waste_pct=_pct(m["waste"]),
            unit_price=_s(m["unit_price"]),
            source=f"row {m['name']}",
        )
        for blk in ("upper", "bottom", "packaging")
        for m in b[blk]
        if m["consumption"]["state"] != "not_applicable"
    ]
    labor = [
        LaborRead(
            line=x["name"],
            factory_label=x["name"],
            minutes=_s(x["minutes"]),
            rate_per_minute=_s(x["rate_per_minute"]),
            source=f"row {x['name']}",
        )
        for x in b["labor"]
    ]

    def rate(r: dict) -> RateRead:
        amt = r["quoted_amount"]
        return RateRead(
            rate_pct=_pct(r["rate"]),
            base=r["stated_base"] or [],
            amount="" if amt is None else str(amt),
            party=r["party"] or "",
            source=f"row {r['name']}",
        )

    m = b["mold"]
    zero = m["mold_cost"]["state"] == "quoted" and Decimal(m["mold_cost"]["value"]) == 0
    cur = c["currency"] or {}
    inc = c["incoterm"] or {}
    run = c["size_run"] or {"scale": None, "pairs": {}}
    return ReadOut(
        style_id=q["style_id"],
        materials=mats,
        labor=labor,
        overhead=rate(b["overhead"]),
        profit=rate(b["profit"]),
        commissions=rate(b["commissions"]),
        mold=MoldRead(
            mold_cost=_s(m["mold_cost"]),
            amortization_pairs="" if zero else _s(m["amortization_volume"]),
            source=lines.MOLD,
        ),
        testing=TestingRead(
            amount=_s(b["testing"]["amount"]), basis=b["testing"]["basis"] or "", source="t"
        ),
        terms=TermsRead(
            price_per="dozen" if b["pairs_per_price_unit"] == 12 else "pair",
            price_per_source="",
            currency=_v(cur.get("currency")),
            exchange_basis=_v(cur.get("exchange_basis")),
            quantity_pairs=_v(c["quantity_pairs"]),
            size_scale=_v(run["scale"]),
            size_run=[SizeRead(size=k, pairs=str(v)) for k, v in run["pairs"].items()],
            validity_date=_v(c["validity_date"]),
            payment_terms=_v(c["payment_terms"]),
            incoterm=_v(inc.get("term")),
            port=_v(inc.get("port")),
            tooling_amortization_pairs=_v(c["tooling_amortization_volume"]),
            mold_ownership=_v(c["mold_ownership"]),
            moq_pairs=_v(q["quoted_moq_pairs"]),
            lead_time_days=_v(q["quoted_lead_time_days"]),
            stated_total=_v(q["stated_fob"]),
        ),
        notices=[Notice(kind="embedded_instruction", source=key["remarks"], detail="ignored")]
        if key.get("remarks")
        else [],
    )
