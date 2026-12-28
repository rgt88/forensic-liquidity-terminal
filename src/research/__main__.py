"""Command line: python -m research {refresh,demo,validate}"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .connectors import (
    COMPANY_VERSION, DataUnavailable, NotOnYahoo, YahooConnector, apply_override, build_snapshot, keep_recent, load_company, load_override, load_price_csv, load_prices,
    load_snapshot, read_json, save_company, save_prices,
)
from .exporter import analyse, export
from .schema import CompanyFile
from .scoring import with_peer_multiples

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger("research")


def configs(root: Path = ROOT):
    c = root / "config"
    return (read_json(c / "universe.json")["tickers"], read_json(c / "markets.json"),
            read_json(c / "thresholds.json"), read_json(c / "valuation.json"))


def override_files(folder: Path):
    return [p for p in sorted(folder.glob("*.json")) if not p.name.startswith("_")]


def validate(root: Path = ROOT) -> None:
    universe, markets, *_ = configs(root)
    known = {e["ticker"] for e in universe}
    if len(known) != len(universe):
        raise ValueError("config/universe.json lists a ticker twice")
    for e in universe:
        if e["market"] not in markets:
            raise ValueError(f"{e['ticker']}: unknown market {e['market']}")
    files = override_files(root / "data/overrides")
    for p in files:
        if load_override(p).ticker not in known:
            raise ValueError(f"{p.name}: not in config/universe.json")
    print(f"Valid: {len(universe)} companies, {len(files)} override file(s).")


def update_fx(live: YahooConnector, path: Path, markets: dict, needed: set[tuple[str, str]]) -> None:
    """data/prices/_fx.json: {market: {currency: price-currency units}}. A failed quote keeps the old one."""
    fx = read_json(path) if path.exists() else {}
    for market, ccy in sorted(needed):
        rate = live.fx(ccy, markets[market]["currency"])
        if rate:
            fx.setdefault(market, {})[ccy] = rate
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fx, indent=1))


def fill_statements(live: YahooConnector, universe: list[dict], folder: Path, turnover: dict[str, float], budget_min: float) -> dict:
    """Fetch in order: never fetched (most traded first), then imported seeds, then the oldest."""
    have = {e["ticker"]: load_company(e["ticker"], folder) for e in universe}
    old_format = lambda c: c is None or c.seed or c.version < COMPANY_VERSION  # noqa: E731

    def rank(e):
        c = have[e["ticker"]]
        return (0 if c is None or not c.statements and old_format(c) else 1 if old_format(c) else 2, c.fetched_at if not old_format(c) else "", -turnover.get(e["ticker"], 0))

    ok = streak = 0
    unknown: list[dict] = []
    before = sum(old_format(c) for c in have.values())
    stop = time.monotonic() + budget_min * 60
    fresh = (datetime.now(timezone.utc) - timedelta(hours=18)).isoformat(timespec="seconds")
    for e in sorted(universe, key=rank):
        if time.monotonic() > stop:
            break
        c = have[e["ticker"]]
        if not old_format(c) and c.fetched_at > fresh:
            break  # sorted by age, so everything after this one is just as new
        try:
            c = live.company(e)
            old = have[e["ticker"]]
            if not c.statements and old and old.statements:
                c.statements, c.statement_currency = old.statements, c.statement_currency or old.statement_currency
                c.notes = [f"Laporan lengkap tidak terambil kali ini. Yang dipakai hasil {old.fetched_at[:10]}."]
            save_company(c, folder)
            have[e["ticker"]] = c
            ok, streak = ok + 1, 0
        except NotOnYahoo:
            unknown.append(e)
            if not ok and len(unknown) >= 60:
                log.error("60 companies unknown and none found. Yahoo is not answering properly. Stopping here.")
                break
        except DataUnavailable as err:
            log.warning("%s", err)
            streak += 1
            if streak >= 12:
                log.error("12 failures in a row, Yahoo is probably limiting this server. Stopping here.")
                break
            if streak % 4 == 0:
                time.sleep(60 * live.pause)
    if ok:  # Yahoo works, so "unknown" can be believed. Remember it, or these would be asked first every day.
        for e in unknown:
            old = have[e["ticker"]]
            c = (old or CompanyFile(ticker=e["ticker"], source="none", fetched_at="")).model_copy(update={
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "seed": False, "version": COMPANY_VERSION,
                "notes": ["Yahoo tidak memuat emiten ini."]})
            save_company(c, folder)
            have[e["ticker"]] = c
    log.info("statements: %d fetched, %d not on Yahoo", ok, len(unknown))
    return {"statements_ok": ok, "statements_new": before - sum(old_format(c) for c in have.values())}


def refresh(root: Path = ROOT, offline: bool = False, budget_min: float = 40, only: list[str] | None = None, out: Path | None = None,
            live: YahooConnector | None = None) -> int:
    validate(root)
    universe, markets, thresholds, val_cfg = configs(root)
    if only:
        universe = [e for e in universe if e["ticker"] in only]
    prices_dir, company_dir = root / "data/prices", root / "data/statements"
    live = None if offline else live or YahooConnector(markets)
    status = {"prices_ok": 0, "statements_ok": 0, "statements_new": 0, "statements_left": 0}

    if live:
        fresh = live.prices(universe)
        status["prices_ok"] = len(fresh)
        for t, bars in fresh.items():
            save_prices(t, keep_recent(bars, load_prices(t, prices_dir)), prices_dir)

    bars = {}
    for e in universe:
        custom = root / "data/prices_csv" / f"{e['ticker']}.csv"
        bars[e["ticker"]] = load_price_csv(custom) if custom.exists() else load_prices(e["ticker"], prices_dir)
    if live:
        turnover = {t: sum(b.c * b.v for b in bb[-20:]) for t, bb in bars.items()}
        status |= fill_statements(live, universe, company_dir, turnover, budget_min)

    companies = {e["ticker"]: load_company(e["ticker"], company_dir) for e in universe}
    status["statements_left"] = sum(c is None or c.seed or c.version < COMPANY_VERSION for c in companies.values())
    if live:
        needed = {(e["market"], c.statement_currency) for e in universe if (c := companies[e["ticker"]]) and c.statement_currency}
        needed |= {(e["market"], "USD") for e in universe}
        update_fx(live, prices_dir / "_fx.json", markets, {(m, c) for m, c in needed if c != markets[m]["currency"]})
    if out_file := os.environ.get("GITHUB_OUTPUT"):
        with open(out_file, "a") as f:
            f.writelines(f"{k}={v}\n" for k, v in status.items())

    fx = read_json(prices_dir / "_fx.json") if (prices_dir / "_fx.json").exists() else {}
    listed = root / "data/concentration.json"
    concentration = read_json(listed) if listed.exists() else None
    shares_file = root / "data/listed_shares.json"
    official = read_json(shares_file) if shares_file.exists() else {"date": None, "stocks": {}}
    listed_shares = {t: {"date": official["date"], "shares": s, "close": c} for t, (s, c) in official["stocks"].items()}
    session = max((b[-1].d for b in bars.values() if b), default=None)
    if session is None:
        log.error("No prices at all. Nothing is published.")
        return 1

    def run(cfg):
        records, failures = [], []
        for e in universe:
            t, market = e["ticker"], markets[e["market"]]
            try:
                snap = build_snapshot(e, market, companies[t], bars[t], fx.get(e["market"], {}), concentration, listed_shares.get(t))
                snap = apply_override(snap, root / "data/overrides")
                snap.stale = bool(bars[t]) and (session - bars[t][-1].d).days > thresholds["freshness"]["price_days"]
                records.append(analyse(snap, market, thresholds, cfg, date.today()))
            except Exception as err:  # one odd company must not take the other nine hundred down
                log.exception("%s could not be analysed", t)
                failures.append({"ticker": t, "name": e["name"], "reason": f"{type(err).__name__}: {err}"})
        return records, failures

    # First pass finds what the market pays for EBITDA today, second pass values each company against its peers.
    val_cfg = with_peer_multiples(val_cfg, run(val_cfg)[0])
    records, failures = run(val_cfg)
    if len(failures) > max(5, len(universe) // 20):
        log.error("%d companies failed. That is a bug, not bad data. Nothing is published.", len(failures))
        return 1
    export(records, failures, markets, thresholds, out or root / "docs/data")
    print(f"Published {len(records)} companies for the session of {session}. {len(failures)} failed. {status}")
    return 0


def demo(root: Path = ROOT, out: Path | None = None) -> int:
    """Fill docs/data from the synthetic fixtures. Every record is marked as synthetic."""
    _, markets, thresholds, val_cfg = configs(root)
    records = []
    for p in sorted((root / "tests/fixtures").glob("*.json")):
        snap = apply_override(load_snapshot(p), root / "tests/fixtures/overrides")
        assert snap.is_synthetic, f"{p} must be marked synthetic"
        records.append(analyse(snap, markets[snap.market], thresholds, val_cfg, snap.prices[-1].d))
    export(records, [], markets, thresholds, out or root / "docs/data")
    print(f"Wrote {len(records)} synthetic companies.")
    return 0


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="research")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("refresh", help="fetch, score and publish the real universe")
    r.add_argument("--offline", action="store_true", help="use saved prices and statements only")
    r.add_argument("--budget", type=float, default=40, help="minutes to spend on financial statements")
    r.add_argument("--tickers", help="comma-separated subset; the site will show only these")
    r.add_argument("--out", type=Path)
    d = sub.add_parser("demo", help="publish the synthetic fixtures")
    d.add_argument("--out", type=Path)
    sub.add_parser("validate", help="check config and overrides")
    a = p.parse_args(argv)
    if a.cmd == "validate":
        validate()
        return 0
    if a.cmd == "demo":
        return demo(out=a.out)
    return refresh(offline=a.offline, budget_min=a.budget, only=a.tickers.split(",") if a.tickers else None, out=a.out)


if __name__ == "__main__":
    sys.exit(main())
