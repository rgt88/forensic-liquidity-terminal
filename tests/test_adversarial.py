"""The two hostile fixtures must be caught, and the honest controls must not be."""
import pytest


def switches(rec):
    return {k["id"]: k["state"] for k in (*rec["kill_switches_fixed"], rec["default"]["liquidity"])}


def checks(rec):
    return {c["id"]: c for c in rec["forensic"]["checks"]}


def test_manipulated_earnings_are_caught(records):
    r = records["SYN-ACCR"]
    c = checks(r)
    assert switches(r)["KS_CASH_DIVERGENCE"] == "tripped"
    assert c["cash_conversion"]["status"] == "fail"
    assert c["accruals"]["status"] in ("warn", "fail") and c["accruals"]["value"] > 0.10
    assert c["working_capital"]["status"] == "fail"
    assert r["forensic"]["score"] < 40
    assert r["default"]["overweight_blocked"]
    ni = [s["net_income"] for s in r["forensic"]["series"]]
    assert ni == sorted(ni), "the bait is steadily rising profit"


def test_pump_is_caught_although_adtv_looks_fine(records):
    r = records["SYN-PUMP"]
    d = next(t for t in r["tickets"] if t["ticket"] == 25e9)
    # The plain 25% rule is fooled: the pump inflated the very average it relies on.
    assert d["participation"] < 0.25
    assert d["participation_stressed"] > 10
    assert r["market_data"]["is_pump"]
    assert d["liquidity"]["state"] == "tripped" and r["default"]["liquidity"]["state"] == "clear", "a retail amount can still get out"
    assert switches(r)["KS_GOVERNANCE_OVERRIDE"] == "tripped"
    assert r["forensic"]["score"] > 80, "clean books alone must not rescue it"
    assert d["market_score"] <= 40 and d["rating"] != "OVERWEIGHT"


def test_clean_company_can_be_overweight(records):
    r = records["SYN-GOOD"]
    assert set(switches(r).values()) == {"clear"}
    assert r["default"]["rating"] == "OVERWEIGHT"


def test_bank_cash_flow_is_no_false_positive(records):
    r = records["SYN-BANK"]
    assert r["forensic"]["series"][-1]["cfo"] < 0 < r["forensic"]["series"][-1]["net_income"]
    assert switches(r)["KS_CASH_DIVERGENCE"] == "not_assessed"
    c = checks(r)
    assert all(c[k]["status"] == "not_applicable" for k in ("cash_conversion", "accruals", "working_capital", "leverage"))
    assert r["default"]["tripped"] == 0 and r["forensic"]["score"] > 70


def test_heavy_capex_is_not_called_manipulation(records):
    c = checks(records["SYN-USDR"])
    assert c["accruals"]["status"] != "fail"
    assert switches(records["SYN-USDR"])["KS_CASH_DIVERGENCE"] == "clear"


def test_loss_maker_gets_runway_and_gaps_not_a_silent_pass(records):
    r = records["SYN-LOSS"]
    assert checks(r)["cash_conversion"]["unit"] == "years"
    assert r["forensic"]["completeness"] < 1 and r["forensic"]["score"] < r["forensic"]["raw"]
    assert "utang jangka pendek" in r["lineage"]["gaps"]
    assert switches(r)["KS_GOVERNANCE_OVERRIDE"] == "not_assessed"
    assert r["valuation"]["scenarios"] is None and r["valuation"]["reason"]


@pytest.mark.parametrize("t", ["SYN-ACCR", "SYN-PUMP", "SYN-GOOD", "SYN-BANK", "SYN-USDR", "SYN-LOSS"])
def test_every_fixture_is_labelled_synthetic(records, t):
    assert records[t]["is_synthetic"]


def test_non_bank_financials_are_not_accused_by_cash_tests(records, thresholds, markets):
    from conftest import FIXTURES, cfg
    from research.connectors import load_snapshot
    from research.exporter import analyse
    s = load_snapshot(FIXTURES / "SYN-BANK.json")
    s.model, s.concentration_pct = "financial", 96.5
    r = analyse(s, markets["IDX"], thresholds, cfg("valuation"), s.prices[-1].d)
    c = checks(r)
    assert switches(r)["KS_CASH_DIVERGENCE"] == "not_assessed" and c["accruals"]["status"] == "not_applicable"
    assert c["fin_profit"]["status"] == "pass" and r["forensic"]["score"] is not None
    assert "96,5%" in r["governance_warnings"][0]
