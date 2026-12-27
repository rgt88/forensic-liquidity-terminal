"""Write the static files the dashboard reads: JSON, CSV and Markdown memos."""
from __future__ import annotations

import csv
import json
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

from .forensics import run_forensics
from .microstructure import run_microstructure
from .schema import KillSwitch, Snapshot, SwitchState
from .scoring import (
    evaluate_ticket, forensic_score, freshness_notes, ks_cash, ks_governance, market_static, valuation,
)

SWITCH_LABEL = {"KS_CASH_DIVERGENCE": "Cash divergence", "KS_GOVERNANCE_OVERRIDE": "Governance", "KS_LIQUIDITY_TRAP": "Liquidity trap"}
STATE_LABEL = {"tripped": "TRIPPED", "clear": "Clear", "not_assessed": "Not assessed"}
RATING_LABEL = {"OVERWEIGHT": "Overweight", "NEUTRAL": "Neutral", "UNDERWEIGHT": "Underweight", "NOT RATED": "Not rated"}


def analyse(snap: Snapshot, market: dict, thresholds: dict, val_cfg: dict, today: date) -> dict:
    """One company in, one JSON-ready record out."""
    f = run_forensics(snap, thresholds)
    m = run_microstructure(snap.prices, market, thresholds["market"])
    fs = forensic_score(f.checks, thresholds["forensic"])
    period = _period(f, today, thresholds["freshness"]["current_days"])
    if period and not period["current"] and not snap.is_synthetic:
        fs["score"] = None  # a rating describes today, so old accounts do not get one
    cash = ks_cash(f, snap.model, thresholds["forensic"]["cash_conversion_floor"])
    gov, gov_warnings = ks_governance(snap, thresholds["governance"], market["free_float_min_pct"])
    fixed: list[KillSwitch] = [cash, gov]
    price = m.metrics.get("last_price")
    val = valuation(snap, f, price, val_cfg, cash.state == SwitchState.TRIPPED)
    upside = val["scenarios"]["base"]["upside"] if val["scenarios"] else None
    static = market_static(m, thresholds["market"]) if m.ok else None
    tickets = [evaluate_ticket(t, m, static, fs["score"], upside, fixed, thresholds)
               for t in market["standard_tickets"]]
    default = evaluate_ticket(market["default_ticket"], m, static, fs["score"], upside, fixed, thresholds)
    return {
        "ticker": snap.ticker, "name": snap.name, "market": snap.market, "sector": snap.sector, "model": snap.model,
        "is_synthetic": snap.is_synthetic, "stale": snap.stale,
        "currency": snap.price_currency, "statement_currency": snap.statement_currency,
        "fx_statement_to_price": snap.fx_statement_to_price, "fx_price_per_usd": snap.fx_price_per_usd,
        "forensic": {**fs, "checks": [c.model_dump(mode="json") for c in f.checks], "series": f.series},
        "market_data": {"ok": m.ok, "reason": m.reason, "metrics": m.metrics, "static": static,
                        "pump_signals": m.pump_signals, "is_pump": m.is_pump},
        "kill_switches_fixed": [k.model_dump(mode="json") for k in fixed],
        "governance_warnings": gov_warnings, "concentration_pct": snap.concentration_pct,
        "governance": snap.governance.model_dump(mode="json") if snap.governance else None,
        "valuation": val, "tickets": tickets, "default": default,
        "lineage": {
            "source": snap.source, "fetched_at": snap.fetched_at,
            "overrides": [o.model_dump(mode="json") for o in snap.override_log],
            "fields": f.periods[-1].s.lineage if f.periods else {},
            "latest_period": f.periods[-1].s.label if f.periods else None,
            "gaps": sorted({x for c in f.checks for x in c.missing}),
            "notes": freshness_notes(snap, f, m, today, thresholds["freshness"]),
        },
        "chart": m.chart,
        "period": period,
    }


def _period(f, today: date, current_days: int) -> dict | None:
    """How current the figures are. `cash_label` is the newest period with cash flow."""
    if not f.periods:
        return None
    s = f.periods[-1].s
    cash = next((p.s for p in reversed(f.periods) if p.s.get("cfo") is not None), None)
    return {"label": s.label, "end": s.period_end.isoformat(), "current": (today - s.period_end).days <= current_days,
            "cash_label": cash.label if cash else None, "cash_current": cash is not None and cash.period_end == s.period_end}


def _slim(x):
    """Six significant digits are plenty on a phone, and halve the download."""
    if isinstance(x, float):
        return float(f"{x:.6g}")
    if isinstance(x, dict):
        return {k: _slim(v) for k, v in x.items()}
    return [_slim(v) for v in x] if isinstance(x, list) else x


ROW_METRICS = ("last_date", "adtv_20d", "adtv_stressed", "sigma_daily", "tick_pct")


