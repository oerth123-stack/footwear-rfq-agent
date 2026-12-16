"""Data model: RFP inputs, factory profiles and the C-1 open cost breakdown.

Arithmetic lives in costing.py. These models only hold data and reject shapes the forms forbid.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from rfp_agent import lines


def _blank_to_none(v: object) -> object:
    return (v.strip() or None) if isinstance(v, str) else v


# Free text where blank means "not stated": stripped, and "" or "  " becomes None (= missing).
Text = Annotated[str | None, BeforeValidator(_blank_to_none)]
MATERIAL_LINES = frozenset(lines.UPPER + lines.BOTTOM + lines.PACKAGING)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- cells -----------------------------------------------------------------------------------


class CellState(StrEnum):
    QUOTED = "quoted"
    NOT_QUOTED = "not_quoted"  # factory left it out
    NOT_APPLICABLE = "not_applicable"  # e.g. waste on labor, laces on a slip-on


class Cell(Strict):
    """One quoted input. A real zero is QUOTED with value 0 — never the same as NOT_QUOTED."""

    state: CellState
    value: Decimal | None = None

    @model_validator(mode="after")
    def _value_only_when_quoted(self) -> Self:
        if (self.state is CellState.QUOTED) != (self.value is not None):
            raise ValueError("a cell has a value exactly when it is quoted")
        return self

    @classmethod
    def q(cls, value: Decimal | int | str) -> Cell:
        return cls(state=CellState.QUOTED, value=Decimal(str(value)))

    @classmethod
    def nq(cls) -> Cell:
        return cls(state=CellState.NOT_QUOTED)

    @classmethod
    def na(cls) -> Cell:
        return cls(state=CellState.NOT_APPLICABLE)

    def __str__(self) -> str:
        if self.state is CellState.QUOTED:
            return str(self.value)
        return "— not quoted —" if self.state is CellState.NOT_QUOTED else "n/a"


def line_state(*cells: Cell) -> CellState:
    states = {c.state for c in cells}
    if states == {CellState.NOT_APPLICABLE}:
        return CellState.NOT_APPLICABLE
    if CellState.NOT_APPLICABLE in states:
        raise ValueError("a line is either wholly not applicable or not; mixed inputs are rejected")
    if CellState.NOT_QUOTED in states:
        return CellState.NOT_QUOTED
    return CellState.QUOTED


def _nonneg(name: str, *values: Cell | Decimal | None) -> None:
    for v in values:
        x = v.value if isinstance(v, Cell) else v
        if x is not None and x < 0:
            raise ValueError(f"{name}: values cannot be negative (got {x})")


def _fraction(name: str, *values: Cell | Decimal | None) -> None:
    """Waste and % rates are fractions: 0.08 = 8 %. Catches a reader that writes 8 for 8 %."""
    for v in values:
        x = v.value if isinstance(v, Cell) else v
        if x is not None and not 0 <= x < 1:
            raise ValueError(f"{name}: a rate is a fraction in [0, 1) (got {x})")


def _validated_only_when_quoted(name: str, state: CellState, *validated: Decimal | None) -> None:
    """C-1: a missing line goes back to the factory; don't fill in what they meant."""
    if state is not CellState.QUOTED and any(v is not None for v in validated):
        raise ValueError(f"{name}: a validated value needs a quoted line (state is {state})")


# --- cost breakdown lines --------------------------------------------------------------------


class Unit(StrEnum):
    SQFT = "sqft"
    SQDM = "sqdm"
    PAIR = "pair"
    PIECE = "piece"
    METRE = "metre"
    GRAM = "gram"
    SET = "set"


class MaterialLine(Strict):
    """Upper, bottom or packaging line: cost = consumption × (1 + waste) × unit price."""

    name: str
    spec: str | None = None
    unit: Unit | None = None
    consumption: Cell
    waste: Cell  # fraction: 0.08 = 8 %
    unit_price: Cell
    validated_cost: Decimal | None = None  # reviewer's correction; None = same as quoted
    note: str | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        state = line_state(self.consumption, self.waste, self.unit_price)
        if self.consumption.state is CellState.QUOTED and self.unit is None:
            raise ValueError(f"{self.name}: a quoted consumption needs a unit")
        _nonneg(self.name, self.consumption, self.unit_price, self.validated_cost)
        _fraction(self.name, self.waste)
        _validated_only_when_quoted(self.name, state, self.validated_cost)
        return self

    @property
    def state(self) -> CellState:
        return line_state(self.consumption, self.waste, self.unit_price)


