"""Independent answer-key calculator: the C-1 sheet, cell by cell, in exact fractions.

Reads a quote as a plain JSON dict (never model objects) and must never import rfp_agent.costing.
Deviations from the raw Excel form are re-stated here on purpose (DECISIONS.md, checkpoint 1):
blank waste = not quoted; blank validated = quoted; validated % lines = rate x validated base;
a printed % amount that is the formula rounded half-up to cents means the formula.
"""

from __future__ import annotations

from fractions import Fraction as F

from rfp_agent import lines

Q, NQ, NA = "quoted", "not_quoted", "not_applicable"

# C-1 row numbers: upper G12:G23, bottom G28:G35, packaging G40:G44, labor G49:G52.
ROWS = {
    "upper": (12, lines.UPPER),
    "bottom": (28, lines.BOTTOM),
    "packaging": (40, lines.PACKAGING),
    "labor": (49, lines.LABOR),
}


def frac(x) -> F | None:
    return None if x is None else F(str(x))


def half_up_cents(x: F) -> F:
    return F(int(x * 100 + F(1, 2)), 100)  # x is never negative here


def dec(x: F | None) -> str | None:
    """Exact decimal string; the input grid guarantees every value terminates."""
    if x is None:
        return None
    d, k = x.denominator, 0
    for prime in (2, 5):
        while d % prime == 0:
            d //= prime
    if d != 1:
        raise ValueError(f"{x} does not terminate")
    while (x * 10**k).denominator != 1:
        k += 1
    n = int(x * 10**k)
    sign, n = ("-", -n) if n < 0 else ("", n)
    s = str(n).rjust(k + 1, "0")
    return sign + (s if k == 0 else f"{s[:-k]}.{s[-k:]}")


def _cells_state(*cells: dict) -> str:
    states = {c["state"] for c in cells}
    if states == {NA}:
        return NA
    return NQ if NQ in states else Q


