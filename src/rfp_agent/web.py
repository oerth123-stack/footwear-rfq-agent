"""Local web app over the engine (docs/APP_PLAN.md). Stdlib WSGI + Jinja2, bound to 127.0.0.1.

This module parses forms, calls the engine and renders. It does no cost arithmetic: every number
on every page comes from compare_all / scenarios / recommend / record_award. Nothing sends.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from email.parser import BytesParser
from email.policy import HTTP
from pathlib import Path
from urllib.parse import parse_qs, quote

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape
from pydantic import ValidationError

from rfp_agent import award as aw
from rfp_agent import clarify, lines, llm, reader
from rfp_agent import scenarios as sc
from rfp_agent.compare import Row, all_flags, compare_all, load_quotes
from rfp_agent.costing import cost
from rfp_agent.intake import (
    build_packages,
    factory_from_sheet,
    factory_sheet,
    load_event,
    read_order_sheet,
)
from rfp_agent.landed import Config, load_config, load_hts
from rfp_agent.models import (
    Cell,
    CellState,
    Component,
    FactoryProfile,
    OrderLine,
    Quote,
    RfpEvent,
    SizeRun,
    TechPack,
)

UPLOAD_TYPES = {".pdf", ".xlsx", ".txt", ".eml"}
RISK_CODES = (
    "capacity_use_high",
    "concentration",
    "moq_above_order",
    "new_factory",
    "usmca_assumed",
    "close_call",
)
BLOCKS = (("upper", lines.UPPER), ("bottom", lines.BOTTOM), ("packaging", lines.PACKAGING))
RATES = (("overhead", lines.OVERHEAD), ("profit", lines.PROFIT), ("commissions", lines.COMMISSIONS))


class FormError(ValueError):
    """A form the engine rejected; the page is shown again with the message and the inputs."""


# --- formatting (display only) -------------------------------------------------------------------


def money(x) -> str:
    return "—" if x is None else f"{Decimal(x):,.2f}"


def pct(x) -> str:
    return "" if x is None else f"{(Decimal(x) * 100).normalize():f}"


def codes(flags) -> str:
    return ", ".join(sorted({str(getattr(f.code, "value", f.code)) for f in flags}))


ENV = Environment(
    loader=PackageLoader("rfp_agent", "templates/app"),
    autoescape=select_autoescape(default=True, default_for_string=True),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)
ENV.filters.update(money=money, pct=pct, codes=codes, signed=lambda x: f"{Decimal(x):+,.2f}")


# --- form parsing --------------------------------------------------------------------------------


def parse_body(environ) -> tuple[dict[str, list[str]], dict[str, list[tuple[str, bytes]]]]:
    """Fields and uploaded files (name -> [(filename, bytes), ...]) of a POST."""
    size = int(environ.get("CONTENT_LENGTH") or 0)
    body = environ["wsgi.input"].read(size) if size else b""
    ctype = environ.get("CONTENT_TYPE", "")
    if not ctype.startswith("multipart/form-data"):
        return parse_qs(body.decode(), keep_blank_values=True), {}
    msg = BytesParser(policy=HTTP).parsebytes(f"Content-Type: {ctype}\r\n\r\n".encode() + body)
    fields: dict[str, list[str]] = {}
    files: dict[str, list[tuple[str, bytes]]] = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        data = part.get_payload(decode=True) or b""
        if filename is not None:
            files.setdefault(name, []).append((filename, data))
        else:
            fields.setdefault(name, []).append(data.decode())
    return fields, files


def one(form: dict[str, list[str]], name: str, default: str = "") -> str:
    return (form.get(name) or [default])[0].strip()


def dec(s: str, label: str) -> Decimal:
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation:
        raise FormError(f"{label}: {s!r} is not a number") from None


def whole(s: str, label: str) -> int | None:
    if not s:
        return None
    d = dec(s, label)
    if d != d.to_integral_value():
        raise FormError(f"{label}: {s!r} is not a whole number")
    return int(d)


def cell(s: str, label: str, percent: bool = False) -> Cell:
    """Blank = not quoted, n/a = not applicable, else a number (a percent when `percent`)."""
    if not s:
        return Cell.nq()
    if s.lower() in ("n/a", "na", "-"):
        return Cell.na()
    d = dec(s.rstrip("%"), label)
    return Cell.q(d / 100 if percent else d)


def cell_text(c: Cell, percent: bool = False) -> str:
    if c.state is CellState.NOT_QUOTED:
        return ""
    if c.state is CellState.NOT_APPLICABLE:
        return "n/a"
    return pct(c.value) if percent else f"{c.value.normalize():f}"


def size_run(text: str, scale: str, label: str) -> SizeRun:
    """'6:100, 6.5:150' -> SizeRun."""
    pairs = {}
    for part in filter(None, (p.strip() for p in text.split(","))):
        size, _, n = part.partition(":")
        if not n:
            raise FormError(f"{label}: write the size run as size:pairs, e.g. 6:100, 7:200")
        pairs[dec(size.strip(), label)] = whole(n.strip(), label)
    try:
        return SizeRun(scale=scale, pairs=pairs)
    except ValidationError as e:
        raise FormError(f"{label}: {_msg(e)}") from None


def run_text(run: SizeRun | None) -> str:
    if run is None:
        return ""
    return ", ".join(f"{s.normalize():f}:{n}" for s, n in run.pairs.items())


def _msg(e: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, err['loc'])) + ': ' if err['loc'] else ''}"
        f"{err['msg'].removeprefix('Value error, ')}"
        for err in e.errors()
    )


# --- the quote form (C-1 fill-in-the-blanks) -----------------------------------------------------


def quote_form(q: Quote | None) -> dict[str, str]:
    """Field values for the hand-entry form: an existing quote's own inputs, or blanks."""
    v: dict[str, str] = {}
    if q is None:
        return v
    b, c = q.breakdown, q.conditions
    for block, _ in BLOCKS:
        for i, ln in enumerate(getattr(b, block)):
            p = f"{block}.{i}."
            v[p + "consumption"] = cell_text(ln.consumption)
            v[p + "unit"] = ln.unit.value if ln.unit else ""
            v[p + "waste"] = cell_text(ln.waste, percent=True)
            v[p + "price"] = cell_text(ln.unit_price)
    for i, ln in enumerate(b.labor):
        v[f"labor.{i}.minutes"] = cell_text(ln.minutes)
        v[f"labor.{i}.rate"] = cell_text(ln.rate_per_minute)
    for key, _ in RATES:
        r = getattr(b, key)
        v[key + ".rate"] = cell_text(r.rate, percent=True)
        v[key + ".amount"] = "" if r.quoted_amount is None else f"{r.quoted_amount:f}"
        v[key + ".base"] = ", ".join(sorted(r.stated_base)) if r.stated_base else ""
        v[key + ".party"] = r.party or ""
    v["mold.cost"] = cell_text(b.mold.mold_cost)
    v["mold.volume"] = cell_text(b.mold.amortization_volume)
    v["testing.amount"] = cell_text(b.testing.amount)
    v["testing.basis"] = b.testing.basis or ""
    v["per"] = str(b.pairs_per_price_unit)
    v["currency"] = c.currency.currency if c.currency else ""
    v["exchange_basis"] = (c.currency.exchange_basis or "") if c.currency else ""
    v["quantity"] = str(c.quantity_pairs or "")
    v["size_scale"] = c.size_run.scale if c.size_run else ""
    v["size_run"] = run_text(c.size_run)
    v["validity"] = str(c.validity_date or "")
    v["payment"] = c.payment_terms or ""
    v["incoterm"] = c.incoterm.term if c.incoterm else ""
    v["port"] = (c.incoterm.port or "") if c.incoterm else ""
    v["tooling"] = str(c.tooling_amortization_volume or "")
    v["mold_ownership"] = c.mold_ownership or ""
    v["moq"] = str(q.quoted_moq_pairs or "")
    v["lead"] = str(q.quoted_lead_time_days or "")
    v["stated_fob"] = "" if q.stated_fob is None else f"{q.stated_fob:f}"
    v["received"] = str(q.received)
    return v


