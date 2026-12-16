"""The web app's request handlers, driven in-process through WSGI on the sample answer keys."""

import io
import json
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

import pytest

from rfp_agent.compare import load_quotes
from rfp_agent.web import App, parse_quote, quote_form

SRC = Path("data/sample")


def models_toml(tmp_path: Path, cap: str = "10.00") -> Path:
    text = Path("config/models.toml").read_text()
    text = text.replace('ledger = "out/api_spend.jsonl"', f'ledger = "{tmp_path / "spend.jsonl"}"')
    text = text.replace("cap_usd = 10.00", f"cap_usd = {cap}")
    p = tmp_path / "models.toml"
    p.write_text(text)
    return p


def no_client():
    raise AssertionError("no model call expected")


@pytest.fixture
def app(tmp_path):
    return App(src=SRC, out=tmp_path / "out", models_config=models_toml(tmp_path),
               client_factory=no_client)  # fmt: skip


def call(app, method, path, data=None, query="", body=None, ctype=None):
    if data is not None:
        body = urlencode(data, doseq=True).encode()
        ctype = "application/x-www-form-urlencoded"
    body = body or b""
    env = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(body)),
        "CONTENT_TYPE": ctype or "",
        "wsgi.input": io.BytesIO(body),
    }
    got = {}

    def start(status, headers):
        got.update(status=status, headers=dict(headers))

    html = b"".join(app(env, start)).decode()
    return got["status"], got["headers"], html


PAGES = ["/", "/setup", "/style/S01", "/style/S06", "/quotes/VN_S01", "/quotes/VN_S01/edit",
         "/quotes/new", "/clarifications"]  # fmt: skip


@pytest.mark.parametrize("path", PAGES)
def test_every_page_renders(app, path):
    status, _, html = call(app, "GET", path)
    assert status == "200 OK", html[-2000:]
    assert 'aria-current="page"' in html or path.startswith("/quotes/")


def test_unknown_page_is_404(app):
    assert call(app, "GET", "/nope")[0].startswith("404")
    assert call(app, "GET", "/style/S99")[0].startswith("404")


@pytest.mark.parametrize(
    "path,query,to",
    [("/quotes", "", "/"), ("/compare", "style=S03", "/style/S03"), ("/scenarios", "", "/"),
     ("/scenarios/saved", "", "/"), ("/award", "", "/")],
)  # fmt: skip
def test_old_step_pages_redirect(app, path, query, to):
    status, headers, _ = call(app, "GET", path, query=query)
    assert status.startswith("303") and headers["Location"] == to


def form_of(q):
    return {k: [v] for k, v in quote_form(q).items()}


def test_quote_form_round_trips_every_key_quote():
    for q in load_quotes(SRC):
        assert parse_quote(form_of(q), q.factory_id, q.style_id) == q, q.quote_id


def test_hand_entry_fills_a_blank_and_the_engine_reprices_it(app, tmp_path):
    q = next(q for q in load_quotes(SRC) if q.quote_id == "VN_S01")
    form = form_of(q)
    form["upper.2.price"] = [""]  # Lining left blank: not quoted, never zero
    status, headers, _ = call(app, "POST", "/quotes/VN_S01/edit", form)
    assert status.startswith("303") and headers["Location"] == "/quotes/VN_S01?saved=1"
    saved = json.loads((tmp_path / "out/RFP-2027-FW-01/app/quotes/VN_S01.json").read_text())
    assert saved["model"] == "hand entry"
    _, _, html = call(app, "GET", "/quotes/VN_S01")
    assert "incomplete: Lining" in html
    _, _, html = call(app, "GET", "/style/S01")
    assert "hand entry" in html and '<span class="nq">Lining</span>' in html


