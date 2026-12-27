"""Price, volume and liquidity measures. Pure functions of daily bars."""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median
from typing import Optional

import numpy as np

from .schema import PriceBar


def ema(x: np.ndarray, n: int) -> np.ndarray:
    """Seeded with the first n-bar mean; NaN before that, so short histories cannot fake a trend."""
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    out[n - 1] = x[:n].mean()
    k = 2 / (n + 1)
    for i in range(n, len(x)):
        out[i] = x[i] * k + out[i - 1] * (1 - k)
    return out


def atr(h, l, c, n: int = 14) -> np.ndarray:  # noqa: E741
    """Wilder's average true range."""
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    prev = c[:-1]
    tr = np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - prev), abs(l[1:] - prev)))
    out[n] = tr[:n].mean()
    for i in range(n + 1, len(c)):
        out[i] = (out[i - 1] * (n - 1) + tr[i - 1]) / n
    return out


def tick_size(price: float, table: list) -> float:
    for limit, tick in table:
        if limit is None or price < limit:
            return tick
    raise ValueError("tick table needs a final [null, tick] row")


def weekly_closes(bars: list[PriceBar]) -> np.ndarray:
    weeks: dict[tuple, float] = {}
    for b in bars:
        weeks[tuple(b.d.isocalendar())[:2]] = b.c
    return np.array(list(weeks.values()))


def _regime(price, fast, slow) -> Optional[str]:
    if np.isnan(fast) or np.isnan(slow):
        return None
    if price > fast > slow:
        return "Uptrend"
    if price < fast < slow:
        return "Downtrend"
    return "Mixed"


def volume_profile(bars: list[PriceBar], bins: int) -> dict:
    """Spread each bar's volume evenly over its high-low range. Returns POC and the 70% value area."""
    lo, hi = min(b.l for b in bars), max(b.h for b in bars)
    if hi <= lo:
        return {"low": lo, "step": 0, "volume": [sum(b.v for b in bars)], "poc": lo, "vah": hi, "val": lo}
    step = (hi - lo) / bins
    vol = np.zeros(bins)
    edges = lo + step * np.arange(bins + 1)
    for b in bars:
        if b.h == b.l:
            vol[min(int((b.c - lo) / step), bins - 1)] += b.v
            continue
        overlap = np.clip(np.minimum(edges[1:], b.h) - np.maximum(edges[:-1], b.l), 0, None)
        vol += b.v * overlap / (b.h - b.l)
    poc = i = j = int(vol.argmax())
    got, total = vol[poc], vol.sum()
    while total > 0 and got < 0.7 * total:
        up = vol[j + 1] if j + 1 < bins else -1
        down = vol[i - 1] if i > 0 else -1
        if up >= down:
            j += 1
            got += up
        else:
            i -= 1
            got += down
    mid = lambda k: lo + step * (k + 0.5)  # noqa: E731
    return {"low": lo, "step": step, "volume": [round(float(v)) for v in vol],
            "poc": mid(poc), "vah": lo + step * (j + 1), "val": lo + step * i}