def parse_quote(form: dict[str, list[str]], factory_id: str, style_id: str) -> Quote:
    """The hand-entry form -> a Quote, validated by the model. Raises FormError."""
    f = lambda name: one(form, name)  # noqa: E731
    mats = {}
    for block, names in BLOCKS:
        rows = []
        for i, name in enumerate(names):
            p = f"{block}.{i}."
            rows.append(
                {
                    "name": name,
                    "unit": f(p + "unit") or None,
                    "consumption": cell(f(p + "consumption"), name),
                    "waste": cell(f(p + "waste"), name, percent=True),
                    "unit_price": cell(f(p + "price"), name),
                }
            )
        mats[block] = rows
    labor = [
        {
            "name": name,
            "minutes": cell(f(f"labor.{i}.minutes"), name),
            "rate_per_minute": cell(f(f"labor.{i}.rate"), name),
        }
        for i, name in enumerate(lines.LABOR)
    ]
    rates = {}
    for key, name in RATES:
        base = [b.strip().lower() for b in f(key + ".base").split(",") if b.strip()]
        bad = [b for b in base if b not in {c.value for c in Component}]
        if bad:
            raise FormError(f"{name}: unknown base {', '.join(bad)}")
        amount = f(key + ".amount")
        rates[key] = {
            "name": name,
            "rate": cell(f(key + ".rate"), name, percent=True),
            "stated_base": base or None,
            "quoted_amount": dec(amount, name) if amount else None,
            "party": f(key + ".party") or None,
        }
    scale = f("size_scale")
    run = size_run(f("size_run"), scale or "?", "Size run") if f("size_run") else None
    if run is not None and not scale:
        raise FormError("Size run: give the size scale too, e.g. US women")
    raw = {
        "quote_id": f"{factory_id}_{style_id}",
        "factory_id": factory_id,
        "style_id": style_id,
        "received": f("received") or None,
        "conditions": {
            "currency": {"currency": f("currency"), "exchange_basis": f("exchange_basis")}
            if f("currency")
            else None,
            "quantity_pairs": whole(f("quantity"), "Quantity"),
            "size_run": run,
            "validity_date": f("validity") or None,
            "payment_terms": f("payment") or None,
            "incoterm": {"term": f("incoterm"), "port": f("port")} if f("incoterm") else None,
            "tooling_amortization_volume": whole(f("tooling"), "Tooling amortization volume"),
            "mold_ownership": f("mold_ownership") or None,
        },
        "breakdown": {
            **mats,
            "labor": labor,
            **rates,
            "mold": {
                "mold_cost": cell(f("mold.cost"), lines.MOLD),
                "amortization_volume": cell(f("mold.volume"), lines.MOLD),
            },
            "testing": {
                "amount": cell(f("testing.amount"), lines.TESTING),
                "basis": f("testing.basis") or None,
            },
            "pairs_per_price_unit": int(f("per") or 1),
        },
        "quoted_moq_pairs": whole(f("moq"), "MOQ"),
        "quoted_lead_time_days": whole(f("lead"), "Lead time"),
        "stated_fob": dec(f("stated_fob"), "Stated FOB") if f("stated_fob") else None,
    }
    try:
        return Quote.model_validate(raw)
    except ValidationError as e:
        raise FormError(_msg(e)) from None


# --- the RFP form --------------------------------------------------------------------------------


def parse_event(form: dict[str, list[str]], old: RfpEvent) -> RfpEvent:
    """Setup form -> RfpEvent: existing rows edited in place, plus one optional new style and
    one optional new factory."""
    f = lambda name: one(form, name)  # noqa: E731
    packs, order, factories = [], [], []
    olds = {t.style_id: t for t in old.tech_packs}
    for i in range(len(old.tech_packs) + 1):
        p = f"s{i}."
        sid = f(p + "id")
        if not sid:
            continue
        label = f"Style {sid}"
        scale = f(p + "scale")
        run = size_run(f(p + "run"), scale, label)
        base = olds[sid].model_dump() if sid in olds else {"components": [], "colorways": []}
        base.update(
            style_id=sid,
            name=f(p + "name"),
            gender=f(p + "gender"),
            construction=f(p + "construction"),
            upper=f(p + "upper"),
            lining=f(p + "lining"),
            bottom=f(p + "bottom"),
            upper_thickness=f(p + "thickness") or None,
            heel_height_mm=whole(f(p + "heel"), f"{label} heel height"),
            hts_number=f(p + "hts"),
            size_scale=scale,
            sizes=sorted(run.pairs),
            colorways=[c.strip() for c in f(p + "colorways").split(",") if c.strip()],
        )
        try:
            packs.append(TechPack.model_validate(base))
            order.append(
                OrderLine(
                    style_id=sid,
                    quantity_pairs=whole(f(p + "qty"), label) or 0,
                    size_run=run,
                    delivery_date=f(p + "delivery"),
                )
            )
        except ValidationError as e:
            raise FormError(f"{label}: {_msg(e)}") from None
    for i in range(len(old.factories) + 1):
        p = f"f{i}."
        fid = f(p + "id")
        if not fid:
            continue
        label = f"Factory {fid}"
        tiers = []
        for part in filter(None, (x.strip() for x in f(p + "tiers").split(","))):
            mn, _, adj = part.partition(":")
            tiers.append(
                {"min_pairs": whole(mn.strip(), label), "fob_adjustment": dec(adj or "0", label)}
            )
        try:
            factories.append(
                FactoryProfile(
                    factory_id=fid,
                    name=f(p + "name"),
                    country=f(p + "country"),
                    origin_port=f(p + "port"),
                    address=f(p + "address") or None,
                    currency=f(p + "currency"),
                    labor_rate_per_minute=dec(f(p + "labor") or "0", label),
                    moq_tiers=tiers,
                    monthly_capacity_pairs=whole(f(p + "capacity"), label) or 0,
                    lead_time_days=whole(f(p + "lead"), label) or 0,
                    new_factory=bool(form.get(p + "new")),
                )
            )
        except ValidationError as e:
            raise FormError(f"{label}: {_msg(e)}") from None
    try:
        return RfpEvent(
            rfp_id=old.rfp_id,
            title=f("title"),
            issued=f("issued"),
            reply_deadline=f("reply_deadline"),
            decision_date=f("decision_date"),
            tech_packs=packs,
            order=order,
            factories=factories,
            status={k: v for k, v in old.status.items() if k in {x.factory_id for x in factories}},
        )
    except ValidationError as e:
        raise FormError(_msg(e)) from None


# --- scenario forms ------------------------------------------------------------------------------


def run_scenario(inp: sc.Inputs, form: dict[str, list[str]]) -> sc.Scenario:
    """One of the five engine scenarios from its form. Raises FormError."""
    f = lambda name: one(form, name)  # noqa: E731
    kind = f("kind")
    try:
        if kind == "tariff_change":
            return sc.tariff_change(inp, f("country"), dec(f("points"), "Points") / 100)
        if kind == "fx_move":
            return sc.fx_move(inp, f("currency"), dec(f("pct"), "Move") / 100)
        if kind == "volume_change":
            return sc.volume_change(inp, f("style"), whole(f("quantity"), "Quantity") or 0)
        if kind == "split_award":
            return sc.split_award(inp, f("style"), f("a"), f("b"), dec(f("share_a"), "Share") / 100)
        if kind == "pull_forward":
            due = next(o.delivery_date for o in inp.event.order if o.style_id == f("style"))
            new = date.fromisoformat(f("new_date"))
            return sc.pull_forward(inp, f("style"), (due - new).days)
    except (ValueError, StopIteration) as e:
        raise FormError(str(e) or "unknown style") from None
    raise FormError(f"unknown scenario {kind!r}")


def scenario_view(s: sc.Scenario, recs_before=None, recs_after=None) -> dict:
    """Before/after rows of a scenario, engine values only, as plain data (saved as JSON)."""
    rows = []
    for sid, after in s.after.items():
        before = {o.factory_id: o for o in s.before.get(sid, [])}
        r0, r1 = sc.rank(s.before.get(sid, [])), sc.rank(after)
        for fid in sorted({*before, *(o.factory_id for o in after)}):
            b = before.get(fid)
            a = next((o for o in after if o.factory_id == fid), None)
            rows.append(
                {
                    "style": sid,
                    "factory": fid,
                    "before_pp": _s(b.per_pair if b else None),
                    "after_pp": _s(a.per_pair if a else None),
                    "before_ps": _s(b.per_style if b else None),
                    "after_ps": _s(a.per_style if a else None),
                    "before_rank": r0.get(fid),
                    "after_rank": r1.get(fid),
                    "before_status": b.status if b else "",
                    "after_status": a.status if a else "—",
                    "final": a.final if a else True,
                    "notes": "; ".join(a.notes) if a else "",
                    "flags": codes(a.flags) if a else "",
                    "changed": bool(a and b and (a.per_pair != b.per_pair or a.status != b.status)),
                }
            )
    view = {
        "kind": s.name,
        "inputs": {k: _s(v) for k, v in s.inputs.items() if v is not None},
        "assumptions": s.assumptions,
        "rows": rows,
        "split": None,
        "winners": [],
    }
    if s.name == "split_award" and s.moved:
        m = s.moved[0]
        view["split"] = {
            "shares": m["split"],
            "per_style": _s(m["per_style"]),
            "per_pair": _s(m["per_pair"]),
            "feasible": m["feasible"],
            "vs_all": {k: _s(v) for k, v in m["vs_all"].items()},
        }
    if s.name == "pull_forward":
        view["air"] = [
            {k: _s(v) for k, v in m.items()} for m in s.moved if "air_cost_per_style" in m
        ]
    if recs_before and recs_after:
        view["winners"] = [
            {"style": a.style_id, "before": b.winner, "after": a.winner}
            for b, a in zip(recs_before, recs_after, strict=True)
        ]
    return view


VALUES = (
    ("materials_upper", "Upper materials"),
    ("materials_bottom", "Bottom materials"),
    ("packaging", "Packaging"),
    ("labor_cutting", "Cutting labor"),
    ("labor_stitching", "Stitching labor"),
    ("labor_lasting", "Lasting labor"),
    ("labor_finishing", "Finishing labor"),
    ("overhead", "Overhead"),
    ("profit", "Profit"),
    ("mold", "Mold"),
    ("testing", "Testing"),
    ("commissions", "Commissions"),
)


def bid_grid(cols: list[dict], scenario: bool = False) -> list[dict]:
    """A style's bid grid: factories across, cost lines down, engine values only. The cheapest
    priced cell of a row among unblocked factories is marked. After a scenario run each cell also
    holds the scenario value and its difference from the baseline (a display subtraction)."""

    def get(attr):
        return lambda lnd: getattr(lnd, attr)

    def val(k):
        return lambda lnd: lnd.rebased.values_usd.get(k) if lnd.rebased else None

    def tariff(n):
        return lambda lnd: next((t.amount for t in lnd.tariffs if t.name == n), None)

    names = sorted({t.name for c in cols for x in (c["l"], c["after"]) if x for t in x.tariffs})
    spec = [("fob", "Factory price (FOB)", lambda x: x.rebased.fob_usd if x.rebased else None)]
    spec += [(k, label, val(k)) for k, label in VALUES]
    spec += [("freight", "Freight", get("freight")), ("insurance", "Insurance", get("insurance")),
             ("duty", "Duty", get("duty"))]  # fmt: skip
    spec += [("tariff:" + n, n, tariff(n)) for n in names]
    spec += [
        ("mpf", "Merchandise processing fee", get("mpf")),
        ("hmf", "Harbor maintenance fee", get("hmf")),
        ("landed", "Landed / pair", get("landed_per_pair")),
        ("total", "Order total", get("landed_per_style")),
    ]
    out = []
    for key, label, fn in spec:
        cells = []
        for c in cols:
            lnd, o, a = c["l"], c["after_o"], None
            nq = key in lnd.incomplete
            b = None if nq else fn(lnd)
            if scenario and o is not None:
                if key in ("landed", "total"):
                    a = o.per_pair if key == "landed" else o.per_style
                elif c["after"] is not None and key not in c["after"].incomplete:
                    a = fn(c["after"])
            cells.append(
                {
                    "v": b, "a": a, "d": a - b if a is not None and b is not None else None,
                    "nq": nq, "muted": not lnd.final, "out": bool(c["blocked"]),
                    "ran": scenario and o is not None, "best": False,
                }
            )  # fmt: skip
        pick = [x["a"] if scenario else x["v"] for x in cells]
        pool = [p for p, x in zip(pick, cells, strict=True) if p is not None and not x["out"]]
        if len(pool) > 1:
            for p, x in zip(pick, cells, strict=True):
                x["best"] = p == min(pool) and not x["out"]
        out.append({"key": key, "label": label, "sub": key in dict(VALUES), "cells": cells})
    return out


def _s(x):
    """JSON-safe value: Decimals and dates as strings."""
    if isinstance(x, Decimal | date):
        return str(x)
    return x


# --- the app -------------------------------------------------------------------------------------


@dataclass
class Response:
    status: str = "200 OK"
    body: str | bytes = ""
    headers: list[tuple[str, str]] = field(default_factory=list)


def redirect(to: str) -> Response:
    return Response("303 See Other", "", [("Location", to)])


@dataclass
class App:
    src: Path = Path("data/sample")
    out: Path = Path("out")
    reads: Path | None = None
    config: Path = Path("config/landed.toml")
    award_config: Path = Path("config/award.toml")
    models_config: Path = Path("config/models.toml")
    client_factory: object = llm.make_client

    # --- state ---

    def event(self) -> RfpEvent:
        base = load_event(self.src)
        saved = self.out / base.rfp_id / "event.json"
        return RfpEvent.model_validate_json(saved.read_text()) if saved.exists() else base

    def folder(self, event: RfpEvent) -> Path:
        return self.out / event.rfp_id

    def quotes(self, event: RfpEvent):
        """(quotes, reader flags, source per quote id): the reads folder, then the app's own
        quotes (hand entries and uploads read in the app) over it."""
        if self.reads:
            quotes, flags = reader.load_reads(self.reads)
            source = {q.quote_id: _model(self.reads, q.quote_id) for q in quotes}
        else:
            quotes, flags = load_quotes(self.src), {}
            source = {q.quote_id: "answer key" for q in quotes}
        mine = self.folder(event) / "app" / "quotes"
        if mine.exists():
            extra, extra_flags = reader.load_reads(mine)
            by_id = {q.quote_id: q for q in quotes}
            for q in extra:
                by_id[q.quote_id] = q
                flags[q.quote_id] = extra_flags[q.quote_id]
                source[q.quote_id] = _model(mine, q.quote_id)
            quotes = list(by_id.values())
        styles = {t.style_id for t in event.tech_packs}
        facs = {f.factory_id for f in event.factories}
        quotes = [q for q in quotes if q.style_id in styles and q.factory_id in facs]
        return sorted(quotes, key=lambda q: q.quote_id), flags, source

    def cfg(self) -> Config:
        return load_config(self.config)

    def inputs(self, event=None, cfg=None):
        event = event or self.event()
        cfg = cfg or self.cfg()
        quotes, flags, source = self.quotes(event)
        return sc.Inputs(event, quotes, cfg, load_hts(Path(cfg.hts_export))), flags, source

    def table(self, inp: sc.Inputs, flags, cfg: Config | None = None) -> dict[str, list[Row]]:
        return compare_all(inp.event, inp.quotes, cfg or inp.cfg, inp.hts, flags)

    def recs(self, inp, table):
        return aw.recommend(inp.event, table, aw.load_award_config(self.award_config))

    def ledger(self):
        mc = llm.load_models(self.models_config)
        return mc, llm.Ledger(mc.ledger, mc.cap_usd)

    def awards(self, event) -> list[dict]:
        p = self.folder(event) / "awards.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines() if x] if p.exists() else []

    # --- WSGI ---

    def __call__(self, environ, start_response):
        method = environ["REQUEST_METHOD"]
        path = environ.get("PATH_INFO") or "/"
        query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
        form, files = parse_body(environ) if method == "POST" else ({}, {})
        resp = self.dispatch(method, path, query, form, files)
        headers = resp.headers
        if not any(k == "Content-Type" for k, _ in headers):
            headers = [("Content-Type", "text/html; charset=utf-8"), *headers]
        start_response(resp.status, headers)
        body = resp.body
        return [body if isinstance(body, bytes) else body.encode()]

    def dispatch(self, method, path, query, form, files) -> Response:
        routes = [
            ("GET", r"/", self.home),
            ("GET", r"/setup", self.setup),
            ("POST", r"/setup", self.setup_save),
            ("GET", r"/setup/factory-sheet.xlsx", self.factory_sheet_download),
            ("POST", r"/setup/factory", self.factory_upload),
            ("GET", r"/setup/order-sheet.xlsx", self.order_sheet_download),
            ("POST", r"/setup/order", self.order_upload),
            ("GET", r"/quotes", lambda **_: redirect("/")),
            ("GET", r"/quotes/new", self.quote_edit),
            ("POST", r"/quotes/new", self.quote_save),
            ("POST", r"/quotes/upload", self.upload),
            ("POST", r"/quotes/upload/confirm", self.upload_confirm),
            ("GET", r"/quotes/(?P<qid>[A-Za-z0-9-]+_[A-Za-z0-9-]+)", self.quote_detail),
            ("GET", r"/quotes/(?P<qid>[A-Za-z0-9-]+_[A-Za-z0-9-]+)/edit", self.quote_edit),
            ("POST", r"/quotes/(?P<qid>[A-Za-z0-9-]+_[A-Za-z0-9-]+)/edit", self.quote_save),
            ("GET", r"/style/(?P<sid>[A-Za-z0-9-]+)", self.style),
            ("POST", r"/style/(?P<sid>[A-Za-z0-9-]+)", self.style_post),
            # the old step-by-step pages, now one page per style
            ("GET", r"/compare", self.old_compare),
            ("GET", r"/(scenarios|scenarios/saved|award)", lambda **_: redirect("/")),
            ("GET", r"/clarifications", self.clarifications),
            ("POST", r"/clarifications", self.clarifications_export),
        ]
        for m, pattern, handler in routes:
            match = re.fullmatch(pattern, path)
            if match and m == method:
                return handler(query=query, form=form, files=files, **match.groupdict())
        return Response("404 Not Found", self.render("notfound.html", path=path))

    def old_compare(self, query, **_):
        sid = one(query, "style")
        return redirect(f"/style/{sid}" if re.fullmatch(r"[A-Za-z0-9-]+", sid) else "/")

    def render(self, template: str, **ctx) -> str:
        ctx.setdefault("style_ids", [o.style_id for o in self.event().order])
        ctx.setdefault("sid", None)
        return ENV.get_template(template).render(**ctx)

    def page(self, template: str, status: str = "200 OK", **ctx) -> Response:
        return Response(status, self.render(template, **ctx))

    # --- 1. home ---

    def home(self, query, **_):
        inp, flags, _src = self.inputs()
        table = self.table(inp, flags)
        recs = self.recs(inp, table)
        awarded = {a["style_id"]: a for a in self.awards(inp.event)}  # latest per style wins
        packs = {t.style_id: t for t in inp.event.tech_packs}
        gaps = clarify.gaps(table)
        open_by_style: dict[str, int] = {}
        for gs in gaps.values():
            for g in gs:
                open_by_style[g["style_id"]] = open_by_style.get(g["style_id"], 0) + 1
        styles = []
        for r in recs:
            win = r.ranked[0] if r.ranked else None
            award = awarded.get(r.style_id)
            status = (
                f"awarded to {award['factory_id']}"
                if award
                else "needs clarification"
                if open_by_style.get(r.style_id)
                else "open"
            )
            styles.append(
                {
                    "rec": r,
                    "pack": packs[r.style_id],
                    "win": win,
                    "runner": r.ranked[1] if len(r.ranked) > 1 else None,
                    "risks": [f for f in (win.flags if win else []) if f.code.value in RISK_CODES],
                    "moq_blocked": [s.factory_id for s in r.blocked
                                    if "moq_above_order" in s.blocked],
                    "status": status,
                    "questions": open_by_style.get(r.style_id, 0),
                }
            )  # fmt: skip
        mc, ledger = self.ledger()
        return self.page(
            "home.html",
            nav="home",
            event=inp.event,
            styles=styles,
            open_questions=sum(map(len, gaps.values())),
            awarded=len(awarded),
            spent=ledger.spent(),
            cap=mc.cap_usd,
            quote_count=sum(map(len, table.values())),
            reads=self.reads,
        )

    # --- 2. setup ---

    def setup(self, query, form=None, error=None, **_):
        event = self.event()
        return self.page(
            "setup.html",
            "400 Bad Request" if error else "200 OK",
            nav="setup",
            event=event,
            orders={o.style_id: o for o in event.order},
            run_text=run_text,
            form=form,
            error=error,
            saved=one(query, "saved"),
            tiers_text=lambda f: ", ".join(
                f"{t.min_pairs}:{t.fob_adjustment}" for t in f.moq_tiers
            ),
            countries=["IN", "PT", "VN", "CN", "KH", "MX"],
            currencies=["USD", "EUR", "INR", "MXN"],
        )

    def setup_save(self, form, **_):
        old = self.event()
        try:
            event = parse_event(form, old)
        except FormError as e:
            return self.setup({}, form=form, error=str(e))
        files = build_packages(event, self.folder(event))
        return redirect(f"/setup?saved={len(files)}")

    def factory_sheet_download(self, **_):
        return Response("200 OK", factory_sheet(), [
            ("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("Content-Disposition", 'attachment; filename="factory-info-sheet.xlsx"'),
        ])  # fmt: skip

    def factory_upload(self, form, files, **_):
        """A factory's filled-in info sheet -> one factory added to (or replaced in) the RFP."""
        old = self.event()
        fid = one(form, "id")
        filename, data = (files.get("sheet") or [("", b"")])[0]
        if not re.fullmatch(r"[A-Za-z0-9-]{1,12}", fid):
            return self.setup({}, error="Factory sheet: give a short factory id (letters, digits)")
        if not filename.lower().endswith(".xlsx") or not data:
            return self.setup({}, error="Factory sheet: upload the filled-in .xlsx")
        try:
            new = factory_from_sheet(data, fid, bool(form.get("new")))
            event = RfpEvent.model_validate(
                old.model_dump() | {
                    "factories": [f.model_dump() for f in old.factories if f.factory_id != fid]
                    + [new.model_dump()]
                }
            )  # fmt: skip
        except ValueError as e:
            return self.setup({}, error=f"Factory sheet: {e}")
        files_ = build_packages(event, self.folder(event))
        return redirect(f"/setup?saved={len(files_)}")

    def order_sheet_download(self, **_):
        return Response("200 OK", (self.src / "order_sheet.xlsx").read_bytes(), [
            ("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("Content-Disposition", 'attachment; filename="order-sheet.xlsx"'),
        ])  # fmt: skip

    def order_upload(self, files, **_):
        """The buyer's order sheet (.xlsx) -> the order lines replaced; bid packages rewritten."""
        old = self.event()
        filename, data = (files.get("sheet") or [("", b"")])[0]
        if not filename.lower().endswith(".xlsx") or not data:
            return self.setup({}, error="Order sheet: upload the .xlsx")
        try:
            order = read_order_sheet(io.BytesIO(data))
            event = RfpEvent.model_validate(
                old.model_dump() | {"order": [o.model_dump() for o in order]}
            )
        except (ValueError, KeyError, IndexError, zipfile.BadZipFile) as e:
            return self.setup({}, error=f"Order sheet: {e}")
        files_ = build_packages(event, self.folder(event))
        return redirect(f"/setup?saved={len(files_)}")

    # --- 3. quotes ---

    def quote_detail(self, query, qid, **_):
        inp, flags, source = self.inputs()
        q = next((x for x in inp.quotes if x.quote_id == qid), None)
        if q is None:
            return Response("404 Not Found", self.render("notfound.html", path=f"quote {qid}"))
        table = self.table(inp, flags)
        _, c, lnd = next(r for r in table[q.style_id] if r[0].quote_id == qid)
        record = self._record(inp.event, qid)
        sources = {}
        if record and record.get("read"):
            rd = record["read"]
            for m in rd["materials"] + rd["labor"]:
                sources[m["line"]] = m["source"]
            for key, name in RATES:
                sources[name] = rd[key]["source"]
            sources[lines.MOLD] = rd["mold"]["source"]
            sources[lines.TESTING] = rd["testing"]["source"]
        terms = record["read"]["terms"] if record and record.get("read") else None
        return self.page(
            "quote.html",
            nav="style",
            sid=q.style_id,
            q=q,
            c=c,
            lnd=lnd,
            flags=all_flags(c, lnd),
            source=source.get(qid, ""),
            sources=sources,
            terms=terms,
            record=record,
            names={f.factory_id: f.name for f in inp.event.factories},
            conditions=lines.CONDITIONS,
            saved=one(query, "saved"),
        )

    def _record(self, event, qid) -> dict | None:
        for folder in (self.folder(event) / "app" / "quotes", self.reads):
            if folder and (folder / f"{qid}.json").exists():
                return json.loads((folder / f"{qid}.json").read_text())
        return None

    def quote_edit(self, query, qid=None, form=None, error=None, **_):
        inp, _flags, _src = self.inputs()
        q = next((x for x in inp.quotes if x.quote_id == qid), None) if qid else None
        if qid and q is None:
            return Response("404 Not Found", self.render("notfound.html", path=f"quote {qid}"))
        values = {k: one(form, k) for k in form} if form else quote_form(q)
        if not values.get("received"):
            values["received"] = str(inp.event.reply_deadline)
        return self.page(
            "quote_edit.html",
            "400 Bad Request" if error else "200 OK",
            nav="style",
            sid=q.style_id if q else one(form or query, "style"),
            event=inp.event,
            q=q,
            qid=qid,
            v=values,
            error=error,
            blocks=BLOCKS,
            labor=lines.LABOR,
            rates=RATES,
            units=["sqft", "sqdm", "pair", "piece", "metre", "gram", "set"],
            pick_factory=one(form or query, "factory"),
            pick_style=one(form or query, "style"),
        )

    def quote_save(self, form, qid=None, **_):
        event = self.event()
        fid, sid = qid.split("_") if qid else (one(form, "factory"), one(form, "style"))
        try:
            if fid not in {f.factory_id for f in event.factories}:
                raise FormError(f"pick a factory of this RFP (got {fid!r})")
            if sid not in {t.style_id for t in event.tech_packs}:
                raise FormError(f"pick a style of this RFP (got {sid!r})")
            q = parse_quote(form, fid, sid)
            cost(q, next(t for t in event.tech_packs if t.style_id == sid))  # engine accepts it
        except FormError as e:
            return self.quote_edit({}, qid=qid, form=form, error=str(e))
        except ValueError as e:
            return self.quote_edit({}, qid=qid, form=form, error=str(e))
        prior = self._record(event, q.quote_id) or {}
        record = {  # a correction keeps the read's source rows and the reader's flags
            "quote_id": q.quote_id,
            "model": "hand entry" + (" over a read" if prior.get("read") else ""),
            "document": prior.get("document"),
            "quote": q.model_dump(mode="json"),
            "reader_flags": prior.get("reader_flags", []),
            "read": prior.get("read"),
        }
        reader.save_read(self.folder(event) / "app" / "quotes", q.quote_id, record)
        return redirect(f"/quotes/{q.quote_id}?saved=1")

    def upload(self, form, files, **_):
        """One or many replies in -> parked under uploads/pending, each matched to a factory and
        style (guessed from the file name, or the style page's picks), cost shown. Nothing read."""
        event = self.event()
        got = [(n, d) for n, d in files.get("reply", []) if n]
        if not got:
            return self.page("upload.html", "400 Bad Request", nav="style", error="pick a file")
        bad = [n for n, _ in got if Path(n).suffix.lower() not in UPLOAD_TYPES]
        if bad:
            kinds = ", ".join(sorted(UPLOAD_TYPES))
            error = f"{', '.join(bad)}: upload one of {kinds}"
            return self.page("upload.html", "400 Bad Request", nav="style", error=error)
        if any(not d for _, d in got):
            return self.page("upload.html", "400 Bad Request", nav="style", error="a file is empty")
        pending = self.folder(event) / "app" / "uploads" / "pending"
        pending.mkdir(parents=True, exist_ok=True)
        rows = []
        for i, (filename, data) in enumerate(got):
            stem = re.sub(r"[^A-Za-z0-9-]+", "-", Path(filename).stem).strip("-")[:60] or "reply"
            name = f"{i}-{stem}{Path(filename).suffix.lower()}"
            (pending / name).write_bytes(data)
            fid, sid = _guess(event, filename)
            fid, sid = one(form, "factory") or fid, one(form, "style") or sid
            rows.append({"file": name, "shown": filename, "factory": fid, "style": sid})
        return self._estimate(event, rows)

    def _estimate(self, event, rows: list[dict], error: str | None = None) -> Response:
        mc, ledger = self.ledger()
        per = _single_read_cost(ledger, mc.reader)
        estimate = (per or Decimal("0.25")) * len(rows)
        spent = ledger.spent()
        return self.page(
            "upload.html",
            "400 Bad Request" if error else "200 OK",
            nav="style",
            error=error,
            event=event,
            rows=rows,
            model=mc.reader,
            estimate=estimate,
            from_history=per is not None,
            spent=spent,
            cap=mc.cap_usd,
            over=spent + estimate > mc.cap_usd,
        )

    def upload_confirm(self, form, **_):
        """The buyer's matches confirmed -> each file filed as <FID>_<SID> and read by Claude."""
        event = self.event()
        pending = self.folder(event) / "app" / "uploads" / "pending"
        names, fids, sids = form.get("file", []), form.get("factory", []), form.get("style", [])
        if not names or not (len(names) == len(fids) == len(sids)):
            return self.page("upload.html", "400 Bad Request", nav="style", error="upload again")
        rows = [{"file": n, "shown": n.split("-", 1)[-1], "factory": f, "style": s}
                for n, f, s in zip(names, fids, sids, strict=True)]  # fmt: skip
        if any(
            not re.fullmatch(r"\d+-[A-Za-z0-9.-]+", n) or not (pending / n).is_file() for n in names
        ):
            return self.page("upload.html", "400 Bad Request", nav="style", error="upload again")
        facs, styles = (
            {f.factory_id for f in event.factories},
            {t.style_id for t in event.tech_packs},
        )
        pairs = [f"{r['factory']}_{r['style']}" for r in rows]
        error = next((f"{r['shown']}: pick a factory and a style" for r in rows
                      if r["factory"] not in facs or r["style"] not in styles), None)  # fmt: skip
        if not error and len(set(pairs)) < len(pairs):
            error = "two files are matched to the same factory and style"
        mc, ledger = self.ledger()
        estimate = (_single_read_cost(ledger, mc.reader) or Decimal("0.25")) * len(rows)
        if not error and ledger.spent() + estimate > mc.cap_usd:
            error = f"stopped: this would pass the {mc.cap_usd} USD cap. Stop and ask the owner."
        if error:
            return self._estimate(event, rows, error=error)
        folder = pending.parent
        paths = []
        for r, qid in zip(rows, pairs, strict=True):
            for old in folder.glob(f"{qid}.*"):
                old.unlink()
            path = folder / f"{qid}{Path(r['file']).suffix.lower()}"
            (pending / r["file"]).replace(path)
            paths.append(path)
        try:
            recs = reader.read_all(
                event, paths, model=mc.reader, effort=mc.effort,
                out=self.folder(event) / "app" / "quotes", client=self.client_factory(),
                ledger=ledger, prices=mc.prices, batch=False, estimate=estimate,
            )  # fmt: skip
        except llm.BudgetExceeded as e:
            return self.page("upload.html", "400 Bad Request", nav="style", error=f"stopped: {e}")
        if len(recs) == 1 and recs[0]["quote"] is not None:
            return redirect(f"/quotes/{recs[0]['quote_id']}?saved=1")
        return self.page("upload.html", nav="style", error=None, results=recs)

    # --- 3. style page: bid grid, scenarios, award ---

    def _assumptions(self, cfg: Config, query, fids) -> tuple[Config, list[str]]:
        """A copy of the config with this run's edits; config/ is never written."""
        edits, fx = [], []
        for f in cfg.fx:
            s = one(query, f"fx_{f.currency}")
            if s and dec(s, f"FX {f.currency}") != f.rate:
                rate = dec(s, f"FX {f.currency}")
                if rate <= 0:
                    raise FormError(f"FX {f.currency}: must be above zero")
                fx.append(f.model_copy(update={"rate": rate, "source": "edited for this run"}))
                edits.append(f"{f.currency} {f.rate} -> {rate} {f.direction}")
            else:
                fx.append(f)
        lanes = list(cfg.lane)
        for fid in fids:
            mode = one(query, f"lane_{fid}")
            rate = one(query, f"freight_{fid}")
            current = cfg.lane_for(fid)
            if not current:
                continue
            pick = cfg.lane_for(fid, mode) if mode and mode != current.mode else current
            if pick is None:
                raise FormError(f"{fid}: no {mode} lane in config")
            new_rate = dec(rate, f"Freight {fid}") if rate else pick.freight_usd_per_pair
            if new_rate < 0:
                raise FormError(f"Freight {fid}: cannot be negative")
            if pick is current and new_rate == current.freight_usd_per_pair:
                continue
            lanes = [
                ln.model_copy(update={"default": False}) if ln.factory == fid else ln
                for ln in lanes
            ]
            i = lanes.index(pick.model_copy(update={"default": False}))
            lanes[i] = pick.model_copy(update={"default": True, "freight_usd_per_pair": new_rate})
            edits.append(f"{fid} freight: {pick.mode} at USD {new_rate}/pair")
        return cfg.model_copy(update={"fx": fx, "lane": lanes}), edits

    # --- 5. scenarios ---

    def _saved_path(self, event) -> Path:
        return self.folder(event) / "app" / "scenarios.json"

    def _saved(self, event) -> list[dict]:
        p = self._saved_path(event)
        return json.loads(p.read_text()) if p.exists() else []

    def style(self, query, sid, form=None, error=None, run=None, award_error=None, **_):
        inp, flags, source = self.inputs()
        if sid not in {o.style_id for o in inp.event.order}:
            return Response("404 Not Found", self.render("notfound.html", path=f"style {sid}"))
        table = self.table(inp, flags)
        rec = next(r for r in self.recs(inp, table) if r.style_id == sid)
        order = next(o for o in inp.event.order if o.style_id == sid)
        rows = {q.factory_id: (q, c, lnd) for q, c, lnd in table[sid]}
        after = run["after"] if run else {}
        cols = []
        for i, scd in enumerate([*rec.ranked, *rec.blocked]):
            q, c, lnd = rows[scd.factory_id]
            o = after.get(scd.factory_id)
            cols.append(
                {
                    "fid": scd.factory_id, "name": scd.name, "q": q, "c": c, "l": lnd,
                    "rank": i + 1 if not scd.blocked else None, "score": scd.score,
                    "blocked": scd.blocked, "flags": scd.flags, "after_o": o,
                    "after": o.entries[0] if o and len(o.entries) == 1 else None,
                }
            )  # fmt: skip
        quoted = set(rows)
        questions = {
            f["fid"]: [g for g in f["questions"] if g["style_id"] == sid]
            for f in self._questions(inp.event, table)
        }
        saved = [v for v in self._saved(inp.event) if any(r["style"] == sid for r in v["rows"])]
        v = {k: one(form, k) for k in form} if form else {}
        return self.page(
            "style.html",
            "400 Bad Request" if (error or award_error) else "200 OK",
            nav="style",
            sid=sid,
            event=inp.event,
            pack=next(t for t in inp.event.tech_packs if t.style_id == sid),
            order=order,
            rec=rec,
            cols=cols,
            grid=bid_grid(cols, bool(run)),
            run=run,
            v=v,
            error=error,
            award_error=award_error,
            awards=[a for a in self.awards(inp.event) if a["style_id"] == sid],
            just=one(query, "recorded"),
            just_saved=one(query, "saved"),
            saved=saved,
            source=source,
            questions=questions,
            unquoted=[f for f in inp.event.factories if f.factory_id not in quoted],
            countries=sorted({t.country for t in inp.cfg.tariff}),
            currencies=[f.currency for f in inp.cfg.fx],
            base_cfg=inp.cfg,
            path=self.folder(inp.event) / "awards.jsonl",
        )

    def style_post(self, form, sid, **_):
        inp, flags, _src = self.inputs()
        if sid not in {o.style_id for o in inp.event.order}:
            return Response("404 Not Found", self.render("notfound.html", path=f"style {sid}"))
        action = one(form, "action")
        if action == "award":
            return self._award(inp, flags, sid, form)
        if action == "delete":
            drop = {int(x) for x in form.get("delete", []) if x.isdigit()}
            keep = [s for s in self._saved(inp.event) if s["id"] not in drop]
            self._saved_path(inp.event).write_text(json.dumps(keep, indent=1) + "\n")
            return redirect(f"/style/{sid}#scenarios")
        try:
            run = self._run(inp, flags, sid, form)
        except FormError as e:
            return self.style({}, sid=sid, form=form, error=str(e))
        if action == "save":
            saved = self._saved(inp.event)
            view = run["view"]
            view["id"] = max((x["id"] for x in saved), default=0) + 1
            view["name"] = one(form, "name") or f"{view['kind'].replace('_', ' ')} {view['id']}"
            p = self._saved_path(inp.event)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps([*saved, view], indent=1) + "\n")
            return redirect(f"/style/{sid}?saved={view['id']}#scenarios")
        return self.style({}, sid=sid, form=form, run=run)

    def _run(self, inp, flags, sid, form) -> dict:
        """One scenario on this style's page: the engine scenario, its outcomes for this style and,
        for config scenarios, the award scoring rerun. Raises FormError."""
        form = {**form, "style": [sid]}
        if one(form, "kind") == "freight_lane":
            fids = sorted({q.factory_id for q in inp.quotes_for(sid)})
            cfg, edits = self._assumptions(inp.cfg, form, fids)
            if not edits:
                raise FormError("Freight: change a lane or a rate first")
            after = compare_all(inp.event, inp.quotes, cfg, inp.hts, flags)
            s = sc.Scenario("freight_lane", {}, edits, inp.base(),
                            sc._outcomes(after), [], cfg)  # fmt: skip
        else:
            s = run_scenario(inp, form)
        before = after_recs = None
        if s.cfg_after is not None:
            before = self.recs(inp, self.table(inp, flags))
            after_recs = self.recs(inp, compare_all(inp.event, inp.quotes, s.cfg_after, inp.hts,
                                                    flags))  # fmt: skip
        view = scenario_view(s, before, after_recs)
        view["form"] = {k: one(form, k) for k in form if k not in ("action", "name")}
        return {
            "view": view,
            "after": {o.factory_id: o for o in s.after.get(sid, [])},
            "rec_after": next((r for r in after_recs if r.style_id == sid), None)
            if after_recs
            else None,
        }

    def _award(self, inp, flags, sid, form):
        recs = self.recs(inp, self.table(inp, flags))
        try:
            entry = aw.record_award(
                self.folder(inp.event) / "awards.jsonl",
                inp.event,
                recs,
                style_id=sid,
                factory_id=one(form, "factory"),
                approver=one(form, "approver"),
                reason=one(form, "reason"),
                now=aw._now(),
                landed_as_of=str(inp.cfg.as_of),
            )
        except aw.AwardRefused as e:
            why = str(e).replace("give --reason", "give a reason").replace(" (--approver)", "")
            return self.style({}, sid=sid, form=form, award_error=f"Refused: {why}")
        return redirect(f"/style/{sid}?recorded={quote(entry['award_id'])}#award")

    # --- 7. clarifications ---

    def _questions(self, event, table) -> list[dict]:
        names = {f.factory_id: f.name for f in event.factories}
        drafts = self.folder(event) / "clarifications"
        out = []
        for fid, gaps in sorted(clarify.gaps(table).items()):
            drafted, listed = _drafted(drafts / f"{fid}.md")
            qs = []
            for g in gaps:
                text = drafted.get(_gap_line(g))
                dropped = listed is not None and _gap_line(g) not in listed  # removed by hand
                qs.append(
                    {**g, "text": text or clarify.template(g), "drafted": bool(text),
                     "dropped": dropped}
                )  # fmt: skip
            out.append({"fid": fid, "name": names[fid], "questions": qs})
        return out

    def clarifications(self, query, written=None, **_):
        inp, flags, _src = self.inputs()
        return self.page(
            "clarifications.html",
            nav="clarifications",
            factories=self._questions(inp.event, self.table(inp, flags)),
            written=written,
            export=self.folder(inp.event) / "clarifications" / "export",
        )

    def clarifications_export(self, form, **_):
        inp, flags, _src = self.inputs()
        folder = self.folder(inp.event) / "clarifications" / "export"
        folder.mkdir(parents=True, exist_ok=True)
        written = []
        for f in self._questions(inp.event, self.table(inp, flags)):
            keep = [g for g in f["questions"] if not form.get("drop." + g["gap_id"])]
            path = folder / f"{f['fid']}.md"
            if not keep:
                path.unlink(missing_ok=True)
                continue
            texts = {g["gap_id"]: one(form, "q." + g["gap_id"]) or g["text"] for g in keep}
            path.write_text(clarify.render(f["name"], keep, texts, "Claude, reviewed by the buyer"))
            written.append(path)
        return self.clarifications({}, written=written)


def _single_read_cost(ledger: llm.Ledger, model: str) -> Decimal | None:
    """The dearest past one-off read on this model: the app reads one document at full price,
    and the batch-read average (half price) understated it fivefold."""
    xs = [
        Decimal(e["usd"])
        for e in ledger.entries()
        if (e["model"], e["kind"], e.get("batch")) == (model, "read", False)
    ]
    return max(xs, default=None)


def _guess(event: RfpEvent, filename: str) -> tuple[str, str]:
    """Factory and style ids found as words in a file name ("INB S03 quote.xlsx"), else ""."""
    words = set(re.split(r"[^A-Z0-9]+", Path(filename).stem.upper()))
    fid = next((f.factory_id for f in event.factories if f.factory_id.upper() in words), "")
    sid = next((t.style_id for t in event.tech_packs if t.style_id.upper() in words), "")
    return fid, sid


def _model(folder: Path, qid: str) -> str:
    try:
        return json.loads((folder / f"{qid}.json").read_text()).get("model") or "read"
    except (OSError, ValueError):
        return "read"


def _gap_line(g: dict) -> str:
    """The '- gap:' line clarify.render writes under each question, used to match drafts."""
    return f"gap: `{g['code']}`{' — ' + g['line'] if g['line'] else ''}; {g['detail']}"


def _drafted(path: Path) -> tuple[dict[str, str], set[str] | None]:
    """Saved draft questions by their gap line (template fallbacks are not drafts), and every
    gap line in the file (None when there is no draft file)."""
    if not path.exists():
        return {}, None
    out, listed, question = {}, set(), None
    for line in path.read_text().splitlines():
        m = re.match(r"^\d+\. (.*)$", line)
        if m:
            question = m.group(1)
        elif line.strip().startswith("- gap:") and question:
            listed.add(line.strip()[2:])
            if not question.endswith("(template)"):
                out[line.strip()[2:]] = question
            question = None
    return out, listed


def serve(app: App, port: int) -> None:
    from wsgiref.simple_server import WSGIRequestHandler, make_server

    class Quiet(WSGIRequestHandler):
        def log_message(self, fmt, *args):  # request lines only, never bodies
            print(f"{self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}")

    with make_server("127.0.0.1", port, app, handler_class=Quiet) as httpd:
        print(f"rfp-agent app on http://127.0.0.1:{port}/ (local only; nothing sends)")
        httpd.serve_forever()
