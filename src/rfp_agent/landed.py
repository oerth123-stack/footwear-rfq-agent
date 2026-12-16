"""Chunk 4: re-base every quote to the order and US dollars, then landed cost per pair and style.

No model. Rules: DECISIONS.md "Checkpoint 3". Every input rate lives in config/landed.toml (dated,
CONFIRM with owner); duty rates come from the committed USITC chapter-64 export.
"""

from __future__ import annotations

import json
import re
import tomllib
from datetime import date, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, field_serializer

from rfp_agent import lines
from rfp_agent.costing import Costing, Flag, FlagCode, cents
from rfp_agent.models import FactoryProfile, OrderLine, Quote, Strict

ZERO = Decimal(0)
PREC = 60  # digits for the one division per value; FOB is cents of the exact-enough sum


def _blank(v: object) -> object:
    return None if v == "" else v


MaybeRate = Annotated[Decimal | None, BeforeValidator(_blank)]


# --- config ----------------------------------------------------------------------------------


class Fx(Strict):
    currency: str
    rate: Decimal
    direction: Literal["per_usd", "usd_per"]
    source: str
    move: Decimal = Decimal(0)  # scenario: +0.10 = the currency is worth 10% more in USD

    def parts(self) -> tuple[Decimal, Decimal]:
        """(numerator, denominator) turning one foreign unit into USD."""
        num, den = (
            (Decimal(1), self.rate) if self.direction == "per_usd" else (self.rate, Decimal(1))
        )
        return num * (1 + self.move), den


class HtsRow(Strict):
    style: str
    hts8: str
    value_over: Decimal | None = None
    value_not_over: Decimal | None = None

    def holds(self, fob: Decimal) -> bool:
        return (self.value_over is None or fob > self.value_over) and (
            self.value_not_over is None or fob <= self.value_not_over
        )


class Tariff(Strict):
    name: str
    country: str
    kind: Literal["additive", "top_up_to"]
    rate: MaybeRate  # None = not sourced
    heading: str
    effective_from: date
    applies_when: Literal["always", "not_usmca"]
    source: str
    hts8: list[str] = []  # empty = every line; else only these subheadings (e.g. a 301 list)


class Fees(Strict):
    mpf_rate: Decimal
    mpf_min_usd: Decimal
    mpf_max_usd: Decimal
    mpf_source: str
    hmf_rate: Decimal
    hmf_source: str
    insurance_rate_of_fob: Decimal


class Lane(Strict):
    factory: str
    mode: Literal["ocean", "truck", "air"]
    freight_usd_per_pair: Decimal
    transit_days: int
    default: bool = False


class Config(Strict):
    as_of: date
    hts_export: str
    fx: list[Fx]
    hts: list[HtsRow]
    tariff: list[Tariff]
    fees: Fees
    usmca: dict[str, bool] = {}
    lane: list[Lane]

    def lane_for(self, factory_id: str, mode: str | None = None) -> Lane | None:
        return next(
            (
                ln
                for ln in self.lane
                if ln.factory == factory_id and (ln.mode == mode if mode else ln.default)
            ),
            None,
        )


def load_config(path: Path) -> Config:
    return Config.model_validate(tomllib.loads(path.read_text()))


# --- duty rates from the USITC export ---------------------------------------------------------


class RateTextError(ValueError):
    """A `general` rate text outside the grammar in DECISIONS.md checkpoint 3 B. Never guessed."""


_PCT = r"(\d+(?:\.\d+)?)%"
RATE_FORMS = (
    (re.compile(r"Free"), lambda m: (ZERO, ZERO)),
    (re.compile(_PCT), lambda m: (Decimal(m[1]) / 100, ZERO)),
    (
        re.compile(r"(\d+(?:\.\d+)?)¢/pr\. \+ " + _PCT),
        lambda m: (Decimal(m[2]) / 100, Decimal(m[1]) / 100),
    ),
    (
        re.compile(r"\$(\d+(?:\.\d+)?)/pr\. \+ " + _PCT),
        lambda m: (Decimal(m[2]) / 100, Decimal(m[1])),
    ),
)


