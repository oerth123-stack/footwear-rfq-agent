"""Trace every number in model-written text back to the files it was written from.

A number in the text passes when some number in the source data, rounded to the decimals the text
shows, equals it (a percent may also match its fraction × 100). Dates must appear verbatim. Anything
else is untraced, and the text is rejected. Counts must be written in words.
"""

from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
NUM = re.compile(r"(?<![\w.\-/])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(\s?%)?(?![\w])")


def numbers_in(text: str) -> list[tuple[str, Decimal, int, bool]]:
    """(as written, value, decimals shown, is percent) for each number outside dates and ids."""
    text = DATE.sub(" ", text)
    out = []
    for m in NUM.finditer(text):
        whole, frac, pct = m.group(1), m.group(2) or "", m.group(3)
        out.append(
            (
                m.group(0).strip(),
                Decimal(whole.replace(",", "") + frac),
                max(len(frac) - 1, 0),
                bool(pct),
            )
        )
    return out


def _walk(x, nums: set[Decimal], strings: list[str]) -> None:
    if isinstance(x, dict):
        for v in x.values():
            _walk(v, nums, strings)
    elif isinstance(x, list):
        for v in x:
            _walk(v, nums, strings)
    elif isinstance(x, bool) or x is None:
        return
    elif isinstance(x, int | float | Decimal):
        nums.add(Decimal(str(x)))
    elif isinstance(x, str):
        strings.append(x)
        try:
            nums.add(Decimal(x.replace(",", "")))
        except InvalidOperation:
            nums.update(v for _, v, _, _ in numbers_in(x))


def allowed(*sources) -> tuple[set[Decimal], str]:
    """Numbers and text of the source data (dicts, lists or JSON strings)."""
    nums: set[Decimal] = set()
    strings: list[str] = []
    for s in sources:
        _walk(json.loads(s) if isinstance(s, str) else s, nums, strings)
    return {n for n in nums if n.is_finite()}, "\n".join(strings)


def _q(x: Decimal, places: int) -> Decimal:
    return x.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)


def untraced(text: str, *sources) -> list[str]:
    nums, strings = allowed(*sources)
    bad = [d for d in DATE.findall(text) if d not in strings]
    for raw, value, places, pct in numbers_in(text):
        candidates = nums | ({n * 100 for n in nums} if pct else set())
        if not any(_q(n, places) == value for n in candidates):
            bad.append(raw)
    return bad


assert (
    untraced(
        "Landed 2,206.74 per pair, 12.5% duty, due 2027-04-30",
        {"a": "2206.7361", "r": "0.125", "d": "2027-04-30"},
    )
    == []
)
assert untraced("costs 99.99", {"a": "1"}) == ["99.99"]
