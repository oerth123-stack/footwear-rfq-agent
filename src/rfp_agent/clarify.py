"""Chunk 1: one clarification question per gap, drafted by Claude, saved as files. Never sent.
A quote's missing cost lines count as one gap.

Gaps come from code (the cost engine's and the comparison's flags on the read quotes). Claude only
words the questions; a draft is kept only if it answers each gap exactly once and every number in
it is in the gap list or the quote. Otherwise the gap gets a plain template question instead.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from rfp_agent import llm, numbers
from rfp_agent.compare import Row, all_flags

GAP_CODES = {
    "line_not_quoted": "a cost line is not quoted",
    "condition_missing": "a quote condition is missing",
    "double_dip": "a percentage is taken on a base that includes itself",
    "basis_differs": "a percentage is taken on a different base from the C-1 form",
    "basis_not_stated": "a percentage has no stated base",
    "rate_not_stated": "an amount is given without its percentage",
    "commission_party_missing": "a commission has no named party",
    "mold_volume_mismatch": "the mold amortization volume differs from the quote's tooling volume",
    "total_mismatch": "the printed total differs from the sum of the lines",
    "na_on_required_line": "a required line is marked not applicable",
    "quoted_on_na_line": "a line the buyer marked not applicable is priced",
    "validity_expired": "the quote expires before the decision date",
    "quantity_mismatch": "the quote is for a different quantity from the order",
    "size_run_mismatch": "the quote's size run differs from the order's",
    "moq_above_order": "the stated MOQ is above the order quantity",
    "lead_time_misses_delivery": "the stated lead time misses the delivery date",
    "read_error": "a value in the reply could not be read",
}


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    gap_id: str
    question: str


class Drafts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    questions: list[Question]


SYSTEM = """You draft clarification questions from a footwear buyer to a supplier about its quote. \
Write one short, polite, specific question per gap, in plain English, asking the supplier to \
confirm or supply what is missing. Name the style and the C-1 line or condition. Do not compute, \
estimate or suggest any value, and quote no number that is not in the gap list. Write counts in \
words. Return each gap_id exactly once."""


def gaps(rows_by_style: dict[str, list[Row]]) -> dict[str, list[dict]]:
    """Factory id -> its gaps, from the flags code raised. Each gap gets a stable id."""
    out: dict[str, list[dict]] = {}
    for rows in rows_by_style.values():
        for q, c, lnd in rows:
            missing: dict | None = None  # every line_not_quoted on one quote -> one gap
            for i, f in enumerate(all_flags(c, lnd)):
                if f.code.value not in GAP_CODES:
                    continue
                if missing and f.code.value == "line_not_quoted":
                    missing["line"] += f", {f.line}"
                    missing["what"] = "cost lines are not quoted"
                    missing["detail"] = "factory left these lines out"
                    continue
                out.setdefault(q.factory_id, []).append(
                    {
                        "gap_id": f"{q.quote_id}-{i}",
                        "style_id": q.style_id,
                        "quote_ref": f"Q-{q.quote_id}",
                        "code": f.code.value,
                        "what": GAP_CODES[f.code.value],
                        "line": f.line,
                        "detail": f.detail,
                    }
                )
                if f.code.value == "line_not_quoted":
                    missing = out[q.factory_id][-1]
    return out


def template(g: dict) -> str:
    where = f" ({g['line']})" if g["line"] else ""
    return (
        f"Style {g['style_id']}, quotation {g['quote_ref']}: {g['what']}{where}. "
        f"Please confirm or send the missing detail. Our note: {g['detail']}"
    )


def check(drafts: Drafts, factory_gaps: list[dict]) -> dict[str, str]:
    """Kept questions by gap id. A draft with any untraced number, or a missing/extra gap, is
    dropped for that gap (and the template is used)."""
    want = {g["gap_id"]: g for g in factory_gaps}
    seen: dict[str, list[str]] = {}
    for q in drafts.questions:
        seen.setdefault(q.gap_id, []).append(q.question)
    kept = {}
    for gid, qs in seen.items():
        if gid in want and len(qs) == 1 and not numbers.untraced(qs[0], want[gid]):
            kept[gid] = qs[0]
    return kept


def render(factory_name: str, factory_gaps: list[dict], kept: dict[str, str], model: str) -> str:
    out = [
        f"# Clarification questions — {factory_name}",
        "",
        "DRAFT. Not sent. A buyer reviews and sends these; the tool sends nothing.",
        f"Worded by {model} from the gaps the cost engine found; questions marked (template) "
        "replaced a draft that failed the number or one-per-gap check.",
        "",
    ]
    for n, g in enumerate(factory_gaps, 1):
        q = kept.get(g["gap_id"])
        out.append(f"{n}. {q if q else template(g) + ' (template)'}")
        out.append(
            f"   - gap: `{g['code']}`{' — ' + g['line'] if g['line'] else ''}; {g['detail']}"
        )
    return "\n".join(out) + "\n"


def draft_all(
    event, rows_by_style, *, model, effort, out: Path, client, ledger, prices
) -> list[Path]:
    all_gaps = gaps(rows_by_style)
    names = {f.factory_id: f.name for f in event.factories}
    schema = llm.schema_for(Drafts)
    requests = [
        {
            "custom_id": fid,
            "params": llm.params(
                model,
                effort,
                SYSTEM,
                [{"type": "text", "text": "Gaps (JSON):\n" + json.dumps(g, indent=1)}],
                schema,
                8000,
            ),  # fmt: skip
        }
        for fid, g in sorted(all_gaps.items())
    ]
    per = ledger.per_call(model, "clarify") or Decimal("0.05")
    results = llm.run(
        requests, client=client, ledger=ledger, prices=prices, kind="clarify", batch=False,
        estimate=per * len(requests),
    )  # fmt: skip
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for fid, g in sorted(all_gaps.items()):
        r = results[fid]
        kept = check(Drafts.model_validate_json(r.text), g) if r.text else {}
        p = out / f"{fid}.md"
        p.write_text(render(names[fid], g, kept, model))
        paths.append(p)
    return paths
