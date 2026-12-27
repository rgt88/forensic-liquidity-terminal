"""Accounting-quality tests. Pure functions of a Snapshot and the thresholds file."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Optional

from .schema import FLOW_FIELDS, Basis, Check, Snapshot, Statement, Status

Curve = list[list[float]]


def interp(x: float, curve: Curve) -> float:
    """Piecewise-linear score. Mirrored by `interp` in docs/assets/model.js."""
    if x <= curve[0][0]:
        return curve[0][1]
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return curve[-1][1]


def div(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return None if a is None or b is None or b == 0 else a / b


def _days(a: date, b: date) -> int:
    return abs((a - b).days)


# --------------------------------------------------------------------------- periods

def _quarter_before(d: date) -> date:
    """31 Mar -> 31 Dec of the year before, 30 Jun -> 31 Mar, and so on."""
    y, m = (d.year - 1, 12) if d.month <= 3 else (d.year, d.month - 3)
    return date(y, m, 31 if m in (3, 12) else 30)


def build_ttm(statements: list[Statement]) -> Optional[Statement]:
    """The latest twelve months, field by field, from either
    (a) FY(t-1) + YTD(t) - YTD(t-1), the way IDX interim reports are filed, or
    (b) four consecutive stand-alone quarters, where one missing quarter is the full year less the other three.

    A field that cannot be built stays empty. Profit can then still be current when cash flow is not.
    """
    annual = [s for s in statements if s.basis == Basis.ANNUAL]
    last_fy = annual[-1].period_end if annual else date.min
    q = {s.period_end: s for s in statements if s.basis == Basis.DISCRETE}

    def quarter(end: date, f: str) -> Optional[float]:
        s = q.get(end)
        if s is not None and s.get(f) is not None:
            return s.get(f)
        fy = next((a for a in annual if 0 <= (a.period_end - end).days < 300), None)
        if fy is None or fy.get(f) is None:
            return None
        rest = [q[d].get(f) for d in q if d != end and 0 <= (fy.period_end - d).days < 300]
        return fy.get(f) - sum(rest) if len(rest) == 3 and None not in rest else None

    options: list[tuple[Statement, str, Callable[[str], list[Optional[float]]]]] = []
    for cur in (s for s in statements if s.basis == Basis.YTD and s.period_end > last_fy):
        prior = next((s for s in statements if s.basis == Basis.YTD and s.months == cur.months
                      and 360 <= (cur.period_end - s.period_end).days <= 370), None)
        if prior and annual and 360 >= (cur.period_end - last_fy).days:
            options.append((cur, f"FY + {cur.months}M - prior {cur.months}M", lambda f, c=cur, p=prior: [
                annual[-1].get(f), c.get(f), None if p.get(f) is None else -p.get(f)]))
    if q and max(q) > last_fy:
        end = max(q)
        ends = [end]
        while len(ends) < 4:
            ends.append(_quarter_before(ends[-1]))
        ends = [next((d for d in q if abs((d - e).days) <= 6), e) for e in ends]
        if end.day >= 25 and end.month % 3 == 0:
            options.append((q[end], "sum of 4 quarters", lambda f: [quarter(d, f) for d in ends]))

    # Newest first; on a tie prefer the filing-style YTD roll.
    options.sort(key=lambda o: (o[0].period_end, o[0].basis == Basis.YTD), reverse=True)
    for cur, how, parts in options:
        values, lineage = {}, {}
        for f in FLOW_FIELDS:
            nums = parts(f)
            if None not in nums:
                values[f], lineage[f] = sum(nums), f"derived: {how}"
        if values.get("net_income") is None and values.get("revenue") is None:
            continue
        for f, v in cur.values.items():
            if f not in FLOW_FIELDS and v is not None:
                values[f], lineage[f] = v, cur.lineage.get(f, "")
        return Statement(period_end=cur.period_end, months=12, basis=Basis.TTM, values=values, lineage=lineage)
    return None


@dataclass
class Period:
    s: Statement
    prior: Optional[Statement] = None  # balance sheet about one year earlier

    def avg(self, name: str) -> Optional[float]:
        now, before = self.s.get(name), self.prior.get(name) if self.prior else None
        if now is None:
            return None
        return now if before is None else (now + before) / 2


def analysis_periods(snap: Snapshot) -> list[Period]:
    annual = [s for s in snap.statements if s.basis == Basis.ANNUAL]
    flows = list(annual)
    ttm = build_ttm(snap.statements)
    if ttm:
        flows.append(ttm)
    out = []
    for s in flows:
        prior = [p for p in snap.statements if 345 <= (s.period_end - p.period_end).days <= 385 and p.get("total_assets") is not None]
        out.append(Period(s, prior[0] if prior else None))
    return out


# --------------------------------------------------------------------------- tests

@dataclass
class ForensicResult:
    checks: list[Check]
    series: list[dict]
    periods: list[Period] = field(repr=False, default_factory=list)
    cash_divergence_periods: list[str] = field(default_factory=list)
    cash_divergence_assessed: bool = False


def _missing(id_, label, weight, fields, why="") -> Check:
    return Check(id=id_, label=label, status=Status.MISSING, weight=weight, coverage=0, missing=fields,
                 detail=why or "Inputs not found: " + ", ".join(fields))


def _na(id_, label, why) -> Check:
    return Check(id=id_, label=label, status=Status.NA, detail=why)


def cash_conversion(periods: list[Period], t: dict, w: float) -> tuple[Check, list[str], bool]:
    """CFO / net income, only where net income is positive."""
    id_, label = "cash_conversion", "Cash conversion (CFO / net income)"
    known = [p.s for p in periods if p.s.get("cfo") is not None and p.s.get("net_income") is not None]
    if not known:
        return _missing(id_, label, w, ["cfo", "net_income"]), [], False
    latest = known[-1]
    recent = known[-t["cash_conversion_window"]:]
    # TTM overlaps the last fiscal year. It counts as a period only once it holds at least six new months.
    if len(recent) > 1 and recent[-1].basis == Basis.TTM and (recent[-1].period_end - recent[-2].period_end).days < 180:
        recent = known[:-1][-t["cash_conversion_window"]:]
        if (latest.get("net_income") or 0) > 0:
            recent = recent[:-1] + [latest]
    profitable = [s for s in recent if s.get("net_income") > 0]
    if latest.get("net_income") <= 0:
        return cash_runway(latest, w), [], False
    ratios = {s.label: s.get("cfo") / s.get("net_income") for s in profitable}
    low = [k for k, r in ratios.items() if r < t["cash_conversion_floor"]]
    now, clip = ratios[latest.label], lambda r: max(-1, min(2, r))
    # Half the score is today's condition, half is the record.
    avg = 0.5 * clip(now) + 0.5 * sum(map(clip, ratios.values())) / len(ratios)
    # An old problem that has been cured is history, so the latest period must be weak too.
    fired = len(low) >= t["cash_conversion_min_periods"] and latest.label in low
    status = Status.FAIL if fired else Status.WARN if low else Status.PASS
    text = ", ".join(f"{k} {r:.2f}x" for k, r in ratios.items())
    detail = f"{text}. Floor {t['cash_conversion_floor']:.1f}x."
    if len(ratios) < t["cash_conversion_min_periods"]:
        detail += " Only one profitable period, so persistence cannot be tested."
    return Check(id=id_, label=label, status=status, weight=w, unit="x", value=ratios[latest.label],
                 score=interp(avg, [[0.0, 0.0], [0.3, 0.1], [0.7, 0.5], [1.0, 1.0]]),
                 detail=detail), (low if fired else []), len(ratios) >= t["cash_conversion_min_periods"]


def cash_runway(s: Statement, w: float) -> Check:
    id_, label = "cash_conversion", "Cash runway (loss-making)"
    cfo, capex, cash = s.get("cfo"), s.get("capex"), s.get("cash")
    if cfo >= 0:
        return Check(id=id_, label=label, status=Status.PASS, weight=w, score=0.8,
                     detail=f"{s.label}: net loss, yet operations bring in cash. CFO / net income has no meaning here.")
    if cash is None:
        return _missing(id_, label, w, ["cash"])
    burn = -(cfo + (capex or 0))
    years = cash / burn
    return Check(id=id_, label=label, weight=w, unit="years", value=years,
                 status=Status.FAIL if years < 1 else Status.WARN if years < 2 else Status.PASS,
                 score=interp(years, [[0.5, 0], [1, 0.2], [3, 0.7]]),
                 coverage=1 if capex is not None else 0.67, missing=[] if capex is not None else ["capex"],
                 detail=f"{s.label}: net loss. Cash lasts {years:.1f} years at the current burn.")


def accrual_ratio(periods: list[Period], t: dict, w: float) -> Check:
    """(NI - CFO - CFI_core) / average total assets."""
    id_, label = "accruals", "Accrual ratio (Sloan, cash-flow form)"
    fields = ("net_income", "cfo", "cfi_core", "total_assets")
    p = next((q for q in reversed(periods) if all(q.s.get(f) is not None for f in fields)), periods[-1])
    need = {f: p.s.get(f) for f in fields}
    gaps = [k for k, v in need.items() if v is None]
    if gaps:
        return _missing(id_, label, w, gaps)
    assets = p.avg("total_assets")
    full = (need["net_income"] - need["cfo"] - need["cfi_core"]) / assets
    operating = (need["net_income"] - need["cfo"]) / assets
    status = Status.FAIL if full > t["accrual_fail"] else Status.WARN if full > t["accrual_warn"] else Status.PASS
    score = interp(full, [[0.0, 1.0], [0.05, 0.8], [t["accrual_warn"], 0.5], [t["accrual_fail"], 0.1], [0.3, 0.0]])
    detail = f"{p.s.label}: {full:.1%} of assets, of which operating accruals {operating:.1%}."
    if status != Status.PASS and operating <= t["operating_accrual_benign"]:
        # A big factory is not an accounting trick. Keep the flag, soften the verdict.
        status, score = Status.WARN, max(score, 0.5)
        detail += " The excess comes from investment spending, not from uncollected profit."
    if p.prior is None:
        detail += " Closing assets used, as no year-earlier balance was found."
    return Check(id=id_, label=label, status=status, weight=w, unit="%", value=full, score=score,
                 coverage=1 if p.prior else 0.9, detail=detail)


def working_capital(statements: list[Statement], periods: list[Period], t: dict, w: float) -> Check:
    id_, label = "working_capital", "Working-capital drift"
    cur, prev = _yoy(statements, "receivables", "inventory")
    # Yahoo often lacks last year's third quarter. Then compare the newest twelve months with the last full year.
    ttm = periods[-1].s
    if ttm.basis == Basis.TTM and (cur is None or cur.period_end < ttm.period_end) and ttm.get("revenue") \
            and any(ttm.get(f) is not None for f in ("receivables", "inventory")):
        fy = next((p.s for p in reversed(periods) if p.s.basis == Basis.ANNUAL), None)
        if fy and fy.get("revenue") and any(fy.get(f) is not None and ttm.get(f) is not None for f in ("receivables", "inventory")):
            cur, prev = ttm, fy
    if cur is None:
        return _missing(id_, label, w, ["two comparable periods of revenue"])
    growth = lambda f: (lambda r: None if r is None else r - 1)(div(cur.get(f), prev.get(f)))  # noqa: E731
    rev, cogs = growth("revenue"), growth("cost_of_revenue")
    gaps, missing = {}, []
    if rev is None:
        return _missing(id_, label, w, ["revenue"])
    for f, base, name in (("receivables", rev, "receivables"), ("inventory", cogs if cogs is not None else rev, "inventory")):
        g = growth(f)
        if g is None:
            missing.append(f)
        else:
            gaps[name] = (g - base) * _materiality(cur, f)
    if not gaps:
        return _missing(id_, label, w, missing)
    name, worst = max(gaps.items(), key=lambda kv: kv[1])
    status = Status.FAIL if worst > t["wc_gap_fail"] else Status.WARN if worst > t["wc_gap_warn"] else Status.PASS
    detail = f"{cur.label} against {prev.label}: {name} grew {worst * 100:+.0f} points relative to sales (scaled by size)."
    pay = growth("payables")
    base = cogs if cogs is not None else rev
    if pay is not None and pay - base > t["wc_gap_fail"]:
        status = Status.WARN if status == Status.PASS else status
        detail += f" Payables outgrew costs by {(pay - base) * 100:.0f} points, which lifts CFO for now."
    if missing:
        detail += f" Not found: {', '.join(missing)}."
    return Check(id=id_, label=label, status=status, weight=w, unit="%", value=worst,
                 score=interp(worst, [[0.05, 1], [t["wc_gap_warn"], 0.8], [t["wc_gap_fail"], 0.4], [0.5, 0]]),
                 coverage=1 - 0.25 * len(missing), missing=missing, detail=detail)


def _materiality(s: Statement, f: str) -> float:
    """Growth from a tiny base is noise. Full weight once the item reaches 5% of sales."""
    share = div(s.get(f), s.get("revenue") * 12 / s.months)  # interim sales are annualised
    return 0.0 if share is None else min(1.0, share / 0.05)


def _yoy(statements: list[Statement], *fields: str):
    """Latest statement with a like-for-like twin one year earlier: FY on FY, 9M on 9M, or quarter on quarter."""
    rank = {Basis.DISCRETE: 0, Basis.ANNUAL: 1, Basis.YTD: 2}
    ok = lambda s: s.get("revenue") and any(s.get(f) is not None for f in fields)  # noqa: E731
    pool = sorted((s for s in statements if s.basis in rank and ok(s)), key=lambda s: (s.period_end, rank[s.basis]), reverse=True)
    for cur in pool:
        for prev in pool:
            if (prev.basis, prev.months) == (cur.basis, cur.months) and 360 <= (cur.period_end - prev.period_end).days <= 370:
                return cur, prev
    return None, None


def fcf_quality(periods: list[Period], t: dict, w: float) -> Check:
    id_, label = "fcf_quality", "Free cash flow after capex"
    rows = [p.s for p in periods if p.s.get("cfo") is not None and p.s.get("capex") is not None]
    if not rows:
        return _missing(id_, label, w, ["cfo", "capex"])
    s = rows[-1]
    cfo, capex = s.get("cfo"), -s.get("capex")
    years = [r for r in rows if r.basis == Basis.ANNUAL][-3:]
    long = div(sum(r.get("cfo") for r in years), -sum(r.get("capex") for r in years)) if len(years) == 3 else None
    record = "" if long is None or long <= 0 else f" Over {years[0].label} to {years[-1].label} it covered {long:.2f}x."
    if cfo <= 0:
        return Check(id=id_, label=label, status=Status.FAIL, weight=w, score=0, unit="x", value=div(cfo, capex),
                     detail=f"{s.label}: operations consumed cash, so all capex was funded from outside.{record}")
    cover = cfo / capex if capex > 0 else 9.99
    status = Status.PASS if cover >= 1 else Status.WARN
    return Check(id=id_, label=label, status=status, weight=w, unit="x", value=cover,
                 score=interp(cover, [[0, 0], [0.5, 0.4], [1.0, 0.8], [1.5, 1.0]]),
                 detail=f"{s.label}: operating cash covered {min(cover, 99):.2f}x of capex.{record}")


def leverage(periods: list[Period], t: dict, w: float) -> Check:
    id_, label = "leverage", "Refinancing and lease stress"
    s = next((p.s for p in reversed(periods) if p.s.get("short_term_debt") is not None and p.s.get("cash") is not None), periods[-1].s)
    debt, lease, cash = s.get("short_term_debt"), s.get("current_lease"), s.get("cash")
    if debt is None or cash is None:
        return _missing(id_, label, w, [f for f, v in (("short_term_debt", debt), ("cash", cash)) if v is None])
    missing = ["current_lease"] if lease is None else []
    liquid = cash + (s.get("short_term_investments") or 0)
    due = debt + (lease or 0)
    ratio = due / liquid if liquid > 0 else 9.99
    cover = None
    if s.get("ebit") is not None and s.get("interest_expense"):
        cover = s.get("ebit") / abs(s.get("interest_expense"))
    status = Status.FAIL if ratio > t["st_cover_fail"] else Status.WARN if ratio > t["st_cover_warn"] else Status.PASS
    score = interp(ratio, [[0.5, 1], [t["st_cover_warn"], 0.7], [t["st_cover_fail"], 0.2], [3, 0]])
    detail = f"{s.label}: debt and leases due within a year are {ratio:.2f}x of liquid funds."
    if cover is not None:
        detail += f" EBIT covers interest {cover:.1f}x."
        if cover < t["interest_cover_warn"]:
            status = Status.WARN if status == Status.PASS else status
            score = min(score, 0.4)
    if missing:
        detail += " Current lease liability not found, so the ratio may be understated."
    return Check(id=id_, label=label, status=status, weight=w, unit="x", value=min(ratio, 99), score=score,
                 coverage=0.75 if missing else 1, missing=missing, detail=detail)


# --------------------------------------------------------------------------- banks

def bank_checks(periods: list[Period], statements: list[Statement], t: dict) -> list[Check]:
    w = t["weights_bank"]
    s = periods[-1].s
    out = []

    # Regulatory ratios are often disclosed on another date than Yahoo's last quarter.
    def latest(name):
        for q in reversed(statements):
            if q.get(name) is not None:
                return q.get(name), q.label
        return None, None

    car, when = latest("car")
    if car is not None:
        out.append(Check(id="bank_capital", label="Capital adequacy (CAR)", weight=w["bank_capital"], unit="%", value=car,
                         status=Status.FAIL if car < 0.12 else Status.WARN if car < 0.15 else Status.PASS,
                         score=interp(car, [[0.10, 0], [0.12, 0.3], [0.15, 0.7], [0.20, 1]]), detail=f"{when}: CAR {car:.1%}."))
    else:
        eq = div(s.get("equity_parent"), s.get("total_assets"))
        out.append(_missing("bank_capital", "Capital adequacy", w["bank_capital"], ["car", "equity_parent", "total_assets"]) if eq is None else
                   Check(id="bank_capital", label="Capital (equity / assets)", weight=w["bank_capital"], unit="%", value=eq,
                         status=Status.WARN if eq < 0.08 else Status.PASS, coverage=0.6, missing=["car"],
                         score=interp(eq, [[0.05, 0], [0.08, 0.5], [0.12, 1]]),
                         detail=f"{s.label}: equity is {eq:.1%} of assets. Stand-in until CAR is added."))

    npl, when = latest("npl_gross")
    out.append(_missing("bank_asset_quality", "Asset quality (gross NPL)", w["bank_asset_quality"], ["npl_gross"],
                        "Gross NPL is not on Yahoo. Add it from the quarterly publication.") if npl is None else
               Check(id="bank_asset_quality", label="Asset quality (gross NPL)", weight=w["bank_asset_quality"], unit="%", value=npl,
                     status=Status.FAIL if npl > t["bank_npl_fail"] else Status.WARN if npl > 0.035 else Status.PASS,
                     score=interp(npl, [[0.02, 1], [0.03, 0.75], [t["bank_npl_fail"], 0.1], [0.07, 0]]), detail=f"{when}: gross NPL {npl:.2%}."))

    ldr, when = latest("ldr")  # as published
    if ldr is None:
        for q in reversed(statements):
            ldr = div(q.get("net_loans"), q.get("deposits"))
            if ldr is not None:
                when = q.label
                break
    out.append(_missing("bank_funding", "Funding (loans / deposits)", w["bank_funding"], ["ldr"],
                        "The loan-to-deposit ratio is not on Yahoo. Add it from the quarterly publication.") if ldr is None else
               Check(id="bank_funding", label="Funding (loans / deposits)", weight=w["bank_funding"], unit="%", value=ldr,
                     status=Status.WARN if ldr > t["bank_ldr_warn"] else Status.PASS,
                     score=interp(ldr, [[0.92, 1], [1.0, 0.6], [1.1, 0.2], [1.2, 0]]), detail=f"{when}: loans are {ldr:.0%} of deposits."))

    # Profit lifted by cutting provisions while the loan book grows is the bank version of an accrual trick.
    label = "Provisioning against loan growth"
    cur, prev = _yoy(statements, "provisions")
    need = ("provisions", "net_loans")
    if cur is None or any(x.get(f) is None for x in (cur, prev) for f in need) or not prev.get("provisions"):
        out.append(_missing("bank_provisioning", label, w["bank_provisioning"], list(need)))
    else:
        loans = cur.get("net_loans") / prev.get("net_loans") - 1
        prov = abs(cur.get("provisions")) / abs(prev.get("provisions")) - 1
        gap = loans - prov
        status = Status.FAIL if gap > 0.5 and loans > 0.10 else Status.WARN if gap > 0.25 else Status.PASS
        out.append(Check(id="bank_provisioning", label=label, weight=w["bank_provisioning"], unit="%", value=gap, status=status,
                         score=interp(gap, [[0.1, 1], [0.25, 0.7], [0.5, 0.2], [0.8, 0]]),
                         detail=f"{cur.label}: loans {loans:+.0%}, provision expense {prov:+.0%}."))

    why = "Not used for banks: deposits and loans flow through operating cash, so this ratio would mislead."
    for id_, name in (("cash_conversion", "Cash conversion (CFO / net income)"), ("accruals", "Accrual ratio (Sloan, cash-flow form)"),
                      ("working_capital", "Working-capital drift"), ("leverage", "Refinancing and lease stress")):
        out.append(_na(id_, name, why))
    return out


# --------------------------------------------------------------------------- insurers, lenders, brokers

def financial_checks(periods: list[Period], t: dict) -> list[Check]:
    """Non-bank financials also lend or invest through operating cash, so cash tests would accuse them wrongly."""
    w, p, s = t["weights_financial"], periods[-1], periods[-1].s
    out, assets, equity, debt = [], s.get("total_assets"), s.get("equity_parent"), s.get("total_debt")
    ratio = div(equity, assets)
    out.append(_missing("fin_capital", "Capital (equity / assets)", w["fin_capital"], ["equity_parent", "total_assets"]) if ratio is None else
               Check(id="fin_capital", label="Capital (equity / assets)", weight=w["fin_capital"], unit="%", value=ratio,
                     status=Status.FAIL if ratio < 0.05 else Status.WARN if ratio < 0.12 else Status.PASS,
                     score=interp(ratio, [[0.05, 0], [0.12, 0.5], [0.25, 1]]), detail=f"{s.label}: equity is {ratio:.0%} of assets."))
    known = [(q.s.label, q.s.get("net_income_parent") if q.s.get("net_income_parent") is not None else q.s.get("net_income")) for q in periods]
    known = [(k, v) for k, v in known if v is not None][-4:]
    base = p.avg("equity_parent")
    if not known or not base or base <= 0:
        out.append(_missing("fin_profit", "Steady profit", w["fin_profit"], ["net_income", "equity_parent"]))
    else:
        losses, roe = [k for k, v in known if v <= 0], known[-1][1] / base
        out.append(Check(id="fin_profit", label="Steady profit", weight=w["fin_profit"], unit="%", value=roe,
                         status=Status.FAIL if known[-1][1] <= 0 else Status.WARN if losses else Status.PASS,
                         score=0.5 * (1 - len(losses) / len(known)) + 0.5 * interp(roe, [[0, 0], [0.05, 0.5], [0.12, 1]]),
                         detail=f"{known[-1][0]}: return on equity {roe:.1%}. " + (f"Loss in {', '.join(losses)}." if losses else f"Profit in all {len(known)} periods.")))
    gear = div(debt, equity) if equity and equity > 0 else None
    out.append(_missing("fin_leverage", "Debt to equity", w["fin_leverage"], ["total_debt"]) if gear is None else
               Check(id="fin_leverage", label="Debt to equity", weight=w["fin_leverage"], unit="x", value=gear,
                     status=Status.FAIL if gear > 8 else Status.WARN if gear > 5 else Status.PASS,
                     score=interp(gear, [[1, 1], [4, 0.7], [8, 0.1], [10, 0]]), detail=f"{s.label}: debt is {gear:.1f}x of equity."))
    why = "Not used for financial companies: lending and investing flow through operating cash, so this ratio would mislead."
    return out + [_na("cash_conversion", "Cash conversion (CFO / net income)", why), _na("accruals", "Accrual ratio (Sloan, cash-flow form)", why)]


# --------------------------------------------------------------------------- entry point

def _series(periods: list[Period], model: str) -> list[dict]:
    rows = []
    for p in periods:
        s, bank = p.s, model != "corporate"
        g = s.get
        ni, cfo, core, assets = g("net_income"), g("cfo"), g("cfi_core"), p.avg("total_assets")
        accr = None if bank or None in (ni, cfo, core, assets) else (ni - cfo - core) / assets
        days = lambda a, b: None if bank else (lambda r: None if r is None else r * 365)(div(a, b))  # noqa: E731
        rows.append({
            "period": s.label, "end": s.period_end.isoformat(), "audited": s.audited,
            "revenue": g("revenue"), "net_income": ni, "cfo": cfo, "capex": g("capex"),
            "fcf": None if cfo is None or g("capex") is None else cfo + g("capex"),
            "cash_conversion": None if bank or ni is None or ni <= 0 else div(cfo, ni),
            "accrual_ratio": accr,
            "dso": days(p.avg("receivables"), g("revenue")),
            "dio": days(p.avg("inventory"), g("cost_of_revenue")),
            "dpo": days(p.avg("payables"), g("cost_of_revenue")),
            "short_term_debt": g("short_term_debt"), "current_lease": g("current_lease"), "cash": g("cash"),
            "short_term_investments": g("short_term_investments"),
            "long_term_debt": g("long_term_debt"), "long_term_lease": g("long_term_lease"),
            "overridden": sorted(k for k, v in s.lineage.items() if v.startswith("override:")),
        })
    return rows


def run_forensics(snap: Snapshot, thresholds: dict) -> ForensicResult:
    t = thresholds["forensic"]
    periods = analysis_periods(snap)
    if not periods:
        weights = t[f"weights_{snap.model}"]
        return ForensicResult([_missing(k, k.replace("_", " ").capitalize(), w, ["financial statements"]) for k, w in weights.items()], [])
    if snap.model == "bank":
        return ForensicResult(bank_checks(periods, snap.statements, t), _series(periods, snap.model), periods)
    if snap.model == "financial":
        return ForensicResult(financial_checks(periods, t), _series(periods, snap.model), periods)
    w = t["weights_corporate"]
    cc, fired, assessed = cash_conversion(periods, t, w["cash_conversion"])
    checks = [cc, accrual_ratio(periods, t, w["accruals"]), working_capital(snap.statements, periods, t, w["working_capital"]),
              fcf_quality(periods, t, w["fcf_quality"]), leverage(periods, t, w["leverage"])]
    return ForensicResult(checks, _series(periods, snap.model), periods, fired, assessed)