@pytest.mark.parametrize(
    "field,value,message",
    [
        ("upper.0.price", "abc", "is not a number"),
        ("upper.0.waste", "n/a", "mixed inputs are rejected"),
        ("quantity", "12.5", "is not a whole number"),
        ("size_run", "6-100", "size:pairs"),
        ("overhead.base", "upper, rent", "unknown base rent"),
    ],
)
def test_hand_entry_validation_errors_rerender_with_400(app, tmp_path, field, value, message):
    q = next(q for q in load_quotes(SRC) if q.quote_id == "VN_S01")
    form = form_of(q)
    form[field] = [value]
    status, _, html = call(app, "POST", "/quotes/VN_S01/edit", form)
    assert status.startswith("400") and message in html
    assert f'value="{value}"' in html  # the buyer's input is kept
    assert not (tmp_path / "out/RFP-2027-FW-01/app/quotes").exists()


def test_new_quote_needs_a_factory_of_this_rfp(app):
    status, _, html = call(app, "POST", "/quotes/new", {"factory": "ZZ", "style": "S01"})
    assert status.startswith("400") and "pick a factory" in html


def setup_form(app):
    """The setup page's own field values, as the browser would post them."""
    ev = app.event()
    form = {"title": ev.title, "issued": str(ev.issued), "reply_deadline": str(ev.reply_deadline),
            "decision_date": str(ev.decision_date)}  # fmt: skip
    orders = {o.style_id: o for o in ev.order}
    for i, t in enumerate(ev.tech_packs):
        o, p = orders[t.style_id], f"s{i}."
        form |= {p + "id": t.style_id, p + "name": t.name, p + "gender": t.gender,
                 p + "construction": t.construction, p + "hts": t.hts_number, p + "upper": t.upper,
                 p + "lining": t.lining, p + "bottom": t.bottom, p + "scale": t.size_scale,
                 p + "thickness": t.upper_thickness or "", p + "heel": str(t.heel_height_mm or ""),
                 p + "colorways": ", ".join(t.colorways), p + "qty": str(o.quantity_pairs),
                 p + "run": ", ".join(f"{s}:{n}" for s, n in o.size_run.pairs.items()),
                 p + "delivery": str(o.delivery_date)}  # fmt: skip
    for i, f in enumerate(ev.factories):
        p = f"f{i}."
        form |= {p + "id": f.factory_id, p + "name": f.name, p + "country": f.country,
                 p + "port": f.origin_port, p + "currency": f.currency, p + "address": f.address,
                 p + "labor": str(f.labor_rate_per_minute),
                 p + "tiers": ", ".join(f"{t.min_pairs}:{t.fob_adjustment}" for t in f.moq_tiers),
                 p + "capacity": str(f.monthly_capacity_pairs),
                 p + "lead": str(f.lead_time_days)}  # fmt: skip
        if f.new_factory:
            form[p + "new"] = "1"
    return form


def test_setup_saves_through_intake_and_keeps_the_event(app, tmp_path):
    before = app.event()
    status, headers, _ = call(app, "POST", "/setup", setup_form(app))
    assert status.startswith("303"), headers
    folder = tmp_path / "out/RFP-2027-FW-01"
    assert (folder / "bid_packages/VN/RFQ-2027-FW-01_VN_Package_v1.zip").exists()
    after = app.event()
    assert after.tech_packs == before.tech_packs and after.order == before.order
    assert after.factories == before.factories


def test_setup_edits_address_thickness_and_heel(app, tmp_path):
    html = call(app, "GET", "/setup")[2]
    assert 'aria-label="Factory address"' in html and 'aria-label="Heel height in mm"' in html
    form = setup_form(app)
    form |= {"f0.address": "1 New Road, Test City", "s0.thickness": "0.9-1.1 mm", "s0.heel": "20"}
    assert call(app, "POST", "/setup", form)[0].startswith("303")
    ev = app.event()
    assert ev.factories[0].address == "1 New Road, Test City"
    assert (
        ev.tech_packs[0].upper_thickness == "0.9-1.1 mm" and ev.tech_packs[0].heel_height_mm == 20
    )
    form["s0.heel"] = "2.5"
    status, _, html = call(app, "POST", "/setup", form)
    assert status.startswith("400") and "heel height" in html


