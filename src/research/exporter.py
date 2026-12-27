"""Write the static files the dashboard reads: JSON, CSV and Markdown memos."""
from __future__ import annotations

import csv
import json
import re
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

from .connectors import summary_statement
from .forensics import basic_checks, cross_check, nama, run_forensics
from .microstructure import run_microstructure
from .schema import RATIO_FIELDS, KillSwitch, Snapshot, SwitchState
from .scoring import (
    SKENARIO, evaluate_ticket, forensic_score, freshness_notes, ks_cash, ks_governance, market_static, valuation,
)

SEKTOR = {
    "Banks": "Bank", "Financial Services": "Keuangan", "Basic Materials": "Bahan baku", "Consumer Cyclical": "Konsumer non-primer", "Consumer Defensive": "Konsumer primer",
    "Energy": "Energi", "Healthcare": "Kesehatan", "Industrials": "Industri", "Real Estate": "Properti", "Technology": "Teknologi",
    "Communication Services": "Komunikasi", "Utilities": "Utilitas", "Telecom Towers": "Menara telekomunikasi", "Infrastructure": "Infrastruktur",
    "Not classified": "Belum diklasifikasi",
}
SWITCH_LABEL = {"KS_CASH_DIVERGENCE": "Arus kas", "KS_GOVERNANCE_OVERRIDE": "Tata kelola", "KS_LIQUIDITY_TRAP": "Likuiditas"}
STATE_LABEL = {"tripped": "Menyala", "clear": "Aman", "not_assessed": "Belum dinilai"}
RATING_LABEL = {"OVERWEIGHT": "Menarik", "NEUTRAL": "Netral", "UNDERWEIGHT": "Kurang menarik", "NOT RATED": "Belum dinilai"}
CHECK_LABEL = {"pass": "Baik", "warn": "Waspada", "fail": "Buruk", "missing": "Data kosong", "not_applicable": "Tidak dipakai"}


def _comma(x):
    """1.5x reads as 1,5x in Indonesian. Applied to finished sentences only, never to numbers in the data."""
    if isinstance(x, str):
        return re.sub(r"(?<=\d)\.(?=\d)", ",", x)
    if isinstance(x, list):
        return [_comma(v) for v in x]
    return x


def grade(tier: str, completeness: float, checked: int, mismatch: list[str], period: dict | None, model: str) -> dict:
    """How far to trust the figures, in words the page can show."""
    if tier == "none":
        return {"level": "rendah", "why": "Data keuangan terbaru tidak tersedia."}
    if mismatch:
        return {"level": "rendah", "why": f"Angka {', '.join(mismatch)} berbeda lebih dari 25% antara laporan kuartalan dan ringkasan Yahoo. " + ("Bisa karena untung atau rugi yang cuma sekali. " if "laba" in mismatch else "") + "Periksa laporan aslinya."}
    if tier == "basic":
        return {"level": "sedang", "why": "Hanya sebagian data tersedia, jadi yang diuji cuma hal dasar."}
    if completeness < 0.75:
        return {"level": "sedang", "why": f"{completeness:.0%} data yang dibutuhkan tersedia."}
    if model == "corporate" and not period["cash_current"]:
        return {"level": "sedang", "why": f"Laba sudah terbaru, tetapi arus kasnya masih {period['cash_label']}."}
    if checked < 2:
        return {"level": "sedang", "why": "Data lengkap, tetapi tidak ada angka pembanding untuk dicek silang."}
    return {"level": "tinggi", "why": f"Data lengkap dan terbaru. {checked} angka utama cocok saat dicek silang."}


