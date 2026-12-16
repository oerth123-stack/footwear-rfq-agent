"""Chunk 2: one self-contained HTML comparison sheet, the five steps in order. Code only, no model:
intake, normalization (reading and re-basing), landed cost, scenarios, award recommendation."""

from __future__ import annotations

from decimal import Decimal
from html import escape

from rfp_agent.award import StyleRec
from rfp_agent.compare import Row, all_flags
from rfp_agent.models import RfpEvent
from rfp_agent.scenarios import Scenario

CSS = """
body{font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;
color:#1d1d1f;margin:32px auto;max-width:1120px;padding:0 20px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:36px 0 8px;padding-top:8px;
border-top:1px solid #d2d2d7}h3{font-size:14px;margin:20px 0 6px}
p.meta,.note{color:#5f5f66}table{border-collapse:collapse;width:100%;margin:6px 0 14px}
th,td{border-bottom:1px solid #e5e5ea;padding:4px 8px;text-align:left;vertical-align:top}
th{font-weight:600;background:#f5f5f7}td.n{text-align:right;font-variant-numeric:tabular-nums}
.muted{color:#8e8e93}.flag{font-family:ui-monospace,Menlo,monospace;font-size:12px}
nav a{margin-right:14px;color:#0b57d0;text-decoration:none}ol.steps{padding-left:18px}
.win{font-weight:600}
"""


def _e(x) -> str:
    return escape("" if x is None else str(x))


def _m(x: Decimal | None, muted: bool = False) -> str:
    if x is None:
        return '<td class="n muted">—</td>'
    s = f"{x:,.2f}"
    return f'<td class="n muted">({s})</td>' if muted else f'<td class="n">{s}</td>'


def _table(head: list[str], rows: list[str]) -> str:
    th = "".join(f"<th>{_e(h)}</th>" for h in head)
    return f"<table><tr>{th}</tr>{''.join(rows)}</table>"


def _codes(flags) -> str:
    codes = sorted({f.code.value if hasattr(f.code, "value") else str(f.code) for f in flags})
    return f'<span class="flag">{_e(", ".join(codes))}</span>' if codes else ""


def intake(event: RfpEvent) -> str:
    order = {o.style_id: o for o in event.order}
    styles = [
        f"<tr><td>{_e(t.style_id)}</td><td>{_e(t.name)}</td><td>{_e(t.construction)}</td>"
        f"<td>{_e(t.hts_number)}</td><td class='n'>{order[t.style_id].quantity_pairs:,}</td>"
        f"<td>{_e(order[t.style_id].delivery_date)}</td></tr>"
        for t in event.tech_packs
    ]
    facs = [
        f"<tr><td>{_e(f.factory_id)}</td><td>{_e(f.name)}</td><td>{_e(f.country)}</td>"
        f"<td>{_e(f.currency)}</td><td class='n'>{f.moq:,}</td>"
        f"<td class='n'>{f.monthly_capacity_pairs:,}</td><td class='n'>{f.lead_time_days}</td>"
        f"<td>{'new' if f.new_factory else ''}</td></tr>"
        for f in event.factories
    ]
    return (
        _table(["Style", "Name", "Construction", "HTS", "Pairs", "Due in US warehouse"], styles)
        + _table(
            ["Factory", "Name", "Country", "Currency", "MOQ", "Capacity/month", "Lead days", ""],
            facs,
        )
        + '<p class="note">One RFQ package per factory (letter, spec PDFs, workbook, zip) is '
        "written as files by <code>rfp-agent intake</code>. Nothing is sent.</p>"
    )


def normalization(table: dict[str, list[Row]], reader: dict | None) -> str:
    intro = (
        f"<p>Replies read by <b>{_e(reader['model'])}</b>: {reader['read']} of "
        f"{reader['documents']} documents became quotes; the model copied values and sources, code "
        "built every number below. Reader flags are shown with the cost flags.</p>"
        if reader
        else "<p>Quotes from the answer keys (no model). Run with <code>--reads</code> to show "
        "Claude's reads.</p>"
    )
    rows = []
    for sid, rs in table.items():
        for q, c, lnd in sorted(rs, key=lambda r: r[0].factory_id):
            cur = q.conditions.currency.currency if q.conditions.currency else "?"
            unit = "dozen" if q.breakdown.pairs_per_price_unit == 12 else "pair"
            rb = lnd.rebased
            rows.append(
                f"<tr><td>{_e(sid)}</td><td>{_e(q.factory_id)}</td>"
                f"<td class='n'>{_e(q.stated_fob)} {_e(cur)}/{unit}</td>"
                + _m(rb.fob_usd if rb else None, not lnd.final)
                + f"<td class='n'>{_e(rb.quantity_factor if rb else '')}</td>"
                f"<td>{_codes(c.flags)}</td></tr>"
            )
    return intro + _table(
        ["Style", "Factory", "Stated total", "FOB USD/pair", "Qty factor", "Cost and reader flags"],
        rows,
    )


