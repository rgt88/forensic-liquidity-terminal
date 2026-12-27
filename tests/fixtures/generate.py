"""Rebuild the synthetic companies: python tests/fixtures/generate.py

None of these companies exists. The seed is fixed, so the output never changes by itself.
SYN-ACCR  adversarial: profit grows while cash does not (accrual manipulation)
SYN-PUMP  adversarial: thin float, price and volume pumped in the last month
SYN-GOOD  control: clean, liquid, cash-backed
SYN-BANK  control: bank whose CFO is wildly negative for ordinary reasons
SYN-USDR  control: USD reporter with large minorities, heavy but honest capex, 9M roll-forward
SYN-LOSS  control: loss-maker with missing line items and no governance review
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[1] / "src"))
from research.connectors import save_snapshot  # noqa: E402
from research.schema import PriceBar, Snapshot, Statement  # noqa: E402

BN, MN = 1e9, 1e6
END = date(2026, 12, 23)
REVIEW = {"source": "Synthetic fixture, no real filing", "reviewed_by": "fixture generator", "reviewed_on": "2026-12-23"}


def days(n):
    d, out = END, []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def tick_round(p):
    t = 1 if p < 200 else 2 if p < 500 else 5 if p < 2000 else 10 if p < 5000 else 25
    return max(1.0, round(p / t) * t)


def bars(rng, start, value_bn, n=420, drift=0.0004, vol=0.014, pump=None):
    """`value_bn` is the typical traded value per day. `pump` = (days, total gain, volume multiple)."""
    out, p = [], start
    for i, d in enumerate(days(n)):
        mu, sigma, mult = drift, vol, 1.0
        if pump and i >= n - pump[0]:
            k = (i - (n - pump[0]) + 1) / pump[0]
            mu, sigma, mult = np.log(1 + pump[1]) / pump[0], 0.03, 1 + (pump[2] - 1) * min(1, 1.6 * k)
        o = p * np.exp(rng.normal(0, sigma / 3))
        c = p * np.exp(rng.normal(mu, sigma))
        h, l = max(o, c) * np.exp(abs(rng.normal(0, sigma / 2.5))), min(o, c) * np.exp(-abs(rng.normal(0, sigma / 2.5)))  # noqa: E741
        o, h, l, c = map(tick_round, (o, h, l, c))  # noqa: E741
        shares = value_bn * BN * mult * np.exp(rng.normal(0, 0.35)) / c
        out.append(PriceBar(d=d, o=o, h=max(o, h, c), l=min(o, l, c), c=c, v=round(shares / 100) * 100))
        p = c
    return out


def fy(year, unit, **v):
    vals = {k: x * unit for k, x in v.items()}
    return Statement(period_end=date(year, 12, 31), months=12, basis="annual", audited=True, values=vals,
                     lineage={k: "synthetic" for k in vals})


def ytd(year, unit, **v):
    vals = {k: x * unit for k, x in v.items()}
    return Statement(period_end=date(year, 9, 30), months=9, basis="ytd", values=vals, lineage={k: "synthetic" for k in vals})


def corp(rev, cogs, ebitda, ebit, intr, ni, cfo, capex, rec, inv, pay, ta, eq, cash, std, lease, ltd, nci=0, sec=0, ltl=0, parent=None):
    return dict(revenue=rev, cost_of_revenue=cogs, ebitda=ebitda, ebit=ebit, interest_expense=intr, net_income=ni,
                net_income_parent=ni if parent is None else parent, cfo=cfo, capex=-capex, cfi=-capex + sec, cfi_core=-capex,
                receivables=rec, inventory=inv, payables=pay, total_assets=ta, equity_parent=eq, minority_interest=nci, cash=cash,
                short_term_investments=0, short_term_debt=std, current_lease=lease, long_term_debt=ltd, long_term_lease=ltl)


def company(ticker, name, sector, prices, statements, shares, model="corporate", ccy="IDR", fx=None, notes=()):
    return Snapshot(ticker=ticker, market="IDX", name=name, sector=sector, model=model, is_synthetic=True,
                    source="tests/fixtures/generate.py", fetched_at=f"{END}T10:00:00+00:00", price_currency="IDR", statement_currency=ccy,
                    fx_statement_to_price=fx, fx_price_per_usd=16000, shares_outstanding=shares, statements=statements, prices=prices,
                    notes=["Synthetic company. The 16,000 USD/IDR rate is invented too.", *notes])


def build():
    r = lambda s: np.random.default_rng(s)  # noqa: E731
    yield company("SYN-ACCR", "Fiktif Akrual Tbk", "Consumer", bars(r(1), 520, 210, drift=0.0009), [
        fy(2023, BN, **corp(5200, 3900, 760, 640, 60, 410, 390, 180, 620, 540, 480, 6100, 3300, 520, 380, 20, 700)),
        fy(2024, BN, **corp(6100, 4500, 930, 800, 75, 520, 240, 200, 1080, 820, 520, 7000, 3780, 430, 620, 24, 880)),
        fy(2025, BN, **corp(7300, 5250, 1210, 1060, 110, 700, -140, 210, 2310, 1450, 560, 8400, 4430, 310, 1150, 28, 1300))], 9e9)
    yield company("SYN-PUMP", "Fiktif Gorengan Tbk", "Property", bars(r(12), 120, 0.7, drift=0, vol=0.016, pump=(18, 4.2, 420)), [
        fy(2023, BN, **corp(310, 210, 62, 48, 9, 28, 30, 14, 40, 55, 30, 900, 520, 45, 40, 2, 90)),
        fy(2024, BN, **corp(325, 222, 64, 49, 9, 29, 27, 15, 43, 58, 31, 930, 545, 44, 42, 2, 88)),
        fy(2025, BN, **corp(332, 228, 63, 48, 10, 27, 26, 15, 45, 60, 32, 950, 566, 41, 47, 2, 86))], 8e9)
    yield company("SYN-GOOD", "Fiktif Sehat Tbk", "Telecom Towers", bars(r(7), 950, 640, drift=0.0009, vol=0.011), [
        fy(2023, BN, **corp(24000, 13500, 10100, 7600, 700, 5300, 7900, 3900, 2100, 400, 1900, 52000, 31000, 4200, 2100, 300, 7200, ltl=900)),
        fy(2024, BN, **corp(26200, 14600, 11100, 8400, 690, 5900, 8800, 4100, 2250, 420, 2050, 55500, 33800, 4900, 2000, 310, 6900, ltl=880)),
        fy(2025, BN, **corp(28700, 15900, 12300, 9400, 670, 6700, 9900, 4300, 2430, 450, 2230, 59400, 37200, 5800, 1900, 320, 6500, ltl=860))], 32e9)

    def bank(rev, ni, cfo, ta, eq, loans, dep, prov, npl, car):
        v = dict(revenue=rev, net_income=ni, net_income_parent=ni, cfo=cfo, cfi=-900, cfi_core=-900, capex=-900, total_assets=ta,
                 equity_parent=eq, cash=21000, net_loans=loans, provisions=prov)
        return v
    yield company("SYN-BANK", "Bank Fiktif Tbk", "Banks", bars(r(4), 4100, 480, drift=0.0003), [
        fy(2023, BN, **bank(41000, 14200, -38500, 520000, 71000, 355000, 402000, 8800, 0, 0)),
        fy(2024, BN, **bank(44500, 15600, 12800, 566000, 78000, 389000, 437000, 9600, 0, 0)),
        fy(2025, BN, **bank(48200, 17100, -51200, 621000, 85500, 428000, 479000, 10500, 0, 0))], 40e9, model="bank")
    usd = lambda k, **o: {**corp(1000 * k, 720 * k, 235 * k, 160 * k, 62 * k, 74 * k, 128 * k, 390 * k, 96 * k, 88 * k, 90 * k,  # noqa: E731
                                 5200 * k, 1500 * k, 610 * k, 240 * k, 9 * k, 900 * k, nci=420 * k, parent=52 * k), **o}
    yield company("SYN-USDR", "Fiktif Petrokimia Tbk", "Basic Materials", bars(r(9), 330, 95, drift=0.0002, vol=0.02), [
        fy(2023, MN, **usd(0.86)), fy(2024, MN, **usd(0.93)), fy(2025, MN, **usd(1.0)),
        ytd(2025, MN, **{k: v * (0.75 if k in FLOWS else 0.98) for k, v in usd(1.0).items()}),
        ytd(2026, MN, **{k: v * (0.81 if k in FLOWS else 1.07) for k, v in usd(1.0).items()})], 30e9, ccy="USD", fx=16000)
    loss = lambda rev, ni, cfo, cash: dict(revenue=rev, ebitda=ni * 0.7, ebit=ni * 0.9, net_income=ni, net_income_parent=ni, cfo=cfo,  # noqa: E731
                                           capex=-120, cfi=-120, cfi_core=-120, total_assets=21000, equity_parent=15500, cash=cash, receivables=410)
    yield company("SYN-LOSS", "Fiktif Rugi Digital Tbk", "Technology", bars(r(3), 88, 310, drift=-0.0009, vol=0.022), [
        fy(2023, BN, **loss(9100, -5200, -2900, 9800)), fy(2024, BN, **loss(11200, -3100, -1900, 7600)),
        fy(2025, BN, **loss(13400, -1300, -900, 5900))], 1.1e12)


FLOWS = ("revenue", "cost_of_revenue", "ebitda", "ebit", "interest_expense", "net_income", "net_income_parent", "cfo", "cfi", "cfi_core", "capex")

OVERRIDES = {
    "SYN-ACCR": {"governance": {**REVIEW, "auditor_opinion": "unqualified", "auditor_changed": True, "auditor_change_explained": False,
                                "related_party_receivables_pct": 62, "free_float_pct": 31, "controller_pledge_pct": 28}},
    "SYN-PUMP": {"governance": {**REVIEW, "auditor_opinion": "unqualified", "auditor_changed": False, "free_float_pct": 5.2,
                                "controller_pledge_pct": 12, "exchange_flags": ["UMA"]}},
    "SYN-GOOD": {"governance": {**REVIEW, "auditor_opinion": "unqualified", "auditor_changed": False, "related_party_receivables_pct": 14,
                                "free_float_pct": 38, "controller_pledge_pct": 0}},
    "SYN-BANK": {"statements": [{**REVIEW, "period_end": "2025-12-31", "months": 12, "basis": "annual", "currency": "IDR", "unit": 1000000,
                                 "audited": True, "values": {"deposits": 479000000, "npl_gross": 0.027, "car": 0.221}}],
                 "governance": {**REVIEW, "auditor_opinion": "unqualified", "free_float_pct": 44}},
    "SYN-USDR": {"governance": {**REVIEW, "auditor_opinion": "unqualified", "free_float_pct": 12.8, "controller_pledge_pct": 9}},
}

if __name__ == "__main__":
    for snap in build():
        save_snapshot(snap, HERE)
    (HERE / "overrides").mkdir(exist_ok=True)
    for t, o in OVERRIDES.items():
        (HERE / "overrides" / f"{t}.json").write_text(json.dumps({"ticker": t, **o}, indent=2) + "\n")