class LaborLine(Strict):
    """Direct labor: cost = minutes × rate per minute. Waste does not apply."""

    name: str
    minutes: Cell
    rate_per_minute: Cell
    validated_cost: Decimal | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        state = line_state(self.minutes, self.rate_per_minute)
        _nonneg(self.name, self.minutes, self.rate_per_minute, self.validated_cost)
        _validated_only_when_quoted(self.name, state, self.validated_cost)
        return self

    @property
    def waste(self) -> Cell:
        return Cell.na()

    @property
    def state(self) -> CellState:
        return line_state(self.minutes, self.rate_per_minute)


class Component(StrEnum):
    """What a percentage line can be taken on."""

    UPPER = "upper"
    BOTTOM = "bottom"
    PACKAGING = "packaging"
    LABOR = "labor"
    OVERHEAD = "overhead"
    PROFIT = "profit"
    MOLD = "mold"
    TESTING = "testing"
    COMMISSION = "commission"


class RateLine(Strict):
    """Overhead, profit or commission: a named % on a named base.

    A factory may give an amount without a rate ("overhead 1.20/pr"): the line is quoted and
    flagged RATE_NOT_STATED.
    """

    name: str
    rate: Cell  # fraction
    stated_base: frozenset[Component] | None = None  # what the factory said the % is taken on
    quoted_amount: Decimal | None = None  # factory's own printed figure, if it gave one
    validated_rate: Decimal | None = None  # reviewer's corrected rate; None = same as quoted
    party: str | None = None  # commissions: the named party
    note: str | None = None

    @field_serializer("stated_base")
    def _sorted_base(self, base: frozenset[Component] | None) -> list[str] | None:
        return None if base is None else sorted(base)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.rate.state is CellState.NOT_APPLICABLE and self.quoted_amount is not None:
            raise ValueError(f"{self.name}: a not-applicable line has no amount")
        _nonneg(self.name, self.quoted_amount)
        _fraction(self.name, self.rate, self.validated_rate)
        _validated_only_when_quoted(self.name, self.state, self.validated_rate)
        return self

    @property
    def state(self) -> CellState:
        if self.rate.state is CellState.NOT_QUOTED and self.quoted_amount is not None:
            return CellState.QUOTED
        return self.rate.state


class MoldLine(Strict):
    """Mold / tooling: cost per pair = mold cost ÷ amortization volume. Both inputs are kept."""

    name: str = lines.MOLD
    mold_cost: Cell  # total, in quote currency
    amortization_volume: Cell  # pairs
    validated_cost: Decimal | None = None  # per price unit, like every other line
    note: str | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.name != lines.MOLD:
            raise ValueError(f"mold line must be named {lines.MOLD!r}")
        v = self.amortization_volume
        if v.state is CellState.QUOTED and (v.value <= 0 or v.value != v.value.to_integral()):
            raise ValueError("amortization volume must be a whole number of pairs above 0")
        _nonneg(self.name, self.mold_cost, self.validated_cost)
        if not (self.mold_cost.state is CellState.QUOTED and self.mold_cost.value == 0):
            line_state(self.mold_cost, self.amortization_volume)
        _validated_only_when_quoted(self.name, self.state, self.validated_cost)
        return self

    @property
    def state(self) -> CellState:
        if self.mold_cost.state is CellState.QUOTED and self.mold_cost.value == 0:
            return CellState.QUOTED  # a quoted zero mold cost needs no volume
        return line_state(self.mold_cost, self.amortization_volume)


class TestingLine(Strict):
    __test__ = False  # not a pytest class
    name: str = lines.TESTING
    amount: Cell  # per price unit
    basis: str | None = None  # "per test plan"
    validated_cost: Decimal | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.name != lines.TESTING:
            raise ValueError(f"testing line must be named {lines.TESTING!r}")
        _nonneg(self.name, self.amount, self.validated_cost)
        _validated_only_when_quoted(self.name, self.state, self.validated_cost)
        return self

    @property
    def state(self) -> CellState:
        return self.amount.state


