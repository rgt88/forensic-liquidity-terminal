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


def test_bank_without_npl_is_not_rated(markets, thresholds):
    from conftest import FIXTURES
    r = run(load_snapshot(FIXTURES / "SYN-BANK.json"), thresholds, markets)  # no override applied
    assert "npl_gross" in r["lineage"]["gaps"]
    assert r["forensic"]["completeness"] < 0.5 and r["default"]["rating"] == "NOT RATED"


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