def _row(rec: dict) -> dict:
    """Only what the screener and the slider need: with every listed company, each byte counts 900 times."""
    md, st, sc = rec["market_data"], rec["market_data"]["static"], rec["valuation"]["scenarios"]
    return _slim({
        **{k: rec[k] for k in ("ticker", "name", "market", "sector", "stale", "is_synthetic")},
        "forensic": {k: rec["forensic"][k] for k in ("score", "completeness")},
        "market_data": {"ok": md["ok"], "is_pump": md["is_pump"], "metrics": {k: md["metrics"].get(k) for k in ROW_METRICS} if md["ok"] else {},
                        "static": st and {k: st[k] for k in ("points", "weight", "cap")}},
        "kill_switches_fixed": [{"id": k["id"], "state": k["state"]} for k in rec["kill_switches_fixed"]],
        "valuation": {"scenarios": sc and {"base": {"upside": sc["base"]["upside"]}}},
        "listed": rec["concentration_pct"] is not None, "period": rec["period"],
    })


# --------------------------------------------------------------------------- memo

def _pct(x, n=0):
    return "n/a" if x is None else f"{x:.{n}%}"


def _score(x):
    return "n/a" if x is None else f"{x:.0f}"


def money(x, ccy):
    if x is None:
        return "n/a"
    sym = {"IDR": "Rp", "USD": "$"}.get(ccy, ccy + " ")
    for lim, suf in ((1e12, "tn"), (1e9, "bn"), (1e6, "m")):
        if abs(x) >= lim:
            return f"{sym}{x / lim:,.4g}{suf}"
    return f"{sym}{x:,.0f}"


def memo(rec: dict, generated: str) -> str:
    d, v, ccy, L = rec["default"], rec["valuation"], rec["currency"], rec["lineage"]
    m = rec["market_data"]["metrics"]
    out = [f"# {rec['ticker']}: {rec['name']}", ""]
    if rec["is_synthetic"]:
        out += ["> **SYNTHETIC TEST DATA.** This company does not exist. Do not use for any decision.", ""]
    line = f"**{RATING_LABEL[d['rating']]}** at a ticket of {money(d['ticket'], ccy)}. {d['tripped']} of 3 kill-switches tripped."
    if d["overweight_blocked"]:
        line += " Overweight is blocked by rule." + (" The scores alone would have allowed it." if d["capped"] else "")
    out += [line, "", f"{rec['sector']}. Generated {generated}. Source: {L['source']}.", "", "## Scores", "",
            "| Measure | Result |", "|---|---|",
            f"| Forensic quality | {_score(rec['forensic']['score'])} / 100 |",
            f"| Market and execution integrity | {_score(d['market_score'])} / 100 |",
            f"| Composite | {_score(d['composite'])} / 100 |",
            f"| Data completeness | {_pct(rec['forensic']['completeness'])} |",
            "", "## Kill-switches", "", "| Switch | State | Reason |", "|---|---|---|"]
    for k in (*rec["kill_switches_fixed"], d["liquidity"]):
        out.append(f"| {k['id']} | {STATE_LABEL[k['state']]} | {' '.join(k['reasons']) or 'No trigger met.'} |")
    if rec["governance_warnings"]:
        out += ["", "Governance warnings:", ""] + [f"- {w}" for w in rec["governance_warnings"]]
    out += ["", "## Accounting tests", "", "| Test | Result | Finding |", "|---|---|---|"]
    for c in rec["forensic"]["checks"]:
        out.append(f"| {c['label']} | {c['status'].replace('_', ' ')} | {c['detail']} |")
    out += ["", "## Liquidity", ""]
    if rec["market_data"]["ok"]:
        out += [f"ADTV_20D is {money(m['adtv_20d'], ccy)}. Before the latest 20 days the median day traded {money(m['adtv_baseline'], ccy)}. "
                f"Trend: {m['regime'] or 'history too short'}. Extension: {'n/a' if m['extension_atr'] is None else format(m['extension_atr'], '+.1f')} ATR.", "",
                "| Ticket | Share of ADTV | Share of earlier ADTV | Days to exit | Est. cost | Liquidity switch |", "|---|---|---|---|---|---|"]
        for t in rec["tickets"]:
            days = "n/a" if t["days"] is None else f"{t['days']:.1f}"
            state = "Slippage warning" if t["slippage_warning"] and t["liquidity"]["state"] == "clear" else STATE_LABEL[t["liquidity"]["state"]]
            out.append(f"| {money(t['ticket'], ccy)} | {_pct(t['participation'], 1)} | {_pct(t['participation_stressed'], 1)} | {days} | {_pct(t['cost'], 2)} | {state} |")
        if rec["market_data"]["pump_signals"]:
            out += ["", "Spike signals:", ""] + [f"- {s}" for s in rec["market_data"]["pump_signals"]]
    else:
        out.append(rec["market_data"]["reason"])
    out += ["", "## Valuation range", ""]
    if v["scenarios"]:
        out += [f"Method: {v['method']}. This is a rough range, not a forecast.", "",
                "| Case | Value per share | Against price |", "|---|---|---|"]
        out += [f"| {k.capitalize()} | {money(s['value'], ccy)} | {s['upside']:+.0%} |" for k, s in v["scenarios"].items()]
        out += [""] + [f"- {k}: {(_pct(a, 1) if a < 1 else f'{a:g}x') if isinstance(a, float) else a}" for k, a in v["assumptions"].items()]
        out += [f"- {n}" for n in v["notes"]]
    else:
        out.append(f"No range: {v['reason']}")
    out += ["", "## Data trail", ""]
    out.append(f"- Latest period: {L['latest_period'] or 'none'}")
    out.append(f"- Missing inputs: {', '.join(L['gaps']) or 'none'}")
    out += [f"- {n}" for n in L["notes"]]
    for o in L["overrides"]:
        out.append(f"- Override {o['period']} {o['field']}: {'none' if o['old'] is None else format(o['old'], ',.6g')} to {o['new']:,.6g}. {o['source']} ({o['reviewed_by']}, {o['reviewed_on']})")
    out += ["", "Rule-based screen for research. Not investment advice.", ""]
    return "\n".join(out)


