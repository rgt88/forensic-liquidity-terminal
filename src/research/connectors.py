"""Load raw data: yfinance, saved JSON/CSV files, and Git-reviewed overrides.

Rules this module keeps:
* A field that is not found stays ``None``. It is never filled with zero.
* If Yahoo fails, the last saved prices and statements are used.
* An invalid override stops the build, so a bad pull request cannot publish.
"""
from __future__ import annotations

import csv
import json
import logging
import math
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .schema import (
    RATIO_FIELDS, UNSCALED_FIELDS, Basis, CompanyFile, OverrideChange, OverrideFile, PriceBar, Snapshot, Statement,
)

log = logging.getLogger(__name__)

# Our field -> Yahoo row names, first hit wins. Names are yfinance's `pretty=False` keys.
YAHOO_INCOME = {
    "revenue": ["TotalRevenue", "OperatingRevenue"],
    "cost_of_revenue": ["CostOfRevenue", "ReconciledCostOfRevenue"],
    "ebitda": ["EBITDA", "NormalizedEBITDA"],
    "ebit": ["EBIT", "OperatingIncome"],
    "interest_expense": ["InterestExpense", "InterestExpenseNonOperating"],
    # CFO is consolidated, so it is compared with profit *before* minorities.
    "net_income": ["NetIncomeIncludingNoncontrollingInterests", "NetIncomeContinuousOperations", "NetIncome"],
    "net_income_parent": ["NetIncomeCommonStockholders", "NetIncome"],
    "provisions": ["ProvisionForDoubtfulAccounts"],
}
YAHOO_BALANCE = {
    "receivables": ["AccountsReceivable", "Receivables"],
    "inventory": ["Inventory"],
    "payables": ["AccountsPayable", "Payables"],
    "total_assets": ["TotalAssets"],
    "equity_parent": ["CommonStockEquity", "StockholdersEquity"],
    "minority_interest": ["MinorityInterest"],
    "cash": ["CashAndCashEquivalents", "CashCashEquivalentsAndFederalFundsSold"],
    "short_term_investments": ["OtherShortTermInvestments"],
    "total_debt": ["TotalDebt"],
    "short_term_debt": ["CurrentDebt"],
    "current_lease": ["CurrentCapitalLeaseObligation"],
    "long_term_debt": ["LongTermDebt"],
    "long_term_lease": ["LongTermCapitalLeaseObligation"],
    "shares_outstanding": ["OrdinarySharesNumber", "ShareIssued"],
    "net_loans": ["NetLoan"],
    # Yahoo has no deposits, NPL or CAR rows: banks need data/overrides for those.
}
YAHOO_CASHFLOW = {
    # Most IDX companies file the direct method, which Yahoo keeps under its own name.
    "cfo": ["OperatingCashFlow", "CashFlowFromContinuingOperatingActivities", "CashFlowsfromusedinOperatingActivitiesDirect"],
    "cfi": ["InvestingCashFlow", "CashFlowFromContinuingInvestingActivities"],
    "capex": ["CapitalExpenditure", "PurchaseOfPPE"],
}


COMPANY_VERSION = 2  # raise when a field is added: every company is then fetched once more


class DataUnavailable(RuntimeError):
    pass


class NotOnYahoo(DataUnavailable):
    """Yahoo answered, and does not know the company. Unlike a block, trying again will not help."""


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _num(x) -> Optional[float]:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


# --------------------------------------------------------------------------- yfinance