def anchored_vwap(bars: list[PriceBar], start: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * start
    pv = v = 0.0
    for b in bars[start:]:
        pv += (b.h + b.l + b.c) / 3 * b.v
        v += b.v
        out.append(pv / v if v else None)
    return out


@dataclass
class MarketResult:
    ok: bool
    reason: str = ""
    metrics: dict = field(default_factory=dict)
    chart: dict = field(default_factory=dict)
    pump_signals: list[str] = field(default_factory=list)
    is_pump: bool = False


def _r(x, n=4):
    return None if x is None or not np.isfinite(x) else round(float(x), n)


def run_microstructure(bars: list[PriceBar], market: dict, cfg: dict, chart_days: int = 260) -> MarketResult:
    if len(bars) < 20:
        last = {"last_price": bars[-1].c, "last_date": bars[-1].d.isoformat(), "bars": len(bars)} if bars else {}
        return MarketResult(False, f"Baru {len(bars)} hari perdagangan. Perlu minimal 20.", metrics=last)
    o, h, l, c, v = (np.array([getattr(b, k) for b in bars], dtype=float) for k in "ohlcv")  # noqa: E741
    value = c * v
    adtv20 = float(value[-20:].mean())

    # The 60 days *before* the latest 20: a pump cannot vouch for its own liquidity.
    base = value[-80:-20]
    baseline = float(median(base)) if len(base) >= 20 else None
    stressed = min(adtv20, baseline) if baseline is not None else adtv20
    ratio = adtv20 / baseline if baseline else None

    e20, e50, e200 = ema(c, 20), ema(c, 50), ema(c, 200)
    a = atr(h, l, c)
    ext = (c[-1] - e20[-1]) / a[-1] if a[-1] > 0 else None
    wk = weekly_closes(bars)
    w10, w30 = ema(wk, 10), ema(wk, 30)
    daily, weekly = _regime(c[-1], e50[-1], e200[-1]), _regime(wk[-1], w10[-1], w30[-1])
    known = [r for r in (daily, weekly) if r]
    regime = None if not known else known[0] if len(set(known)) == 1 else "Mixed"

    prior_v = v[-21:-1].mean()
    rvol = v[-1] / prior_v if prior_v > 0 else None
    rvol_peak = max((v[i] / v[i - 20:i].mean() for i in range(max(20, len(v) - 20), len(v)) if v[i - 20:i].mean() > 0), default=None)
    ret60 = c[-1] / c[-61] - 1 if len(c) > 60 else None
    rets = np.diff(np.log(c[-61:]))
    sigma = float(rets.std(ddof=1)) if len(rets) > 5 else None
    recent = bars[-60:]
    dead = sum(1 for b in recent if b.v == 0 or b.h == b.l) / len(recent)
    tick = tick_size(c[-1], market["tick_table"])

    p = cfg["pump"]
    ext_peak = max((abs((c[i] - e20[i]) / a[i]) for i in range(len(c) - 20, len(c)) if a[i] > 0 and np.isfinite(e20[i])), default=0)
    signals = []
    if ret60 is not None and ret60 >= p["return_60d"]:
        signals.append(f"Harga naik {ret60:.0%} dalam 60 hari")
    if ratio is not None and ratio >= p["adtv_ratio"]:
        signals.append(f"Nilai transaksi 20 hari terakhir {ratio:.1f}x dari sebelumnya")
    elif baseline == 0 and adtv20 > 0:
        signals.append("Hampir tidak ada transaksi sebelum 20 hari terakhir")
    if ext_peak >= p["extension_atr"] and ret60 is not None and ret60 > 0:
        signals.append(f"Harga sempat {ext_peak:.1f} ATR di atas rata-rata 20 harinya")
    if rvol_peak is not None and rvol_peak >= p["rvol"]:
        signals.append(f"Volume sempat {rvol_peak:.1f}x dari normal dalam 20 hari")

    lo_i = max(0, len(bars) - 250)
    window = range(lo_i, len(bars))
    anchors = {
        "Terendah 52 minggu": min(window, key=lambda i: l[i]),
        "Tertinggi 52 minggu": max(window, key=lambda i: h[i]),
        "Hari volume terbesar": max(window, key=lambda i: v[i]),
    }
    start = max(0, len(bars) - chart_days)
    avwap = {}
    for name, i in anchors.items():
        full = anchored_vwap(bars, i)
        avwap[name] = {"date": bars[i].d.isoformat(), "last": _r(full[-1], 2), "line": [_r(x, 2) for x in full[start:]]}
    vp = volume_profile(bars[-cfg["volume_profile_days"]:], cfg["volume_profile_bins"])
    cut = lambda x: [_r(k, 2) for k in x[start:]]  # noqa: E731
    return MarketResult(
        ok=True,
        metrics={
            "last_price": float(c[-1]), "last_date": bars[-1].d.isoformat(), "bars": len(bars),
            "adtv_20d": adtv20, "adtv_baseline": baseline, "adtv_stressed": stressed, "adtv_ratio": _r(ratio),
            "atr_14": _r(a[-1]), "extension_atr": _r(ext), "rvol": _r(rvol), "rvol_peak_20d": _r(rvol_peak),
            "ema_20": _r(e20[-1], 2), "ema_50": _r(e50[-1], 2), "ema_200": _r(e200[-1], 2),
            "regime_daily": daily, "regime_weekly": weekly, "regime": regime,
            "return_60d": _r(ret60), "sigma_daily": sigma, "dead_day_share": _r(dead),
            "tick": tick, "tick_pct": tick / c[-1],
            "poc": _r(vp["poc"], 2), "vah": _r(vp["vah"], 2), "val": _r(vp["val"], 2),
        },
        chart={
            "date": [b.d.isoformat() for b in bars[start:]], "high": cut(h), "low": cut(l), "close": cut(c),
            "volume": [round(x) for x in v[start:]], "ema20": cut(e20), "ema50": cut(e50), "ema200": cut(e200),
            "avwap": avwap, "profile": vp,
        },
        pump_signals=signals, is_pump=len(signals) >= p["min_signals"],
    )


def ticket_impact(ticket: float, m: dict, cfg: dict) -> dict:
    """What it takes to sell `ticket` (price currency). Mirrored in docs/assets/model.js.

    Cost = half a tick + k * daily volatility * sqrt(share of ADTV): the usual square-root
    rule, an estimate and not a quote.
    """
    adtv, stressed = m["adtv_20d"], m["adtv_stressed"]
    if not adtv:
        return {"ticket": ticket, "participation": None, "participation_stressed": None, "days": None, "cost": None}
    part = ticket / adtv
    sigma = m["sigma_daily"]
    return {
        "ticket": ticket,
        "participation": part,
        "participation_stressed": ticket / stressed if stressed else None,
        "days": part / cfg["max_daily_participation"],
        "cost": None if sigma is None or part > 2 else  # beyond two days of trading the rule says nothing
         m["tick_pct"] / 2 + cfg["impact_coefficient"] * sigma * part ** 0.5,
    }