# --------------------------------------------------------------------------- files

def _dump(path: Path, obj) -> None:
    # allow_nan=False: a NaN would be invalid JSON and break the page in every browser.
    path.write_text(json.dumps(obj, allow_nan=False, separators=(",", ":"), default=str), encoding="utf-8")


CSV_COLUMNS = ["ticker", "name", "sector", "is_synthetic", "stale", "period", "cash_flow_period", "rating", "composite", "forensic_score", "market_score", "completeness",
               "kill_switches", "ks_cash", "ks_governance", "ks_liquidity", "last_price", "currency", "adtv_20d", "ticket",
               "participation", "days", "cost", "bear", "base", "bull"]


def export(records: list[dict], failures: list[dict], markets: dict, thresholds: dict, out: Path, now: datetime | None = None,
           coverage: dict | None = None) -> None:
    """Build in a side folder, then swap, so a crash never leaves half a site."""
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    tmp = out.parent / (out.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "tickers").mkdir(parents=True)
    (tmp / "memos").mkdir()
    for r in records:
        _dump(tmp / "tickers" / f"{r['ticker']}.json", r)
        (tmp / "memos" / f"{r['ticker']}.md").write_text(memo(r, now.strftime("%d %b %Y %H:%M UTC")), encoding="utf-8")
    used = {r["market"] for r in records}
    _dump(tmp / "universe.json", {
        "generated_at": stamp, "is_synthetic": any(r["is_synthetic"] for r in records),
        "config": {"market": thresholds["market"], "rating": thresholds["rating"], "forensic": thresholds["forensic"]},
        "markets": {k: v for k, v in markets.items() if k in used},
        "fx_price_per_usd": {r["market"]: r["fx_price_per_usd"] for r in records if r["fx_price_per_usd"]},
        "session": max((r["market_data"]["metrics"].get("last_date") or "" for r in records), default=""),
        "coverage": coverage or {"companies": len(records), "with_statements": sum(bool(r["forensic"]["series"]) for r in records)},
        "rows": [_row(r) for r in records], "failures": failures,
    })
    with open(tmp / "universe.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, CSV_COLUMNS)
        w.writeheader()
        for r in records:
            d, s = r["default"], r["valuation"]["scenarios"] or {}
            w.writerow({
                "ticker": r["ticker"], "name": r["name"], "sector": r["sector"], "is_synthetic": r["is_synthetic"], "stale": r["stale"],
                "period": (r["period"] or {}).get("label"), "cash_flow_period": (r["period"] or {}).get("cash_label"),
                "rating": d["rating"], "composite": d["composite"], "forensic_score": r["forensic"]["score"], "market_score": d["market_score"],
                "completeness": r["forensic"]["completeness"], "kill_switches": d["tripped"],
                "ks_cash": r["kill_switches_fixed"][0]["state"], "ks_governance": r["kill_switches_fixed"][1]["state"],
                "ks_liquidity": d["liquidity"]["state"], "last_price": r["market_data"]["metrics"].get("last_price"), "currency": r["currency"],
                "adtv_20d": r["market_data"]["metrics"].get("adtv_20d"), "ticket": d["ticket"], "participation": d["participation"],
                "days": d["days"], "cost": d["cost"], **{k: s.get(k, {}).get("value") for k in ("bear", "base", "bull")},
            })
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)
