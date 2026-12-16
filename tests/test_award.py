"""Chunk 6: award recommendation, recorded award, demo. Score literals are Fable's hand-worked
chunk-6 answers on the frozen fixture (DECISIONS.md "Chunk 6 design")."""

import json
from datetime import UTC, datetime
from decimal import Decimal as D
from pathlib import Path

import pytest
from test_landed import DATA, EVENT, FIX, HTS, ROOT
from typer.testing import CliRunner

from rfp_agent.award import (
    AwardRefused,
    load_award_config,
    recommend,
    record_award,
    render_markdown,
    to_json,
)
from rfp_agent.cli import app
from rfp_agent.compare import compare_all, load_quotes

CFG = load_award_config(ROOT / "config/award.toml")
RECS = recommend(EVENT, compare_all(EVENT, load_quotes(DATA), FIX, HTS), CFG)
BY = {r.style_id: r for r in RECS}
NOW = datetime(2027, 2, 1, 9, 0, tzinfo=UTC)


def scores(sid):
    return [(s.factory_id, s.score) for s in BY[sid].ranked]


def test_winners_and_scores_on_the_fixture():
    assert {r.style_id: r.winner for r in RECS} == {
        "S01": "KH", "S02": "MX", "S03": "KH", "S04": "KH", "S05": "MX", "S06": "MX",
    }  # fmt: skip
    assert scores("S01")[:3] == [("KH", D("99.04")), ("MX", D("94.15")), ("CN", D("37.35"))]
    assert scores("S02")[:3] == [("MX", D("98.20")), ("KH", D("85.08")), ("CN", D("37.78"))]
    assert scores("S03")[:2] == [("KH", D("98.80")), ("VN", D("28.90"))]
    assert scores("S05")[0] == ("MX", D("95.20"))
    assert scores("S06")[:2] == [("MX", D("96.40")), ("KH", D("77.26"))]


def test_s04_parts_worked_by_hand():
    """KH 42.81: cost 100; buffer 65 -> 100; MOQ 1200/1200 - 1 = 0; capacity 1 - 1200/25000 = 95.20;
    no faults. 50 + 20 + 0 + 9.52 + 10 = 89.52. MX 43.82: premium 2.36% -> 76.40; MOQ 500 -> 100;
    capacity 88.00 -> 87.00. CN 46.31: premium 8.18% -> 18.20; double_dip -> 75 -> 46.45."""
    kh, mx, cn = BY["S04"].ranked[:3]
    assert kh.parts == {
        "landed_cost": D("100.00"), "delivery_fit": D("100.00"), "moq_fit": D("0.00"),
        "capacity_headroom": D("95.20"), "quote_completeness": D("100"),
    }  # fmt: skip
    assert (kh.score, mx.score, cn.score) == (D("89.52"), D("87.00"), D("46.45"))
    assert (mx.parts["landed_cost"], cn.parts["quote_completeness"]) == (D("76.40"), D("75"))


def test_blocked_rows_are_listed_not_scored():
    assert {s.factory_id: s.blocked for s in BY["S03"].blocked} == {
        "MX": ["incomplete", "validity_expired"],
        "INA": ["lead_time_misses_delivery"],
        "PT": ["incomplete"],
    }
    assert all(s.score is None for s in BY["S03"].blocked)
    assert BY["S04"].blocked[0].blocked == ["lead_time_misses_delivery", "moq_above_order"]


def test_reasons_are_templates_over_numbers():
    r = BY["S03"].reasons
    assert r[0].endswith(
        "is recommended for S03 (3,000 pairs, due 2027-07-01): score 98.80 of 100."
    )
    assert r[1] == "Landed 32.44/pair, 97,320.00 for the order: the lowest eligible landed cost."
    assert any("0.50/pair cheaper (1,500.00 over the order) but blocked: incomplete, "
               "validity_expired" in line for line in r)  # fmt: skip


def test_concentration_flag_on_mexico():
    for sid in ("S02", "S05", "S06"):
        conc = [f for f in BY[sid].ranked[0].flags if f.code == "concentration"]
        assert conc and "10,200 pairs = 102.00% of one month's capacity (10,000)" in conc[0].detail
    assert not [f for f in BY["S01"].ranked[0].flags if f.code == "concentration"]  # KH 26.40%


def test_weights_must_sum_to_100(tmp_path):
    bad = (ROOT / "config/award.toml").read_text().replace("landed_cost = 50", "landed_cost = 40")
    (tmp_path / "a.toml").write_text(bad)
    with pytest.raises(ValueError):
        load_award_config(tmp_path / "a.toml")


# --- the recorded award ---------------------------------------------------------------------------


