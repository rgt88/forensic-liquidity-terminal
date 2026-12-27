"""Scores, kill-switches, valuation ranges and the rating rule."""
from __future__ import annotations

from statistics import quantiles
from typing import Optional

from .forensics import ForensicResult, div, interp
from .microstructure import MarketResult, ticket_impact
from .schema import Basis, Check, KillSwitch, Snapshot, Status, SwitchState

SKENARIO = {"bear": "pesimis", "base": "wajar", "bull": "optimis"}
T, C, N = SwitchState.TRIPPED, SwitchState.CLEAR, SwitchState.NOT_ASSESSED


# --------------------------------------------------------------------------- forensic score

def forensic_score(checks: list[Check], cfg: dict) -> dict:
    live = [c for c in checks if c.status != Status.NA and c.weight > 0]
    total = sum(c.weight for c in live)
    completeness = sum(c.weight * c.coverage for c in live) / total if total else 0.0
    scored = [c for c in live if c.score is not None]
    raw = 100 * sum(c.weight * c.score for c in scored) / sum(c.weight for c in scored) if scored else None
    if raw is None or completeness < cfg["min_completeness"]:
        return {"score": None, "raw": raw, "completeness": completeness}
    return {"score": raw * (1 - cfg["missing_penalty"] * (1 - completeness)), "raw": raw, "completeness": completeness}


# --------------------------------------------------------------------------- market score

def market_static(m: MarketResult, cfg: dict) -> dict:
    """Everything that does not depend on the ticket, so the browser only adds the ticket part."""
    w, x = cfg["weights"], m.metrics
    parts = {"continuity": interp(x["dead_day_share"], cfg["continuity_curve"])}
    if x["adtv_ratio"] is not None:
        parts["stability"] = interp(x["adtv_ratio"], cfg["stability_curve"])
    if x["extension_atr"] is not None:
        parts["extension"] = interp(abs(x["extension_atr"]), cfg["extension_curve"])
    if x["regime"] is not None:
        parts["regime"] = cfg["regime_scores"][x["regime"]]
    return {"points": sum(w[k] * s for k, s in parts.items()), "weight": sum(w[k] for k in parts),
            "parts": parts, "cap": cfg["pump"]["score_cap"] if m.is_pump else 100}


def market_score(static: dict, impact: dict, cfg: dict) -> Optional[float]:
    if impact["participation"] is None:
        return None
    w = cfg["weights"]["ticket"]
    s = interp(impact["participation"], cfg["ticket_curve"])
    return min(static["cap"], 100 * (static["points"] + w * s) / (static["weight"] + w))


# --------------------------------------------------------------------------- kill-switches

def ks_cash(f: ForensicResult, model: str, floor: float) -> KillSwitch:
    id_ = "KS_CASH_DIVERGENCE"
    if model != "corporate":
        return KillSwitch(id=id_, state=N, reasons=["Tidak berlaku untuk bank dan perusahaan keuangan."])
    if f.cash_divergence_periods:
        return KillSwitch(id=id_, state=T, reasons=[f"Kas operasi di bawah {floor:.1f}x laba pada {', '.join(f.cash_divergence_periods)}. Laba belum menjadi uang tunai."])
    if not f.cash_divergence_assessed:
        return KillSwitch(id=id_, state=N, reasons=["Perlu dua periode untung, termasuk yang terbaru, yang arus kasnya lengkap."])
    return KillSwitch(id=id_, state=C)