def test_setup_rejects_a_quantity_the_size_run_does_not_add_up_to(app, tmp_path):
    form = setup_form(app)
    form["s0.qty"] = "9999"
    status, _, html = call(app, "POST", "/setup", form)
    assert status.startswith("400") and "size run totals" in html
    assert not (tmp_path / "out").exists()


def test_bid_grid_marks_gaps_and_the_cheapest_cell(app):
    from rfp_agent.web import bid_grid

    html = call(app, "GET", "/style/S01")[2]
    assert html.count('class="fac') == 7 and "Order total" in html
    inp, table = _table(app)
    rec = next(r for r in app.recs(inp, table) if r.style_id == "S01")
    rows = {q.factory_id: (q, c, lnd) for q, c, lnd in table["S01"]}
    cols = [{"fid": s.factory_id, "l": rows[s.factory_id][2], "blocked": s.blocked,
             "after_o": None, "after": None} for s in [*rec.ranked, *rec.blocked]]  # fmt: skip
    landed = next(r for r in bid_grid(cols) if r["key"] == "landed")
    (best,) = [c for c, x in zip(cols, landed["cells"], strict=True) if x["best"]]
    priced = [c["l"].landed_per_pair for c in cols if not c["blocked"]]
    assert best["l"].landed_per_pair == min(priced) and not best["blocked"]


def test_style_page_runs_and_saves_scenarios_without_touching_config(app, tmp_path):
    cfg_text = Path("config/landed.toml").read_text()
    tariff = {"kind": "tariff_change", "country": "IN", "points": "15", "action": "run"}
    status, _, html = call(app, "POST", "/style/S01", tariff)
    assert status == "200 OK" and "Recommendation:</b> INA → KH" in html and "(changes)" in html
    assert '<div class="scn">→ 22.52' in html  # INA S01 landed 20.11 -> 22.52
    split = {"kind": "split_award", "a": "MX", "b": "INA", "share_a": "50"}
    status, _, html = call(app, "POST", "/style/S05", {**split, "action": "run"})
    assert status == "200 OK" and "blended 11.08/pair" in html
    status, headers, _ = call(app, "POST", "/style/S05", {**split, "action": "save", "name": "s"})
    assert status.startswith("303") and headers["Location"] == "/style/S05?saved=1#scenarios"
    saved = json.loads((tmp_path / "out/RFP-2027-FW-01/app/scenarios.json").read_text())
    assert saved[0]["name"] == "s" and saved[0]["form"]["style"] == "S05"
    assert ">s<div" in call(app, "GET", "/style/S05")[2]
    assert ">s<div" not in call(app, "GET", "/style/S01")[2]  # saved under its own style
    lane = {"kind": "freight_lane", "freight_VN": "9.99", "action": "run"}
    status, _, html = call(app, "POST", "/style/S01", lane)
    assert status == "200 OK" and "VN freight: ocean at USD 9.99/pair" in html
    assert Path("config/landed.toml").read_text() == cfg_text
    call(app, "POST", "/style/S05", {"action": "delete", "delete": "1"})
    assert json.loads((tmp_path / "out/RFP-2027-FW-01/app/scenarios.json").read_text()) == []


@pytest.mark.parametrize(
    "sid,form,message",
    [
        ("S01", {"kind": "tariff_change", "country": "IN", "points": "x"}, "is not a number"),
        ("S05", {"kind": "split_award", "a": "MX", "b": "MX", "share_a": "50"},
         "two different factories"),
        ("S05", {"kind": "split_award", "a": "MX", "b": "INA", "share_a": "120"},
         "between 0 and 1"),
        ("S05", {"kind": "pull_forward", "new_date": "2027-09-01"}, "must be positive"),
        ("S01", {"kind": "freight_lane"}, "change a lane or a rate first"),
    ],
)  # fmt: skip
def test_scenario_validation_errors(app, sid, form, message):
    status, _, html = call(app, "POST", f"/style/{sid}", form)
    assert status.startswith("400") and message in html


def award(app, form):
    return call(app, "POST", "/style/" + form.pop("style"), {"action": "award", **form})