def compute(quote: dict) -> dict:
    b = quote["breakdown"]
    ppu = F(b["pairs_per_price_unit"])
    G: dict[int, F | None] = {}  # quoted column
    H: dict[int, F | None] = {}  # validated column
    state: dict[int, str] = {}
    name_of: dict[int, str] = {}

    for block, (first, names) in ROWS.items():
        for i, row in enumerate(b[block]):
            r = first + i
            name_of[r] = names[i]
            if block == "labor":
                st = _cells_state(row["minutes"], row["rate_per_minute"])
                g = (
                    frac(row["minutes"]["value"]) * frac(row["rate_per_minute"]["value"])
                    if st == Q
                    else None
                )
            else:
                st = _cells_state(row["consumption"], row["waste"], row["unit_price"])
                # G12 = C12 * (1 + E12) * F12
                g = (
                    (
                        frac(row["consumption"]["value"])
                        * (1 + frac(row["waste"]["value"]))
                        * frac(row["unit_price"]["value"])
                    )
                    if st == Q
                    else None
                )
            if st == NA:
                g = F(0)
            state[r], G[r] = st, g
            v = frac(row.get("validated_cost"))
            H[r] = v if v is not None else g

    def col_sum(col, rows):
        return sum((col[r] or F(0) for r in rows), F(0))

    upper, bottom, pack, labor = (range(f, f + len(n)) for f, n in ROWS.values())
    for total_row, rows in ((24, upper), (36, bottom), (45, pack), (53, labor)):
        G[total_row], H[total_row] = col_sum(G, rows), col_sum(H, rows)  # G24 = SUM(G12:G23)

    def rate_line(row: int, line: dict, gbase: F, hbase: F) -> None:
        name_of[row] = line["name"]
        rate, amount, vrate = (
            line["rate"],
            frac(line.get("quoted_amount")),
            frac(line.get("validated_rate")),
        )
        if rate["state"] == NA:
            state[row], G[row], H[row] = NA, F(0), F(0)
            return
        if rate["state"] == NQ and amount is None:
            state[row], G[row], H[row] = NQ, None, None
            return
        state[row] = Q
        if rate["state"] == NQ:  # amount given without a %
            G[row] = amount
            H[row] = vrate * hbase if vrate is not None else amount
            return
        r = frac(rate["value"])
        formula = r * gbase
        G[row] = formula if amount is None or half_up_cents(formula) == amount else amount
        H[row] = (vrate if vrate is not None else r) * hbase

    # G57 = C57 * (G24 + G36 + G53)            overhead: materials + labor, no packaging
    rate_line(57, b["overhead"], G[24] + G[36] + G[53], H[24] + H[36] + H[53])
    # G58 = C58 * (G24 + G36 + G45 + G53 + G57) profit: cost including overhead
    rate_line(
        58,
        b["profit"],
        G[24] + G[36] + G[45] + G[53] + (G[57] or F(0)),
        H[24] + H[36] + H[45] + H[53] + (H[57] or F(0)),
    )

    # G59 = mold cost / amortization volume (x pairs per price unit)
    mold = b["mold"]
    name_of[59] = lines.MOLD
    cost_cell, vol_cell = mold["mold_cost"], mold["amortization_volume"]
    if cost_cell["state"] == Q and frac(cost_cell["value"]) == 0:
        state[59], G[59] = Q, F(0)
    else:
        state[59] = _cells_state(cost_cell, vol_cell)
        G[59] = (
            {NA: F(0), NQ: None}.get(state[59])
            if state[59] != Q
            else (frac(cost_cell["value"]) / frac(vol_cell["value"]) * ppu)
        )
    H[59] = frac(mold.get("validated_cost")) if mold.get("validated_cost") is not None else G[59]

    # G60 = testing per price unit
    t = b["testing"]
    name_of[60] = lines.TESTING
    state[60] = t["amount"]["state"]
    G[60] = {Q: frac(t["amount"]["value"]), NA: F(0), NQ: None}[state[60]]
    H[60] = frac(t.get("validated_cost")) if t.get("validated_cost") is not None else G[60]

    # G61 = commission % on every other line  (CONFIRM with owner)
    others = (24, 36, 45, 53, 57, 58, 59, 60)
    rate_line(
        61,
        b["commissions"],
        sum((G[r] or F(0) for r in others), F(0)),
        sum((H[r] or F(0) for r in others), F(0)),
    )

    # G63 = G24 + G36 + G45 + G53 + SUM(G57:G61)
    other_rows = range(57, 62)
    G[63] = G[24] + G[36] + G[45] + G[53] + col_sum(G, other_rows)
    H[63] = H[24] + H[36] + H[45] + H[53] + col_sum(H, other_rows)

    line_rows = [*upper, *bottom, *pack, *labor, *other_rows]
    missing_lines = [name_of[r] for r in line_rows if state[r] == NQ]
    missing_conditions = _missing_conditions(quote["conditions"])

    nq = {r for r in line_rows if state[r] == NQ}
    gap_upper, gap_bottom, gap_pack = (bool(nq & set(rs)) for rs in (upper, bottom, pack))
    gap_labor = bool(nq & set(labor))
    incomplete = set()
    if gap_upper:
        incomplete.add("materials_upper")
    if gap_bottom:
        incomplete.add("materials_bottom")
    if gap_pack:
        incomplete.add("packaging")
    for field, r in zip(
        ("labor_cutting", "labor_stitching", "labor_lasting", "labor_finishing"), labor, strict=True
    ):
        if r in nq:
            incomplete.add(field)
    oh_gap = gap_upper or gap_bottom or gap_labor
    pr_gap = oh_gap or gap_pack or 57 in nq
    cm_gap = pr_gap or bool(nq & {58, 59, 60})
    for field, r, gap in (
        ("overhead", 57, oh_gap),
        ("profit", 58, pr_gap),
        ("commissions", 61, cm_gap),
    ):
        if state[r] == NQ or (state[r] == Q and gap):
            incomplete.add(field)
    for field, r in (("mold", 59), ("testing", 60)):
        if state[r] == NQ:
            incomplete.add(field)

    h = {r: (H[r] or F(0)) for r in H}
    values = {
        "materials_upper": h[24],
        "materials_bottom": h[36],
        "packaging": h[45],
        "labor_cutting": h[49],
        "labor_stitching": h[50],
        "labor_lasting": h[51],
        "labor_finishing": h[52],
        "overhead": h[57],
        "profit": h[58],
        "mold": h[59],
        "testing": h[60],
        "commissions": h[61],
    }
    return {
        "lines": {
            name_of[r]: {"state": state[r], "quoted": dec(G[r]), "validated": dec(H[r])}
            for r in line_rows
        },
        "subtotals": {
            blk: {"quoted": dec(G[r]), "validated": dec(H[r])}
            for blk, r in (("upper", 24), ("bottom", 36), ("packaging", 45), ("labor", 53))
        },
        "fob": {
            "quoted": dec(G[63]),
            "validated": dec(H[63]),
            "final": not missing_lines and not missing_conditions,
            "missing_lines": missing_lines,
            "missing_conditions": missing_conditions,
            "quoted_cents": dec(half_up_cents(G[63])),
        },
        "values": {k: dec(v) for k, v in values.items()},
        "incomplete": sorted(incomplete),
        "printed": {name_of[r]: dec(half_up_cents(G[r])) for r in line_rows if G[r] is not None},
    }


