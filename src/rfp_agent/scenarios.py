"""Chunk 5: what-if scenarios. Each is a small function over the same inputs that returns the
changed comparison plus what moved. No model. Rules: DECISIONS.md "Checkpoint 4"."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from rfp_agent.compare import Row, compare_all
from rfp_agent.costing import Flag, cents, cost
from rfp_agent.landed import Config, DutyRate, Landed, Tariff, land
from rfp_agent.models import Quote, RfpEvent

ZERO = Decimal(0)


@dataclass
class Outcome:
    """One factory's result for one style: one or more entries (shipments or shares)."""

    factory_id: str
    entries: list[Landed]
    per_style: Decimal | None  # sum of entry pairs x entry landed per pair
    per_pair: Decimal | None  # blended: cents(per style / pairs)
    status: str  # ok | muted | withheld | on_time | on_time_with_air | cannot_make | infeasible
    flags: list[Flag] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    final: bool = True  # False = built on an incomplete quote: show muted, never as a clean number


@dataclass
class Scenario:
    name: str
    inputs: dict
    assumptions: list[str]
    before: dict[str, list[Outcome]]
    after: dict[str, list[Outcome]]
    moved: list[dict] = field(default_factory=list)
    cfg_after: Config | None = None  # tariff and FX scenarios: re-run the award on this


def _single(lnd: Landed) -> Outcome:
    status = "withheld" if lnd.landed_per_pair is None else "ok" if lnd.final else "muted"
    return Outcome(
        lnd.factory_id,
        [lnd],
        lnd.landed_per_style,
        lnd.landed_per_pair,
        status,
        list(lnd.flags),
        final=lnd.final,
    )


def _outcomes(table: dict[str, list[Row]]) -> dict[str, list[Outcome]]:
    return {sid: [_single(lnd) for _, _, lnd in rows] for sid, rows in table.items()}


def _combine(fid: str, entries: list[Landed], status: str | None = None) -> Outcome:
    pairs = sum(e.quantity_pairs for e in entries)
    flags = list({(f.code, f.detail): f for e in entries for f in e.flags}.values())
    final = all(e.final for e in entries)
    if any(e.landed_per_pair is None for e in entries):
        return Outcome(fid, entries, None, None, status or "withheld", flags, final=final)
    per_style = sum((e.landed_per_pair * e.quantity_pairs for e in entries), ZERO)
    return Outcome(
        fid,
        entries,
        per_style,
        cents(per_style / pairs),
        status or ("ok" if final else "muted"),
        flags,
        final=final,
    )


def rank(outcomes: list[Outcome]) -> dict[str, int]:
    """1 = cheapest landed per pair among factories with a number; muted ones are ranked too."""
    priced = sorted((o for o in outcomes if o.per_pair is not None), key=lambda o: o.per_pair)
    return {o.factory_id: i for i, o in enumerate(priced, 1)}


def diff(before: dict[str, list[Outcome]], after: dict[str, list[Outcome]]) -> list[dict]:
    out = []
    for sid, new in after.items():
        old = {o.factory_id: o for o in before.get(sid, [])}
        r0, r1 = rank(before.get(sid, [])), rank(new)
        for o in new:
            b = old.get(o.factory_id)
            pair = {
                "fob": (_fob(b), _fob(o)),
                "per_pair": (b.per_pair if b else None, o.per_pair),
                "per_style": (b.per_style if b else None, o.per_style),
                "cost_rank_all_quotes": (r0.get(o.factory_id), r1.get(o.factory_id)),
                "status": (_st(b) if b else None, _st(o)),
                "final": (b.final if b else None, o.final),
            }
            changed = {k: v for k, v in pair.items() if v[0] != v[1]}
            if changed:
                out.append({"style": sid, "factory": o.factory_id, **changed})
        w0 = min(r0, key=r0.get) if r0 else None
        w1 = min(r1, key=r1.get) if r1 else None
        if w0 != w1:  # cheapest landed, incomplete quotes included; the award ranks differently
            out.append({"style": sid, "cheapest": (w0, w1)})
    return out


def _pct(x: Decimal) -> str:
    return f"{(x * 100).normalize():f}%"


def _st(o: Outcome) -> str:
    """On time is the normal case, not a change; an incomplete quote stays muted."""
    if o.status == "on_time":
        return "ok" if o.final else "muted"
    return o.status


def _fob(o: Outcome | None) -> Decimal | None:
    if o is None or not o.entries or o.entries[0].rebased is None:
        return None
    return o.entries[0].rebased.fob_usd