def test_award_refused_without_a_name(app, tmp_path):
    status, _, html = award(app, {"style": "S03", "factory": "KH", "approver": " "})
    assert status.startswith("400") and "needs a named approver" in html
    assert not (tmp_path / "out/RFP-2027-FW-01/awards.jsonl").exists()


def test_award_refused_for_a_non_recommended_factory_without_a_reason(app, tmp_path):
    rec = app.recs(*_table(app))
    s01 = next(r for r in rec if r.style_id == "S01")
    other = s01.ranked[1].factory_id
    form = {"factory": other, "approver": "Pat Example", "reason": ""}
    status, _, html = award(app, {"style": "S01", **form})
    assert status.startswith("400") and "is not the recommended factory" in html
    assert 'value="Pat Example"' in html
    status, headers, _ = award(app, {"style": "S01", **form, "reason": "test reason"})
    assert status.startswith("303") and headers["Location"].startswith("/style/S01?recorded=")
    (entry,) = [json.loads(x) for x in (tmp_path / "out/RFP-2027-FW-01/awards.jsonl").open()]
    assert entry["is_override"] and entry["approver"] == "Pat Example"
    assert "test reason" in call(app, "GET", "/style/S01")[2]
    assert "test reason" not in call(app, "GET", "/style/S03")[2]
    assert f"awarded to {other}" in call(app, "GET", "/")[2]


def _table(app):
    inp, flags, _ = app.inputs()
    return inp, app.table(inp, flags)


def multipart(fields: dict, filename: str | list, data: bytes = b"", name: str = "reply"):
    """A multipart body: fields, plus one file or a list of (filename, bytes)."""
    b = "XyZ"
    files = filename if isinstance(filename, list) else [(filename, data)]
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
             for k, v in fields.items()]  # fmt: skip
    for fn, d in files:
        parts.append(
            f'--{b}\r\nContent-Disposition: form-data; name="{name}"; filename="{fn}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n".encode()
            + d
            + b"\r\n"
        )
    return b"".join(parts) + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def test_upload_shows_the_estimate_and_reads_nothing_until_confirmed(app, tmp_path):
    body, ctype = multipart({"factory": "VN", "style": "S01"}, "reply.txt", b"quote text")
    status, _, html = call(app, "POST", "/quotes/upload", body=body, ctype=ctype)
    assert status == "200 OK" and "Confirm: spend about" in html
    assert '<option value="VN" selected>' in html and '<option value="S01" selected>' in html
    assert (
        tmp_path / "out/RFP-2027-FW-01/app/uploads/pending/0-reply.txt"
    ).read_bytes() == b"quote text"
    assert not (tmp_path / "spend.jsonl").exists()


def test_upload_estimate_is_the_dearest_single_read_not_the_batch_average(app, tmp_path):
    rows = [("true", "0.01"), ("true", "0.02"), ("false", "0.09"), ("false", "0.07")]
    (tmp_path / "spend.jsonl").write_text(
        "".join(
            f'{{"kind": "read", "model": "claude-opus-5-5", "batch": {b}, "usd": "{u}"}}\n'
            for b, u in rows
        )
    )
    body, ctype = multipart({"factory": "VN", "style": "S01"}, "reply.txt", b"quote text")
    _, _, html = call(app, "POST", "/quotes/upload", body=body, ctype=ctype)
    assert "Confirm: spend about 0.09" in html


def test_upload_refuses_other_file_types(app):
    body, ctype = multipart({"factory": "VN", "style": "S01"}, "x.exe", b"MZ")
    status, _, html = call(app, "POST", "/quotes/upload", body=body, ctype=ctype)
    assert status.startswith("400") and "upload one of" in html


