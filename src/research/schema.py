"""Typed records. Every number that enters a score can be traced to a source.

Sign conventions: cash-flow items keep their cash-flow sign (capex and CFI are
negative when cash leaves). Rates are fractions (0.03 = 3%) except fields that
end in ``_pct``.
"""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FLOW_FIELDS = (
    "revenue", "cost_of_revenue", "ebitda", "ebit", "interest_expense",
    "net_income", "net_income_parent", "cfo", "cfi", "cfi_core", "capex", "provisions",
)
STOCK_FIELDS = (
    "receivables", "inventory", "payables", "total_assets", "equity_parent",
    "minority_interest", "cash", "short_term_investments", "short_term_debt",
    "current_lease", "long_term_debt", "long_term_lease", "total_debt", "shares_outstanding",
    "net_loans", "deposits", "npl_gross", "car", "ldr", "current_ratio",
)
RATIO_FIELDS = ("npl_gross", "car", "ldr", "current_ratio")  # never scaled by an override's `unit`
UNSCALED_FIELDS = RATIO_FIELDS + ("shares_outstanding",)
ALL_FIELDS = FLOW_FIELDS + STOCK_FIELDS


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Basis(str, Enum):
    ANNUAL = "annual"      # 12 months
    DISCRETE = "discrete"  # one stand-alone quarter
    YTD = "ytd"            # cumulative 3M / 6M / 9M, as IDX interim reports show
    TTM = "ttm"            # derived by this package


def _month(d: date) -> str:
    return f"{('Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des')[d.month - 1]} {d.year}"


class Statement(Strict):
    period_end: date
    months: int = Field(ge=3, le=12)
    basis: Basis
    audited: bool = False
    values: dict[str, Optional[float]] = Field(default_factory=dict)
    lineage: dict[str, str] = Field(default_factory=dict)

    @field_validator("values")
    @classmethod
    def _known(cls, v):
        bad = set(v) - set(ALL_FIELDS)
        if bad:
            raise ValueError(f"unknown statement fields: {sorted(bad)}")
        return v

    @model_validator(mode="after")
    def _basis_months(self):
        ok = {Basis.ANNUAL: (12,), Basis.TTM: (12,), Basis.DISCRETE: (3,), Basis.YTD: (3, 6, 9)}
        if self.months not in ok[self.basis]:
            raise ValueError(f"{self.basis.value} statement cannot cover {self.months} months")
        return self

    def get(self, name: str) -> Optional[float]:
        if name not in ALL_FIELDS:
            raise KeyError(name)
        return self.values.get(name)

    @property
    def label(self) -> str:
        if self.basis == Basis.ANNUAL:
            return f"FY{self.period_end:%Y}"
        if self.basis == Basis.TTM:
            return f"12 bln s.d. {_month(self.period_end)}"
        if self.basis == Basis.YTD:
            return f"{self.months}M{self.period_end:%Y}"
        return f"Kuartal {_month(self.period_end)}"


class PriceBar(Strict):
    d: date
    o: float
    h: float
    l: float  # noqa: E741
    c: float
    v: float

    @model_validator(mode="after")
    def _sane(self):
        if min(self.o, self.h, self.l, self.c) <= 0 or self.v < 0:
            raise ValueError(f"bad bar on {self.d}")
        return self


class Reviewed(Strict):
    """Anything typed by a person must say where it came from and who checked it."""
    source: str = Field(min_length=4)
    reviewed_by: str = Field(min_length=2)
    reviewed_on: date
    note: str = ""


class StatementOverride(Reviewed):
    period_end: date
    months: int
    basis: Basis
    currency: str
    unit: float = Field(1, gt=0, description="Multiplier, e.g. 1000000 when the filing is in Rp million")
    audited: bool = False
    values: dict[str, float]


