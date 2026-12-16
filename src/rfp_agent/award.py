"""Chunk 6: award recommendation and the recorded award. Rules: DECISIONS.md "Chunk 6 design".

The tool recommends; a named person decides. Every number here comes from code, and every
reason is a template filled with those numbers."""

from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from rfp_agent.compare import Row, all_flags
from rfp_agent.costing import Flag
from rfp_agent.models import RfpEvent

FIT_CODES = {"moq_above_order", "lead_time_misses_delivery", "capacity_short"}
WARN_ONLY = {"embedded_instruction"}  # flagged beside the quote, never a fault (DECISIONS chunk 6)
D100 = Decimal(100)


def q2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), ROUND_HALF_UP)


def clamp(x: Decimal) -> Decimal:
    return min(D100, max(Decimal(0), x))


@dataclass(frozen=True)
class AwardConfig:
    weights: dict[str, Decimal]
    scales: dict[str, Decimal]
    blocking: frozenset[str]
    flags: dict[str, Decimal]


def load_award_config(path: Path) -> AwardConfig:
    raw = tomllib.loads(path.read_text())
    weights = {k: Decimal(str(v)) for k, v in raw["weights"].items()}
    if sum(weights.values()) != 100:
        raise ValueError(f"award weights must sum to 100, got {sum(weights.values())}")
    return AwardConfig(
        weights,
        {k: Decimal(str(v)) for k, v in raw["scales"].items()},
        frozenset(raw["blocking"]["codes"]),
        {k: Decimal(str(v)) for k, v in raw["flags"].items()},
    )


@dataclass
class Scored:
    factory_id: str
    name: str
    landed: Decimal | None
    per_style: Decimal | None
    score: Decimal | None = None
    parts: dict[str, Decimal] = field(default_factory=dict)
    blocked: list[str] = field(default_factory=list)  # reasons
    flags: list[Flag] = field(default_factory=list)
    numbers: dict = field(default_factory=dict)  # inputs the reasons quote


@dataclass
class StyleRec:
    style_id: str
    quantity: int
    due: str
    winner: str | None
    ranked: list[Scored]
    blocked: list[Scored]
    reasons: list[str]


def _blockers(row: Row, cfg: AwardConfig) -> list[str]:
    _, c, lnd = row
    out = []
    if lnd.landed_per_pair is None:
        out.append("withheld: " + "; ".join(lnd.withheld))
    if not lnd.final:
        out.append("incomplete")
    out += sorted({f.code.value for f in all_flags(c, lnd) if f.code in cfg.blocking})
    return out


def score_style(event: RfpEvent, sid: str, rows: list[Row], cfg: AwardConfig) -> StyleRec:
    order = next(o for o in event.order if o.style_id == sid)
    names = {f.factory_id: f.name for f in event.factories}
    new = {f.factory_id for f in event.factories if f.new_factory}
    qty, s, w = order.quantity_pairs, cfg.scales, cfg.weights
    ranked, blocked = [], []
    eligible = [r for r in rows if not _blockers(r, cfg)]
    best = min((r[2].landed_per_pair for r in eligible), default=None)
    for row in rows:
        q, c, lnd = row
        sc = Scored(q.factory_id, names[q.factory_id], lnd.landed_per_pair, lnd.landed_per_style)
        sc.flags = list(all_flags(c, lnd))
        if q.factory_id in new:
            sc.flags.append(Flag(code="new_factory", detail="the buyer has not worked with it"))
        if lnd.landed_if_not_usmca is not None:
            sc.flags.append(
                Flag(
                    code="usmca_assumed",
                    detail=(
                        f"landed {lnd.landed_per_pair} assumes USMCA origin; "
                        f"{lnd.landed_if_not_usmca} without"
                    ),
                )
            )
        use = Decimal(qty) / lnd.capacity_pairs
        if use >= cfg.flags["capacity_use_warn"]:
            sc.flags.append(
                Flag(code="capacity_use_high", detail=f"{q2(use * 100)}% of one month's capacity")
            )
        sc.blocked = _blockers(row, cfg)
        if sc.blocked:
            blocked.append(sc)
            continue
        premium = q2((lnd.landed_per_pair - best) / best * 100)
        buffer = (order.delivery_date - lnd.arrival).days
        faults = {f.code.value for f in all_flags(c, lnd)} - FIT_CODES - WARN_ONLY
        sc.parts = {
            "landed_cost": D100 - s["cost_points_per_pct"] * premium,
            "delivery_fit": q2(clamp(D100 * buffer / s["full_buffer_days"])),
            "moq_fit": q2(
                clamp(D100 * (Decimal(qty) / lnd.moq_pairs - 1) / (s["moq_full_multiple"] - 1))
            ),
            "capacity_headroom": q2(clamp(D100 * (1 - use))),
            "quote_completeness": clamp(D100 - s["fault_points"] * len(faults)),
        }
        sc.score = q2(max(Decimal(0), sum(w[k] * v / 100 for k, v in sc.parts.items())))
        sc.numbers = {
            "premium_pct": premium,
            "buffer_days": buffer,
            "arrival": lnd.arrival,
            "moq": lnd.moq_pairs,
            "cap": lnd.capacity_pairs,
            "use_pct": q2(use * 100),
            "faults": sorted(faults),
            "moq_multiple": q2(Decimal(qty) / lnd.moq_pairs),
            "estimate": "quantity_mismatch" in faults,
        }
        ranked.append(sc)
    ranked.sort(key=lambda x: (-x.score, x.landed, x.factory_id))
    blocked.sort(key=lambda x: (x.landed is None, x.landed or 0, x.factory_id))
    if ranked:  # stored, so a memo quoting these deltas can be checked against the JSON
        top = ranked[0].landed
        for sc in [*ranked[1:], *blocked]:
            if sc.landed is not None:
                sc.numbers["vs_winner_per_pair"] = sc.landed - top
                sc.numbers["vs_winner_per_order"] = (sc.landed - top) * qty
    rec = StyleRec(
        sid,
        qty,
        str(order.delivery_date),
        ranked[0].factory_id if ranked else None,
        ranked,
        blocked,
        [],
    )
    if len(ranked) > 1 and ranked[0].score - ranked[1].score < cfg.flags["close_call_points"]:
        ranked[0].flags.append(
            Flag(
                code="close_call",
                detail=(f"{ranked[1].name} is {ranked[0].score - ranked[1].score} points behind"),
            )
        )
    return rec