def ks_governance(snap: Snapshot, cfg: dict, free_float_min: Optional[float]) -> tuple[KillSwitch, list[str]]:
    id_, g = "KS_GOVERNANCE_OVERRIDE", snap.governance
    listed = [] if snap.concentration_pct is None else [
        f"Masuk daftar kepemilikan terkonsentrasi BEI: pemegang teratas menguasai {snap.concentration_pct:.1f}%."]
    if g is None:
        return KillSwitch(id=id_, state=N, reasons=["Belum ada yang meninjau tata kelola emiten ini."]), listed
    kill, warn = [], listed
    if g.force_kill_switch:
        kill.append(f"Ditandai manual: {g.force_reason}")
    if g.auditor_opinion in ("qualified", "adverse", "disclaimer"):
        kill.append(f"Opini auditor: {g.auditor_opinion}.")
    elif g.auditor_opinion == "emphasis_going_concern":
        warn.append("Auditor meragukan kelangsungan usaha.")
    if g.auditor_changed and not g.auditor_change_explained:
        warn.append("Auditor berganti tanpa alasan yang dijelaskan.")
    for value, w, k, text in (
        (g.controller_pledge_pct, cfg["pledge_warn_pct"], cfg["pledge_kill_pct"], "saham pengendali digadaikan"),
        (g.related_party_receivables_pct, cfg["related_party_receivables_warn_pct"], cfg["related_party_receivables_kill_pct"],
         "piutang berasal dari pihak berelasi"),
    ):
        if value is not None and value > w:
            (kill if value > k else warn).append(f"{value:.0f}% {text}.")
    if g.free_float_pct is not None:
        if g.free_float_pct < cfg["free_float_kill_pct"]:
            kill.append(f"Free float hanya {g.free_float_pct:.1f}%.")
        elif free_float_min and g.free_float_pct < free_float_min:
            warn.append(f"Free float {g.free_float_pct:.1f}%, di bawah minimum BEI {free_float_min:.0f}%.")
    for flag in g.exchange_flags:
        text = flag.replace("_", " ").lower() if flag != "UMA" else "UMA (aktivitas pasar tidak biasa)"
        (kill if flag in ("SUSPENDED", "SPECIAL_MONITORING_BOARD") else warn).append(f"Tanda dari bursa: {text}.")
    return KillSwitch(id=id_, state=T if kill else C, reasons=kill), warn


def ks_liquidity(m: MarketResult, impact: Optional[dict], cfg: dict) -> KillSwitch:
    """Trips above 25% of ADTV_20D. A pump pattern is judged on the traded value that came before it."""
    id_, limit = "KS_LIQUIDITY_TRAP", cfg["participation_kill"]
    if not m.ok or impact is None:
        return KillSwitch(id=id_, state=N, reasons=[m.reason or "Tidak ada data transaksi."])
    if impact["participation"] is None:
        return KillSwitch(id=id_, state=T, reasons=["Tidak ada transaksi dalam 20 hari terakhir."])
    reasons = []
    if impact["participation"] > limit:
        reasons.append(f"Nilai jual Anda {impact['participation']:.0%} dari transaksi sehari (batas {limit:.0%}).")
    s = impact["participation_stressed"]
    if m.is_pump and (s is None or s > limit):
        reasons.append("Lonjakan tidak wajar: " + ("hampir tidak ada transaksi sebelumnya." if s is None else f"nilai jual Anda {s:.1f}x transaksi sehari sebelum lonjakan."))
    return KillSwitch(id=id_, state=T if reasons else C, reasons=reasons)


# --------------------------------------------------------------------------- valuation

def with_peer_multiples(cfg: dict, records: list[dict]) -> dict:
    """Replace the typed-in EV/EBITDA table by each sector's own quartiles: bear = 25th, base = median, bull = 75th."""
    c = cfg["corporate"]
    if not c["use_peer_multiples"]:
        return cfg
    lo, hi = c["peer_range"]
    seen: dict[str, list[float]] = {"default": []}
    books: dict[str, list[float]] = {"default": []}
    for r in records:
        x = r["valuation"]["implied"].get("ev_ebitda")
        turnover, rate = r["market_data"]["metrics"].get("adtv_20d") or 0, r["fx_price_per_usd"]
        if rate and turnover / rate < c["peer_min_adtv_usd"]:
            continue  # the price of a stock nobody trades says nothing about what the market pays
        pb = r["valuation"]["implied"].get("pb")
        if pb is not None and 0.05 < pb < 30:
            books.setdefault(r["sector"], []).append(pb)
            books["default"].append(pb)
        if x is not None and lo < x < hi:
            seen.setdefault(r["sector"], []).append(x)
            seen["default"].append(x)
    table, counts = dict(c["multiples"]), {}
    for sector, xs in seen.items():
        if len(xs) >= c["min_peers"]:
            q = quantiles(xs, n=4, method="inclusive")
            table[sector], counts[sector] = dict(zip(("bear", "base", "bull"), (round(v, 1) for v in q))), len(xs)
    if "default" in counts:  # a sector with too few peers uses the whole market, not a typed-in guess
        table = {k: v for k, v in table.items() if k in counts}
    pbs = {k: {**dict(zip(SKENARIO, (round(v, 2) for v in quantiles(xs, n=4, method="inclusive")))), "n": len(xs)}
           for k, xs in books.items() if len(xs) >= c["min_peers"]}
    return {**cfg, "corporate": {**c, "multiples": table, "peer_counts": counts}, "peer_pb": pbs}