def _fixed(block: str, got: list, expected: tuple[str, ...]) -> None:
    names = tuple(line.name for line in got)
    if names != expected:
        raise ValueError(
            f"{block} lines are fixed and must be exactly {list(expected)} in order; "
            f"got {list(names)}"
        )


class CostBreakdown(Strict):
    """C-1 open cost breakdown, values as the factory quoted them.

    Every value is per price unit (pair, or dozen when pairs_per_price_unit is 12) in the quote's
    currency. costing.py keeps that basis; chunk 4's re-base divides by pairs_per_price_unit.
    """

    upper: list[MaterialLine]
    bottom: list[MaterialLine]
    packaging: list[MaterialLine]
    labor: list[LaborLine]
    overhead: RateLine
    profit: RateLine
    mold: MoldLine
    testing: TestingLine
    commissions: RateLine
    pairs_per_price_unit: Literal[1, 12] = 1  # 12 = factory quoted per dozen

    @model_validator(mode="after")
    def _lines_fixed(self) -> Self:
        _fixed("upper", self.upper, lines.UPPER)
        _fixed("bottom", self.bottom, lines.BOTTOM)
        _fixed("packaging", self.packaging, lines.PACKAGING)
        _fixed("labor", self.labor, lines.LABOR)
        for line, name in (
            (self.overhead, lines.OVERHEAD),
            (self.profit, lines.PROFIT),
            (self.commissions, lines.COMMISSIONS),
        ):
            if line.name != name:
                raise ValueError(f"expected line {name!r}, got {line.name!r}")
        return self


# --- quote conditions ------------------------------------------------------------------------

Currency = Literal["USD", "EUR", "INR", "MXN"]


class SizeRun(Strict):
    """Pairs per size. Sizes are numeric on one scale (e.g. US women's)."""

    scale: str  # "US women", "US men", "US kids", "EU"
    pairs: dict[Decimal, int]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not self.pairs or any(n <= 0 for n in self.pairs.values()):
            raise ValueError("a size run lists sizes with at least one pair each")
        return self

    @property
    def total(self) -> int:
        return sum(self.pairs.values())

    @property
    def weighted_avg(self) -> Decimal:
        return sum(s * n for s, n in self.pairs.items()) / Decimal(self.total)


class CurrencyBasis(Strict):
    currency: Currency
    exchange_basis: Text = None  # e.g. "USD 1 = INR 84.00, fixed for validity"


class Incoterm(Strict):
    term: Literal["FOB", "FCA", "EXW", "CIF", "DDP"]
    port: Text = None


class QuoteConditions(Strict):
    """The 8 mandatory conditions. None, blank, or half-stated = missing."""

    currency: CurrencyBasis | None = None
    quantity_pairs: int | None = Field(default=None, gt=0)
    size_run: SizeRun | None = None
    validity_date: date | None = None
    payment_terms: Text = None
    incoterm: Incoterm | None = None
    tooling_amortization_volume: int | None = Field(default=None, gt=0)
    mold_ownership: Text = None

    def missing(self) -> list[str]:
        gaps = []
        for field, label in lines.CONDITIONS.items():
            v = getattr(self, field)
            if (
                v is None
                or (field == "currency" and v.exchange_basis is None)
                or (field == "incoterm" and v.port is None)
            ):
                gaps.append(label)
        return gaps


# --- RFP inputs ------------------------------------------------------------------------------

Gender = Literal["women", "men", "kids"]
Country = Literal["IN", "PT", "VN", "CN", "KH", "MX"]


