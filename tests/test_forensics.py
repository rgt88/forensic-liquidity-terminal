from datetime import date

import pytest

from research.forensics import Period, accrual_ratio, analysis_periods, build_ttm, cash_conversion, interp, leverage, working_capital
from research.schema import Snapshot, Statement, Status


def st(end, basis="annual", months=12, **v):
    return Statement(period_end=end, months=months, basis=basis, values=v)


def snap(*s, **k):
    return Snapshot(**{**dict(ticker="X", market="IDX", name="X", sector="S", model="corporate", source="t", fetched_at="t",
                              price_currency="IDR", statement_currency="IDR", statements=list(s)), **k})


@pytest.fixture
def t(thresholds):
    return thresholds["forensic"]


def test_interp():
    curve = [[0, 0], [1, 10], [3, 0]]
    assert [interp(x, curve) for x in (-1, 0.5, 1, 2, 9)] == [0, 5, 10, 5, 0]


def test_accrual_ratio_by_hand(t):
    a = st(date(2024, 12, 31), total_assets=900)
    b = st(date(2025, 12, 31), net_income=100, cfo=20, cfi_core=-30, total_assets=1100)
    c = accrual_ratio([Period(b, a)], t, 25)
    assert c.value == pytest.approx((100 - 20 + 30) / 1000)
    assert c.status == Status.WARN


def test_accrual_excess_from_capex_is_softened(t):
    a = st(date(2024, 12, 31), total_assets=1000)
    b = st(date(2025, 12, 31), net_income=100, cfo=150, cfi_core=-500, total_assets=1000)
    c = accrual_ratio([Period(b, a)], t, 25)
    assert c.value == pytest.approx(0.45) and c.status == Status.WARN and "belanja modal" in c.detail


def test_missing_input_is_missing_not_zero(t):
    c = accrual_ratio([Period(st(date(2025, 12, 31), net_income=100, total_assets=1000))], t, 25)
    assert c.status == Status.MISSING and c.score is None and c.missing == ["cfo", "cfi_core"]


@pytest.mark.parametrize("cfo,fired,status", [((50, 90, 60), True, "fail"), ((50, 60, 95), False, "warn"), ((90, 95, 60), False, "warn"), ((90, 95, 70), False, "pass")])
def test_cash_divergence_needs_two_periods(t, cfo, fired, status):
    p = [Period(st(date(2023 + i, 12, 31), net_income=100, cfo=c)) for i, c in enumerate(cfo)]
    c, low, assessed = cash_conversion(p, t, 30)
    assert bool(low) is fired and c.status == status and assessed


def test_one_profitable_year_is_not_enough_to_clear(t):
    p = [Period(st(date(2024, 12, 31), net_income=-10, cfo=5)), Period(st(date(2025, 12, 31), net_income=100, cfo=90))]
    assert cash_conversion(p, t, 30)[2] is False


def test_ttm_from_ytd_filings():
    s = [st(date(2025, 9, 30), "ytd", 9, net_income=70, cfo=60), st(date(2025, 12, 31), net_income=100, cfo=90),
         st(date(2026, 9, 30), "ytd", 9, net_income=85, cfo=20, cash=7)]
    ttm = build_ttm(snap(*s).statements)
    assert (ttm.get("net_income"), ttm.get("cfo"), ttm.get("cash"), ttm.get("capex")) == (115, 50, 7, None)


def test_ttm_from_quarters_needs_no_gap():
    ends = [date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)]
    q = [st(e, "discrete", 3, net_income=10, cfo=8) for e in ends]
    fy = st(date(2025, 12, 31), net_income=1, cfo=1)
    assert build_ttm(snap(fy, *q).statements).get("net_income") == 40
    q[0].period_end = date(2025, 6, 30)
    assert build_ttm(snap(fy, *q).statements) is None


def test_missing_fourth_quarter_comes_from_the_full_year():
    q = [st(e, "discrete", 3, net_income=10) for e in (date(2025, 3, 31), date(2025, 6, 30), date(2025, 9, 30), date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30))]
    ttm = build_ttm(snap(st(date(2025, 12, 31), net_income=100, cfo=90), *q).statements)
    assert ttm.get("net_income") == 70 + 30 and ttm.get("cfo") is None


def test_any_single_missing_quarter_is_filled():
    q = [st(e, "discrete", 3, net_income=10) for e in (date(2025, 3, 31), date(2025, 6, 30), date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30))]
    ttm = build_ttm(snap(st(date(2025, 12, 31), net_income=100), *q).statements)
    assert ttm.period_end == date(2026, 6, 30) and ttm.get("net_income") == 70 + 30


def test_working_capital_uses_the_newest_balance_when_last_year_is_missing(t):
    ends = [date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)]
    s = snap(st(date(2024, 12, 31), revenue=100, receivables=10), st(date(2025, 12, 31), revenue=100, receivables=10),
             *[st(e, "discrete", 3, revenue=25, receivables=30) for e in ends])
    c = working_capital(s.statements, analysis_periods(s), t, 15)
    assert c.detail.startswith("12 bln s.d. Sep 2026 dibanding FY2025") and c.status == Status.FAIL


def test_balance_and_profit_stay_current_without_quarterly_cash_flow(t):
    ends = [date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)]
    s = snap(st(date(2025, 12, 31), net_income=30, cfo=30, capex=-5, short_term_debt=1, cash=9),
             *[st(e, "discrete", 3, net_income=10, short_term_debt=50, cash=10) for e in ends])
    p = analysis_periods(s)
    assert p[-1].s.basis == "ttm" and leverage(p, t, 15).status == Status.FAIL
    assert "FY2025" in cash_conversion(p, t, 30)[0].detail


def test_early_ttm_does_not_double_count_last_year(t):
    """TTM March shares nine months with the fiscal year, so it replaces it instead of adding a period."""
    s = snap(st(date(2024, 12, 31), net_income=100, cfo=95), st(date(2025, 3, 31), "ytd", 3, net_income=25, cfo=25),
             st(date(2025, 12, 31), net_income=100, cfo=60), st(date(2026, 3, 31), "ytd", 3, net_income=25, cfo=20))
    _, low, _ = cash_conversion(analysis_periods(s), t, 30)
    assert low == []


def test_working_capital_compares_like_with_like(t):
    s = snap(st(date(2025, 9, 30), "ytd", 9, revenue=750, receivables=100), st(date(2025, 12, 31), revenue=1000, receivables=100),
             st(date(2026, 9, 30), "ytd", 9, revenue=825, receivables=200))
    c = working_capital(s.statements, analysis_periods(s), t, 15)
    assert c.value == pytest.approx(0.90) and c.status == Status.FAIL and c.missing == ["inventory"]


def test_lease_counts_as_short_term_claim(t):
    base = dict(short_term_debt=80, cash=100)
    without = leverage([Period(st(date(2025, 12, 31), **base))], t, 15)
    with_lease = leverage([Period(st(date(2025, 12, 31), current_lease=50, **base))], t, 15)
    assert without.status == Status.PASS and without.missing == ["current_lease"] and without.coverage < 1
    assert with_lease.value == pytest.approx(1.3) and with_lease.status == Status.WARN