def statements_from_frames(income, balance, cashflow, basis: Basis) -> list[Statement]:
    """Turn three Yahoo frames (rows = items, columns = period ends) into Statements."""
    by_period: dict[date, dict] = {}

    def pick(frame, col, names):
        for n in names:
            if n in frame.index:
                v = _num(frame.at[n, col])
                if v is not None:
                    return v, n
        return None, None

    for frame, mapping in ((income, YAHOO_INCOME), (balance, YAHOO_BALANCE), (cashflow, YAHOO_CASHFLOW)):
        if frame is None or frame.empty:
            continue
        for col in frame.columns:
            slot = by_period.setdefault(col.date(), {"v": {}, "l": {}})
            for field, names in mapping.items():
                v, src = pick(frame, col, names)
                if v is not None:
                    slot["v"][field], slot["l"][field] = v, f"yahoo:{src}"
            if mapping is YAHOO_BALANCE and "short_term_debt" not in slot["v"]:
                v, src = pick(frame, col, ["CurrentDebtAndCapitalLeaseObligation"])
                if v is not None:  # this Yahoo row already contains the current lease
                    slot["v"]["short_term_debt"], slot["l"]["short_term_debt"] = v, f"yahoo:{src} (includes current lease)"
                    slot["v"]["current_lease"], slot["l"]["current_lease"] = 0.0, "included in short_term_debt"
            if mapping is YAHOO_CASHFLOW:
                cfi = slot["v"].get("cfi")
                securities, src = pick(frame, col, ["NetInvestmentPurchaseAndSale"])
                if cfi is not None and securities is not None:
                    slot["v"]["cfi_core"] = cfi - securities
                    slot["l"]["cfi_core"] = f"derived: InvestingCashFlow - {src}"
                elif cfi is not None:
                    slot["v"]["cfi_core"] = cfi
                    slot["l"]["cfi_core"] = "yahoo:InvestingCashFlow (securities trades not separable)"
                elif slot["v"].get("capex") is not None:
                    slot["v"]["cfi_core"] = slot["v"]["capex"]
                    slot["l"]["cfi_core"] = "derived: capex only"

    months = 12 if basis == Basis.ANNUAL else 3
    return [
        Statement(period_end=d, months=months, basis=basis, values=s["v"], lineage=s["l"])
        for d, s in by_period.items() if s["v"]
    ]


SUMMARY = {"revenue": "totalRevenue", "net_income_parent": "netIncomeToCommon", "ebitda": "ebitda", "cfo": "operatingCashflow",
           "cash": "totalCash", "total_debt": "totalDebt", "book_value_per_share": "bookValue", "current_ratio": "currentRatio"}


def read_summary(info: dict) -> Optional[dict]:
    """The twelve-month totals on Yahoo's profile page. They exist for hundreds of small companies whose
    full statements Yahoo does not serve, and give a second opinion on the rest."""
    out = {ours: v for ours, theirs in SUMMARY.items() if (v := _num(info.get(theirs))) is not None}
    end = _num(info.get("mostRecentQuarter"))
    if end is None or "revenue" not in out:
        return None
    return {"period_end": datetime.fromtimestamp(end, timezone.utc).date().isoformat(), **out}


def summary_statement(summary: dict, shares: Optional[float]) -> Statement:
    v = {k: x for k, x in summary.items() if k not in ("period_end", "book_value_per_share")}
    if "net_income_parent" in v:
        v["net_income"] = v["net_income_parent"]
    if shares and summary.get("book_value_per_share"):
        v["equity_parent"] = summary["book_value_per_share"] * shares
    return Statement(period_end=summary["period_end"], months=12, basis=Basis.TTM, values=v,
                     lineage={k: "ringkasan 12 bulan Yahoo" for k in v})


def bars_from_frame(frame) -> list[PriceBar]:
    """Use split-adjusted Close, never the dividend-adjusted one: traded value needs the real price."""
    bars = []
    for ts, r in frame.iterrows():
        o, h, l, c, v = (_num(r.get(k)) for k in ("Open", "High", "Low", "Close", "Volume"))
        if None in (o, h, l, c) or min(o, h, l, c) <= 0:
            continue
        bars.append(PriceBar(d=ts.date(), o=o, h=max(h, o, c), l=min(l, o, c), c=c, v=max(v or 0, 0)))
    return bars


def _retry(fn: Callable, attempts: int = 4, base_delay: float = 8.0):
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:  # yfinance raises many types; the last one is re-raised
            if i == attempts - 1:
                raise
            wait = base_delay * 2 ** i
            log.warning("attempt %d failed (%s: %s), waiting %.0fs", i + 1, type(e).__name__, e, wait)
            time.sleep(wait)


def last_close(yf, symbol: str) -> float:
    h = _retry(lambda: yf.Ticker(symbol).history(period="10d", auto_adjust=False))
    closes = h["Close"].dropna()
    if closes.empty:
        raise DataUnavailable(f"no FX quote for {symbol}")
    return float(closes.iloc[-1])