def analyse(snap: Snapshot, market: dict, thresholds: dict, val_cfg: dict, today: date) -> dict:
    """One company in, one JSON-ready record out."""
    if snap.summary:
        # Some companies have statements that hold nothing but revenue. They would hide the summary.
        core = {"net_income", "net_income_parent", "cfo", "total_assets", "equity_parent", *RATIO_FIELDS}
        snap.statements = [s for s in snap.statements if core & {k for k, v in s.values.items() if v is not None}]
        snap.statements = [*snap.statements, summary_statement(snap.summary, snap.shares_outstanding)]
    f = run_forensics(snap, thresholds)
    m = run_microstructure(snap.prices, market, thresholds["market"])
    fs = forensic_score(f.checks, thresholds["forensic"])
    gaps = {x for c in f.checks for x in c.missing}  # of the full test set, even when the short one is used
    period = _period(f, today, thresholds["freshness"]["current_days"])
    newest = f.periods[-1].s if f.periods else None
    from_summary = newest is not None and any("ringkasan" in v for v in newest.lineage.values())
    current = snap.is_synthetic or bool(period and period["current"])
    tier = "none" if not current or newest is None else "full" if fs["score"] is not None and not from_summary else "basic"
    if tier == "basic":
        w = thresholds["forensic"]["weights_basic"]
        kept = [c for c in f.checks if c.score is not None and c.id in ("bank_asset_quality", "bank_funding", "bank_capital") and not c.missing]
        short = [c for c in basic_checks(newest, None, snap.model, w) if not (c.id == "basic_debt" and any(k.id == "bank_capital" for k in kept))]
        f.checks = short + kept
        fs = forensic_score(f.checks, thresholds["forensic"])
    if tier == "none" or fs["score"] is None:
        tier, fs["score"] = "none", None  # a rating describes today, so old accounts do not get one
    checked, mismatch = cross_check(snap, f.periods)
    trust = grade(tier, fs["completeness"], checked, mismatch, period, snap.model)
    limited = tier == "basic" or bool(mismatch)
    cash = ks_cash(f, snap.model, thresholds["forensic"]["cash_conversion_floor"])
    gov, gov_warnings = ks_governance(snap, thresholds["governance"], market["free_float_min_pct"])
    fixed: list[KillSwitch] = [cash, gov]
    price = m.metrics.get("last_price")
    val = valuation(snap, f, price, val_cfg, cash.state == SwitchState.TRIPPED)
    upside = val["scenarios"]["base"]["upside"] if val["scenarios"] and not val["fallback"] else None
    static = market_static(m, thresholds["market"]) if m.ok else None
    tickets = [evaluate_ticket(t, m, static, fs["score"], upside, fixed, thresholds, limited)
               for t in market["standard_tickets"]]
    default = evaluate_ticket(market["default_ticket"], m, static, fs["score"], upside, fixed, thresholds, limited)
    for t in (*tickets, default):
        t["liquidity"]["reasons"] = _comma(t["liquidity"]["reasons"])
    checks = [c.model_dump(mode="json") for c in f.checks]
    for c in checks:
        c["detail"] = _comma(c["detail"])
    switches = [k.model_dump(mode="json") for k in fixed]
    for k in switches:
        k["reasons"] = _comma(k["reasons"])
    val = {**val, **{k: _comma(val[k]) for k in ("reason", "notes")}}
    return {
        "ticker": snap.ticker, "name": snap.name, "market": snap.market, "sector": snap.sector, "sector_label": SEKTOR.get(snap.sector, snap.sector), "model": snap.model,
        "is_synthetic": snap.is_synthetic, "stale": snap.stale,
        "currency": snap.price_currency, "statement_currency": snap.statement_currency,
        "fx_statement_to_price": snap.fx_statement_to_price, "fx_price_per_usd": snap.fx_price_per_usd,
        "tier": tier, "trust": _comma(trust["why"]) and {**trust, "why": _comma(trust["why"])},
        "forensic": {**fs, "limited": limited, "checks": checks, "series": f.series},
        "market_data": {"ok": m.ok, "reason": m.reason, "metrics": m.metrics, "static": static,
                        "pump_signals": _comma(m.pump_signals), "is_pump": m.is_pump},
        "kill_switches_fixed": switches,
        "governance_warnings": _comma(gov_warnings), "concentration_pct": snap.concentration_pct,
        "governance": snap.governance.model_dump(mode="json") if snap.governance else None,
        "valuation": val, "tickets": tickets, "default": default,
        "lineage": {
            "source": snap.source, "fetched_at": snap.fetched_at,
            "overrides": [o.model_dump(mode="json") for o in snap.override_log],
            "fields": newest.lineage if newest else {},
            "latest_period": newest.label if newest else None,
            "gaps": sorted({nama(x) for x in gaps}),
            "notes": _comma(freshness_notes(snap, f, m, today, thresholds["freshness"])),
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
        **{k: rec[k] for k in ("ticker", "name", "market", "stale", "is_synthetic")}, "sector": rec["sector_label"],
        "forensic": {k: rec["forensic"][k] for k in ("score", "completeness", "limited")},
        "trust": rec["trust"]["level"],
        "market_data": {"ok": md["ok"], "is_pump": md["is_pump"], "metrics": {k: md["metrics"].get(k) for k in ROW_METRICS} if md["ok"] else {},
                        "static": st and {k: st[k] for k in ("points", "weight", "cap")}},
        "kill_switches_fixed": [{"id": k["id"], "state": k["state"]} for k in rec["kill_switches_fixed"]],
        "valuation": {"fallback": rec["valuation"]["fallback"], "scenarios": sc and {"base": {"upside": sc["base"]["upside"]}}},
        "listed": rec["concentration_pct"] is not None, "period": rec["period"],
    })