@dataclass
class Inputs:
    event: RfpEvent
    quotes: list[Quote]
    cfg: Config
    hts: dict[str, DutyRate]

    def base(self) -> dict[str, list[Outcome]]:
        return _outcomes(compare_all(self.event, self.quotes, self.cfg, self.hts))

    def land_one(self, q: Quote, **kw) -> Landed:
        e = self.event
        pack = next(t for t in e.tech_packs if t.style_id == q.style_id)
        order = next(o for o in e.order if o.style_id == q.style_id)
        profile = next(f for f in e.factories if f.factory_id == q.factory_id)
        return land(q, cost(q, pack), order, profile, self.cfg, self.hts, e.decision_date, **kw)

    def quotes_for(self, style_id: str) -> list[Quote]:
        return [q for q in self.quotes if q.style_id == style_id]


# --- 1. tariff change ----------------------------------------------------------------------------


def tariff_change(
    inp: Inputs, country: str, points: Decimal, tariff_name: str | None = None
) -> Scenario:
    rows = [t for t in inp.cfg.tariff if t.country == country]
    named = [t for t in rows if t.name == tariff_name] if tariff_name else None
    pick = None
    if named:
        pick = named[0]
    elif rows and not tariff_name:
        sourced = [t for t in rows if t.rate is not None and t.effective_from <= inp.cfg.as_of]
        latest = max((t.effective_from for t in sourced), default=None)
        pick = next((t for t in sourced if t.effective_from == latest), None)
    elif tariff_name:
        raise ValueError(f"no tariff named {tariff_name!r} for {country}")
    tariffs = list(inp.cfg.tariff)
    if pick is None:
        new = Tariff(
            name=f"scenario: +{points} on {country}",
            country=country,
            kind="additive",
            rate=points,
            heading="scenario",
            effective_from=inp.cfg.as_of,
            applies_when="always",
            source="scenario input",
        )
        if points < 0:
            raise ValueError("a new tariff row cannot be negative")
        tariffs.append(new)
        what = f"new additive row at {_pct(points)}"
    else:
        if pick.rate is None:
            raise ValueError(f"{pick.name}: rate not sourced, cannot move it")
        if pick.rate + points < 0:
            raise ValueError(f"{pick.name} would go below zero ({pick.rate} + {points})")
        i = tariffs.index(pick)
        tariffs[i] = pick.model_copy(update={"rate": pick.rate + points})
        what = f"{pick.name}: {_pct(pick.rate)} -> {_pct(pick.rate + points)} ({pick.kind})"
    assumptions = [what]
    if pick is not None and pick.kind == "top_up_to":
        assumptions.append("top-up row: the target moves and nets against duty")
    if pick is not None and pick.hts8:
        assumptions.append("applies only to lines " + ", ".join(pick.hts8))
    if pick is not None and pick.applies_when == "not_usmca":
        assumptions.append("no effect on factories assumed USMCA-exempt")
    after_cfg = inp.cfg.model_copy(update={"tariff": tariffs})
    before = inp.base()
    after = _outcomes(compare_all(inp.event, inp.quotes, after_cfg, inp.hts))
    return Scenario(
        "tariff_change",
        {"country": country, "points": points, "tariff_name": tariff_name},
        assumptions,
        before,
        after,
        diff(before, after),
        after_cfg,
    )


# --- 5. exchange-rate move -----------------------------------------------------------------------


def fx_move(inp: Inputs, currency: str, pct: Decimal) -> Scenario:
    if not any(f.currency == currency for f in inp.cfg.fx):
        raise ValueError(f"no exchange rate for {currency} in config")
    if pct <= -1:
        raise ValueError("a currency cannot lose 100% or more")
    fx = [
        f.model_copy(update={"move": (1 + f.move) * (1 + pct) - 1}) if f.currency == currency else f
        for f in inp.cfg.fx
    ]
    before = inp.base()
    after_cfg = inp.cfg.model_copy(update={"fx": fx})
    after = _outcomes(compare_all(inp.event, inp.quotes, after_cfg, inp.hts))
    return Scenario(
        "fx_move",
        {"currency": currency, "pct": pct},
        [f"{currency} worth {pct:+} in USD; USD-quoted factories' own exposure is not modeled"],
        before,
        after,
        diff(before, after),
        after_cfg,
    )


# --- 4. volume change ----------------------------------------------------------------------------


def volume_change(inp: Inputs, style_id: str, new_quantity: int) -> Scenario:
    before = {style_id: inp.base()[style_id]}
    after = {
        style_id: [
            _single(inp.land_one(q, quantity=new_quantity)) for q in inp.quotes_for(style_id)
        ]
    }
    return Scenario(
        "volume_change",
        {"style_id": style_id, "new_quantity": new_quantity},
        [
            "re-based with each factory's MOQ tier table: an estimate, not a quoted price",
            "mold amortization per pair unchanged (it runs on its own volume)",
        ],
        before,
        after,
        diff(before, after),
    )


# --- 2. split award ------------------------------------------------------------------------------