def recommend(event: RfpEvent, table: dict[str, list[Row]], cfg: AwardConfig) -> list[StyleRec]:
    recs = [score_style(event, sid, rows, cfg) for sid, rows in table.items()]
    caps = {f.factory_id: f.monthly_capacity_pairs for f in event.factories}
    wins: dict[str, list[StyleRec]] = {}
    for r in recs:
        if r.winner:
            wins.setdefault(r.winner, []).append(r)
    for fid, won in wins.items():
        pairs = sum(r.quantity for r in won)
        share = Decimal(pairs) / caps[fid]
        if share >= cfg.flags["concentration_warn"] or (
            Decimal(len(won)) / len(recs) > cfg.flags["style_share_warn"]
        ):
            detail = (
                f"wins {', '.join(r.style_id for r in won)}: {pairs:,} pairs = "
                f"{q2(share * 100)}% of one month's capacity ({caps[fid]:,}); "
                "production windows assumed to overlap"
            )
            for r in won:
                r.ranked[0].flags.append(Flag(code="concentration", detail=detail))
    for r in recs:
        r.reasons = reasons(r)
    return recs


def _m(x: Decimal) -> str:
    return f"{x:,.2f}"


def reasons(r: StyleRec) -> list[str]:
    if r.winner is None:
        return [f"No recommendation for {r.style_id}: every quote is blocked."]
    win, n = r.ranked[0], r.ranked[0].numbers
    best = min(r.ranked, key=lambda x: x.landed)
    cost = (
        "the lowest eligible landed cost"
        if n["premium_pct"] == 0
        else f"{n['premium_pct']}% above the lowest eligible ({best.name}, {best.landed})"
    )
    out = [
        f"{win.name} is recommended for {r.style_id} ({r.quantity:,} pairs, due {r.due}): "
        f"score {win.score} of 100.",
        f"Landed {win.landed}/pair, {_m(win.per_style)} for the order: {cost}.",
        f"Arrives {n['arrival']}, {n['buffer_days']} days before the delivery date.",
        f"Order is {n['moq_multiple']}x its MOQ of {n['moq']:,}.",
        f"Uses {n['use_pct']}% of one month's capacity ({n['cap']:,}).",
        "No faults in the quote."
        if not n["faults"]
        else f"Quote faults: {', '.join(n['faults'])}.",
    ]
    if n["estimate"]:
        out.append(
            "Price is a tier-table estimate: the factory quoted a different quantity. Ask it to "
            "re-quote at the order quantity before award."
        )
    if len(r.ranked) > 1:
        ru = r.ranked[1]
        d, dd = ru.numbers["vs_winner_per_pair"], ru.numbers["vs_winner_per_order"]
        out.append(
            f"Runner-up: {ru.name}, score {ru.score}, landed {ru.landed} "
            f"({d:+}/pair, {dd:+,.2f} for the order)."
        )
    for b in r.blocked:
        if b.landed is not None and b.landed < win.landed:
            d, dd = -b.numbers["vs_winner_per_pair"], -b.numbers["vs_winner_per_order"]
            out.append(
                f"{b.name} is {d}/pair cheaper ({_m(dd)} over the order) but "
                f"blocked: {', '.join(b.blocked)}. Clear this before award if the saving "
                "matters."
            )
    out += [f"{f.code}: {f.detail}" for f in win.flags]
    return out