# --------------------------------------------------------------------------- memo

def _num(x: float, spec: str) -> str:
    """Format with Indonesian separators: 1.234,5"""
    return format(x, spec).translate(str.maketrans(",.", ".,"))


def _pct(x, n=0):
    return "-" if x is None else _num(100 * x, f",.{n}f") + "%"


def _score(x):
    return "-" if x is None else f"{x:.0f}"


def money(x, ccy):
    if x is None:
        return "-"
    sym = {"IDR": "Rp", "USD": "US$"}.get(ccy, ccy + " ")
    for lim, suf in ((1e12, " triliun"), (1e9, " miliar"), (1e6, " juta")):
        if abs(x) >= lim:
            return f"{sym}{_num(x / lim, ',.4g')}{suf}"
    return f"{sym}{_num(x, ',.0f' if abs(x) >= 10 else ',.2f')}"


def memo(rec: dict, generated: str) -> str:
    d, v, ccy, L = rec["default"], rec["valuation"], rec["currency"], rec["lineage"]
    m = rec["market_data"]["metrics"]
    out = [f"# {rec['ticker']}: {rec['name']}", ""]
    if rec["is_synthetic"]:
        out += ["> **DATA UJI SINTETIS.** Perusahaan ini tidak ada. Jangan dipakai untuk keputusan apa pun.", ""]
    line = f"**{RATING_LABEL[d['rating']]}** untuk nilai jual {money(d['ticket'], ccy)}. {d['tripped']} dari 3 sakelar menyala."
    if d["capped"]:
        line += " Skornya cukup untuk Menarik, tetapi ditahan karena " + ("dua sakelar atau lebih menyala." if d["overweight_blocked"] else "datanya terbatas.")
    out += [line, "", f"{rec['sector_label']}. Dibuat {generated}. Sumber: {L['source']}. Angka: {L['latest_period'] or 'tidak ada'}.", "",
            "## Skor", "", "| Ukuran | Hasil |", "|---|---|",
            f"| Mutu laporan keuangan | {_score(rec['forensic']['score'])} / 100 |",
            f"| Mudah diperdagangkan | {_score(d['market_score'])} / 100 |",
            f"| Gabungan | {_score(d['composite'])} / 100 |",
            f"| Keyakinan data | {rec['trust']['level'].capitalize()}. {rec['trust']['why']} |",
            "", "## Sakelar bahaya", "", "| Sakelar | Status | Alasan |", "|---|---|---|"]
    for k in (*rec["kill_switches_fixed"], d["liquidity"]):
        out.append(f"| {SWITCH_LABEL[k['id']]} | {STATE_LABEL[k['state']]} | {' '.join(k['reasons']) or 'Tidak ada pemicu.'} |")
    if rec["governance_warnings"]:
        out += ["", "Catatan tata kelola:", ""] + [f"- {w}" for w in rec["governance_warnings"]]
    out += ["", "## Uji laporan keuangan", "", "| Uji | Hasil | Temuan |", "|---|---|---|"]
    for c in rec["forensic"]["checks"]:
        out.append(f"| {c['label']} | {CHECK_LABEL[c['status']]} | {c['detail']} |")
    out += ["", "## Likuiditas", ""]
    if rec["market_data"]["ok"]:
        out += [f"Transaksi rata-rata 20 hari: {money(m['adtv_20d'], ccy)} sehari. Sebelumnya, median {money(m['adtv_baseline'], ccy)}.", "",
                "| Nilai jual | Porsi transaksi sehari | Lama jual | Perkiraan biaya | Sakelar |", "|---|---|---|---|---|"]
        for t in rec["tickets"]:
            days = "-" if t["days"] is None else "kurang dari sehari" if t["days"] < 1 else f"{_num(t['days'], ',.0f')} hari bursa"
            state = "Harga bisa terdorong" if t["slippage_warning"] and t["liquidity"]["state"] == "clear" else STATE_LABEL[t["liquidity"]["state"]]
            out.append(f"| {money(t['ticket'], ccy)} | {_pct(t['participation'], 1)} | {days} | {_pct(t['cost'], 2)} | {state} |")
        if rec["market_data"]["pump_signals"]:
            out += ["", "Tanda lonjakan:", ""] + [f"- {s}" for s in rec["market_data"]["pump_signals"]]
    else:
        out.append(rec["market_data"]["reason"])
    out += ["", "## Kisaran nilai", ""]
    if v["scenarios"]:
        out += [f"Cara hitung: {v['method']}. Ini kisaran kasar, bukan target harga." + (" Cara cadangan tidak memengaruhi rating." if v["fallback"] else ""), "",
                "| Skenario | Nilai per saham | Dibanding harga |", "|---|---|---|"]
        out += [f"| {SKENARIO[k].capitalize()} | {money(s['value'], ccy)} | {'+' if s['upside'] > 0 else ''}{_pct(s['upside'])} |" for k, s in v["scenarios"].items()]
        out += [""] + [f"- {k}: {(_pct(a, 1) if a < 1 and 'P/B' not in k else _num(a, 'g') + 'x') if isinstance(a, float) else a}" for k, a in v["assumptions"].items()]
        out += [f"- {n}" for n in v["notes"]]
    else:
        out.append(f"Tidak dihitung: {v['reason']}")
    out += ["", "## Asal data", ""]
    out.append(f"- Data yang tidak ditemukan: {', '.join(L['gaps']) or 'tidak ada'}")
    out += [f"- {n}" for n in L["notes"]]
    for o in L["overrides"]:
        show = (lambda x: _pct(x, 2)) if o["field"] in RATIO_FIELDS else (lambda x: _num(x, ",.6g"))
        out.append(f"- {o['period']} {nama(o['field'])}: {'kosong' if o['old'] is None else show(o['old'])} menjadi {show(o['new'])}. {o['source']} ({o['reviewed_by']}, {o['reviewed_on']})")
    out += ["", "Disusun otomatis dari aturan tetap. Bukan nasihat investasi.", ""]
    return "\n".join(out)


