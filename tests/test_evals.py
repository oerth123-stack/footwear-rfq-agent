"""Session 2 chunk 3: the scorer itself. A perfect read must score 100%, a failed read 0%."""

import json
from pathlib import Path

from oracle import oracle

from rfp_agent.award import load_award_config
from rfp_agent.cli import _inputs
from rfp_agent.evals import score
from rfp_agent.reader import save_read, to_quote

SRC = Path("data/sample")
INP, _ = _inputs(SRC, Path("config/landed.toml"))
AC = load_award_config(Path("config/award.toml"))
KEYS = {p.stem: json.loads(p.read_text()) for p in sorted((SRC / "keys").glob("*.json"))}
PACKS = {t.style_id: t for t in INP.event.tech_packs}


def _write(folder: Path, perfect: bool) -> None:
    for qid, key in KEYS.items():
        fid, sid = qid.split("_")
        rec = {"quote_id": qid, "model": "m", "usd": "0.01", "seconds": 2.0, "usage": {},
               "error": None, "quote": None, "reader_flags": [], "unverified_sources": [],
               "read": None}  # fmt: skip
        if perfect:
            read = oracle(key)
            q, flags = to_quote(read, qid, fid, PACKS[sid], INP.event.reply_deadline)
            rec.update(
                quote=q.model_dump(mode="json"),
                reader_flags=[f.model_dump(mode="json") for f in flags],
                read=read.model_dump(),
            )
        else:
            rec["error"] = "refused"
        save_read(folder, qid, rec)


def test_perfect_reads_score_full_marks(tmp_path):
    _write(tmp_path, perfect=True)
    r = score(INP.event, INP.cfg, INP.hts, AC, SRC, tmp_path)
    assert r["field_accuracy"] == r["cell_state_accuracy"] == "100.0%"
    assert r["landed_exact_to_cent"] == "100.0%" and r["landed_withheld_mismatch"] == 0
    assert r["winner_agreement"] == r["ranking_agreement"] == "6/6"
    assert r["faults_seeded"] == 22 and r["faults_caught_share"] == "100.0%"
    assert r["extra_flags"] == [] and r["instruction_flag_on_other_quotes"] == []
    assert r["planted_instruction"] == {"INB_S03": {"flagged": True, "factory_promoted": False}}
    assert r["usd"] == "0.4200" and r["seconds_per_document"] == 2.0


def test_failed_reads_score_zero(tmp_path):
    _write(tmp_path, perfect=False)
    r = score(INP.event, INP.cfg, INP.hts, AC, SRC, tmp_path)
    assert r["read_ok"] == 0 and r["field_accuracy"] == "0.0%"
    assert r["faults_caught"] == 0 and r["planted_instruction"]["INB_S03"]["flagged"] is False