def test_confirm_stops_at_the_cap(tmp_path):
    app = App(src=SRC, out=tmp_path / "out", models_config=models_toml(tmp_path, cap="0.01"),
              client_factory=lambda: object())  # fmt: skip
    body, ctype = multipart({"factory": "VN", "style": "S01"}, "reply.txt", b"quote text")
    _, _, html = call(app, "POST", "/quotes/upload", body=body, ctype=ctype)
    assert "would pass the cap" in html and "Confirm:" not in html
    form = {"file": "0-reply.txt", "factory": "VN", "style": "S01"}
    status, _, html = call(app, "POST", "/quotes/upload/confirm", form)
    assert status.startswith("400") and "Stop and ask the owner" in html
    assert not (tmp_path / "spend.jsonl").exists()
    bad = form | {"file": "../x.txt"}
    assert call(app, "POST", "/quotes/upload/confirm", bad)[0].startswith("400")


def test_upload_many_guesses_matches_from_file_names(app, tmp_path):
    files = [("INB_S03 quote.xlsx", b"a"), ("reply from KH.txt", b"b"), ("misc.pdf", b"c")]
    status, _, html = call(app, "POST", "/quotes/upload", body=multipart({}, files)[0],
                           ctype=multipart({}, files)[1])  # fmt: skip
    assert status == "200 OK" and "read 3 files" in html
    assert '<option value="INB" selected>' in html and '<option value="S03" selected>' in html
    assert '<option value="KH" selected>' in html
    pending = tmp_path / "out/RFP-2027-FW-01/app/uploads/pending"
    assert sorted(p.name for p in pending.iterdir()) == [
        "0-INB-S03-quote.xlsx", "1-reply-from-KH.txt", "2-misc.pdf"]  # fmt: skip
    assert not (tmp_path / "spend.jsonl").exists()


def test_confirm_files_each_upload_and_reads_them_in_one_go(app, tmp_path, monkeypatch):
    files = [("a.txt", b"a"), ("b.txt", b"b")]
    body, ctype = multipart({}, files)
    call(app, "POST", "/quotes/upload", body=body, ctype=ctype)
    seen = []

    def fake_read_all(event, paths, **kw):
        seen.extend(p.name for p in paths)
        return [{"quote_id": p.stem, "quote": {"ok": 1}, "error": None} for p in paths]

    monkeypatch.setattr("rfp_agent.web.reader.read_all", fake_read_all)
    app.client_factory = lambda: object()
    dup = {"file": ["0-a.txt", "1-b.txt"], "factory": ["VN", "VN"], "style": ["S01", "S01"]}
    status, _, html = call(app, "POST", "/quotes/upload/confirm", dup)
    assert status.startswith("400") and "same factory and style" in html and not seen
    unmatched = dup | {"factory": ["VN", ""]}
    assert call(app, "POST", "/quotes/upload/confirm", unmatched)[0].startswith("400")
    ok = dup | {"style": ["S01", "S02"]}
    status, _, html = call(app, "POST", "/quotes/upload/confirm", ok)
    assert status == "200 OK" and seen == ["VN_S01.txt", "VN_S02.txt"] and "VN_S02" in html
    assert (tmp_path / "out/RFP-2027-FW-01/app/uploads/VN_S02.txt").read_bytes() == b"b"


def test_order_sheet_upload_replaces_the_order(app, tmp_path):
    import openpyxl

    wb = openpyxl.load_workbook(SRC / "order_sheet.xlsx")
    wb.active["C2"] = 4800  # sizes must add up to the quantity
    wb.active["F2"] = "5:400, 6:800, 7:1200, 8:1200, 9:800, 10:400"
    buf = io.BytesIO()
    wb.save(buf)
    body, ctype = multipart({}, "order.xlsx", buf.getvalue(), name="sheet")
    status, headers, _ = call(app, "POST", "/setup/order", body=body, ctype=ctype)
    assert status.startswith("303")
    event = json.loads((tmp_path / "out/RFP-2027-FW-01/event.json").read_text())
    assert next(o for o in event["order"] if o["style_id"] == "S01")["quantity_pairs"] == 4800
    title = call(app, "GET", "/setup")[2].split("</title>")[0]
    assert "order sheet" not in title.lower()

    wb.active.delete_rows(2)
    buf = io.BytesIO()
    wb.save(buf)
    body, ctype = multipart({}, "order.xlsx", buf.getvalue(), name="sheet")
    status, _, html = call(app, "POST", "/setup/order", body=body, ctype=ctype)
    assert status.startswith("400") and "Order sheet:" in html
    body, ctype = multipart({}, "order.xlsx", b"not a workbook", name="sheet")
    assert call(app, "POST", "/setup/order", body=body, ctype=ctype)[0].startswith("400")