def split_award(
    inp: Inputs,
    style_id: str,
    a: str,
    b: str,
    share_a: Decimal,
    capacity_share: Decimal = Decimal(1),
) -> Scenario:
    if not 0 < share_a < 1:
        raise ValueError("share_a must be between 0 and 1")
    if a == b:
        raise ValueError("a split needs two different factories")
    if capacity_share <= 0:
        raise ValueError("capacity_share must be positive")
    order = next(o for o in inp.event.order if o.style_id == style_id)
    pairs_a = int(order.quantity_pairs * share_a + Decimal("0.5"))
    shares = {a: pairs_a, b: order.quantity_pairs - pairs_a}
    quotes = {q.factory_id: q for q in inp.quotes_for(style_id)}
    missing = [fid for fid in (a, b) if fid not in quotes]
    if missing:
        raise ValueError(f"no quote for {style_id} from {', '.join(missing)}")
    caps = {f.factory_id: f.monthly_capacity_pairs for f in inp.event.factories}
    outcomes, feasible = [], True
    for fid, pairs in shares.items():
        lnd = inp.land_one(quotes[fid], quantity=pairs)
        o = _single(lnd)
        o.notes.append(f"{pairs:,} pairs as its own purchase order and entry")
        if pairs > caps[fid] * capacity_share:
            o.flags.append(
                Flag(
                    code="capacity_short",
                    detail=f"{pairs:,} pairs > {caps[fid] * capacity_share:,} a month",
                )
            )
        if any(f.code in ("moq_above_order", "capacity_short") for f in o.flags):
            feasible = False
            o.status = "infeasible"
        outcomes.append(o)
    total = (
        None
        if any(o.per_style is None for o in outcomes)
        else sum((o.per_style for o in outcomes), ZERO)
    )
    base = {o.factory_id: o for o in inp.base()[style_id]}
    moved = [
        {
            "style": style_id,
            "split": {fid: shares[fid] for fid in shares},
            "per_style": total,
            "per_pair": cents(total / order.quantity_pairs) if total is not None else None,
            "feasible": feasible,
            "vs_all": {
                fid: (
                    total - base[fid].per_style
                    if total is not None and base[fid].per_style is not None
                    else None
                )
                for fid in shares
            },
        }
    ]
    return Scenario(
        "split_award",
        {
            "style_id": style_id,
            "a": a,
            "b": b,
            "share_a": share_a,
            "capacity_share": capacity_share,
        },
        [
            "each share re-based with its factory's tier table: an estimate",
            f"capacity share {capacity_share} of monthly capacity (assumption); other "
            "styles are not netted out",
        ],
        {style_id: list(base.values())},
        {style_id: outcomes},
        moved,
    )


# --- 3. delivery pulled forward ------------------------------------------------------------------


def _made(t: int, start: int, qty: int, cap: Decimal) -> int:
    if t <= start:
        return 0
    return min(qty, int((cap * (t - start) / 30).to_integral_value(ROUND_FLOOR)))