# --- output ---------------------------------------------------------------------------------------


def _plain(x):
    if hasattr(x, "model_dump"):  # pydantic (flags): plain JSON, never a repr
        return _plain(x.model_dump(mode="json"))
    if isinstance(x, Decimal):
        return str(x)
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [_plain(v) for v in x]
    return x if isinstance(x, str | int | float | bool | type(None)) else str(x)


def to_json(recs: list[StyleRec]) -> str:
    return json.dumps(_plain([asdict(r) for r in recs]), indent=2, sort_keys=True)


def _codes(sc: Scored) -> str:
    return ", ".join(dict.fromkeys(f.code.value for f in sc.flags))


def render_markdown(
    event: RfpEvent, recs: list[StyleRec], title: str = "Award recommendation"
) -> str:
    out = [
        f"# {title}: {event.rfp_id}",
        "",
        "All amounts USD. The tool recommends; a named person decides (`rfp-agent award`). "
        "Weights and thresholds are assumptions to CONFIRM (config/award.toml). The cost part "
        "loses 10 points per 1% above the cheapest eligible quote and can go below zero; the "
        "total score cannot. Nothing was sent.",
        "",
    ]
    for r in recs:
        out += [
            f"## {r.style_id}",
            "",
            *[f"- {line}" for line in r.reasons],
            "",
            "| Rank | Factory | Landed/pair | Score | Cost | Delivery | MOQ | Capacity "
            "| Complete | Flags |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for i, sc in enumerate(r.ranked, 1):
            p = sc.parts
            out.append(
                f"| {i} | {sc.name} | {sc.landed} | {sc.score} | {p['landed_cost']} | "
                f"{p['delivery_fit']} | {p['moq_fit']} | {p['capacity_headroom']} | "
                f"{p['quote_completeness']} | {_codes(sc)} |"
            )
        for sc in r.blocked:
            out.append(
                f"| — | {sc.name} | {sc.landed if sc.landed is not None else '—'} | "
                f"blocked: {', '.join(sc.blocked)} | | | | | | {_codes(sc)} |"
            )
        out.append("")
    return "\n".join(out)


# --- the recorded award ---------------------------------------------------------------------


class AwardRefused(Exception):
    pass


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def record_award(
    path: Path,
    event: RfpEvent,
    recs: list[StyleRec],
    *,
    style_id: str,
    factory_id: str,
    approver: str,
    reason: str | None,
    now: datetime,
    landed_as_of: str,
) -> dict:
    """Append one approved award to `path` (JSON lines). Refuses without a named approver,
    and refuses a non-recommended or blocked factory unless a reason is given."""
    approver = (approver or "").strip()
    if not approver:
        raise AwardRefused("an award needs a named approver (--approver)")
    rec = next((r for r in recs if r.style_id == style_id), None)
    if rec is None:
        raise AwardRefused(f"no style {style_id} in this RFP")
    chosen = next((s for s in [*rec.ranked, *rec.blocked] if s.factory_id == factory_id), None)
    if chosen is None:
        raise AwardRefused(f"{factory_id} has no quote for {style_id}")
    override = factory_id != rec.winner
    reason = (reason or "").strip() or None
    if override and not reason:
        why = "is blocked" if chosen.blocked else f"is not the recommended factory ({rec.winner})"
        raise AwardRefused(f"{factory_id} {why}; give --reason to award it anyway")
    lines = path.read_text().splitlines() if path.exists() else []
    previous = [json.loads(x) for x in lines if json.loads(x)["style_id"] == style_id]
    snapshot = _plain(asdict(rec))
    whole = json.dumps(_plain([asdict(r) for r in recs]), sort_keys=True).encode()
    entry = {
        "award_id": f"{event.rfp_id}-{style_id}-{len(lines) + 1}",
        "rfp_id": event.rfp_id,
        "style_id": style_id,
        "factory_id": factory_id,
        "factory_name": chosen.name,
        "approver": approver,
        "decided_at": now.isoformat(),
        "recommended_factory_id": rec.winner,
        "is_override": override,
        "override_reason": reason if override else None,
        "blockers_acknowledged": chosen.blocked,
        "quantity_pairs": rec.quantity,
        "landed_per_pair": _plain(chosen.landed),
        "landed_per_style": _plain(chosen.per_style),
        "score": _plain(chosen.score),
        "flags": [{"code": f.code, "detail": f.detail} for f in chosen.flags],
        "snapshot": snapshot,
        "recommendation_sha256": hashlib.sha256(whole).hexdigest(),
        "landed_config_as_of": landed_as_of,
        "supersedes": previous[-1]["award_id"] if previous else None,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry
