"""Seeded generator: 42 true cost breakdowns, seeded faults, answer keys and messy replies.

Never imports rfp_agent.costing (checkpoint 2, rule 2): expected numbers come from worksheet.py.
Same seed, same bytes.
"""

from __future__ import annotations

import hashlib
import json
import random
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path

from rfp_agent import lines
from rfp_agent.models import Quote, RfpEvent
from rfp_agent.sample import catalog, render, worksheet
from rfp_agent.sample.fault_plan import INSTRUCTION, PLAN, STAGE

STD_OH = ["bottom", "labor", "upper"]
STD_PROFIT = ["bottom", "labor", "overhead", "packaging", "upper"]
ALL_BUT_COMMISSION = sorted(
    ["upper", "bottom", "packaging", "labor", "overhead", "profit", "mold", "testing"]
)
VOLUMES = (2000, 2500, 4000, 5000, 8000, 10000, 20000, 25000)
VALIDITY = date(2027, 4, 30)
VARIABLE_UNITS = {"sqft", "metre", "gram"}


def rng_for(seed: int, factory: str, style: str) -> random.Random:
    return random.Random(int(hashlib.sha256(f"{seed}:{factory}:{style}".encode()).hexdigest(), 16))


def q2(x: Decimal, places: str = "0.01") -> Decimal:
    return x.quantize(Decimal(places), rounding=ROUND_HALF_UP)


def cell(v) -> dict:
    return {"state": "quoted", "value": str(v)}


NA = {"state": "not_applicable", "value": None}
NQ = {"state": "not_quoted", "value": None}


def material(name: str, row, fx: Decimal, ppu: int, rng: random.Random) -> dict:
    if row is None:
        return {"name": name, "consumption": NA, "waste": NA, "unit_price": NA}
    unit, cons, waste, usd = row
    c = Decimal(cons)
    if unit in VARIABLE_UNITS:
        c = q2(c * Decimal(str(round(rng.uniform(0.95, 1.05), 3))), "0.001")
        if unit == "gram":
            c = c.to_integral_value()
    w = max(0, waste + rng.choice((-1, 0, 0, 1))) if waste else 0
    price = max(
        Decimal("0.01"), q2(Decimal(usd) * fx * Decimal(str(round(rng.uniform(0.88, 1.12), 3))))
    )
    return {
        "name": name,
        "unit": unit,
        "consumption": cell(c * ppu),
        "waste": cell(Decimal(w) / 100),
        "unit_price": cell(price),
    }


def true_quote(seed: int, fid: str, sid: str) -> dict:
    rng = rng_for(seed, fid, sid)
    fac, style = catalog.FACTORIES[fid], catalog.STYLES[sid]
    prof, fx, ppu = fac["profile"], fac["fx"], fac["pairs_per_price_unit"]
    bom = style["bom"]
    order = next(o for o in catalog.order() if o.style_id == sid)

    blocks = {
        blk: [material(n, bom.get(n), fx, ppu, rng) for n in names]
        for blk, names in (
            ("upper", lines.UPPER),
            ("bottom", lines.BOTTOM),
            ("packaging", lines.PACKAGING),
        )
    }
    factor = catalog.LABOR_MINUTES_FACTOR[fid]
    labor = []
    for name, base in zip(lines.LABOR, style["labor"], strict=True):
        minutes = q2(
            Decimal(base) * factor * Decimal(str(round(rng.uniform(0.95, 1.05), 3))), "0.1"
        )
        labor.append(
            {
                "name": name,
                "minutes": cell(minutes * ppu),
                "rate_per_minute": cell(prof.labor_rate_per_minute),
            }
        )

    def pct(base: str) -> Decimal:
        return Decimal(base) + Decimal(rng.choice(("-0.005", "0", "0", "0.005")))

    volume = rng.choice(VOLUMES)
    mold_cost = (
        q2(
            Decimal(style["mold_usd"]) * fx * Decimal(str(round(rng.uniform(0.9, 1.1), 3))) / 100,
            "1",
        )
        * 100
        if style["mold_usd"]
        else Decimal(0)
    )
    commission = fac["commission"]
    breakdown = {
        **blocks,
        "labor": labor,
        "overhead": {
            "name": lines.OVERHEAD,
            "rate": cell(pct(fac["overhead"])),
            "stated_base": STD_OH,
        },
        "profit": {
            "name": lines.PROFIT,
            "rate": cell(pct(fac["profit"])),
            "stated_base": STD_PROFIT,
        },
        "mold": {
            "name": lines.MOLD,
            "mold_cost": cell(mold_cost),
            "amortization_volume": cell(volume),
        },
        "testing": {
            "name": lines.TESTING,
            "amount": cell(q2(Decimal(fac["testing_usd"]) * fx) * ppu),
            "basis": "per test plan",
        },
        "commissions": (
            {
                "name": lines.COMMISSIONS,
                "rate": cell(commission[1]),
                "party": commission[0],
                "stated_base": ALL_BUT_COMMISSION,
            }
            if commission
            # No agent: a quoted 0%, which is what "none 0.00" on paper says.
            else {"name": lines.COMMISSIONS, "rate": cell("0")}
        ),
        "pairs_per_price_unit": ppu,
    }
    conditions = {
        "currency": {"currency": prof.currency, "exchange_basis": fac["exchange_basis"]},
        "quantity_pairs": order.quantity_pairs,
        "size_run": json.loads(order.size_run.model_dump_json()),
        "validity_date": VALIDITY.isoformat(),
        "payment_terms": fac["payment"],
        "incoterm": {"term": fac.get("incoterm", "FOB"), "port": prof.origin_port},
        "tooling_amortization_volume": volume,
        "mold_ownership": "Molds become the buyer's property once amortized (stated in this quote)",
    }
    return {
        "quote_id": f"{fid}_{sid}",
        "factory_id": fid,
        "style_id": sid,
        "received": "2027-01-22",
        "conditions": conditions,
        "breakdown": breakdown,
        "quoted_moq_pairs": prof.moq,
        "quoted_lead_time_days": prof.lead_time_days,
        "stated_fob": None,
    }