def valuation(snap: Snapshot, f: ForensicResult, price: Optional[float], cfg: dict, cash_tripped: bool) -> dict:
    """The main method, or P/B of similar companies where it cannot be used. The stand-in is marked `fallback`
    and never earns or costs a rating: it says how the market prices the sector, not what this company is worth."""
    v = _valuation(snap, f, price, cfg, cash_tripped)
    v["fallback"] = False
    pb, table = v["implied"].get("pb"), cfg.get("peer_pb") or {}
    if v["scenarios"] or not pb or not price or not table:
        return v
    own = snap.sector in table
    q = table[snap.sector if own else "default"]
    out = {k: q[k] / pb * price for k in SKENARIO}
    if out["base"] > 4 * price:
        return v
    return {**v, "fallback": True, "method": "P/B emiten sejenis (cara cadangan)", "notes": [v["reason"]],
            "assumptions": {**{f"P/B {n}": q[k] for k, n in SKENARIO.items()},
                            "Pembanding": f"{q['n']} emiten {'sesektor' if own else 'BEI lintas sektor'} yang cukup likuid"},
            "scenarios": {k: {"value": x, "upside": x / price - 1} for k, x in out.items()}}


def _valuation(snap: Snapshot, f: ForensicResult, price: Optional[float], cfg: dict, cash_tripped: bool) -> dict:
    """Bear / base / bull value per share from the assumptions in config/valuation.json."""
    def no(reason):
        return {"method": None, "reason": reason, "scenarios": None, "assumptions": {}, "implied": {}, "notes": []}

    fx, ccy = snap.fx_statement_to_price, snap.statement_currency
    if not f.periods:
        return no("Tidak ada laporan keuangan.")
    if price is None:
        return no("Tidak ada harga.")
    if fx is None:
        return no(f"Kurs {ccy} ke {snap.price_currency} tidak ada.")
    s = f.periods[-1].s
    if s.get("equity_parent") is None:  # the newest quarter can lack its balance sheet
        s = next((p.s for p in reversed(f.periods) if p.s.get("equity_parent") is not None), s)
    shares = snap.shares_outstanding or s.get("shares_outstanding")
    if not shares:
        return no("Jumlah saham tidak ditemukan.")
    equity, ni = s.get("equity_parent"), s.get("net_income_parent")
    ni = s.get("net_income") if ni is None else ni
    cap = price * shares
    pb = div(cap, equity * fx) if equity and equity > 0 else None
    implied = {"market_cap": cap, "pb": pb, "pe": div(cap, ni * fx) if ni and ni > 0 else None}
    if pb is not None and pb < 0.05:
        return no(f"P/B {pb:.3f}x tidak masuk akal, kemungkinan datanya salah.")
    notes = []

    if snap.model != "corporate":
        c = cfg["bank"]
        if not equity or equity <= 0 or ni is None:
            return no("Data modal atau laba tidak ada.")
        if ccy not in c["cost_of_equity"]:
            return no(f"Biaya modal untuk {ccy} belum diatur.")
        coe, g = c["cost_of_equity"][ccy], c["growth"][ccy]
        # Banks are valued on today's return. Other financials book market gains, so one year can be luck: average three.
        years = [(p.s.get("net_income_parent") if p.s.get("net_income_parent") is not None else p.s.get("net_income"), p.avg("equity_parent")) for p in f.periods[-1 if snap.model == "bank" else -3:]]
        years = [n / e for n, e in years if n is not None and e and e > 0]
        if not years:
            return no("Data modal atau laba tidak ada.")
        roe = sum(years) / len(years)
        out = {}
        for k, sc in c["scenarios"].items():
            multiple = max(0.0, (roe * sc["roe_multiplier"] - g) / (coe + sc["coe_add"] - g))
            out[k] = multiple * equity * fx / shares
        implied["roe"] = roe
        if roe <= g:
            return {**no(f"ROE {roe:.1%} masih di bawah pertumbuhan jangka panjang {g:.1%}, jadi rumus utama tidak bisa dipakai."), "implied": implied}
        implied["roe_priced_in"] = g + pb * (coe - g)
        assumptions = {"ROE yang dipakai" if snap.model == "bank" else "Rata-rata ROE": roe, "Biaya modal": coe, "Pertumbuhan jangka panjang": g}
        method = "P/B wajar dari ROE dan biaya modal"
    else:
        c = cfg["corporate"]
        ov = snap.valuation_override
        kind = ov.method if ov else c["method"]
        multiples = ov.multiples if ov else c["multiples"].get(snap.sector, c["multiples"]["default"])
        metric_name = "ebitda" if kind == "ev_ebitda" else "revenue"
        p = next((q.s for q in reversed(f.periods) if q.s.get(metric_name) is not None), None)
        if p is None:
            return {**no("EBITDA tidak ditemukan." if metric_name == "ebitda" else "Pendapatan tidak ditemukan."), "implied": implied}
        metric = p.get(metric_name)
        if metric <= 0:
            return {**no("EBITDA negatif, jadi rumus utama tidak bisa dipakai."), "implied": implied}
        # Balance sheet: the newest one that has cash and debt.
        s = next((q.s for q in reversed(f.periods) if q.s.get("cash") is not None and any(q.s.get(x) is not None for x in ("total_debt", "short_term_debt", "long_term_debt"))), s)
        debt = [s.get(x) for x in ("short_term_debt", "current_lease", "long_term_debt", "long_term_lease")]
        gross = s.get("total_debt") if s.get("total_debt") is not None else sum(x or 0 for x in debt)
        if s.get("cash") is None or (s.get("total_debt") is None and debt[0] is None and debt[2] is None):
            return {**no("Data kas atau utang tidak ada."), "implied": implied}
        net_debt = gross - s.get("cash") - (s.get("short_term_investments") or 0)
        nci = s.get("minority_interest") or 0
        ev_now = cap / fx + net_debt + nci
        implied[f"ev_{metric_name}"] = ev_now / metric
        haircut = c["cash_divergence_haircut"] if cash_tripped else 0.0
        out = {}
        for k in ("bear", "base", "bull"):
            ev = metric * c["ebitda_multiplier"][k] * (1 - haircut) * multiples[k]
            out[k] = max(0.0, (ev - net_debt - nci) * fx / shares)
        if out["base"] == 0:
            return {**no("Utangnya lebih besar dari nilai usaha menurut kelipatan emiten sejenis, jadi rumus utama tidak bisa dipakai."), "implied": implied}
        if out["bear"] == 0:
            notes.append("Di skenario terburuk, utang melebihi nilai usahanya, jadi nilai sahamnya nol.")
        if haircut:
            notes.append(f"Laba usaha dipotong {haircut:.0%} karena sakelar arus kas menyala.")
        assumptions = {f"Kelipatan {n}": multiples[k] for k, n in SKENARIO.items()}
        counts = c.get("peer_counts") or {}
        own = snap.sector in counts
        assumptions["Pembanding"] = (f"diisi oleh {ov.reviewed_by}" if ov else "config/valuation.json" if not counts else
                                 f"{counts[snap.sector if own else 'default']} emiten {'sesektor' if own else 'BEI lintas sektor'} yang cukup likuid")
        method = ("EV/EBITDA" if kind == "ev_ebitda" else "EV/penjualan") + f" emiten sejenis, angka {p.label}"
    if out["base"] > 4 * price:
        return {**no(f"Hasil hitungan {out['base'] / price:.0f}x harga pasar. Itu lebih sering tanda data salah daripada saham murah, jadi tidak ditampilkan."), "implied": implied}
    if pb is not None and pb > 50:
        notes.append(f"P/B {pb:.1f}x sangat tinggi. Periksa lagi sebelum dipakai.")
    return {"method": method, "reason": None, "assumptions": assumptions, "implied": implied, "notes": notes,
            "scenarios": {k: {"value": v, "upside": v / price - 1} for k, v in out.items()}}


