import json
import types

import pandas as pd
import pytest

from conftest import FIXTURES
from research import connectors as c
from research.schema import Basis

ENTRY = {"ticker": "TEST", "market": "IDX", "name": "Test", "sector": "Banks", "model": "corporate"}


def frame(cols, **rows):
    return pd.DataFrame(rows, index=pd.to_datetime(cols)).T


def fake_yf(currency="USD", fail=False, empty=False, blocked=False):
    idx = pd.bdate_range("2026-01-01", periods=60, tz="Asia/Jakarta")
    px = pd.DataFrame({"Open": 100.0, "High": 102.0, "Low": 99.0, "Close": 101.0, "Adj Close": 50.0, "Volume": 1000}, index=idx)
    px.iloc[5, px.columns.get_loc("Close")] = float("nan")

    def download(tickers, **k):
        if fail:
            raise ConnectionError("429")
        assert k["auto_adjust"] is False, "traded value needs unadjusted prices"
        good = [t for t in tickers if t != "GONE.JK"]
        return pd.concat({t: px for t in good}, axis=1) if good else pd.DataFrame()

    class Ticker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, **k):
            if fail:
                raise ConnectionError("429")
            return px.assign(Close=16000.0)

        def get_income_stmt(self, pretty, freq):
            return frame(["2025-12-31"], TotalRevenue=[10.0], NetIncome=[3.0], NetIncomeIncludingNoncontrollingInterests=[5.0]) if freq == "yearly" and not empty and not fail else pd.DataFrame()

        def get_balance_sheet(self, pretty, freq):
            return frame(["2025-12-31"], TotalAssets=[100.0], CurrentDebtAndCapitalLeaseObligation=[9.0], Inventory=[float("nan")]) if freq == "yearly" and not empty and not fail else pd.DataFrame()

        def get_cash_flow(self, pretty, freq):
            return frame(["2025-12-31"], OperatingCashFlow=[4.0], InvestingCashFlow=[-7.0], NetInvestmentPurchaseAndSale=[-2.0]) if freq == "yearly" and not empty and not fail else pd.DataFrame()

        @property
        def info(self):
            if blocked:
                raise ConnectionError("429")
            return {} if fail else {"financialCurrency": currency, "sharesOutstanding": 1000, "quoteType": "EQUITY"}

    return types.SimpleNamespace(Ticker=Ticker, download=download)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(c.time, "sleep", lambda s: None)


def test_yahoo_mapping_uses_real_field_names():
    """Breaks if a yfinance upgrade renames a row this project depends on."""
    from yfinance.const import fundamentals_keys as k
    for ours, theirs in ((c.YAHOO_INCOME, "financials"), (c.YAHOO_BALANCE, "balance-sheet"), (c.YAHOO_CASHFLOW, "cash-flow")):
        for field, names in ours.items():
            assert set(names) <= set(k[theirs]), f"{field}: {names}"


def yahoo(markets, **k):
    return c.YahooConnector(markets, pause=0, yf=fake_yf(**k))


def test_company_file(markets):
    f = yahoo(markets).company(ENTRY)
    v = f.statements[0]
    assert f.statement_currency == "USD" and f.shares_outstanding == 1000
    assert v.get("net_income") == 5 and v.get("net_income_parent") == 3
    assert v.get("cfi_core") == -5, "securities trades are taken out"
    assert v.get("short_term_debt") == 9 and v.get("current_lease") == 0, "combined row must not be counted twice"
    assert v.get("inventory") is None, "NaN is missing, not zero"


def test_batch_prices_skip_what_yahoo_lacks(markets):
    out = yahoo(markets).prices([ENTRY, {**ENTRY, "ticker": "GONE"}])
    assert set(out) == {"TEST"} and len(out["TEST"]) == 59 and out["TEST"][0].c == 101
    assert yahoo(markets, fail=True).prices([ENTRY]) == {}


def test_blocked_is_not_the_same_as_no_statements(markets):
    with pytest.raises(c.DataUnavailable):
        yahoo(markets, blocked=True).company(ENTRY)
    with pytest.raises(c.NotOnYahoo):
        yahoo(markets, fail=True).company(ENTRY)
    f = yahoo(markets, empty=True).company(ENTRY)
    assert f.statements == [] and "tidak punya angka keuangan" in f.notes[0]


def test_unknown_reporting_currency_blocks_valuation_only(markets):
    s = c.build_snapshot(ENTRY, markets["IDX"], yahoo(markets, currency=None).company(ENTRY), [], {"USD": 16000})
    assert s.fx_statement_to_price is None and any("Mata uang laporan" in n for n in s.notes)
    s = c.build_snapshot(ENTRY, markets["IDX"], yahoo(markets).company(ENTRY), [], {"USD": 16000})
    assert s.fx_statement_to_price == s.fx_price_per_usd == 16000