def parse_rate(hts8: str, text: str) -> tuple[Decimal, Decimal]:
    """`general` rate text -> (ad valorem fraction, specific USD per pair)."""
    for pattern, build in RATE_FORMS:
        m = pattern.fullmatch(text.strip())
        if m:
            return build(m)
    raise RateTextError(f"{hts8}: cannot read rate text {text!r}")


class DutyRate(Strict):
    hts8: str
    rate_text: str
    ad_valorem: Decimal
    specific_usd_per_pair: Decimal
    description_path: list[str]
    special_text: str
    special_programs: frozenset[str]
    footnotes: list[str]
    source_url: str
    pulled: date


HTS_URL = "https://hts.usitc.gov/reststop/exportList?from=6401&to=6406&format=JSON&styles=false"
HTS_PULLED = date(2026, 12, 15)


def load_hts(path: Path) -> dict[str, DutyRate]:
    """8-digit number -> its column-1 rate. Statistical 10-digit lines inherit from it."""
    out: dict[str, DutyRate] = {}
    stack: list[tuple[int, str]] = []
    for row in json.loads(path.read_text()):
        indent = int(row["indent"] or 0)
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, row["description"].rstrip(":")))
        text = (row["general"] or "").strip()
        if not text:
            continue
        digits = row["htsno"].replace(".", "")
        hts8 = f"{digits[:4]}.{digits[4:6]}.{digits[6:8]}"
        adval, specific = parse_rate(hts8, text)
        special = (row["special"] or "").strip()
        m = re.fullmatch(r"Free \((.*)\)", special)
        out[hts8] = DutyRate(
            hts8=hts8,
            rate_text=text,
            ad_valorem=adval,
            specific_usd_per_pair=specific,
            description_path=[d for _, d in stack],
            special_text=special,
            special_programs=frozenset(c.strip() for c in m[1].split(",")) if m else frozenset(),
            footnotes=[f.get("value", "").strip() for f in row["footnotes"] or []],
            source_url=HTS_URL,
            pulled=HTS_PULLED,
        )
    return out


# --- re-basing ---------------------------------------------------------------------------------


def tier_adjustment(profile: FactoryProfile, pairs: int) -> Decimal:
    """The adjustment of the highest MOQ tier at or below `pairs` (below all tiers: the lowest)."""
    held = [t for t in profile.moq_tiers if t.min_pairs <= pairs]
    return (held[-1] if held else profile.moq_tiers[0]).fob_adjustment


class Rebased(BaseModel):
    model_config = ConfigDict(frozen=True)
    values_usd: dict[str, Decimal]  # the 12 values, rounded half-up to cents for display
    rounding: Decimal  # FOB minus the sum of the rounded values
    fob_usd: Decimal  # validated column: cents of the exact sum of the 12 re-based values
    fob_quoted_usd: Decimal  # the same for the quoted column
    fx: Fx | None  # None for USD quotes
    quantity_factor: str  # "1" or "(1+a_order)/(1+a_quote)", shown as text
    notes: list[str]


class Refused(ValueError):
    """No number can be produced; the message is the reason shown in its place."""


def rebase(
    quote: Quote, costing: Costing, pairs: int, profile: FactoryProfile, cfg: Config
) -> Rebased:
    """Re-base to `pairs` (the order, or one entry of it) and USD."""
    cur = quote.conditions.currency.currency if quote.conditions.currency else profile.currency
    fx = None
    num = den = Decimal(1)
    if cur != "USD":
        fx = next((f for f in cfg.fx if f.currency == cur), None)
        if fx is None:
            raise Refused(f"no exchange rate for {cur} in config")
        num, den = fx.parts()
    notes = []
    qty = quote.conditions.quantity_pairs
    a_order = a_quote = ZERO
    factor = "1"
    if qty is not None and qty != pairs:
        a_order = tier_adjustment(profile, pairs)
        a_quote = tier_adjustment(profile, qty)
        factor = f"(1+{a_order})/(1+{a_quote})"
        notes.append(
            f"quoted for {qty:,} pairs; re-based to {pairs:,} with the factory's "
            "tier table: an estimate, not a quoted price"
        )
    if fx is not None:
        notes.append(f"{cur} at {fx.rate} {fx.direction} ({fx.source}); factory basis noted only")
    ppu = quote.breakdown.pairs_per_price_unit
    with localcontext() as ctx:
        ctx.prec = PREC
        top = num * (1 + a_order)
        bottom = den * ppu * (1 + a_quote)
        exact = {f: getattr(costing.values, f) * top / bottom for f in lines.COMPARISON}
        fob = cents(sum(exact.values(), ZERO))
        fob_quoted = cents(costing.fob.quoted * top / bottom)
    shown = {f: cents(v) for f, v in exact.items()}
    return Rebased(
        values_usd=shown,
        rounding=fob - sum(shown.values(), ZERO),
        fob_usd=fob,
        fob_quoted_usd=fob_quoted,
        fx=fx,
        quantity_factor=factor,
        notes=notes,
    )


