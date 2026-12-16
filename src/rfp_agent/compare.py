"""Chunk 4: the per-style comparison table (C-2 layout: values down, factories across). No model."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from rfp_agent import lines
from rfp_agent.costing import Costing, Flag, cost
from rfp_agent.landed import Config, DutyRate, Landed, land
from rfp_agent.models import Quote, RfpEvent


def load_quotes(src: Path) -> list[Quote]:
    """Session 1 reads quotes from the answer keys; session 2 reads them from the replies."""
    return [
        Quote.model_validate(json.loads(p.read_text())["quote"])
        for p in sorted((src / "keys").glob("*.json"))
    ]


Row = tuple[Quote, Costing, Landed]


def compare_all(
    event: RfpEvent,
    quotes: list[Quote],
    cfg: Config,
    hts: dict[str, DutyRate],
    reader_flags: dict[str, list[Flag]] | None = None,
    **land_kw,
) -> dict[str, list[Row]]:
    """reader_flags (session 2): flags the reader raised per quote id, shown with the cost flags."""
    packs = {t.style_id: t for t in event.tech_packs}
    orders = {o.style_id: o for o in event.order}
    facs = {f.factory_id: f for f in event.factories}
    out: dict[str, list[Row]] = {o.style_id: [] for o in event.order}
    for q in quotes:
        c = cost(q, packs[q.style_id])
        if reader_flags and reader_flags.get(q.quote_id):
            c = c.model_copy(update={"flags": [*c.flags, *reader_flags[q.quote_id]]})
        landed = land(
            q, c, orders[q.style_id], facs[q.factory_id], cfg, hts, event.decision_date, **land_kw
        )
        if cfg.usmca.get(q.factory_id):
            plain = cfg.model_copy(update={"usmca": {**cfg.usmca, q.factory_id: False}})
            alt = land(
                q, c, orders[q.style_id], facs[q.factory_id], plain, hts, event.decision_date,
                **land_kw,
            )  # fmt: skip
            landed = landed.model_copy(update={"landed_if_not_usmca": alt.landed_per_pair})
        out[q.style_id].append((q, c, landed))
    return out


def all_flags(c: Costing, landed: Landed) -> list[Flag]:
    return [*c.flags, *landed.flags]


def _money(x: Decimal | None, muted: bool = False) -> str:
    if x is None:
        return "—"
    s = f"{x:,.2f}"
    return f"({s})" if muted else s


def _duty(lnd: Landed) -> str:
    if lnd.hts8 is None:
        return "—"
    if lnd.duty == 0 and any("USMCA" in n for n in lnd.notes):
        return f"0.00 ({lnd.hts8} Free, USMCA assumed)"
    return f"{_money(lnd.duty)} ({lnd.hts8} {lnd.rate_text})"


def _tariffs(lnd: Landed) -> str:
    shown = _money(sum((t.amount for t in lnd.tariffs), Decimal(0)))
    return shown + " + not sourced" if any("not sourced" in w for w in lnd.withheld) else shown


def render_markdown(event: RfpEvent, table: dict[str, list[Row]], cfg: Config) -> str:
    names = {t.style_id: t.name for t in event.tech_packs}
    orders = {o.style_id: o for o in event.order}
    facs = {f.factory_id: f for f in event.factories}
    out = [
        f"# Quote comparison — {event.rfp_id}",
        "",
        "All amounts USD per pair, validated column, re-based to the order quantity. Rates "
        f"sourced 2026-12-15 and applied to a {cfg.as_of} decision; proposed Section 301 "
        "increases are pending (see scenarios). Every rate, freight and fee is an assumption to "
        "CONFIRM (config/landed.toml). (Parentheses) = incomplete, shown muted, not final. "
        "— = withheld; the reason is listed under the table. Nothing here is a decision.",
    ]
    for sid, rows in table.items():
        o = orders[sid]
        out += ["", f"## {sid} — {names[sid]} · {o.quantity_pairs:,} pairs · due {o.delivery_date}"]
        out += ["", "| | " + " | ".join(facs[q.factory_id].name for q, _, _ in rows) + " |"]
        out += ["|---|" + "---:|" * len(rows)]

        def row(label: str, cells: list[str], out: list[str] = out) -> None:
            out.append(f"| {label} | " + " | ".join(cells) + " |")

        for field, label in lines.COMPARISON.items():
            row(
                label,
                [
                    _money(
                        lnd.rebased.values_usd[field] if lnd.rebased else None,
                        field in lnd.incomplete,
                    )
                    for _, _, lnd in rows
                ],
            )
        row("Rounding to FOB", [_money(lnd.rebased.rounding if lnd.rebased else None)
                                for _, _, lnd in rows])  # fmt: skip
        row("**FOB**", [_money(lnd.rebased.fob_usd if lnd.rebased else None, not lnd.final)
                        for _, _, lnd in rows])  # fmt: skip
        row("Freight (assumed)", [f"{_money(lnd.freight)} {lnd.mode or ''}" for _, _, lnd in rows])
        row("Insurance", [_money(lnd.insurance) for _, _, lnd in rows])
        row("Duty", [_duty(lnd) for _, _, lnd in rows])
        row("Additional tariffs", [_tariffs(lnd) for _, _, lnd in rows])
        row("Entry fees (MPF + HMF)", [_money(lnd.mpf + lnd.hmf) if lnd.hmf is not None else "—"
                                       for _, _, lnd in rows])  # fmt: skip
        row("**Landed / pair**", [_money(lnd.landed_per_pair, not lnd.final)
                                  for _, _, lnd in rows])  # fmt: skip
        row("**Landed / style**", [_money(lnd.landed_per_style, not lnd.final)
                                   for _, _, lnd in rows])  # fmt: skip
        if any(lnd.landed_if_not_usmca is not None for _, _, lnd in rows):
            row("Landed / pair if not USMCA", [_money(lnd.landed_if_not_usmca, not lnd.final)
                                               for _, _, lnd in rows])  # fmt: skip
        row("MOQ (pairs)", [f"{lnd.moq_pairs:,}" for _, _, lnd in rows])
        row("Lead time (days)", [str(lnd.lead_time_days) for _, _, lnd in rows])
        row("Arrives", [str(lnd.arrival or "—") for _, _, lnd in rows])
        row("Capacity (pairs/month)", [f"{lnd.capacity_pairs:,}" for _, _, lnd in rows])
        row("Flags", [str(len(all_flags(c, lnd))) for _, c, lnd in rows])
        notes = []
        for q, c, lnd in rows:
            name = facs[q.factory_id].name
            for f in all_flags(c, lnd):
                notes.append(f"- {name}: **{f.code.value}**{f' ({f.line})' if f.line else ''}: "
                             f"{f.detail}")  # fmt: skip
            notes += [f"- {name}: withheld: {w}" for w in lnd.withheld]
            if lnd.tariffs:
                notes.append(f"- {name}: tariffs: " + "; ".join(f"{t.name} {t.amount}"
                                                                for t in lnd.tariffs))  # fmt: skip
            notes += [f"- {name}: {n}" for n in lnd.notes]
        if notes:
            out += ["", *notes]
    return "\n".join(out) + "\n"


def to_json(table: dict[str, list[Row]]) -> str:
    return json.dumps(
        {
            sid: [
                {
                    "quote_id": q.quote_id,
                    "landed": json.loads(lnd.model_dump_json()),
                    "costing_flags": [json.loads(f.model_dump_json()) for f in c.flags],
                }
                for q, c, lnd in rows
            ]
            for sid, rows in table.items()
        },
        indent=2,
        sort_keys=True,
    )