def _missing_conditions(c: dict) -> list[str]:
    out = []
    for field, label in lines.CONDITIONS.items():
        v = c.get(field)
        if (
            v is None
            or (field == "currency" and not v.get("exchange_basis"))
            or (field == "incoterm" and not v.get("port"))
        ):
            out.append(label)
    return out


def rate_formula_amounts(quote: dict) -> dict[str, str]:
    """Cents half-up of rate x C-1 base for each % line, as a factory would print it."""
    out = {}
    for name in (lines.OVERHEAD, lines.PROFIT, lines.COMMISSIONS):
        g = compute(quote)["lines"][name]
        if g["state"] == Q:
            out[name] = dec(half_up_cents(F(g["quoted"])))
    return out


# --- chunk 4: US dollars and landed cost (DECISIONS.md checkpoint 3), still plain dicts ----------

# Sample exchange rates as (USD numerator, denominator) per one foreign unit.
SAMPLE_FX = {
    "USD": (F(1), F(1)),
    "INR": (F(1), F(84)),
    "MXN": (F(1), F(35, 2)),
    "EUR": (F(1087, 1000), F(1)),
}


def tier_adj(tiers: list[dict], pairs: int) -> F:
    """Adjustment of the highest MOQ tier with min_pairs <= pairs; below every tier, the lowest."""
    best = tiers[0]
    for t in tiers:
        if t["min_pairs"] <= pairs:
            best = t
    return F(str(best["fob_adjustment"]))


def expected_usd(quote: dict, order_qty: int, tiers: list[dict], fx: dict = SAMPLE_FX) -> dict:
    """The 12 values and FOB per pair in USD, re-based to the order quantity."""
    ws = compute(quote)
    cur = (quote["conditions"].get("currency") or {}).get("currency") or "USD"
    num, den = fx[cur]
    qty = quote["conditions"].get("quantity_pairs")
    a_order = a_quote = F(0)
    if qty is not None and qty != order_qty:
        a_order, a_quote = tier_adj(tiers, order_qty), tier_adj(tiers, qty)
    k = num * (1 + a_order) / (den * quote["breakdown"]["pairs_per_price_unit"] * (1 + a_quote))
    exact = {f: F(v) * k for f, v in ws["values"].items()}
    fob = half_up_cents(sum(exact.values(), F(0)))
    shown = {f: half_up_cents(v) for f, v in exact.items()}
    return {
        "currency": cur,
        "values": {f: dec(v) for f, v in shown.items()},
        "fob": dec(fob),
        "fob_quoted": dec(half_up_cents(F(ws["fob"]["quoted"]) * k)),
        "rounding": dec(fob - sum(shown.values(), F(0))),
    }


def landed(
    fob: F,
    qty: int,
    *,
    duty: tuple[F, F] | None,  # (ad valorem, specific per pair); None = Free under USMCA
    tariffs: list[tuple[str, F]],  # ("additive" | "top_up_to", rate)
    freight: F,
    insurance_rate: F,
    mpf: tuple[F, F, F] | None,  # (rate, min, max) per entry; None = exempt
    hmf_rate: F | None,  # None off the ocean
) -> dict:
    """Landed cost per pair for one entry of `qty` pairs, every part in cents."""
    d = F(0) if duty is None else half_up_cents(duty[1] + duty[0] * fob)
    extra = []
    for kind, rate in tariffs:
        amount = half_up_cents(rate * fob)
        extra.append(amount if kind == "additive" else max(F(0), amount - d))
    ins = half_up_cents(insurance_rate * fob)
    m = F(0)
    if mpf is not None:
        rate, lo, hi = mpf
        m = half_up_cents(min(max(rate * fob * qty, lo), hi) / qty)
    h = F(0) if hmf_rate is None else half_up_cents(hmf_rate * fob)
    per_pair = fob + freight + ins + d + sum(extra, F(0)) + m + h
    return {
        "duty": dec(d),
        "tariffs": [dec(x) for x in extra],
        "insurance": dec(ins),
        "mpf": dec(m),
        "hmf": dec(h),
        "per_pair": dec(per_pair),
    }
