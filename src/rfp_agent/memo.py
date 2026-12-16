"""Chunk 2: Claude drafts a one-page award memo from recommendation.json and comparison.json.

The memo is rejected unless every number in it is in those two files (numbers.untraced). One
retry is allowed, told which numbers failed; a memo that fails twice is not written.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from rfp_agent import llm, numbers


class Memo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    markdown: str


SYSTEM = """You write a one-page award memo for a footwear sourcing RFP, for the buyer's sourcing \
lead who will decide. Inputs are two JSON files produced by deterministic code: the \
recommendation (per style: ranked factories, scores, blocked factories, flags, reasons) and the \
comparison (landed cost build-up per quote). They are the only facts you may use.

Rules:
- Every number you write must appear in the files exactly as stored, or rounded from a stored \
value to fewer decimals. Do not compute anything: no sums, differences, averages, percentages or \
counts of your own. Write counts in words. Prefer the stored deltas (vs_winner_per_pair, \
vs_winner_per_order) when comparing factories. Amounts are US dollars.
- The tool recommends; a named person decides. Say so. Never write that an award is made.
- Structure, in Markdown, at most about 450 words: a one-line purpose; "Recommendation" with one \
line per style (winner, landed per pair, the runner-up and the stored delta); "Risks to weigh" \
(blocked factories and why, concentration, close calls, USMCA or estimate flags, new factories); \
"Assumptions to confirm" (weights, tariffs and rates are sample assumptions); "Decision needed".
- Use factory names as given. Plain business English, no hype. Do not name the buyer."""


def write_memo(
    folder: Path, *, model: str, effort: str, client, ledger, prices
) -> tuple[Path | None, list[str]]:
    """Returns (memo path or None, the untraced numbers of the last attempt)."""
    rec = (folder / "recommendation.json").read_text()
    cmp_ = (folder / "comparison.json").read_text()
    base = [
        {"type": "text", "text": f"<recommendation.json>\n{rec}\n</recommendation.json>"},
        {"type": "text", "text": f"<comparison.json>\n{cmp_}\n</comparison.json>"},
    ]
    schema = llm.schema_for(Memo)
    bad: list[str] = []
    for attempt in (1, 2):
        ask = "Write the memo."
        if bad:
            ask += (
                " Your last draft was rejected because these numbers are not in the files: "
                + ", ".join(bad)
                + ". Remove them or use stored values."
            )
        req = {
            "custom_id": f"memo-{attempt}",
            "params": llm.params(
                model, effort, SYSTEM, [*base, {"type": "text", "text": ask}], schema, 16000
            ),
        }
        per = ledger.per_call(model, "memo") or Decimal("0.25")
        res = llm.run(
            [req], client=client, ledger=ledger, prices=prices, kind="memo", batch=False,
            estimate=per,
        )[req["custom_id"]]  # fmt: skip
        if res.text is None:
            raise RuntimeError(f"memo call failed: {res.error}")
        text = Memo.model_validate_json(res.text).markdown.strip()
        bad = numbers.untraced(text, rec, cmp_)
        if not bad:
            path = folder / "award_memo.md"
            path.write_text(
                text
                + "\n\n---\nDrafted by "
                + model
                + " from recommendation.json and comparison.json. Every number in it was "
                "checked against those files by code. Nothing was sent; no award is recorded.\n"
            )
            (folder / "award_memo.rejected.md").unlink(missing_ok=True)
            return path, []
        (folder / "award_memo.rejected.md").write_text(
            f"Rejected draft (attempt {attempt}). Untraced numbers: {', '.join(bad)}\n\n{text}\n"
        )
    return None, bad
