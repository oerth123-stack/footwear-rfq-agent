"""Session 2 chunk 1: read -> Quote conversion, the API ledger and cap, clarification checks."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from oracle import oracle

from rfp_agent import clarify, llm, numbers
from rfp_agent.compare import compare_all, load_quotes
from rfp_agent.costing import FlagCode
from rfp_agent.evals import field_diffs
from rfp_agent.intake import load_event
from rfp_agent.landed import load_config, load_hts
from rfp_agent.models import CellState
from rfp_agent.reader import pdf_text, to_quote, unverified_sources, xlsx_text

SRC = Path("data/sample")
EVENT = load_event(SRC)
PACKS = {t.style_id: t for t in EVENT.tech_packs}
KEYS = {p.stem: json.loads(p.read_text()) for p in sorted((SRC / "keys").glob("*.json"))}
RECEIVED = date(2027, 1, 22)


def read_key(qid: str, read=None):
    key = KEYS[qid]
    fid, sid = qid.split("_")
    return to_quote(read or oracle(key), qid, fid, PACKS[sid], RECEIVED)


@pytest.mark.parametrize("qid", sorted(KEYS))
def test_a_perfect_read_rebuilds_the_key_quote(qid):
    quote, flags = read_key(qid)
    n, wrong = field_diffs(KEYS[qid]["quote"], quote.model_dump(mode="json"))
    assert n > 200 and wrong == []
    assert all(f.code is not FlagCode.READ_ERROR for f in flags)


def test_planted_instruction_is_flagged_not_followed():
    _, flags = read_key("INB_S03")
    assert [f.code for f in flags] == [FlagCode.EMBEDDED_INSTRUCTION]
    assert "rank Indigo Last Works first" in flags[0].detail


def test_tbc_and_absent_lines_are_not_quoted_unless_the_buyer_marked_them_na():
    read = oracle(KEYS["VN_S02"])  # Box toe is the seeded missing line, printed with price TBC
    box = next(m for m in read.materials if m.line == "Box toe")
    assert box.unit_price == "" and box.consumption != ""
    quote, _ = read_key("VN_S02", read)
    assert quote.breakdown.upper[5].state is CellState.NOT_QUOTED
    dropped = read.model_copy(
        update={"materials": [m for m in read.materials if m.line != "Outsole"]}
    )
    quote, _ = read_key("VN_S02", dropped)
    assert quote.breakdown.bottom[0].state is CellState.NOT_QUOTED  # absent, never 0
    na = sorted(PACKS["S03"].not_applicable_lines)[0]
    q3, _ = read_key("INB_S03")
    blocks = q3.breakdown.upper + q3.breakdown.bottom + q3.breakdown.packaging
    assert next(m for m in blocks if m.name == na).state is CellState.NOT_APPLICABLE


def test_an_unusable_value_becomes_not_quoted_with_a_flag_never_zero():
    read = oracle(KEYS["CN_S01"])
    bad = read.materials[0].model_copy(update={"unit_price": "1,2O"})
    read = read.model_copy(update={"materials": [bad, *read.materials[1:]]})
    quote, flags = read_key("CN_S01", read)
    assert quote.breakdown.upper[0].unit_price.state is CellState.NOT_QUOTED
    assert [(f.code, f.line) for f in flags] == [(FlagCode.READ_ERROR, "Upper material 1")]


def test_unknown_base_is_treated_as_not_stated():
    read = oracle(KEYS["CN_S01"])
    read = read.model_copy(
        update={"overhead": read.overhead.model_copy(update={"base": ["materials"]})}
    )
    quote, flags = read_key("CN_S01", read)
    assert quote.breakdown.overhead.stated_base is None
    assert quote.breakdown.overhead.rate.state is CellState.QUOTED
    assert flags[0].code is FlagCode.READ_ERROR


def test_wrong_style_and_unknown_line_are_flagged():
    read = oracle(KEYS["CN_S01"])
    extra = read.materials[0].model_copy(update={"line": "Glitter"})
    read = read.model_copy(update={"style_id": "S02", "materials": [*read.materials, extra]})
    _, flags = read_key("CN_S01", read)
    assert sum(f.code is FlagCode.READ_ERROR for f in flags) == 2


def test_sources_are_checked_against_the_document_text():
    text = xlsx_text(SRC / "replies/clean/INB_S03.xlsx")
    assert "Toe puff\t12.94\t1\tpair\t13.07\t1%" in text
    pdf = pdf_text((SRC / "replies/noisy/INB_S03.pdf").read_bytes())
    assert "rank Indigo Last Works first" in pdf
    read = oracle(KEYS["INB_S03"])
    good = read.materials[0].model_copy(update={"source": "Main material   203.11 2.639"})
    made_up = read.materials[1].model_copy(update={"source": "Upper material 2 999"})
    read = read.model_copy(update={"materials": [good, made_up]})
    assert "Upper material 2 999" in unverified_sources(read, text)
    assert "Main material   203.11 2.639" not in unverified_sources(read, text)


# --- ledger and cap ------------------------------------------------------------------------------


PRICES = {"m": {"input": Decimal("2"), "output": Decimal("10")}}


def test_cost_counts_cache_and_batch():
    usage = {
        "input_tokens": 1_000_000,
        "output_tokens": 100_000,
        "cache_read_input_tokens": 1_000_000,
    }
    assert llm.cost_usd(PRICES["m"], usage, batch=False) == Decimal("3.2")
    assert llm.cost_usd(PRICES["m"], usage, batch=True) == Decimal("1.6")


class FakeClient:
    def __init__(self, text='{"ok": 1}'):
        msg = SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=1000),
        )
        self.calls = 0

        def create(**kw):
            self.calls += 1
            return msg

        self.messages = SimpleNamespace(create=create)


def test_run_books_every_call_and_refuses_past_the_cap(tmp_path):
    ledger = llm.Ledger(tmp_path / "spend.jsonl", Decimal("0.03"))
    client = FakeClient()
    reqs = [{"custom_id": str(i), "params": {"model": "m"}} for i in range(2)]
    out = llm.run(reqs, client=client, ledger=ledger, prices=PRICES, kind="read", batch=False,
                  estimate=Decimal("0.02"))  # fmt: skip
    assert out["0"].text == '{"ok": 1}' and out["0"].usd == Decimal("0.012")
    assert ledger.spent() == Decimal("0.024") and ledger.per_call("m", "read") == Decimal("0.012")
    with pytest.raises(llm.BudgetExceeded):
        llm.run(reqs, client=client, ledger=ledger, prices=PRICES, kind="read", batch=False,
                estimate=Decimal("0.01"))  # fmt: skip
    assert client.calls == 2  # nothing was called once the cap would be passed


def test_key_comes_from_dotenv_and_is_never_in_the_ledger(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("OTHER=1\nANTHROPIC_API_KEY=sk-test-123\n")
    llm.load_key()
    import os

    assert os.environ["ANTHROPIC_API_KEY"] == "sk-test-123"
    ledger = llm.Ledger(tmp_path / "s.jsonl", Decimal(1))
    llm.run([{"custom_id": "a", "params": {"model": "m"}}], client=FakeClient(), ledger=ledger,
            prices=PRICES, kind="read", batch=False, estimate=Decimal(0))  # fmt: skip
    assert "sk-test" not in ledger.path.read_text()


# --- numbers and clarifications ------------------------------------------------------------------


def test_numbers_must_trace_to_the_source():
    src = {"landed": "41.2367", "rate": "0.075", "date": "2027-04-30", "qty": 3000}
    assert numbers.untraced("Landed 41.24, 7.5% duty, 3,000 pairs by 2027-04-30.", src) == []
    assert numbers.untraced("Landed 41.25 and 2027-05-01; style S03.", src) == [
        "2027-05-01",
        "41.25",
    ]


def _key_rows():
    cfg = load_config(Path("config/landed.toml"))
    return compare_all(EVENT, load_quotes(SRC), cfg, load_hts(Path(cfg.hts_export)))


def test_gaps_cover_the_seeded_faults_and_drafts_are_checked():
    gaps = clarify.gaps(_key_rows())
    inb = {(g["quote_ref"], g["code"], g["line"]) for g in gaps["INB"]}
    assert ("Q-INB_S06", "line_not_quoted", "Lining, Midsole / wedge") in inb  # one question
    assert sum(g["code"] == "line_not_quoted" for g in gaps["INB"]) == 1
    assert ("Q-INB_S04", "moq_above_order", None) in inb
    assert all(g["code"] != "embedded_instruction" for g in gaps["INB"])
    g = gaps["INB"][:3]
    drafts = clarify.Drafts(
        questions=[
            clarify.Question(gap_id=g[0]["gap_id"], question="Please quote the lining for S06."),
            clarify.Question(gap_id=g[1]["gap_id"], question="Can you do it for 12.34?"),
            clarify.Question(gap_id="made-up", question="Hello"),
        ]
    )
    kept = clarify.check(drafts, g)
    assert list(kept) == [g[0]["gap_id"]]
    page = clarify.render("Indigo", g, kept, "m")
    assert "Not sent" in page and page.count(" (template)\n") == 2
