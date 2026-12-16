"""Cost-model rules from C-1: line costs, subtotals, % lines, FOB, flags, the 12 C-2 values.

Every LineCost is per price unit (pair or dozen) in the quote's own currency — mold included.
Re-basing to per pair, US dollars, quantity and size run is chunk 4.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, field_serializer

from rfp_agent import lines
from rfp_agent.models import (
    CellState,
    Component,
    LaborLine,
    MaterialLine,
    Quote,
    RateLine,
    TechPack,
)

C = Component
OVERHEAD_BASE = frozenset({C.UPPER, C.BOTTOM, C.LABOR})  # C-1 G57
PROFIT_BASE = OVERHEAD_BASE | {C.PACKAGING, C.OVERHEAD}  # C-1 G58
COMMISSION_BASE = PROFIT_BASE | {C.PROFIT, C.MOLD, C.TESTING}  # CONFIRM with owner
# Order the % lines are built in; a base that holds the line itself or a later one double-dips.
RATE_ORDER = (C.OVERHEAD, C.PROFIT, C.COMMISSION)
ZERO = Decimal(0)


def cents(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class FlagCode(StrEnum):
    LINE_NOT_QUOTED = "line_not_quoted"
    CONDITION_MISSING = "condition_missing"
    DOUBLE_DIP = "double_dip"
    BASIS_DIFFERS = "basis_differs"
    BASIS_NOT_STATED = "basis_not_stated"
    RATE_NOT_STATED = "rate_not_stated"
    COMMISSION_PARTY_MISSING = "commission_party_missing"
    MOLD_VOLUME_MISMATCH = "mold_volume_mismatch"
    TOTAL_MISMATCH = "total_mismatch"
    NA_ON_REQUIRED_LINE = "na_on_required_line"
    QUOTED_ON_NA_LINE = "quoted_on_na_line"
    # Comparison stage (landed.py): all carry line None.
    VALIDITY_EXPIRED = "validity_expired"
    QUANTITY_MISMATCH = "quantity_mismatch"
    SIZE_RUN_MISMATCH = "size_run_mismatch"
    MOQ_ABOVE_ORDER = "moq_above_order"
    LEAD_TIME_MISSES_DELIVERY = "lead_time_misses_delivery"
    CAPACITY_SHORT = "capacity_short"  # scenarios: more pairs than the capacity allows
    # award (chunk 6): warnings beside a recommendation
    NEW_FACTORY = "new_factory"
    USMCA_ASSUMED = "usmca_assumed"
    CAPACITY_USE_HIGH = "capacity_use_high"
    CLOSE_CALL = "close_call"
    CONCENTRATION = "concentration"
    # reader (session 2): warn only, never a quote fault, never touches a score
    EMBEDDED_INSTRUCTION = "embedded_instruction"  # supplier text addressed to software; ignored
    READ_ERROR = "read_error"  # a value the reader could not use; the line is left not quoted


class Flag(BaseModel):
    model_config = ConfigDict(frozen=True)
    code: FlagCode
    line: str | None = None
    detail: str


class LineCost(BaseModel):
    model_config = ConfigDict(frozen=True)
    block: str
    name: str
    state: CellState
    quoted: Decimal | None  # None when not quoted; 0 when not applicable
    validated: Decimal | None

    @property
    def difference(self) -> Decimal | None:
        if self.state is not CellState.QUOTED:
            return None
        return self.validated - self.quoted


class FobTotal(BaseModel):
    model_config = ConfigDict(frozen=True)
    quoted: Decimal
    validated: Decimal
    missing_lines: list[str]
    missing_conditions: list[str]

    @property
    def is_final(self) -> bool:
        return not self.missing_lines and not self.missing_conditions

    def display(self, column: str = "validated") -> str:
        value = cents(getattr(self, column))
        if self.is_final:
            return f"{value}"
        gaps = []
        if self.missing_conditions:
            gaps.append(f"{len(self.missing_conditions)} condition(s) missing")
        if self.missing_lines:
            gaps.append(f"{len(self.missing_lines)} line(s) not quoted")
        return f"({value}) incomplete: {', '.join(gaps)}"


class ComparisonValues(BaseModel):
    """The 12 C-2 values from the validated column, in the quote's own currency and price unit.

    `incomplete` names each value that is, or whose % base contains, a not-quoted line.
    """

    model_config = ConfigDict(frozen=True)
    materials_upper: Decimal
    materials_bottom: Decimal
    packaging: Decimal
    labor_cutting: Decimal
    labor_stitching: Decimal
    labor_lasting: Decimal
    labor_finishing: Decimal
    overhead: Decimal
    profit: Decimal
    mold: Decimal
    testing: Decimal
    commissions: Decimal
    incomplete: frozenset[str] = frozenset()

    @field_serializer("incomplete")
    def _sorted(self, v: frozenset[str]) -> list[str]:
        return sorted(v)

    @property
    def total(self) -> Decimal:
        return sum((getattr(self, f) for f in lines.COMPARISON), ZERO)


class Costing(BaseModel):
    model_config = ConfigDict(frozen=True)
    lines: list[LineCost]
    fob: FobTotal
    flags: list[Flag]
    values: ComparisonValues

    def line(self, name: str) -> LineCost:
        return next(lc for lc in self.lines if lc.name == name)

    def subtotal(self, block: str, column: str = "validated") -> Decimal:
        return sum((getattr(lc, column) or ZERO for lc in self.lines if lc.block == block), ZERO)


def _material_cost(line: MaterialLine) -> Decimal | None:
    if line.state is not CellState.QUOTED:
        return None if line.state is CellState.NOT_QUOTED else ZERO
    return line.consumption.value * (1 + line.waste.value) * line.unit_price.value


def _labor_cost(line: LaborLine) -> Decimal | None:
    if line.state is not CellState.QUOTED:
        return None if line.state is CellState.NOT_QUOTED else ZERO
    return line.minutes.value * line.rate_per_minute.value


def _simple(block: str, line, quoted: Decimal | None) -> LineCost:
    validated = line.validated_cost if line.validated_cost is not None else quoted
    return LineCost(
        block=block, name=line.name, state=line.state, quoted=quoted, validated=validated
    )


def _rate(
    line: RateLine, component: Component, standard: frozenset, qbase: Decimal, vbase: Decimal
) -> tuple[LineCost, list[Flag]]:
    def result(quoted, validated) -> LineCost:
        return LineCost(
            block="other", name=line.name, state=line.state, quoted=quoted, validated=validated
        )

    if line.state is CellState.NOT_APPLICABLE:
        return result(ZERO, ZERO), []
    if line.state is CellState.NOT_QUOTED:
        return result(None, None), []

    flags: list[Flag] = []
    amount = line.quoted_amount
    if line.rate.state is CellState.NOT_QUOTED:  # amount given, no %
        flags.append(
            Flag(code=FlagCode.RATE_NOT_STATED, line=line.name, detail=f"amount {amount}, no %")
        )
        validated = line.validated_rate * vbase if line.validated_rate is not None else amount
        return result(amount, validated), flags

    rate = line.rate.value
    on_base = rate * qbase
    if amount is None:
        quoted = on_base
    elif on_base.quantize(amount, rounding=ROUND_HALF_UP) == amount:
        quoted = on_base  # the factory only rounded its own formula
    else:
        quoted = amount
    validated = (line.validated_rate if line.validated_rate is not None else rate) * vbase

    if rate == 0:
        return result(quoted, validated), flags
    later = set(RATE_ORDER[RATE_ORDER.index(component) :])
    no_amount = "; amount not stated, quoted shown on the C-1 base" if amount is None else ""
    if line.stated_base is None:
        flags.append(
            Flag(code=FlagCode.BASIS_NOT_STATED, line=line.name, detail="no named basis for the %")
        )
    elif line.stated_base & later:
        hits = ", ".join(sorted(line.stated_base & later))
        flags.append(
            Flag(
                code=FlagCode.DOUBLE_DIP,
                line=line.name,
                detail=f"% taken on a base that already contains {hits}{no_amount}",
            )
        )
    elif line.stated_base != standard:
        flags.append(
            Flag(
                code=FlagCode.BASIS_DIFFERS,
                line=line.name,
                detail=f"stated base {sorted(line.stated_base)}, "
                f"C-1 base {sorted(standard)}{no_amount}",
            )
        )
    return result(quoted, validated), flags


def cost(quote: Quote, tech_pack: TechPack | None = None) -> Costing:
    b = quote.breakdown
    out: list[LineCost] = []
    for block, block_lines in (
        ("upper", b.upper),
        ("bottom", b.bottom),
        ("packaging", b.packaging),
    ):
        out += [_simple(block, ln, _material_cost(ln)) for ln in block_lines]
    out += [_simple("labor", ln, _labor_cost(ln)) for ln in b.labor]

    done: dict[Component, LineCost] = {}

    def base(parts: frozenset, column: str) -> Decimal:
        s = ZERO
        for p in parts:
            if p in done:
                s += getattr(done[p], column) or ZERO
            else:
                s += sum((getattr(lc, column) or ZERO for lc in out if lc.block == p.value), ZERO)
        return s

    flags: list[Flag] = []
    for line, comp, std in (
        (b.overhead, C.OVERHEAD, OVERHEAD_BASE),
        (b.profit, C.PROFIT, PROFIT_BASE),
    ):
        lc, f = _rate(line, comp, std, base(std, "quoted"), base(std, "validated"))
        done[comp] = lc
        flags += f

    m = b.mold
    if m.state is CellState.QUOTED:
        mold_q = (
            ZERO
            if m.mold_cost.value == 0
            else m.mold_cost.value / m.amortization_volume.value * b.pairs_per_price_unit
        )
    else:
        mold_q = None if m.state is CellState.NOT_QUOTED else ZERO
    done[C.MOLD] = _simple("other", m, mold_q)
    t = b.testing
    test_q = None if t.state is CellState.NOT_QUOTED else (t.amount.value or ZERO)
    done[C.TESTING] = _simple("other", t, test_q)

    cm_line = b.commissions
    lc, f = _rate(
        cm_line,
        C.COMMISSION,
        COMMISSION_BASE,
        base(COMMISSION_BASE, "quoted"),
        base(COMMISSION_BASE, "validated"),
    )
    done[C.COMMISSION] = lc
    flags += f
    if cm_line.state is CellState.QUOTED and (lc.quoted or ZERO) > 0 and not cm_line.party:
        flags.append(
            Flag(
                code=FlagCode.COMMISSION_PARTY_MISSING,
                line=cm_line.name,
                detail="C-1 requires the named party",
            )
        )
    out += [done[c] for c in (C.OVERHEAD, C.PROFIT, C.MOLD, C.TESTING, C.COMMISSION)]

    cond = quote.conditions
    vol = m.amortization_volume
    if (
        vol.state is CellState.QUOTED
        and cond.tooling_amortization_volume is not None
        and vol.value != cond.tooling_amortization_volume
    ):
        flags.append(
            Flag(
                code=FlagCode.MOLD_VOLUME_MISMATCH,
                line=lines.MOLD,
                detail=f"mold line amortizes over {vol.value} pairs, "
                f"conditions say {cond.tooling_amortization_volume}",
            )
        )

    if tech_pack is not None:
        for lc in out:
            if lc.block not in ("upper", "bottom", "packaging"):
                continue
            na_by_buyer = lc.name in tech_pack.not_applicable_lines
            if na_by_buyer and lc.state is CellState.QUOTED:
                flags.append(
                    Flag(
                        code=FlagCode.QUOTED_ON_NA_LINE,
                        line=lc.name,
                        detail="quoted on a line the tech pack marks not applicable",
                    )
                )
            elif not na_by_buyer and lc.state is CellState.NOT_APPLICABLE:
                flags.append(
                    Flag(
                        code=FlagCode.NA_ON_REQUIRED_LINE,
                        line=lc.name,
                        detail="marked not applicable but the style needs it",
                    )
                )

    missing_lines = [lc.name for lc in out if lc.state is CellState.NOT_QUOTED]
    flags += [
        Flag(code=FlagCode.LINE_NOT_QUOTED, line=n, detail="factory left this line out")
        for n in missing_lines
    ]
    missing_conditions = cond.missing()
    flags += [
        Flag(code=FlagCode.CONDITION_MISSING, detail=f"missing condition: {c}")
        for c in missing_conditions
    ]

    fob = FobTotal(
        quoted=sum((lc.quoted or ZERO for lc in out), ZERO),
        validated=sum((lc.validated or ZERO for lc in out), ZERO),
        missing_lines=missing_lines,
        missing_conditions=missing_conditions,
    )
    if quote.stated_fob is not None and cents(fob.quoted) != quote.stated_fob:
        flags.append(
            Flag(
                code=FlagCode.TOTAL_MISMATCH,
                detail=f"factory states {quote.stated_fob}, its lines sum to {cents(fob.quoted)}",
            )
        )

    nq_blocks = {lc.block for lc in out if lc.state is CellState.NOT_QUOTED}
    incomplete: set[Component] = set()
    for comp, std in (
        (C.OVERHEAD, OVERHEAD_BASE),
        (C.PROFIT, PROFIT_BASE),
        (C.COMMISSION, COMMISSION_BASE),
    ):
        state = done[comp].state
        # Bases nest (overhead within profit within commission), so block gaps propagate.
        base_gaps = {p for p in std if p.value in nq_blocks}
        base_gaps |= {p for p in std if p in done and done[p].state is CellState.NOT_QUOTED}
        if state is CellState.NOT_QUOTED or (state is CellState.QUOTED and base_gaps):
            incomplete.add(comp)

    def v(name: str) -> Decimal:
        return next(lc.validated or ZERO for lc in out if lc.name == name)

    def total(block: str) -> Decimal:
        return sum((lc.validated or ZERO for lc in out if lc.block == block), ZERO)

    labor_fields = ("labor_cutting", "labor_stitching", "labor_lasting", "labor_finishing")
    gaps = {
        f
        for f, blk in (
            ("materials_upper", "upper"),
            ("materials_bottom", "bottom"),
            ("packaging", "packaging"),
        )
        if blk in nq_blocks
    }
    gaps |= {
        f
        for f, name in zip(labor_fields, lines.LABOR, strict=True)
        if next(lc for lc in out if lc.name == name).state is CellState.NOT_QUOTED
    }
    gaps |= {
        f
        for f, c in (("overhead", C.OVERHEAD), ("profit", C.PROFIT), ("commissions", C.COMMISSION))
        if c in incomplete
    }
    gaps |= {
        f
        for f, c in (("mold", C.MOLD), ("testing", C.TESTING))
        if done[c].state is CellState.NOT_QUOTED
    }

    values = ComparisonValues(
        materials_upper=total("upper"),
        materials_bottom=total("bottom"),
        packaging=total("packaging"),
        labor_cutting=v(lines.LABOR[0]),
        labor_stitching=v(lines.LABOR[1]),
        labor_lasting=v(lines.LABOR[2]),
        labor_finishing=v(lines.LABOR[3]),
        overhead=done[C.OVERHEAD].validated or ZERO,
        profit=done[C.PROFIT].validated or ZERO,
        mold=done[C.MOLD].validated or ZERO,
        testing=done[C.TESTING].validated or ZERO,
        commissions=done[C.COMMISSION].validated or ZERO,
        incomplete=frozenset(gaps),
    )
    return Costing(lines=out, fob=fob, flags=flags, values=values)
