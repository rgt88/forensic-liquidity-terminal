import copy
from datetime import date

import pytest

from conftest import cfg
from research.connectors import load_snapshot
from research.exporter import analyse
from research.forensics import run_forensics
from research.schema import Governance
from research.scoring import ks_governance, rate, valuation

REVIEW = dict(source="unit test", reviewed_by="test", reviewed_on=date(2026, 1, 1))


@pytest.mark.parametrize("tripped,rating,capped", [(0, "OVERWEIGHT", False), (1, "OVERWEIGHT", False), (2, "NEUTRAL", True), (3, "NEUTRAL", True)])
def test_two_switches_block_overweight(thresholds, tripped, rating, capped):
    r = rate(95, 95, 0.5, tripped, thresholds["rating"])
    assert (r["rating"], r["capped"]) == (rating, capped)


def test_cap_never_lifts_a_bad_rating(thresholds):
    assert rate(20, 20, 0.5, 3, thresholds["rating"])["rating"] == "UNDERWEIGHT"


def test_no_valuation_means_no_overweight(thresholds):
    assert rate(95, 95, None, 0, thresholds["rating"])["rating"] == "NEUTRAL"


@pytest.fixture
def good():
    from conftest import FIXTURES
    return load_snapshot(FIXTURES / "SYN-GOOD.json")


def run(s, thresholds, markets):
    return analyse(s, markets["IDX"], thresholds, cfg("valuation"), s.prices[-1].d)


def test_cap_works_end_to_end(good, thresholds, markets):
    assert run(good, thresholds, markets)["default"]["rating"] == "OVERWEIGHT"
    good.governance = Governance(**REVIEW, force_kill_switch=True, force_reason="Regulator opened an investigation")
    m = copy.deepcopy(markets)
    m["IDX"]["default_ticket"] = 170e9  # just above 25% of ADTV: scores still allow OVERWEIGHT
    r = analyse(good, m["IDX"], thresholds, cfg("valuation"), good.prices[-1].d)["default"]
    assert r["tripped"] == 2 and r["participation"] > 0.25
    assert r["capped"] and r["rating"] == "NEUTRAL"


def test_bank_without_npl_gets_a_short_rating_that_cannot_recommend(markets, thresholds):
    from conftest import FIXTURES
    r = run(load_snapshot(FIXTURES / "SYN-BANK.json"), thresholds, markets)  # no override applied
    assert "NPL" in r["lineage"]["gaps"] and r["tier"] == "basic" and r["trust"]["level"] == "sedang"
    assert r["default"]["rating"] == "NEUTRAL" and r["default"]["limited"]


def test_summary_only_company_is_rated_with_care(good, thresholds, markets):
    good.is_synthetic, good.statements = False, []
    good.summary = {"period_end": "2026-09-30", "revenue": 30e12, "net_income_parent": 7e12, "cfo": 8e12, "cash": 6e12, "total_debt": 9e12,
                    "book_value_per_share": 1200.0, "current_ratio": 1.4, "ebitda": 12e12}
    r = run(good, thresholds, markets)
    assert r["tier"] == "basic" and r["period"]["label"] == "12 bln s.d. Sep 2026"
    assert r["forensic"]["score"] > 70 and r["valuation"]["scenarios"] and r["default"]["rating"] == "NEUTRAL"


def test_statements_with_revenue_only_do_not_hide_the_summary(good, thresholds, markets):
    from research.schema import Statement
    good.is_synthetic = False
    good.statements = [Statement(period_end="2026-09-30", months=3, basis="discrete", values={"revenue": 1e12}),
                       Statement(period_end="2025-12-31", months=12, basis="annual", values={"revenue": 4e12})]
    good.summary = {"period_end": "2026-09-30", "revenue": 4e12, "net_income_parent": 5e11, "cfo": 6e11, "total_debt": 1e12, "book_value_per_share": 300.0}
    r = run(good, thresholds, markets)
    assert r["tier"] == "basic" and r["forensic"]["score"] is not None