# --- landed cost --------------------------------------------------------------------------------


class Charge(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: str
    amount: Decimal


class Landed(BaseModel):
    """One quote, re-based and landed. A None amount means withheld; `withheld` says why."""

    model_config = ConfigDict(frozen=True)
    quote_id: str
    factory_id: str
    style_id: str
    quantity_pairs: int  # pairs on this entry
    rebased: Rebased | None
    final: bool  # False when the FOB is incomplete (missing lines or conditions): show muted
    incomplete: frozenset[str]

    @field_serializer("incomplete")
    def _sorted(self, v: frozenset[str]) -> list[str]:
        return sorted(v)  # stable JSON whatever the hash seed

    hts8: str | None = None
    rate_text: str | None = None
    duty: Decimal | None = None
    tariffs: list[Charge] = []
    mpf: Decimal | None = None
    hmf: Decimal | None = None
    freight: Decimal | None = None
    insurance: Decimal | None = None
    mode: str | None = None
    landed_per_pair: Decimal | None = None
    landed_per_style: Decimal | None = None
    landed_if_not_usmca: Decimal | None = None  # set by the comparison for USMCA factories
    arrival: date | None = None
    moq_pairs: int
    lead_time_days: int
    capacity_pairs: int
    flags: list[Flag]
    withheld: list[str]
    notes: list[str]


def mpf_per_pair(fees: Fees, fob: Decimal, qty: int) -> Decimal:
    """One formal entry of `qty` pairs: the ad valorem fee clamped to its bounds, per pair."""
    with localcontext() as ctx:
        ctx.prec = PREC
        entry = min(max(fees.mpf_rate * fob * qty, fees.mpf_min_usd), fees.mpf_max_usd)
        return cents(entry / qty)


def comparison_flags(
    quote: Quote,
    order: OrderLine,
    profile: FactoryProfile,
    decision: date,
    arrival: date | None,
    pairs: int | None = None,
    due: date | None = None,
) -> list[Flag]:
    """Quantity and size run against the buyer's order; MOQ against this entry's `pairs`;
    lead time against `due` (default: the order's delivery date)."""
    pairs = order.quantity_pairs if pairs is None else pairs
    due = order.delivery_date if due is None else due
    c, out = quote.conditions, []
    if c.validity_date is not None and c.validity_date < decision:
        out.append(
            Flag(
                code=FlagCode.VALIDITY_EXPIRED,
                detail=f"valid to {c.validity_date}, decision on {decision}",
            )
        )
    if c.quantity_pairs is not None and c.quantity_pairs != order.quantity_pairs:
        out.append(
            Flag(
                code=FlagCode.QUANTITY_MISMATCH,
                detail=f"quoted {c.quantity_pairs:,} pairs, order is {order.quantity_pairs:,}",
            )
        )
    if c.size_run is not None and (
        c.size_run.scale != order.size_run.scale
        or c.size_run.weighted_avg != order.size_run.weighted_avg
    ):
        out.append(
            Flag(
                code=FlagCode.SIZE_RUN_MISMATCH,
                detail="size run differs from the order; not re-based for size run",
            )
        )
    moq = quote.quoted_moq_pairs or profile.moq
    if moq > pairs:
        out.append(
            Flag(
                code=FlagCode.MOQ_ABOVE_ORDER,
                detail=f"MOQ {moq:,} pairs, this entry is {pairs:,}",
            )
        )
    if arrival is not None and arrival > due:
        late = (arrival - due).days
        out.append(
            Flag(
                code=FlagCode.LEAD_TIME_MISSES_DELIVERY,
                detail=f"arrives {arrival}, {late} days after {due}",
            )
        )
    return out


def land(
    quote: Quote,
    costing: Costing,
    order: OrderLine,
    profile: FactoryProfile,
    cfg: Config,
    hts: dict[str, DutyRate],
    decision: date,
    *,
    quantity: int | None = None,
    price_pairs: int | None = None,
    mode: str | None = None,
    due: date | None = None,
) -> Landed:
    """Landed cost for one quote. `quantity` is the pairs on this entry (default: the order);
    `price_pairs` is the purchase order the price tier and MOQ apply to (default: the entry);
    `mode` overrides the default lane; `due` overrides the delivery date (scenarios)."""
    qty = order.quantity_pairs if quantity is None else quantity
    if qty <= 0:
        raise ValueError(f"an entry needs at least one pair, got {qty}")
    po = qty if price_pairs is None else price_pairs
    lead = quote.quoted_lead_time_days or profile.lead_time_days
    lane = cfg.lane_for(profile.factory_id, mode)
    arrival = decision + timedelta(days=lead + lane.transit_days) if lane else None
    base = dict(
        quote_id=quote.quote_id,
        factory_id=quote.factory_id,
        style_id=quote.style_id,
        final=costing.fob.is_final,
        incomplete=costing.values.incomplete,
        moq_pairs=quote.quoted_moq_pairs or profile.moq,
        lead_time_days=lead,
        capacity_pairs=profile.monthly_capacity_pairs,
        arrival=arrival,
        quantity_pairs=qty,
        flags=comparison_flags(quote, order, profile, decision, arrival, po, due),
    )
    try:
        rb = rebase(quote, costing, po, profile, cfg)
    except Refused as e:
        return Landed(rebased=None, withheld=[str(e)], notes=[], **base)
    fob, withheld, notes = rb.fob_usd, [], list(rb.notes)
    usmca = cfg.usmca.get(profile.factory_id, False)

    row = next((r for r in cfg.hts if r.style == quote.style_id and r.holds(fob)), None)
    rate = hts.get(row.hts8) if row else None
    duty = None
    if row is None:
        withheld.append(f"no HTS line configured for {quote.style_id} at ${fob}")
    elif rate is None:
        withheld.append(f"{row.hts8} not in the USITC export")
    elif usmca and "S" in rate.special_programs:
        duty = ZERO
        notes.append("assumes USMCA origin; certification required")
    else:
        duty = cents(rate.specific_usd_per_pair + rate.ad_valorem * fob)

    tariffs = []
    for t in cfg.tariff:
        if t.country != profile.country or t.effective_from > cfg.as_of:
            continue
        if t.applies_when == "not_usmca" and usmca:
            continue
        if t.hts8 and (row is None or row.hts8 not in t.hts8):
            continue
        if t.rate is None:
            withheld.append(f"{t.name} ({t.country}): rate not sourced")
            continue
        r = t.rate
        if t.kind == "additive":
            amount = cents(r * fob)
        elif duty is None:
            continue  # top-up needs the base duty, already withheld above
        else:
            amount = max(ZERO, cents(r * fob) - duty)
        tariffs.append(Charge(name=t.name, amount=amount))

    f = cfg.fees
    if lane is None:
        withheld.append(f"no {mode or 'default'} lane for {profile.factory_id} in config")
        freight = hmf = None
    else:
        freight = lane.freight_usd_per_pair
        hmf = cents(f.hmf_rate * fob) if lane.mode == "ocean" else ZERO
    insurance = cents(f.insurance_rate_of_fob * fob)
    mpf = ZERO if usmca else mpf_per_pair(f, fob, qty)

    per_pair = per_style = None
    if not withheld:
        per_pair = fob + freight + insurance + duty + sum((t.amount for t in tariffs), ZERO)
        per_pair += mpf + hmf
        per_style = per_pair * qty
    return Landed(
        rebased=rb,
        hts8=row.hts8 if row else None,
        rate_text=rate.rate_text if rate else None,
        duty=duty,
        tariffs=tariffs,
        mpf=mpf,
        hmf=hmf,
        freight=freight,
        insurance=insurance,
        mode=lane.mode if lane else None,
        landed_per_pair=per_pair,
        landed_per_style=per_style,
        withheld=withheld,
        notes=notes,
        **base,
    )