def landed(table: dict[str, list[Row]]) -> str:
    out = []
    for sid, rs in table.items():
        rows = []
        for q, c, lnd in sorted(
            rs, key=lambda r: (r[2].landed_per_pair is None, r[2].landed_per_pair or 0)
        ):
            muted = not lnd.final
            tariffs = sum((t.amount for t in lnd.tariffs), Decimal(0)) if lnd.tariffs else None
            rows.append(
                f"<tr><td>{_e(q.factory_id)}</td>"
                + _m(lnd.rebased.fob_usd if lnd.rebased else None, muted)
                + _m(lnd.duty, muted)
                + _m(tariffs, muted)
                + _m(lnd.freight, muted)
                + _m(lnd.insurance, muted)
                + _m((lnd.mpf or 0) + (lnd.hmf or 0) if lnd.mpf is not None else None, muted)
                + _m(lnd.landed_per_pair, muted)
                + _m(lnd.landed_per_style, muted)
                + f"<td>{_e(lnd.arrival)}</td><td>{_codes(all_flags(c, lnd))}"
                + (
                    f" <span class='muted'>withheld: {_e('; '.join(lnd.withheld))}</span>"
                    if lnd.withheld
                    else ""
                )
                + "</td></tr>"
            )
        out.append(
            f"<h3>{_e(sid)}</h3>"
            + _table(
                [
                    "Factory",
                    "FOB",
                    "Duty",
                    "301 tariffs",
                    "Freight",
                    "Insurance",
                    "MPF+HMF",
                    "Landed/pair",
                    "Per style",
                    "Arrives",
                    "Flags",
                ],
                rows,
            )  # fmt: skip
        )
    return (
        '<p class="note">US dollars per pair. (Parentheses) = built on an incomplete quote, '
        "shown but never ranked. Rates, fees and freight are sample assumptions to CONFIRM.</p>"
        + "".join(out)
    )


def scenarios(runs: list[Scenario]) -> str:
    out = []
    for sc in runs:
        given = ", ".join(f"{k} {v}" for k, v in sc.inputs.items() if v is not None)
        parts = [f"<h3>{_e(sc.name.replace('_', ' '))}: {_e(given)}</h3>"]
        parts += [f"<p class='note'>Assumption: {_e(a)}</p>" for a in sc.assumptions]
        rows = []
        for sid, outcomes in sc.after.items():
            was = {o.factory_id: o for o in sc.before.get(sid, [])}
            for o in outcomes:
                b = was.get(o.factory_id)
                if b is not None and b.per_pair == o.per_pair and b.status == o.status:
                    continue
                rows.append(
                    f"<tr><td>{_e(sid)}</td><td>{_e(o.factory_id)}</td><td>{_e(o.status)}</td>"
                    + _m(b.per_pair if b else None, bool(b) and not b.final)
                    + _m(o.per_pair, not o.final)
                    + _m(o.per_style, not o.final)
                    + f"<td>{_e('; '.join(o.notes))}</td></tr>"
                )
        parts.append(
            _table(
                [
                    "Style",
                    "Factory",
                    "Status",
                    "Landed/pair was",
                    "Landed/pair",
                    "Per style",
                    "Notes",
                ],
                rows,
            )  # fmt: skip
            if rows
            else "<p class='muted'>No landed cost moved.</p>"
        )
        out.append("".join(parts))
    return (
        '<p class="note">Estimates on the stated assumptions; none is a quoted price.</p>'
        + "".join(out)
    )


def award(recs: list[StyleRec], heading: str = "") -> str:
    out = [f"<p>{_e(heading)}</p>"] if heading else []
    for r in recs:
        rows = []
        for i, sc in enumerate(r.ranked, 1):
            cls = " class='win'" if i == 1 else ""
            rows.append(
                f"<tr{cls}><td>{i}</td><td>{_e(sc.name)}</td>"
                + _m(sc.landed)
                + f"<td class='n'>{_e(sc.score)}</td><td>{_codes(sc.flags)}</td></tr>"
            )
        for sc in r.blocked:
            rows.append(
                f"<tr class='muted'><td>—</td><td>{_e(sc.name)}</td>"
                + _m(sc.landed, True)
                + f"<td>blocked: {_e(', '.join(sc.blocked))}</td><td>{_codes(sc.flags)}</td></tr>"
            )
        out.append(
            f"<h3>{_e(r.style_id)}: {r.quantity:,} pairs due {_e(r.due)}</h3>"
            + "<ul>"
            + "".join(f"<li>{_e(x)}</li>" for x in r.reasons)
            + "</ul>"
            + _table(["Rank", "Factory", "Landed/pair", "Score", "Flags"], rows)
        )
    return "".join(out)


def render(
    event: RfpEvent,
    table: dict[str, list[Row]],
    runs: list[Scenario],
    recs: list[StyleRec],
    reader: dict | None = None,
) -> str:
    steps = [
        ("intake", "1. Intake", intake(event)),
        ("normalization", "2. Normalization", normalization(table, reader)),
        ("landed", "3. Landed cost", landed(table)),
        ("scenarios", "4. Scenarios", scenarios(runs)),
        (
            "award",
            "5. Award recommendation",
            award(recs)
            + '<p class="note">The tool recommends; a named person decides and records it: '
            '<code>rfp-agent award --style S01 --factory &lt;ID&gt; --approver "First Last"'
            "</code>. Weights and thresholds are assumptions to CONFIRM.</p>",
        ),
    ]
    nav = "".join(f'<a href="#{k}">{_e(t)}</a>' for k, t, _ in steps)
    body = "".join(f'<h2 id="{k}">{_e(t)}</h2>{h}' for k, t, h in steps)
    flagged = sum(1 for rs in table.values() for q, c, lnd in rs if all_flags(c, lnd))
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{_e(event.rfp_id)} comparison sheet</title><style>{CSS}</style></head><body>"
        f"<h1>{_e(event.title)}</h1>"
        f"<p class='meta'>{_e(event.rfp_id)} · issued {_e(event.issued)} · replies due "
        f"{_e(event.reply_deadline)} · decision {_e(event.decision_date)} · "
        f"{sum(map(len, table.values()))} quotes, {flagged} with flags · all amounts USD · "
        "sample data, invented factories · nothing was sent</p>"
        f"<nav>{nav}</nav>{body}</body></html>\n"
    )