class YahooConnector:
    """Free loader. Prices come in batches for the whole market, statements one company at a time."""

    def __init__(self, markets: dict, pause: float = 1.0, yf=None):
        if yf is None:
            import yfinance as yf  # imported late so offline runs do not need the network stack
        self.yf, self.markets, self.pause = yf, markets, pause

    def symbol(self, entry: dict) -> str:
        return entry.get("yahoo") or entry["ticker"] + self.markets[entry["market"]]["yahoo_suffix"]

    def fx(self, base: str, quote: str) -> Optional[float]:
        """Units of `quote` per one unit of `base`."""
        try:
            return last_close(self.yf, f"{quote}=X" if base == "USD" else f"{base}{quote}=X")
        except Exception as e:
            log.error("FX %s/%s unavailable: %s", base, quote, e)
            return None

    def prices(self, entries: list[dict], chunk: int = 50) -> dict[str, list[PriceBar]]:
        """Two years of daily bars. Tickers Yahoo skipped in a big batch get a second try in small ones."""
        out: dict[str, list[PriceBar]] = {}
        todo = list(entries)
        for size in (chunk, 10):
            for i in range(0, len(todo), size):
                part = {self.symbol(e): e["ticker"] for e in todo[i:i + size]}
                try:
                    raw = self.yf.download(tickers=list(part), period="2y", interval="1d", group_by="ticker",
                                           auto_adjust=False, threads=True, progress=False)
                except Exception as e:
                    log.warning("price batch failed: %s: %s", type(e).__name__, e)
                    time.sleep(self.pause * 20)
                    continue
                for sym, t in part.items():
                    try:
                        bars = bars_from_frame(raw[sym])
                    except (KeyError, AttributeError):
                        continue
                    if bars:
                        out[t] = bars
                time.sleep(self.pause * 2)
            todo = [e for e in todo if e["ticker"] not in out]
            log.info("prices: %d of %d", len(out), len(entries))
        return out

    def company(self, entry: dict) -> CompanyFile:
        """Annual and quarterly statements plus share count. Raises if Yahoo gives nothing at all."""
        t = self.yf.Ticker(self.symbol(entry))
        try:
            info = _retry(lambda: t.info, attempts=2) or {}
        except Exception as e:
            raise DataUnavailable(f"{entry['ticker']}: profile failed ({type(e).__name__})") from e
        notes: list[str] = []

        def frame(method, freq):
            try:
                return _retry(lambda: getattr(t, method)(pretty=False, freq=freq), attempts=2)
            except Exception as e:
                notes.append(f"{method} ({freq}) could not be fetched: {type(e).__name__}")
                return None

        statements: list[Statement] = []
        for freq, basis in (("yearly", Basis.ANNUAL), ("quarterly", Basis.DISCRETE)):
            statements += statements_from_frames(
                *(frame(m, freq) for m in ("get_income_stmt", "get_balance_sheet", "get_cash_flow")), basis=basis)
        time.sleep(self.pause)
        if not statements and notes:
            raise DataUnavailable(f"{entry['ticker']}: Yahoo returned nothing")
        summary = read_summary(info)
        if not statements and not info.get("quoteType"):
            raise NotOnYahoo(f"{entry['ticker']}: not on Yahoo")
        if not statements:
            notes.append("Laporan lengkap tidak ada di Yahoo. Yang dipakai adalah ringkasan 12 bulannya." if summary else "Yahoo tidak punya angka keuangan emiten ini.")
        return CompanyFile(
            ticker=entry["ticker"], source=f"yfinance:{self.symbol(entry)}",
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            version=COMPANY_VERSION, summary=summary, statement_currency=info.get("financialCurrency"), shares_outstanding=_num(info.get("sharesOutstanding")),
            statements=sorted(statements, key=lambda s: (s.period_end, s.months)), notes=notes)


# --------------------------------------------------------------------------- stored files