class Governance(Reviewed):
    auditor_opinion: Optional[Literal["unqualified", "emphasis_going_concern", "qualified", "adverse", "disclaimer"]] = None
    auditor_changed: Optional[bool] = None
    auditor_change_explained: Optional[bool] = None
    related_party_receivables_pct: Optional[float] = Field(None, ge=0, le=100)
    free_float_pct: Optional[float] = Field(None, ge=0, le=100)
    controller_pledge_pct: Optional[float] = Field(None, ge=0, le=100)
    exchange_flags: list[Literal["UMA", "SPECIAL_MONITORING_BOARD", "SPECIAL_NOTATION", "SUSPENDED"]] = Field(default_factory=list)
    force_kill_switch: bool = False
    force_reason: str = ""

    @model_validator(mode="after")
    def _reason(self):
        if self.force_kill_switch and len(self.force_reason) < 10:
            raise ValueError("force_kill_switch needs a force_reason of at least 10 characters")
        return self


class ValuationOverride(Reviewed):
    method: Literal["ev_ebitda", "ev_sales"]
    multiples: dict[Literal["bear", "base", "bull"], float]

    @model_validator(mode="after")
    def _ordered(self):
        m = self.multiples
        if set(m) != {"bear", "base", "bull"} or not (0 < m["bear"] <= m["base"] <= m["bull"]):
            raise ValueError("multiples need 0 < bear <= base <= bull")
        return self


class OverrideFile(Strict):
    ticker: str
    statements: list[StatementOverride] = Field(default_factory=list)
    governance: Optional[Governance] = None
    valuation: Optional[ValuationOverride] = None


class OverrideChange(Strict):
    period: str
    field: str
    old: Optional[float]
    new: float
    source: str
    reviewed_by: str
    reviewed_on: date


class CompanyFile(Strict):
    """data/statements/<TICKER>.json: everything about a company except its prices."""
    ticker: str
    source: str
    fetched_at: str
    version: int = 1
    summary: Optional[dict[str, float | str]] = None  # Yahoo's own twelve-month totals, see connectors.read_summary
    seed: bool = False  # imported from another project; fetched again as soon as there is time
    statement_currency: Optional[str] = None
    shares_outstanding: Optional[float] = Field(None, gt=0)
    statements: list[Statement] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class Snapshot(Strict):
    """Everything known about one company before any analysis."""
    ticker: str
    market: str
    name: str
    sector: str
    model: Literal["bank", "financial", "corporate"]
    is_synthetic: bool = False
    source: str
    fetched_at: str
    price_currency: str
    statement_currency: str
    fx_statement_to_price: Optional[float] = Field(None, gt=0)
    fx_price_per_usd: Optional[float] = Field(None, gt=0)
    shares_outstanding: Optional[float] = Field(None, gt=0)
    summary: Optional[dict[str, float | str]] = None
    statements: list[Statement] = Field(default_factory=list)
    prices: list[PriceBar] = Field(default_factory=list)
    stale: bool = False
    notes: list[str] = Field(default_factory=list)
    concentration_pct: Optional[float] = None  # on the IDX high-shareholding-concentration list
    concentration_source: str = ""
    governance: Optional[Governance] = None
    valuation_override: Optional[ValuationOverride] = None
    override_log: list[OverrideChange] = Field(default_factory=list)

    @model_validator(mode="after")
    def _order(self):
        self.prices.sort(key=lambda b: b.d)
        self.statements.sort(key=lambda s: (s.period_end, s.months))
        if self.statement_currency == self.price_currency:
            self.fx_statement_to_price = 1.0
        if self.price_currency == "USD":
            self.fx_price_per_usd = 1.0
        return self


class Status(str, Enum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    NA = "not_applicable"  # the test makes no sense for this company
    MISSING = "missing"    # the test applies but the inputs are absent


class Check(Strict):
    id: str
    label: str
    status: Status
    weight: float = 0
    score: Optional[float] = Field(None, ge=0, le=1)
    value: Optional[float] = None
    unit: Literal["x", "%", "days", "years", ""] = ""
    coverage: float = Field(1, ge=0, le=1, description="Share of the inputs that were found")
    detail: str = ""
    missing: list[str] = Field(default_factory=list)


class SwitchState(str, Enum):
    TRIPPED = "tripped"
    CLEAR = "clear"
    NOT_ASSESSED = "not_assessed"


class KillSwitch(Strict):
    id: Literal["KS_CASH_DIVERGENCE", "KS_GOVERNANCE_OVERRIDE", "KS_LIQUIDITY_TRAP"]
    state: SwitchState
    reasons: list[str] = Field(default_factory=list)