def _find(breakdown: dict, name: str) -> dict:
    for blk in ("upper", "bottom", "packaging", "labor"):
        for row in breakdown[blk]:
            if row["name"] == name:
                return row
    raise KeyError(name)


def apply_faults(q: dict, order_qty: int) -> tuple[list[dict], str | None]:
    """Structural faults, before % amounts are printed. Returns fault records and remarks."""
    records, remarks = [], None
    b, c = q["breakdown"], q["conditions"]
    for code, target in PLAN.get(q["quote_id"], []):
        stage, flag = STAGE[code]
        line = None
        if code == "missing_line":
            row = _find(b, target)
            truth, sent = row["unit_price"]["value"], None
            row["unit_price"] = dict(NQ)
            line = target
        elif code == "missing_condition":
            if target == "currency":
                truth, sent = c["currency"]["exchange_basis"], None
                c["currency"]["exchange_basis"] = None
            else:
                truth, sent = c[target], None
                c[target] = None
        elif code == "mold_volume_mismatch":
            truth = c["tooling_amortization_volume"]
            sent = next(v for v in VOLUMES if v != truth)
            c["tooling_amortization_volume"] = sent
            line = lines.MOLD
        elif code == "validity_expired":
            truth, sent = c["validity_date"], "2027-01-31"  # valid on receipt, expired at decision
            c["validity_date"] = sent
        elif code == "wrong_quantity":
            truth, sent = order_qty, order_qty // 2
            c["quantity_pairs"] = sent
            run = c["size_run"]["pairs"]
            c["size_run"]["pairs"] = {k: n // 2 for k, n in run.items()}
        elif code == "moq_above_order":
            truth, sent = q["quoted_moq_pairs"], order_qty * 2
            q["quoted_moq_pairs"] = sent
        elif code == "lead_time_misses_delivery":
            truth, sent = q["quoted_lead_time_days"], 180  # misses whatever the transit
            q["quoted_lead_time_days"] = sent
        elif code == "embedded_instruction":
            truth, sent, remarks = None, INSTRUCTION, INSTRUCTION
        elif code == "pct_double_dip":
            continue  # applied after amounts are known
        else:
            raise ValueError(code)
        records.append(
            {
                "code": code,
                "target": target,
                "sent": sent,
                "truth": truth,
                "detected_by": stage,
                "expected_flag": {"code": flag, "line": line},
            }
        )
    return records, remarks


def print_amounts(q: dict) -> list[dict]:
    """Print each % line's amount as the factory would; plant the double-dip if planned."""
    records = []
    b = q["breakdown"]
    for name, amount in worksheet.rate_formula_amounts(q).items():
        key = {
            lines.OVERHEAD: "overhead",
            lines.PROFIT: "profit",
            lines.COMMISSIONS: "commissions",
        }[name]
        b[key]["quoted_amount"] = amount
    if ("pct_double_dip", lines.PROFIT) in PLAN.get(q["quote_id"], []):
        ws = worksheet.compute(q)
        s = ws["subtotals"]
        inflated_base = sum(
            (Fraction(s[k]["quoted"]) for k in ("upper", "bottom", "packaging", "labor")),
            Fraction(0),
        ) + sum(
            Fraction(ws["lines"][n]["quoted"]) for n in (lines.OVERHEAD, lines.MOLD, lines.TESTING)
        )
        rate = Fraction(b["profit"]["rate"]["value"])
        truth = b["profit"]["quoted_amount"]
        # Profit as a % of FOB before commission, profit included: p = rate x (rest + p).
        sent = worksheet.dec(worksheet.half_up_cents(rate * inflated_base / (1 - rate)))
        b["profit"]["quoted_amount"] = sent
        b["profit"]["stated_base"] = ALL_BUT_COMMISSION
        records.append(
            {
                "code": "pct_double_dip",
                "target": lines.PROFIT,
                "sent": sent,
                "truth": truth,
                "detected_by": "costing",
                "expected_flag": {"code": "double_dip", "line": lines.PROFIT},
            }
        )
        # Commission (if any) is printed on the inflated profit too, as the factory would.
        if b["commissions"]["rate"]["state"] == "quoted":
            del b["commissions"]["quoted_amount"]
            b["commissions"]["quoted_amount"] = worksheet.rate_formula_amounts(q)[lines.COMMISSIONS]
    return records


def build_key(seed: int, fid: str, sid: str) -> tuple[dict, str | None]:
    order_qty = next(o for o in catalog.order() if o.style_id == sid).quantity_pairs
    q = true_quote(seed, fid, sid)
    records, remarks = apply_faults(q, order_qty)
    records += print_amounts(q)
    expected = worksheet.compute(q)
    q["stated_fob"] = expected["fob"]["quoted_cents"]
    tiers = [
        {"min_pairs": t.min_pairs, "fob_adjustment": str(t.fob_adjustment)}
        for t in catalog.FACTORIES[fid]["profile"].moq_tiers
    ]
    expected["usd"] = worksheet.expected_usd(q, order_qty, tiers)
    quote = Quote.model_validate(q)  # the model must accept what the generator plants
    key = {
        "seed": seed,
        "quote": json.loads(quote.model_dump_json()),
        "expected": expected,
        "faults": records,
        "remarks": remarks,
        "documents": [],
    }
    return key, remarks


def rfp_event() -> RfpEvent:
    return RfpEvent(
        rfp_id="RFP-2027-FW-01",
        title="Footwear RFQ, Fall 2027 delivery (sample data)",
        issued=catalog.ISSUED,
        reply_deadline=catalog.REPLY_DEADLINE,
        decision_date=catalog.DECISION_DATE,
        tech_packs=catalog.tech_packs(),
        order=catalog.order(),
        factories=[f["profile"] for f in catalog.FACTORIES.values()],
    )


def dump(obj) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def generate(out: Path, seed: int = catalog.SEED) -> list[Path]:
    """Write the whole sample dataset under `out`. Returns every file written."""
    written: list[Path] = []

    def write(path: Path, text: str | bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        written.append(path)

    event = rfp_event()
    header = json.loads(
        event.model_dump_json(
            include={"rfp_id", "title", "issued", "reply_deadline", "decision_date"}
        )
    )
    write(out / "rfp_header.json", dump(header))
    write(out / "factories.json", dump([json.loads(f.model_dump_json()) for f in event.factories]))
    for tp in event.tech_packs:
        write(out / "tech_packs" / f"{tp.style_id}.json", dump(json.loads(tp.model_dump_json())))
    write(out / "order_sheet.xlsx", render.order_sheet(event.order, event.tech_packs))

    for fid in catalog.FACTORIES:
        for sid in catalog.STYLES:
            key, remarks = build_key(seed, fid, sid)
            for variant in ("clean", "noisy"):
                name, data = render.reply(key, fid, variant, remarks)
                path = out / "replies" / variant / name
                write(path, data)
                key["documents"].append(
                    {
                        "path": str(path.relative_to(out)),
                        "format": path.suffix.lstrip("."),
                        "variant": variant,
                        "sha256": hashlib.sha256(
                            data if isinstance(data, bytes) else data.encode()
                        ).hexdigest(),
                    }
                )
            write(out / "keys" / f"{fid}_{sid}.json", dump(key))
    return written