def save_company(c: CompanyFile, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    data = c.model_dump(mode="json", exclude={"statements"}, exclude_defaults=True)
    rows = ",\n".join("  " + json.dumps(s, sort_keys=True, allow_nan=False) for s in c.model_dump(mode="json")["statements"])
    # One statement per line, so a restated year shows up as one changed line in Git.
    (folder / f"{c.ticker}.json").write_text(
        json.dumps(data, indent=1, allow_nan=False)[:-2] + f',\n "statements": [\n{rows}\n ]\n}}\n', encoding="utf-8")


def load_company(ticker: str, folder: Path) -> Optional[CompanyFile]:
    p = folder / f"{ticker}.json"
    return CompanyFile.model_validate(read_json(p)) if p.exists() else None


def save_prices(ticker: str, bars: list[PriceBar], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    rows = [[b.d.isoformat(), b.o, b.h, b.l, b.c, int(b.v)] for b in bars]
    (folder / f"{ticker}.json").write_text(json.dumps(rows, separators=(",", ":"), allow_nan=False))


def keep_recent(fetched: list[PriceBar], saved: list[PriceBar], days: int = 10) -> list[PriceBar]:
    """Yahoo sometimes drops its newest daily bar for some hours overnight. Put back the recent days it lost.
    A saved bar is only trusted if both sets agree on a shared recent close, so a split still starts clean."""
    if not fetched or not saved:
        return fetched
    have = {b.d: b for b in fetched}
    recent = [b for b in saved if (saved[-1].d - b.d).days <= days]
    lost = [b for b in recent if b.d not in have]
    shared = [b for b in saved[-30:] if b.d in have]
    if not lost or not shared or abs(have[shared[-1].d].c / shared[-1].c - 1) > 0.01:
        return fetched
    return sorted([*fetched, *lost], key=lambda b: b.d)


def load_prices(ticker: str, folder: Path) -> list[PriceBar]:
    p = folder / f"{ticker}.json"
    return [PriceBar(**dict(zip("dohlcv", r))) for r in read_json(p)] if p.exists() else []


def build_snapshot(entry: dict, market: dict, company: Optional[CompanyFile], bars: list[PriceBar], fx: dict[str, float],
                   concentration: Optional[dict] = None, listed: Optional[dict] = None) -> Snapshot:
    """Join the stored pieces. `fx` holds units of the price currency per unit of each foreign currency."""
    price_ccy = market["currency"]
    ccy = entry.get("statement_currency") or (company.statement_currency if company else None)
    notes = list(company.notes) if company else ["Laporan keuangan belum diambil. Akan masuk di pembaruan berikutnya."]
    if company and (company.statements or company.summary) and not ccy:
        # Guessing here would misprice USD reporters by four orders of magnitude.
        notes.append("Mata uang laporan tidak diketahui, jadi nilai wajar tidak dihitung.")
    shares, listed_shares = company.shares_outstanding if company else None, None
    summary = dict(company.summary) if company and company.summary else None
    if listed:
        listed_shares = listed["shares"]
        # Yahoo restates old prices after a split. If its close for the list's date differs, a split came later.
        then = next((b.c for b in bars if b.d.isoformat() == listed["date"]), None)
        if then and abs(listed["close"] / then - 1) > 0.15:
            listed_shares *= listed["close"] / then
            notes.append(f"Ada stock split sejak {listed['date']}. Jumlah saham resmi dikali {listed['close'] / then:.2f}.")
    if listed_shares and (shares is None or abs(shares / listed_shares - 1) > 0.15):
        # Yahoo often counts one share class only. BBNI came out 100 times too small.
        if shares is not None:
            notes.append(f"Jumlah saham di Yahoo ({shares / 1e9:.2f} miliar) beda dari BEI. Yang dipakai angka BEI, {listed_shares / 1e9:.2f} miliar.")
            if summary:
                summary.pop("book_value_per_share", None)  # it rests on the same wrong count
        shares = listed_shares
    hit = (concentration or {}).get("holders_pct", {}).get(entry["ticker"])
    return Snapshot(
        ticker=entry["ticker"], market=entry["market"], name=entry["name"], sector=entry["sector"], model=entry["model"],
        source=company.source if company else "harga saja", fetched_at=company.fetched_at if company else "",
        price_currency=price_ccy, statement_currency=ccy or "UNKNOWN", fx_statement_to_price=fx.get(ccy) if ccy else None,
        fx_price_per_usd=fx.get("USD"), shares_outstanding=shares,
        summary=summary,
        statements=company.statements if company else [], prices=bars, notes=notes,
        concentration_pct=hit, concentration_source=concentration["source"] if hit is not None else "")


# --------------------------------------------------------------------------- one-file snapshots (test fixtures)

def save_snapshot(snap: Snapshot, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    data = snap.model_dump(mode="json", exclude={"governance", "valuation_override", "override_log", "stale"})
    data["prices"] = [[b["d"], b["o"], b["h"], b["l"], b["c"], b["v"]] for b in data["prices"]]
    path = folder / f"{snap.ticker}.json"
    body = json.dumps({k: v for k, v in data.items() if k not in ("prices", "statements")}, indent=1, allow_nan=False)
    rows = ",\n".join("  " + json.dumps(r) for r in data["prices"])
    stmts = ",\n".join("  " + json.dumps(s, sort_keys=True) for s in data["statements"])
    # One bar and one statement per line keeps daily Git diffs small and readable.
    path.write_text(f'{body[:-2]},\n "statements": [\n{stmts}\n ],\n "prices": [\n{rows}\n ]\n}}\n', encoding="utf-8")
    return path


def load_snapshot(path: Path) -> Snapshot:
    raw = read_json(path)
    raw["prices"] = [dict(zip("dohlcv", r)) if isinstance(r, list) else r for r in raw["prices"]]
    return Snapshot.model_validate(raw)


def load_price_csv(path: Path) -> list[PriceBar]:
    """CSV with date,open,high,low,close,volume. For prices exported from IDX or a broker."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = [{k.strip().lower(): v for k, v in r.items()} for r in csv.DictReader(f)]
    need = {"date", "open", "high", "low", "close", "volume"}
    if not rows or not need <= set(rows[0]):
        raise DataUnavailable(f"{path}: needs columns {sorted(need)}")
    return [PriceBar(d=r["date"], o=r["open"], h=r["high"], l=r["low"], c=r["close"], v=r["volume"]) for r in rows]


# --------------------------------------------------------------------------- overrides

def load_override(path: Path) -> OverrideFile:
    o = OverrideFile.model_validate(read_json(path))
    if o.ticker != path.stem:
        raise ValueError(f"{path.name}: ticker is {o.ticker!r}, file name says {path.stem!r}")
    return o


def apply_override(snap: Snapshot, folder: Path) -> Snapshot:
    """Merge data/overrides/<TICKER>.json and log every changed number."""
    path = folder / f"{snap.ticker}.json"
    if not path.exists():
        return snap
    o = load_override(path)
    snap = snap.model_copy(deep=True)
    for so in o.statements:
        if so.currency != snap.statement_currency and not set(so.values) <= set(RATIO_FIELDS):
            raise ValueError(f"{path.name}: override is in {so.currency}, statements are in {snap.statement_currency}")
        target = next((s for s in snap.statements
                       if (s.period_end, s.months, s.basis) == (so.period_end, so.months, so.basis)), None)
        if target is None:
            target = Statement(period_end=so.period_end, months=so.months, basis=so.basis)
            snap.statements.append(target)
        incoming = Statement(period_end=so.period_end, months=so.months, basis=so.basis, values=dict(so.values))
        for field, raw in incoming.values.items():
            new = raw if field in UNSCALED_FIELDS else raw * so.unit
            snap.override_log.append(OverrideChange(
                period=target.label, field=field, old=target.get(field), new=new,
                source=so.source, reviewed_by=so.reviewed_by, reviewed_on=so.reviewed_on))
            target.values[field] = new
            target.lineage[field] = f"override:{path.name}"
        if "cfi" in incoming.values and "cfi_core" not in incoming.values:
            # Otherwise the accrual test would keep using the number the analyst just corrected.
            target.values["cfi_core"] = target.values["cfi"]
            target.lineage["cfi_core"] = f"override:{path.name} (cfi; securities trades not separated)"
        target.audited = so.audited
    snap.statements.sort(key=lambda s: (s.period_end, s.months))
    snap.governance = o.governance
    snap.valuation_override = o.valuation
    return snap
