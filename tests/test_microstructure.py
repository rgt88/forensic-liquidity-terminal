from datetime import date, timedelta

import numpy as np
import pytest

from research.microstructure import anchored_vwap, atr, ema, run_microstructure, tick_size, ticket_impact, volume_profile
from research.schema import PriceBar


def flat(n, price=1000, vol=1e6, start=date(2025, 1, 1)):
    return [PriceBar(d=start + timedelta(days=i), o=price, h=price + 5, l=price - 5, c=price, v=vol) for i in range(n)]


def test_ema_is_blank_until_it_has_enough_bars():
    e = ema(np.arange(1.0, 6), 3)
    assert np.isnan(e[:2]).all() and list(e[2:]) == [2, 3, 4]


def test_atr_of_constant_range():
    x = np.full(30, 100.0)
    assert atr(x + 2, x - 2, x)[-1] == pytest.approx(4)


@pytest.mark.parametrize("price,tick", [(7, 1), (199, 1), (200, 2), (498, 2), (500, 5), (1995, 5), (2000, 10), (4990, 10), (5000, 25), (9000, 25)])
def test_idx_tick_table(markets, price, tick):
    assert tick_size(price, markets["IDX"]["tick_table"]) == tick


def test_volume_profile_keeps_all_volume():
    b = flat(10) + [PriceBar(d=date(2026, 1, 1), o=1200, h=1200, l=1200, c=1200, v=5e6)]
    vp = volume_profile(b, 24)
    assert sum(vp["volume"]) == pytest.approx(15e6, rel=1e-6)
    assert vp["val"] <= vp["poc"] <= vp["vah"]


def test_anchored_vwap_starts_at_its_anchor():
    b = flat(3, 100) + flat(3, 200, 3e6, date(2025, 2, 1))
    line = anchored_vwap(b, 2)
    assert line[:2] == [None, None] and line[2] == pytest.approx(100) and line[-1] == pytest.approx(190)


def test_adtv_and_participation(markets, thresholds):
    m = run_microstructure(flat(100), markets["IDX"], thresholds["market"])
    assert m.metrics["adtv_20d"] == pytest.approx(1e9)
    i = ticket_impact(3e8, m.metrics, thresholds["market"])
    assert i["participation"] == pytest.approx(0.3) and i["days"] == pytest.approx(1.5)


def test_short_history_reports_why(markets, thresholds):
    m = run_microstructure(flat(12), markets["IDX"], thresholds["market"])
    assert not m.ok and "20" in m.reason


def test_new_listing_has_no_200_day_trend(markets, thresholds):
    m = run_microstructure(flat(60), markets["IDX"], thresholds["market"])
    assert m.metrics["regime_daily"] is None and m.metrics["ema_200"] is None


def test_volume_waking_from_zero_counts_as_a_signal(markets, thresholds):
    b = flat(100, vol=0)
    for x in b[-10:]:
        x.v = 1e7
    m = run_microstructure(b, markets["IDX"], thresholds["market"])
    assert m.metrics["adtv_baseline"] == 0 and any("Hampir tidak ada transaksi" in s for s in m.pump_signals)