def award(path, **kw):
    args = dict(now=NOW, landed_as_of="2027-02-01", reason=None) | kw
    return record_award(path, EVENT, RECS, **args)


def test_award_as_recommended(tmp_path):
    e = award(tmp_path / "a.jsonl", style_id="S01", factory_id="KH", approver="  Pat Lee ")
    assert (e["approver"], e["is_override"], e["landed_per_pair"], e["landed_per_style"],
            e["score"]) == ("Pat Lee", False, "21.73", "52152.00", "99.04")  # fmt: skip
    assert (e["decided_at"], e["award_id"], e["supersedes"]) == (
        "2027-02-01T09:00:00+00:00", f"{EVENT.rfp_id}-S01-1", None,
    )  # fmt: skip
    assert len(e["recommendation_sha256"]) == 64


@pytest.mark.parametrize("approver", ["", "   ", None])
def test_award_refused_without_a_named_approver(tmp_path, approver):
    with pytest.raises(AwardRefused):
        award(tmp_path / "a.jsonl", style_id="S01", factory_id="KH", approver=approver)
    assert not (tmp_path / "a.jsonl").exists()


def test_override_needs_a_reason(tmp_path):
    p = tmp_path / "a.jsonl"
    with pytest.raises(AwardRefused):
        award(p, style_id="S04", factory_id="MX", approver="Pat Lee")
    e = award(p, style_id="S04", factory_id="MX", approver="Pat Lee", reason="tooling in place")
    got = [e[k] for k in ("is_override", "recommended_factory_id", "landed_per_pair",
                          "landed_per_style", "score")]  # fmt: skip
    assert got == [True, "KH", "43.82", "52584.00", "87.00"]
    b = award(p, style_id="S03", factory_id="MX", approver="Pat Lee", reason="will re-quote")
    assert (b["blockers_acknowledged"], b["score"]) == (["incomplete", "validity_expired"], None)
    again = award(p, style_id="S04", factory_id="KH", approver="Pat Lee")
    assert again["supersedes"] == e["award_id"]
    assert len(p.read_text().splitlines()) == 3  # append-only


def test_award_refuses_unknown_factory(tmp_path):
    with pytest.raises(AwardRefused):
        award(tmp_path / "a.jsonl", style_id="S01", factory_id="ZZ", approver="Pat Lee")


# --- command line ---------------------------------------------------------------------------------


def test_cli_award_refuses_without_approver_and_writes_nothing(tmp_path):
    r = CliRunner().invoke(app, ["award", "--style", "S01", "--factory", "KH",
                                 "--out", str(tmp_path)])  # fmt: skip
    assert r.exit_code == 2
    assert not list(tmp_path.rglob("awards.jsonl"))


def test_demo_is_deterministic_and_records_no_award(tmp_path):
    runs = []
    for name in ("a", "b"):
        r = CliRunner().invoke(app, ["demo", "--out", str(tmp_path / name)])
        assert r.exit_code == 0, r.output
        runs.append(r.output.replace(str(tmp_path / name), "OUT"))
    a, b = (tmp_path / n / EVENT.rfp_id for n in ("a", "b"))
    names = sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file())
    assert names == sorted(p.relative_to(b) for p in b.rglob("*") if p.is_file())
    for n in names:
        assert (a / n).read_bytes() == (b / n).read_bytes(), n
    assert runs[0] == runs[1]
    for f in ("comparison.md", "scenarios.md", "recommendation.md", "recommendation.json"):
        assert (a / f).exists(), f
    assert not list(tmp_path.rglob("awards.jsonl"))
    assert "nothing was sent" in runs[0]
    assert "If India's tariff rises 15 points" in (a / "recommendation.md").read_text()


def test_outputs_render(tmp_path):
    md = render_markdown(EVENT, RECS)
    assert "| 1 |" in md and "blocked: incomplete, validity_expired" in md
    assert json.loads(to_json(RECS))[0]["style_id"] == "S01"
    assert Path(ROOT / "config/award.toml").read_text().count("CONFIRM with owner") >= 4


def test_fit_flags_never_count_as_quote_faults(tmp_path):
    """If MOQ stops blocking, PT on S02 is scored: the MOQ gap shows in moq_fit, not as a fault."""
    txt = (ROOT / "config/award.toml").read_text().replace('"moq_above_order", ', "")
    (tmp_path / "a.toml").write_text(txt)
    recs = recommend(EVENT, compare_all(EVENT, load_quotes(DATA), FIX, HTS),
                     load_award_config(tmp_path / "a.toml"))  # fmt: skip
    pt = next(s for r in recs if r.style_id == "S02" for s in r.ranked if s.factory_id == "PT")
    assert (pt.parts["moq_fit"], pt.parts["quote_completeness"]) == (D("0.00"), D("100"))