def test_contradicting_totals_lower_trust_and_block_a_recommendation(good, thresholds, markets):
    from research.schema import Statement
    good.is_synthetic = False
    ends = ("2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")
    fy = good.statements[-1].values
    good.statements += [Statement(period_end=e, months=3, basis="discrete", values={k: v if k in ("total_assets", "cash", "equity_parent") else v / 4 for k, v in fy.items()}) for e in ends]
    totals = {"period_end": "2026-09-30", "revenue": fy["revenue"], "net_income_parent": fy["net_income"], "cfo": fy["cfo"]}
    good.summary = totals
    ok = run(good, thresholds, markets)
    assert ok["trust"]["level"] == "tinggi" and ok["default"]["rating"] == "OVERWEIGHT"
    good.statements = [s for s in good.statements if s.basis != "ttm"]
    good.summary = {**totals, "net_income_parent": fy["net_income"] / 3}
    bad = run(good, thresholds, markets)
    assert bad["trust"]["level"] == "rendah" and "laba" in bad["trust"]["why"] and bad["default"]["rating"] == "NEUTRAL"


def test_peer_book_value_stands_in_but_does_not_rate(good, thresholds, markets):
    f = run_forensics(good, thresholds)
    good.statements[-1].values["ebitda"] = -1.0
    for s in good.statements:
        s.values["ebitda"] = -1.0
    c = {**cfg("valuation"), "peer_pb": {"default": {"bear": 1.0, "base": 2.0, "bull": 3.0, "n": 50}}}
    v = valuation(good, f, 1000, c, False)
    assert v["fallback"] and v["scenarios"]["base"]["value"] == pytest.approx(2.0 / v["implied"]["pb"] * 1000)


@pytest.mark.parametrize("kw,state,warnings", [
    (dict(auditor_opinion="qualified"), "tripped", 0), (dict(free_float_pct=5), "tripped", 0), (dict(free_float_pct=12), "clear", 1),
    (dict(controller_pledge_pct=60), "tripped", 0), (dict(auditor_changed=True), "clear", 1),
    (dict(exchange_flags=["SUSPENDED"]), "tripped", 0), (dict(auditor_opinion="unqualified"), "clear", 0)])
def test_governance_rules(good, thresholds, kw, state, warnings):
    good.governance = Governance(**REVIEW, **kw)
    k, w = ks_governance(good, thresholds["governance"], 15)
    assert k.state.value == state and len(w) == warnings


def test_valuation_converts_usd_reporters(thresholds):
    from conftest import FIXTURES
    s = load_snapshot(FIXTURES / "SYN-USDR.json")
    f = run_forensics(s, thresholds)
    a = valuation(s, f, 300, cfg("valuation"), False)
    s.fx_statement_to_price = 8000
    b = valuation(s, f, 300, cfg("valuation"), False)
    assert a["scenarios"]["base"]["value"] == pytest.approx(2 * b["scenarios"]["base"]["value"])
    s.fx_statement_to_price = None
    assert valuation(s, f, 300, cfg("valuation"), False)["scenarios"] is None


def test_scenarios_are_ordered(records):
    for r in records.values():
        if v := r["valuation"]["scenarios"]:
            assert v["bear"]["value"] <= v["base"]["value"] <= v["bull"]["value"]


def test_old_accounts_get_no_rating(good, thresholds, markets):
    good.is_synthetic = False
    r = run(good, thresholds, markets)  # FY2025 seen from late December 2026
    assert not r["period"]["current"] and r["default"]["rating"] == "NOT RATED"


def test_new_listing_keeps_price_and_range_but_no_rating(good, thresholds, markets):
    good.prices = good.prices[-12:]
    r = run(good, thresholds, markets)
    assert r["market_data"]["metrics"]["last_price"] and r["valuation"]["scenarios"]
    assert r["default"]["rating"] == "NOT RATED" and r["default"]["liquidity"]["state"] == "not_assessed"