class TechPack(Strict):
    """What a factory needs to quote a style."""

    style_id: str
    name: str
    gender: Gender
    construction: str  # "cemented", "vulcanized", "Goodyear welt", "Blake", "strobel"
    upper: str
    lining: str
    bottom: str
    components: list[str] = []  # trims, hardware, laces, packaging notes
    size_scale: str
    sizes: list[Decimal]
    colorways: list[str]
    hts_number: str  # buyer's classification, chapter 64
    # The buyer, not the factory, decides which material lines don't apply to this style.
    # (Labor, overhead, profit, mold and testing always apply; commission is the factory's call.)
    not_applicable_lines: frozenset[str] = frozenset()
    target_fob_usd: Decimal | None = None  # often withheld from factories
    notes: str | None = None
    upper_thickness: str | None = None  # e.g. "1.0-1.2 mm"; canvas states its weight instead
    heel_height_mm: int | None = None  # at the back, base size

    @field_validator("not_applicable_lines")
    @classmethod
    def _known_lines(cls, v: frozenset[str]) -> frozenset[str]:
        unknown = v - MATERIAL_LINES
        if unknown:
            raise ValueError(f"not C-1 material lines: {sorted(unknown)}")
        return v

    @field_serializer("not_applicable_lines")
    def _sorted_na(self, v: frozenset[str]) -> list[str]:
        return sorted(v)


class OrderLine(Strict):
    style_id: str
    quantity_pairs: int = Field(gt=0)
    size_run: SizeRun
    delivery_date: date  # required in the buyer's US warehouse

    @model_validator(mode="after")
    def _qty_matches_run(self) -> Self:
        if self.size_run.total != self.quantity_pairs:
            raise ValueError(
                f"{self.style_id}: size run totals {self.size_run.total}, "
                f"order is {self.quantity_pairs}"
            )
        return self


class MoqTier(Strict):
    """From min_pairs per style upward, FOB moves by fob_adjustment (fraction; +0.08 = 8 % up)."""

    min_pairs: int = Field(gt=0)
    fob_adjustment: Decimal


class FactoryProfile(Strict):
    factory_id: str
    name: str  # invented
    country: Country
    origin_port: str
    address: str | None = None  # the factory's own; invented in the sample
    currency: Currency
    labor_rate_per_minute: Decimal  # in factory currency
    moq_tiers: list[MoqTier]
    monthly_capacity_pairs: int = Field(gt=0)
    lead_time_days: int = Field(gt=0)  # PO to ex-factory
    new_factory: bool  # buyer has never worked with it

    @model_validator(mode="after")
    def _tiers(self) -> Self:
        mins = [t.min_pairs for t in self.moq_tiers]
        if not mins or mins != sorted(set(mins)):
            raise ValueError("MOQ tiers must exist and rise strictly")
        return self

    @property
    def moq(self) -> int:
        return self.moq_tiers[0].min_pairs


class Quote(Strict):
    quote_id: str
    factory_id: str
    style_id: str
    received: date
    conditions: QuoteConditions
    breakdown: CostBreakdown
    # What the reply itself says, which may differ from the factory profile.
    quoted_moq_pairs: int | None = Field(default=None, gt=0)
    quoted_lead_time_days: int | None = Field(default=None, gt=0)
    stated_fob: Decimal | None = None  # the total the factory printed, per price unit


class FactoryStatus(StrEnum):
    NOT_STARTED = "not_started"
    PACKAGE_BUILT = "package_built"
    REPLIED = "replied"
    INCOMPLETE = "incomplete"
    CLARIFICATION_DRAFTED = "clarification_drafted"
    COMPLETE = "complete"


class RfpEvent(Strict):
    model_config = ConfigDict(extra="forbid", frozen=False)

    rfp_id: str
    title: str
    issued: date
    reply_deadline: date
    decision_date: date  # "as of" date for validity checks; never date.today()
    tech_packs: list[TechPack]
    order: list[OrderLine]
    factories: list[FactoryProfile]
    status: dict[str, FactoryStatus] = {}

    @model_validator(mode="after")
    def _check(self) -> Self:
        styles = [t.style_id for t in self.tech_packs]
        factory_ids = [f.factory_id for f in self.factories]
        if len(set(styles)) != len(styles) or len(set(factory_ids)) != len(factory_ids):
            raise ValueError("style and factory ids must be unique")
        if sorted(o.style_id for o in self.order) != sorted(styles):
            raise ValueError("the order needs exactly one line per tech pack")
        unknown = set(self.status) - set(factory_ids)
        if unknown:
            raise ValueError(f"status for unknown factories: {sorted(unknown)}")
        for fid in factory_ids:
            self.status.setdefault(fid, FactoryStatus.NOT_STARTED)
        if not self.issued <= self.reply_deadline <= self.decision_date:
            raise ValueError("dates must run issued <= reply deadline <= decision date")
        return self