# --- Fable chunk-6 review: gaps its mutation run found -------------------------------------------


def test_json_flags_are_plain_codes():
    data = json.loads(to_json(RECS))
    flag = next(f for r in data for s in r["ranked"] for f in s["flags"])
    assert set(flag) >= {"code", "detail"} and "FlagCode" not in json.dumps(data)


def test_demo_bytes_match_across_processes_and_hash_seeds(tmp_path):
    import os
    import subprocess
    import sys

    outs = []
    for seed in ("1", "2"):
        out = tmp_path / seed
        env = os.environ | {"PYTHONHASHSEED": seed}
        subprocess.run([sys.executable, "-m", "rfp_agent", "demo", "--out", str(out)],
                       cwd=ROOT, env=env, check=True, capture_output=True)  # fmt: skip
        outs.append(out / EVENT.rfp_id)
    a, b = outs
    names = sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file())
    assert names and names == sorted(p.relative_to(b) for p in b.rglob("*") if p.is_file())
    assert [n for n in names if (a / n).read_bytes() != (b / n).read_bytes()] == []


def real_recs():
    from rfp_agent.landed import load_config

    real = load_config(ROOT / "config/landed.toml")
    return recommend(EVENT, compare_all(EVENT, load_quotes(DATA), real, HTS), CFG)


def test_real_config_s03_score_beats_cheaper_landed_and_flags_close_call():
    """Sample-data check (moves if CONFIRM values change). KH 93.20 vs INB 92.00: INB is 0.36/pair
    cheaper but arrives with a 21-day buffer (delivery 70.00), so KH ranks first by 1.20 points."""
    s03 = next(r for r in real_recs() if r.style_id == "S03")
    kh, inb = s03.ranked[:2]
    assert (kh.factory_id, kh.score, inb.factory_id, inb.score) == ("KH", D("93.20"), "INB",
                                                                   D("92.00"))  # fmt: skip
    assert inb.landed < kh.landed and inb.parts["delivery_fit"] == D("70.00")
    assert "close_call" in {f.code for f in kh.flags}
    assert "new_factory" in {f.code for f in inb.flags}


def test_new_factory_flag_only_on_new_factories():
    new = {f.factory_id for f in EVENT.factories if f.new_factory}
    for r in RECS:
        for s in [*r.ranked, *r.blocked]:
            assert ("new_factory" in {f.code for f in s.flags}) == (s.factory_id in new)


def test_no_close_call_or_high_capacity_on_the_fixture_and_thresholds_work(tmp_path):
    codes = {f.code for r in RECS for s in r.ranked for f in s.flags}
    assert not codes & {"close_call", "capacity_use_high"}
    txt = (ROOT / "config/award.toml").read_text().replace("capacity_use_warn = 0.50",
                                                           "capacity_use_warn = 0.48")  # fmt: skip
    (tmp_path / "a.toml").write_text(txt)
    recs = recommend(EVENT, compare_all(EVENT, load_quotes(DATA), FIX, HTS),
                     load_award_config(tmp_path / "a.toml"))  # fmt: skip
    mx05 = next(s for r in recs if r.style_id == "S05" for s in r.ranked if s.factory_id == "MX")
    assert "capacity_use_high" in {f.code for f in mx05.flags}  # 4,800 / 10,000 = 48%


def test_withheld_landed_cost_blocks():
    from test_landed import fixture

    rows = [t.model_dump() | ({"rate": None} if t.country == "VN" else {}) for t in FIX.tariff]
    recs = recommend(EVENT, compare_all(EVENT, load_quotes(DATA), fixture(tariff=rows), HTS), CFG)
    vn = next(s for s in recs[3].blocked if s.factory_id == "VN")
    assert vn.blocked[0].startswith("withheld")


def test_supersedes_the_latest_and_blank_reason_is_refused(tmp_path):
    p = tmp_path / "a.jsonl"
    ids = [award(p, style_id="S01", factory_id="KH", approver="Pat Lee")["award_id"]
           for _ in range(3)]  # fmt: skip
    assert award(p, style_id="S01", factory_id="KH", approver="Pat Lee")["supersedes"] == ids[-1]
    with pytest.raises(AwardRefused):
        award(p, style_id="S04", factory_id="MX", approver="Pat Lee", reason="   ")


def test_reasons_say_when_a_price_is_an_estimate():
    s01 = next(r for r in real_recs() if r.style_id == "S01")
    assert s01.winner == "INA" and any("tier-table estimate" in line for line in s01.reasons)
    assert (
        s01.ranked[1].numbers["vs_winner_per_order"]
        == (s01.ranked[1].landed - s01.ranked[0].landed) * 2400
    )
