"""Session 2 chunk 2: the memo number check and the self-contained comparison sheet."""

import json
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from rfp_agent import llm
from rfp_agent.award import load_award_config, recommend, to_json
from rfp_agent.cli import _demo_scenarios, _inputs
from rfp_agent.compare import compare_all
from rfp_agent.compare import to_json as table_json
from rfp_agent.memo import write_memo
from rfp_agent.sheet import render

SRC = Path("data/sample")
PRICES = {"m": {"input": Decimal("2"), "output": Decimal("10")}}


def _inputs_and_recs():
    inp, _ = _inputs(SRC, Path("config/landed.toml"))
    table = compare_all(inp.event, inp.quotes, inp.cfg, inp.hts)
    recs = recommend(inp.event, table, load_award_config(Path("config/award.toml")))
    return inp, table, recs


class ScriptedClient:
    """Returns the given memo drafts in turn."""

    def __init__(self, *drafts):
        self.drafts = list(drafts)
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        text = json.dumps({"markdown": self.drafts.pop(0)})
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=10, output_tokens=10),
        )


def _folder(tmp_path):
    _, table, recs = _inputs_and_recs()
    (tmp_path / "recommendation.json").write_text(to_json(recs))
    (tmp_path / "comparison.json").write_text(table_json(table))
    return tmp_path


def _run(folder, client):
    ledger = llm.Ledger(folder / "spend.jsonl", Decimal(1))
    return write_memo(folder, model="m", effort="low", client=client, ledger=ledger, prices=PRICES)


def test_memo_with_only_stored_numbers_is_written(tmp_path):
    folder = _folder(tmp_path)
    path, bad = _run(
        folder, ScriptedClient("S01: Saffron Welt, 20.11 per pair, +1.62 vs runner-up.")
    )
    assert bad == [] and path.read_text().startswith("S01: Saffron Welt, 20.11")


def test_memo_with_an_invented_number_is_retried_then_rejected(tmp_path):
    folder = _folder(tmp_path)
    path, bad = _run(folder, ScriptedClient("Saves 9,999.99 in total.", "Still 123.45."))
    assert path is None and bad == ["123.45"]
    assert not (folder / "award_memo.md").exists()
    assert "Untraced numbers: 123.45" in (folder / "award_memo.rejected.md").read_text()


def test_memo_retry_can_recover(tmp_path):
    folder = _folder(tmp_path)
    path, _ = _run(folder, ScriptedClient("Sum is 4,321.00.", "S01 lands at 20.11 per pair."))
    assert path is not None and not (folder / "award_memo.rejected.md").exists()


def test_sheet_is_self_contained_and_shows_five_steps_in_order():
    inp, table, recs = _inputs_and_recs()
    html = render(inp.event, table, _demo_scenarios(inp), recs)
    heads = re.findall(r'<h2 id="(\w+)">', html)
    assert heads == ["intake", "normalization", "landed", "scenarios", "award"]
    assert not re.search(r"(src|href)=['\"]https?:", html) and "<script" not in html
    for t in inp.event.tech_packs:
        assert f"<h3>{t.style_id}" in html
    assert "(42.53)" in html  # a muted (incomplete) quote is shown in parentheses
    assert "blocked: validity_expired" in html and "nothing was sent" in html