# --------------------------------------------------------------------------- rating

def rate(forensic: Optional[float], market: Optional[float], base_upside: Optional[float], tripped: int, cfg: dict, limited: bool = False) -> dict:
    """Mirrored in docs/assets/model.js. Two or more tripped switches block OVERWEIGHT, whatever the scores say.
    So does `limited`: thin or contradictory data can warn, but it cannot recommend."""
    blocked = tripped >= cfg["block_at_kill_switches"]
    if forensic is None or market is None:
        return {"rating": "NOT RATED", "composite": None, "overweight_blocked": blocked, "capped": False, "limited": limited}
    composite = cfg["forensic_weight"] * forensic + cfg["market_weight"] * market
    rating = "NEUTRAL"
    if composite < cfg["underweight_score"] or (base_upside is not None and base_upside <= cfg["underweight_downside"]):
        rating = "UNDERWEIGHT"
    elif composite >= cfg["overweight_score"] and base_upside is not None and base_upside >= cfg["overweight_upside"]:
        rating = "OVERWEIGHT"
    capped = (blocked or limited) and rating == "OVERWEIGHT"
    return {"rating": "NEUTRAL" if capped else rating, "composite": composite, "overweight_blocked": blocked, "capped": capped, "limited": limited}


def evaluate_ticket(ticket: float, m: MarketResult, static: Optional[dict], forensic: Optional[float], base_upside: Optional[float],
                    fixed: list[KillSwitch], cfg: dict, limited: bool = False) -> dict:
    impact = ticket_impact(ticket, m.metrics, cfg["market"]) if m.ok else None
    liq = ks_liquidity(m, impact, cfg["market"])
    score = market_score(static, impact, cfg["market"]) if impact else None
    tripped = sum(k.state == T for k in (*fixed, liq))
    return {**(impact or {"ticket": ticket, "participation": None, "participation_stressed": None, "days": None, "cost": None}),
            "market_score": score, "liquidity": liq.model_dump(mode="json"), "tripped": tripped,
            "slippage_warning": bool(impact and impact["participation"] is not None
                                     and impact["participation"] > cfg["market"]["participation_warn"]),
            **rate(forensic, score, base_upside, tripped, cfg["rating"], limited)}


def freshness_notes(snap: Snapshot, f: ForensicResult, m: MarketResult, today, cfg: dict) -> list[str]:
    notes = list(snap.notes)
    if m.ok:
        age = (today - snap.prices[-1].d).days
        if age > cfg["price_days"]:
            notes.append(f"Harga terakhir sudah {age} hari yang lalu.")
    if f.periods:
        age = (today - f.periods[-1].s.period_end).days
        if age > cfg["statement_days"]:
            notes.append(f"Laporan terakhir sudah {age} hari yang lalu.")
        if f.periods[-1].s.basis == Basis.ANNUAL and age > 200:
            notes.append("Kuartal tahun ini tidak lengkap di Yahoo, jadi yang dipakai laporan setahun penuh terakhir.")
    if snap.fx_price_per_usd is None:
        notes.append("Kurs dolar tidak ada.")
    return notes