# --------------------------------------------------------------------------- files

def _dump(path: Path, obj) -> None:
    # allow_nan=False: a NaN would be invalid JSON and break the page in every browser.
    path.write_text(json.dumps(obj, allow_nan=False, separators=(",", ":"), default=str), encoding="utf-8")


CSV_COLUMNS = ["ticker", "name", "sector", "is_synthetic", "stale", "period", "cash_flow_period", "tier", "trust", "rating", "composite", "forensic_score", "market_score", "completeness",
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
        (tmp / "memos" / f"{r['ticker']}.md").write_text(memo(r, now.strftime("%Y-%m-%d %H:%M UTC")), encoding="utf-8")
    used = {r["market"] for r in records}
    _dump(tmp / "universe.json", {
        "generated_at": stamp, "is_synthetic": any(r["is_synthetic"] for r in records),
        "config": {"market": thresholds["market"], "rating": thresholds["rating"], "forensic": thresholds["forensic"]},
        "markets": {k: v for k, v in markets.items() if k in used},
        "fx_price_per_usd": {r["market"]: r["fx_price_per_usd"] for r in records if r["fx_price_per_usd"]},
        "session": max((r["market_data"]["metrics"].get("last_date") or "" for r in records), default=""),
        "coverage": coverage or {"companies": len(records), "with_statements": sum(bool(r["period"]) for r in records), "usable": sum(r["tier"] != "none" for r in records)},
        "rows": [_row(r) for r in records], "failures": failures,
    })
    with open(tmp / "universe.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, CSV_COLUMNS)
        w.writeheader()
        for r in records:
            d, s = r["default"], r["valuation"]["scenarios"] or {}
            w.writerow({
                "ticker": r["ticker"], "name": r["name"], "sector": r["sector"], "is_synthetic": r["is_synthetic"], "stale": r["stale"],
                "tier": r["tier"], "trust": r["trust"]["level"], "period": (r["period"] or {}).get("label"), "cash_flow_period": (r["period"] or {}).get("cash_label"),
                "rating": d["rating"], "composite": d["composite"], "forensic_score": r["forensic"]["score"], "market_score": d["market_score"],
                "completeness": r["forensic"]["completeness"], "kill_switches": d["tripped"],
                "ks_cash": r["kill_switches_fixed"][0]["state"], "ks_governance": r["kill_switches_fixed"][1]["state"],
                "ks_liquidity": d["liquidity"]["state"], "last_price": r["market_data"]["metrics"].get("last_price"), "currency": r["currency"],
                "adtv_20d": r["market_data"]["metrics"].get("adtv_20d"), "ticket": d["ticket"], "participation": d["participation"],
                "days": d["days"], "cost": d["cost"], **{k: s.get(k, {}).get("value") for k in ("bear", "base", "bull")},
            })
    shutil.rmtree(out, ignore_errors=True)
    tmp.rename(out)