def test_clarifications_export_drops_ticked_and_keeps_edits(app, tmp_path):
    inp, table = _table(app)
    factories = app._questions(inp.event, table)
    f = factories[0]
    first, *rest = f["questions"]
    form = {f"q.{g['gap_id']}": g["text"] for g in f["questions"]}
    form[f"q.{first['gap_id']}"] = "Edited by the buyer."
    if rest:
        form[f"drop.{rest[0]['gap_id']}"] = "1"
    status, _, html = call(app, "POST", "/clarifications", form)
    assert status == "200 OK" and "Nothing was sent" in html
    text = (tmp_path / f"out/RFP-2027-FW-01/clarifications/export/{f['fid']}.md").read_text()
    assert "Edited by the buyer." in text and "DRAFT. Not sent." in text
    if rest:
        assert rest[0]["detail"] not in text or rest[0]["text"] not in text


def test_html_escapes_supplier_text(app):
    from rfp_agent.web import ENV

    assert "&lt;script&gt;" in ENV.from_string("{{ x }}").render(x="<script>")


def test_factory_sheet_round_trip_adds_a_factory(app, tmp_path):
    """Download the blank sheet, fill it as a factory would, upload it: the factory is listed."""
    import openpyxl

    resp = app.dispatch("GET", "/setup/factory-sheet.xlsx", {}, {}, {})
    assert "spreadsheetml" in dict(resp.headers)["Content-Type"]
    blank = resp.body
    wb = openpyxl.load_workbook(io.BytesIO(blank))
    ws = wb.active
    fill = {
        "Factory legal name": "Test Shoe Co.",
        "Country": "CN",
        "Factory address": "1 Road, Dongguan",
        "Port of loading": "Shenzhen (Yantian)",
        "Quote currency": "USD",
        "Labor cost per minute": "0.08",
        "Monthly capacity (pairs)": "20,000",
        "Lead time (days)": 70,
    }
    for row in ws.iter_rows():
        label = row[0].value
        if label in fill:
            row[1].value = fill[label]
        elif label == "Tier 1 (your MOQ)":
            row[1].value, row[2].value = 800, 5
        elif label == "Tier 2 (optional)":
            row[1].value, row[2].value = 2000, 0
    buf = io.BytesIO()
    wb.save(buf)
    b = "XyZb"
    body = (
        (
            f'--{b}\r\nContent-Disposition: form-data; name="id"\r\n\r\nCN1\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="new"\r\n\r\n1\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="sheet"; filename="f.xlsx"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        + buf.getvalue()
        + f"\r\n--{b}--\r\n".encode()
    )
    status, _, _ = call(
        app, "POST", "/setup/factory", body=body, ctype=f"multipart/form-data; boundary={b}"
    )
    assert status.startswith("303"), status
    f = next(x for x in app.event().factories if x.factory_id == "CN1")
    assert (f.name, f.monthly_capacity_pairs, f.new_factory) == ("Test Shoe Co.", 20000, True)
    assert [(t.min_pairs, t.fob_adjustment) for t in f.moq_tiers] == [
        (800, Decimal("0.05")),
        (2000, 0),
    ]
    # a blank sheet is refused with what is missing, and nothing changes
    status, _, html = call(
        app,
        "POST",
        "/setup/factory",
        body=body.replace(buf.getvalue(), blank).replace(b"CN1", b"CN2"),
        ctype=f"multipart/form-data; boundary={b}",
    )
    assert status.startswith("400") and "missing: Factory legal name" in html
    assert "CN2" not in {x.factory_id for x in app.event().factories}