def pull_forward(
    inp: Inputs, style_id: str, days_earlier: int, capacity_share: Decimal = Decimal(1)
) -> Scenario:
    if days_earlier <= 0:
        raise ValueError("days_earlier must be positive")
    if capacity_share <= 0:
        raise ValueError("capacity_share must be positive")
    order = next(o for o in inp.event.order if o.style_id == style_id)
    new_date = order.delivery_date - timedelta(days=days_earlier)
    decision = inp.event.decision_date
    window = (new_date - decision).days
    qty = order.quantity_pairs
    profiles = {f.factory_id: f for f in inp.event.factories}
    outcomes, air_used = [], set()
    for q in inp.quotes_for(style_id):
        prof = profiles[q.factory_id]
        lead = q.quoted_lead_time_days or prof.lead_time_days
        cap = prof.monthly_capacity_pairs * capacity_share
        prod_days = int((30 * qty / cap).to_integral_value(ROUND_CEILING))
        start = lead - prod_days
        default, air = inp.cfg.lane_for(q.factory_id), inp.cfg.lane_for(q.factory_id, "air")
        ocean = _made(window - default.transit_days, start, qty, cap)
        by_air = 0
        if air is not None and air.transit_days < default.transit_days:
            by_air = _made(window - air.transit_days, start, qty, cap) - ocean
        late = qty - ocean - by_air
        notes = [f"{ocean:,} by {default.mode}, {by_air:,} by air, {late:,} late"]
        flags = []
        if start < 0:
            flags.append(
                Flag(
                    code="capacity_short",
                    detail=f"needs {prod_days} production days, lead time is {lead}",
                )
            )
        if start < 0:
            base = inp.land_one(q, due=new_date)
            o = _single(base)
            o.status, o.flags = "infeasible", [*o.flags, *flags]
            o.notes = [f"needs {prod_days} production days at this capacity, lead time is {lead}"]
            outcomes.append(o)
            continue
        if late:
            fastest = min(t.transit_days for t in (default, air) if t is not None)
            earliest = decision + timedelta(days=lead + fastest)
            reason = (
                f"{late:,} pairs late even by air; earliest full arrival {earliest}, "
                f"{(earliest - new_date).days} days after {new_date}"
            )
            own = inp.land_one(q)  # keep the quote's own flags (MOQ, validity, faults)
            kept = [f for f in own.flags if f.code != "lead_time_misses_delivery"]
            o = Outcome(
                q.factory_id,
                [],
                None,
                None,
                "cannot_make",
                kept + flags,
                [*notes, reason],
                final=own.final,
            )
            outcomes.append(o)
            continue
        entries = []
        for pairs, mode in ((ocean, None), (by_air, "air")):
            if pairs:
                entries.append(
                    inp.land_one(q, quantity=pairs, price_pairs=qty, mode=mode, due=new_date)
                )
        if by_air:
            air_used.add(f"USD {air.freight_usd_per_pair}/pair, {air.transit_days} days")
        o = _combine(q.factory_id, entries, None)
        if o.per_pair is not None:
            o.status = "on_time_with_air" if by_air else "on_time"
        o.flags = [f for f in o.flags if f.code != "lead_time_misses_delivery"] + flags
        o.notes = notes
        outcomes.append(o)
    before = {style_id: inp.base()[style_id]}
    after = {style_id: outcomes}
    moved = diff(before, after)
    base = {o.factory_id: o for o in before[style_id]}
    for o in outcomes:
        b = base.get(o.factory_id)
        if o.status == "on_time_with_air" and b and b.per_style is not None:
            moved.append(
                {
                    "style": style_id,
                    "factory": o.factory_id,
                    "air_cost_per_style": o.per_style - b.per_style,
                    "air_cost_per_pair_over_order": cents((o.per_style - b.per_style) / qty),
                }
            )
    return Scenario(
        "pull_forward",
        {
            "style_id": style_id,
            "days_earlier": days_earlier,
            "new_date": new_date,
            "capacity_share": capacity_share,
        },
        [
            "lead time is the factory's promise and is not compressed",
            f"capacity share {capacity_share} of monthly capacity (assumption); other styles are "
            "not netted out",
            "air at the config's air lane ("
            + ("; ".join(sorted(air_used)) or "not used")
            + "): assumption",
            "both shipments keep the full order's price tier; entry fees per shipment",
        ],
        before,
        after,
        moved,
    )


# --- output ---------------------------------------------------------------------------------------


def _v(x) -> str:
    if isinstance(x, tuple):
        return " -> ".join(_v(v) for v in x)
    if isinstance(x, dict):
        return ", ".join(f"{k} {_v(v)}" for k, v in x.items())
    if isinstance(x, Decimal):
        return f"{x:,.2f}" if abs(x) >= 1 or x == 0 else str(x)
    return "—" if x is None else str(x)


def _mut(x, final: bool) -> str:
    return _v(x) if final or x is None else f"({_v(x)})"


def render_markdown(scenarios: list[Scenario]) -> str:
    """What moved, per scenario. (Parentheses) = built on an incomplete quote."""
    out = [
        "# Scenarios",
        "",
        "All amounts USD. Every scenario is an estimate on the stated "
        "assumptions; nothing here is a quoted price. Nothing was sent.",
        "",
    ]
    for sc in scenarios:
        out += [f"## {sc.name}: " + ", ".join(f"{k} {_v(v)}" for k, v in sc.inputs.items()), ""]
        out += [f"- Assumption: {a}" for a in sc.assumptions] + [""]
        for sid, outcomes in sc.after.items():
            touched = {m.get("factory") for m in sc.moved if m.get("style") == sid}
            if sc.name in ("pull_forward", "split_award", "volume_change"):
                touched = {o.factory_id for o in outcomes}
            rows = [o for o in outcomes if o.factory_id in touched]
            if not rows:
                continue
            was = {o.factory_id: o for o in sc.before.get(sid, [])}
            out += [
                f"### {sid}",
                "",
                "| Factory | Status | Landed/pair was | Landed/pair | Per style | Notes |",
                "|---|---|---|---|---|---|",
            ]
            for o in rows:
                b = was.get(o.factory_id)
                out.append(
                    f"| {o.factory_id} | {o.status} | {_mut(b.per_pair, b.final) if b else '—'} | "
                    f"{_mut(o.per_pair, o.final)} | {_mut(o.per_style, o.final)} | "
                    f"{'; '.join(o.notes)} |"
                )
            out.append("")
        out += (
            ["What moved:", ""]
            + ["- " + "; ".join(f"{k} {_v(v)}" for k, v in m.items()) for m in sc.moved]
            + [""]
        )
    return "\n".join(out)