def test_exchange_share_count_beats_a_single_share_class(markets):
    f = yahoo(markets).company(ENTRY)
    get = lambda n: c.build_snapshot(ENTRY, markets["IDX"], f, [], {}, None, {"date": "2026-01-01", "shares": n, "close": 1})  # noqa: E731
    assert get(100_000).shares_outstanding == 100_000 and "beda dari BEI" in get(100_000).notes[-1]
    assert get(1050).shares_outstanding == 1000, "small gaps are treasury shares"


def test_official_share_count_follows_a_later_split(markets):
    y = yahoo(markets)
    bars = y.prices([ENTRY])["TEST"]
    s = c.build_snapshot(ENTRY, markets["IDX"], y.company(ENTRY), bars, {}, None, {"date": "2026-01-02", "shares": 200, "close": 505})
    assert s.shares_outstanding == 1000 and "split" in s.notes[-1]


def test_direct_method_cash_flow_is_found():
    s = c.statements_from_frames(None, None, frame(["2025-12-31"], CashFlowsfromusedinOperatingActivitiesDirect=[4.0]), Basis.ANNUAL)
    assert s[0].get("cfo") == 4


def test_stored_files_round_trip(markets, tmp_path):
    f = yahoo(markets).company(ENTRY)
    c.save_company(f, tmp_path)
    assert c.load_company("TEST", tmp_path) == f and c.load_company("NONE", tmp_path) is None
    bars = yahoo(markets).prices([ENTRY])["TEST"]
    c.save_prices("TEST", bars, tmp_path / "p")
    assert c.load_prices("TEST", tmp_path / "p") == bars


def test_snapshot_round_trip(tmp_path):
    a = c.load_snapshot(FIXTURES / "SYN-GOOD.json")
    c.save_snapshot(a, tmp_path)
    assert c.load_snapshot(tmp_path / "SYN-GOOD.json") == a


def write(tmp_path, **o):
    review = {"source": "Audited FY2025 report, p. 12", "reviewed_by": "analyst", "reviewed_on": "2026-04-01"}
    body = {"ticker": "SYN-GOOD", "statements": [{**review, "period_end": "2025-12-31", "months": 12, "basis": "annual", "currency": "IDR",
                                                  "unit": 1e6, "audited": True, "values": {"cfo": 9000000, "cfi": -5000000}, **o}]}
    (tmp_path / "SYN-GOOD.json").write_text(json.dumps(body))


def test_override_scales_logs_and_tags(tmp_path):
    base = c.load_snapshot(FIXTURES / "SYN-GOOD.json")
    write(tmp_path)
    s = c.apply_override(base, tmp_path)
    fy = [x for x in s.statements if x.basis == Basis.ANNUAL][-1]
    assert fy.get("cfo") == 9e12 and fy.lineage["cfo"].startswith("override:")
    assert fy.get("cfi_core") == -5e12, "accruals must follow the corrected CFI"
    log = next(x for x in s.override_log if x.field == "cfo")
    assert (log.old, log.new) == (9.9e12, 9e12)
    assert base.statements[-1].get("cfo") == 9.9e12, "the input snapshot is not modified"


@pytest.mark.parametrize("bad", [{"currency": "USD"}, {"values": {"cash_flow": 1}}, {"source": ""}, {"months": 9}])
def test_bad_override_stops_the_build(tmp_path, bad):
    write(tmp_path, **bad)
    with pytest.raises(ValueError):
        c.apply_override(c.load_snapshot(FIXTURES / "SYN-GOOD.json"), tmp_path)


def test_price_csv(tmp_path):
    p = tmp_path / "X.prices.csv"
    p.write_text("Date,Open,High,Low,Close,Volume\n2026-01-02,10,12,9,11,500\n")
    assert c.load_price_csv(p)[0].c == 11


def test_ratio_only_override_needs_no_statements(tmp_path):
    base = c.load_snapshot(FIXTURES / "SYN-BANK.json")
    review = {"source": "Quarterly publication", "reviewed_by": "analyst", "reviewed_on": "2026-11-01"}
    (tmp_path / "SYN-BANK.json").write_text(json.dumps({"ticker": "SYN-BANK", "statements": [
        {**review, "period_end": "2026-09-30", "months": 9, "basis": "ytd", "currency": "IDR", "values": {"npl_gross": 0.02}}]}))
    base.statement_currency = "UNKNOWN"
    assert c.apply_override(base, tmp_path).statements[-1].get("npl_gross") == 0.02


def test_a_day_yahoo_drops_overnight_is_kept_but_not_across_a_split():
    from research.connectors import keep_recent
    from research.schema import PriceBar
    bar = lambda d, c: PriceBar(d=d, o=c, h=c, l=c, c=c, v=10)  # noqa: E731
    saved = [bar("2026-12-22", 236), bar("2026-12-23", 234), bar("2026-12-28", 228)]
    assert [b.c for b in keep_recent(saved[:2], saved)] == [236, 234, 228]
    assert keep_recent([*saved, bar("2026-12-29", 230)], saved)[-1].c == 230
    split = [bar("2026-12-22", 47.2), bar("2026-12-23", 46.8)]
    assert keep_recent(split, saved) == split
