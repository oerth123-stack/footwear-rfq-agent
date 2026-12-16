"""The only place that talks to the Claude API. Every call is costed into a ledger and checked
against the session cap before it is made. Nothing here sends anything to a supplier.

The key comes from ANTHROPIC_API_KEY or the git-ignored .env; it is never printed or logged.
"""

from __future__ import annotations

import json
import os
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

MILLION = Decimal(1_000_000)
CACHE_WRITE, CACHE_READ, BATCH = Decimal("1.25"), Decimal("0.1"), Decimal("0.5")


@dataclass(frozen=True)
class ModelConfig:
    reader: str
    writer: str
    effort: str
    cap_usd: Decimal
    ledger: Path
    prices: dict[str, dict[str, Decimal]]


def load_models(path: Path = Path("config/models.toml")) -> ModelConfig:
    raw = tomllib.loads(path.read_text())
    prices = {m: {k: Decimal(str(v)) for k, v in p.items()} for m, p in raw["prices"].items()}
    for m in (raw["use"]["reader"], raw["use"]["writer"]):
        if m not in prices:
            raise ValueError(f"no price for {m} in {path}")
    return ModelConfig(
        raw["use"]["reader"],
        raw["use"]["writer"],
        raw["use"]["effort"],
        Decimal(str(raw["budget"]["cap_usd"])),
        Path(raw["budget"]["ledger"]),
        prices,
    )


def cost_usd(prices: dict[str, Decimal], usage: dict, batch: bool) -> Decimal:
    tokens_in = (
        Decimal(usage.get("input_tokens") or 0)
        + CACHE_WRITE * Decimal(usage.get("cache_creation_input_tokens") or 0)
        + CACHE_READ * Decimal(usage.get("cache_read_input_tokens") or 0)
    )
    out = Decimal(usage.get("output_tokens") or 0)
    usd = (tokens_in * prices["input"] + out * prices["output"]) / MILLION
    return usd * BATCH if batch else usd


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Ledger:
    path: Path
    cap: Decimal

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text().splitlines() if x.strip()]

    def spent(self) -> Decimal:
        return sum((Decimal(e["usd"]) for e in self.entries()), Decimal(0))

    def per_call(self, model: str, kind: str) -> Decimal | None:
        """Mean cost of past calls of this kind on this model (for estimates)."""
        xs = [Decimal(e["usd"]) for e in self.entries() if (e["model"], e["kind"]) == (model, kind)]
        return sum(xs, Decimal(0)) / len(xs) if xs else None

    def guard(self, estimate: Decimal) -> None:
        spent = self.spent()
        if spent + estimate > self.cap:
            raise BudgetExceeded(
                f"spent ${spent:.4f}; this step is estimated at ${estimate:.4f}, which would pass "
                f"the ${self.cap} cap. Stop and ask the owner."
            )

    def add(self, entry: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")


def load_key() -> None:
    """Put ANTHROPIC_API_KEY into this process from .env when the shell has none. Never echoed."""
    if os.environ.get("ANTHROPIC_API_KEY") or not Path(".env").exists():
        return
    for line in Path(".env").read_text().splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "ANTHROPIC_API_KEY" and value.strip():
            os.environ["ANTHROPIC_API_KEY"] = value.strip()


def make_client():
    import anthropic

    load_key()
    return anthropic.Anthropic(max_retries=4)


def params(
    model: str, effort: str, system: str, content: list[dict], schema: dict, max_tokens: int
):
    return {
        "model": model,
        "max_tokens": max_tokens,
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": content}],
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    }


def schema_for(model_cls) -> dict:
    from anthropic import transform_schema

    return transform_schema(model_cls)


@dataclass
class Result:
    custom_id: str
    text: str | None = None  # the JSON the model returned
    error: str | None = None
    usage: dict = field(default_factory=dict)
    usd: Decimal = Decimal(0)
    seconds: float | None = None  # per call (direct) or the whole batch's wall time


def _text(message) -> tuple[str | None, str | None]:
    if message.stop_reason == "refusal":
        return None, "refused"
    if message.stop_reason == "max_tokens":
        return None, "hit max_tokens"
    text = next((b.text for b in message.content if b.type == "text"), None)
    return (text, None) if text else (None, "no text block")


def _usage(message) -> dict:
    u = message.usage
    return {
        k: getattr(u, k, None) or 0
        for k in (
            "input_tokens",
            "output_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        )
    }


def run(
    requests: list[dict],
    *,
    client,
    ledger: Ledger,
    prices: dict[str, dict[str, Decimal]],
    kind: str,
    batch: bool,
    estimate: Decimal,
    workers: int = 4,
    poll_seconds: float = 15,
) -> dict[str, Result]:
    """requests: [{"custom_id", "params"}]. Guards the cap on the estimate, then on every result."""
    ledger.guard(estimate)
    out: dict[str, Result] = {}

    def book(r: Result, model: str) -> None:
        r.usd = cost_usd(prices[model], r.usage, batch)
        ledger.add(
            {
                "kind": kind,
                "model": model,
                "custom_id": r.custom_id,
                "batch": batch,
                "usd": str(r.usd),
                "seconds": r.seconds,
                "error": r.error,
                **r.usage,
            }
        )
        out[r.custom_id] = r

    models = {q["custom_id"]: q["params"]["model"] for q in requests}
    if not batch:

        def one(q: dict) -> Result:
            t = time.monotonic()
            try:
                m = client.messages.create(**q["params"])
            except Exception as e:  # noqa: BLE001 - recorded per document, never hides cost
                return Result(q["custom_id"], error=f"{type(e).__name__}: {e}")
            text, err = _text(m)
            return Result(q["custom_id"], text, err, _usage(m), seconds=time.monotonic() - t)

        with ThreadPoolExecutor(workers) as pool:
            for r in pool.map(one, requests):
                book(r, models[r.custom_id])
        return out

    t = time.monotonic()
    created = client.messages.batches.create(requests=requests)
    while client.messages.batches.retrieve(created.id).processing_status != "ended":
        time.sleep(poll_seconds)
    wall = time.monotonic() - t
    for item in client.messages.batches.results(created.id):
        r = Result(item.custom_id, seconds=wall)
        if item.result.type == "succeeded":
            r.usage = _usage(item.result.message)
            r.text, r.error = _text(item.result.message)
        else:
            err = getattr(getattr(item.result, "error", None), "error", None)
            r.error = f"{item.result.type}: {getattr(err, 'message', '')}".rstrip(": ")
        book(r, models[r.custom_id])
    return out
