"""Rebuild the company list and seed data from two sibling projects.

    git clone --depth 1 -b gh-pages https://github.com/rgt88/idx-lite /tmp/idx
    git clone --depth 1 https://github.com/rgt88/nilai-wajar /tmp/nilai
    python tools/import_idx_lite.py /tmp/idx/data /tmp/nilai [--seed]

Writes config/universe.json (every stock in the latest IDX stock summary), data/concentration.json, and bank NPL overrides.
With --seed it also writes data/prices and data/statements, but never over a file that already exists.
Run it without --seed when companies list or delist.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from research.connectors import save_company  # noqa: E402
from research.schema import CompanyFile, Statement  # noqa: E402

NOT_ISSUERS = {"GOTOM"}  # GoTo's multiple-voting shares, not a separate company
CURATED = {"MTEL": "Telecom Towers", "TOWR": "Telecom Towers", "TBIG": "Telecom Towers", "CENT": "Telecom Towers", "CDIA": "Infrastructure"}
FIELDS = {"revenue": "revenue", "cost_of_revenue": "cost", "ebitda": "ebitda", "ebit": "ebit", "interest_expense": "interest",
          "net_income": "ni_total", "net_income_parent": "ni", "cfo": "ocf", "capex": "capex", "receivables": "receivables",
          "inventory": "inventory", "total_assets": "assets", "equity_parent": "equity", "minority_interest": "minority",
          "cash": "cash", "total_debt": "debt", "shares_outstanding": "shares"}

ap = argparse.ArgumentParser()
ap.add_argument("idx", type=Path)
ap.add_argument("nilai", type=Path)
ap.add_argument("--seed", action="store_true")
a = ap.parse_args()
read = lambda p: json.loads(Path(p).read_text())  # noqa: E731


def clean(name):
    name = re.sub(r"\bClass [A-Z]\b", "", re.sub(r"\(Persero\)", "", name, flags=re.I))
    name = re.sub(r"^\s*PT\.?\s+|,?\s*\bPT\.?\s*$|\s*\bTbk\b\.?", "", name, flags=re.I)
    name = re.sub(r"\s+", " ", name).strip(" .,")
    return (name.title() if name.isupper() and len(name) > 5 else name) or None


latest = sorted((a.idx / "idx/days").glob("*.json"))[-1]
codes = sorted({r[0] for r in read(latest)["stocks"]} - NOT_ISSUERS)
tv, own = read(a.idx / "tv/stocks.json")["stocks"], read(a.idx / "ownership/index.json")
own = own.get("stocks", own)
fund = read(a.idx / "fundamentals.json")["stocks"]
old = {e["ticker"]: e for e in read(ROOT / "config/universe.json")["tickers"]}
rows = []
for c in codes:
    f = fund.get(c) or {}
    names = [(tv.get(c) or {}).get("name"), own[c][5] if c in own and len(own[c]) > 5 else None]
    industry, sector = f.get("industry") or "", f.get("sector") or "Not classified"
    model = "bank" if industry.startswith("Banks") else "financial" if sector == "Financial Services" else "corporate"
    keep = old.get(c) or {}
    rows.append({**keep, "ticker": c, "market": "IDX", "name": next((clean(n) for n in names if n and clean(n)), c),
                 "sector": CURATED.get(c) or ("Banks" if model == "bank" else sector), "model": model})
body = ",\n".join("  " + json.dumps(r, ensure_ascii=False) for r in rows)
(ROOT / "config/universe.json").write_text(
    f'{{\n "source": "IDX stock summary of {latest.stem}, via rgt88/idx-lite. Sectors from Yahoo Finance.",\n "tickers": [\n{body}\n ]\n}}\n', encoding="utf-8")
print(len(rows), "companies from", latest.name)

(ROOT / "data/listed_shares.json").write_text(json.dumps({
    "source": f"IDX stock summary of {latest.stem}, via rgt88/idx-lite",
    "date": latest.stem, "columns": "listed shares, official close",
    "stocks": {r[0]: [r[8], r[1]] for r in sorted(read(latest)["stocks"]) if r[0] in codes and r[8] and r[1]}}).replace("], ", "],\n ") + "\n")

hsc = read(a.idx / "hsc.json")
(ROOT / "data/concentration.json").write_text(json.dumps({
    "source": f"IDX and KSEI high shareholding concentration list, as of {hsc['as_of']}, via rgt88/idx-lite", "reference": hsc["ref"],
    "holders_pct": {c: hsc["details"][c]["pct"] for c in sorted(hsc["codes"]) if c in codes and hsc["details"].get(c, {}).get("pct")}}, indent=1) + "\n")

banks: dict[str, list] = {}
for e in read(a.nilai / "manual_data.json")["entries"]:
    if e["metric"] == "npl_pct" and e["ticker"] in codes:
        annual = e["period"].endswith("12-31")
        banks.setdefault(e["ticker"], []).append({
            "period_end": e["period"], "months": 12 if annual else int(e["period"][5:7]), "basis": "annual" if annual else "ytd", "currency": "IDR",
            "values": {"npl_gross": round(e["value"] / 100, 6)}, "source": f"{e['source']} ({e['basis']} basis) {e['url']}",
            "reviewed_by": "rgt88/nilai-wajar manual_data.json", "reviewed_on": e["checked"], "note": e.get("note") or ""})
for t, st in banks.items():
    p = ROOT / f"data/overrides/{t}.json"
    if not p.exists():
        p.write_text(json.dumps({"ticker": t, "statements": st}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("NPL overrides:", ", ".join(banks))

if a.seed:
    n = m = 0
    (ROOT / "data/prices").mkdir(parents=True, exist_ok=True)
    for c in codes:
        src, dst = a.idx / f"prices/{c}.json", ROOT / f"data/prices/{c}.json"
        if src.exists() and not dst.exists():
            dst.write_text(src.read_text())
            n += 1
    cache = read(a.nilai / "data/cache.json")
    fx = ROOT / "data/prices/_fx.json"
    if not fx.exists():
        fx.write_text(json.dumps({"IDX": {"USD": cache["usd_idr"]}}, indent=1))
    for sym, s in cache["stocks"].items():
        c = sym.removesuffix(".JK")
        if c not in codes or (ROOT / f"data/statements/{c}.json").exists():
            continue
        st = []
        for y in [*s.get("archive", {}).values(), *s["annual"]]:
            v = {k: float(y[src]) for k, src in FIELDS.items() if y.get(src) is not None}
            line = {k: "yahoo, via nilai-wajar" for k in v}
            if "net_income" not in v and "net_income_parent" in v:
                v["net_income"], line["net_income"] = v["net_income_parent"], "yahoo, via nilai-wajar (after minorities)"
            if "capex" in v:
                v["cfi_core"], line["cfi_core"] = v["capex"], "derived: capex only"
            st.append(Statement(period_end=y["date"], months=12, basis="annual", values=v, lineage=line))
        save_company(CompanyFile(ticker=c, source=f"yfinance:{sym}, via rgt88/nilai-wajar", fetched_at=s["fetched_at"], seed=True,
                                 statement_currency=s["fin_currency"], shares_outstanding=s["shares"], statements=st,
                                 notes=["First import: annual figures only. The full statements replace this in a later run."]), ROOT / "data/statements")
        m += 1
    print("seeded", n, "price files and", m, "statement files")
