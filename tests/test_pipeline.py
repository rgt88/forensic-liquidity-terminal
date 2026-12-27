"""Dry run of what GitHub Actions does, without the network."""
import json
import re
import shutil

import pytest
import yaml

from conftest import FIXTURES, ROOT
from research.__main__ import demo, override_files, refresh, validate
from research.connectors import COMPANY_VERSION, DataUnavailable, NotOnYahoo, load_snapshot, save_company, save_prices
from research.schema import CompanyFile
from research.scoring import with_peer_multiples


@pytest.fixture
def repo(tmp_path):
    """A throwaway repo whose universe is the synthetic companies, stored as if fetched earlier."""
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.copytree(FIXTURES / "overrides", tmp_path / "data/overrides")
    (tmp_path / "docs").mkdir()
    rows = []
    for p in FIXTURES.glob("*.json"):
        s = load_snapshot(p)
        rows.append({k: getattr(s, k) for k in ("ticker", "market", "name", "sector", "model")})
        save_prices(s.ticker, s.prices, tmp_path / "data/prices")
        save_company(CompanyFile(ticker=s.ticker, source="test", fetched_at=s.fetched_at, statement_currency=s.statement_currency,
                                 shares_outstanding=s.shares_outstanding, statements=s.statements, version=COMPANY_VERSION), tmp_path / "data/statements")
    (tmp_path / "data/prices/_fx.json").write_text('{"IDX": {"USD": 16000}}')
    (tmp_path / "config/universe.json").write_text(json.dumps({"tickers": rows}))
    return tmp_path


def strict(text):
    def no(x):
        raise ValueError(f"{x} is not valid JSON")
    return json.loads(text, parse_constant=no)


def test_offline_refresh_publishes_everything_the_site_reads(repo):
    assert refresh(repo, offline=True) == 0
    d = repo / "docs/data"
    u = strict((d / "universe.json").read_text())
    assert len(u["rows"]) == 6 and not u["failures"] and u["session"] == "2026-12-23" and u["fx_price_per_usd"] == {"IDX": 16000}
    for r in u["rows"]:
        full = strict((d / "tickers" / f"{r['ticker']}.json").read_text())
        assert full["chart"]["close"] and "chart" not in r
        assert (d / "memos" / f"{r['ticker']}.md").read_text().startswith(f"# {r['ticker']}")
    assert len((d / "universe.csv").read_text().splitlines()) == 7


def test_no_prices_at_all_keeps_the_old_site(repo):
    refresh(repo, offline=True)
    before = (repo / "docs/data/universe.json").read_text()
    shutil.rmtree(repo / "data/prices")
    assert refresh(repo, offline=True) == 1
    assert (repo / "docs/data/universe.json").read_text() == before


def test_company_without_any_data_is_still_listed(repo):
    (repo / "data/prices/SYN-GOOD.json").unlink()
    (repo / "data/statements/SYN-GOOD.json").unlink()
    assert refresh(repo, offline=True) == 0
    u = strict((repo / "docs/data/universe.json").read_text())
    row = next(r for r in u["rows"] if r["ticker"] == "SYN-GOOD")
    assert len(u["rows"]) == 6 and not row["market_data"]["ok"] and u["coverage"] == {"companies": 6, "with_statements": 5, "usable": 1}


class Live:
    """Stands in for Yahoo: no prices, and statements for every company except one."""
    pause = 0

    def __init__(self, broken=(), unknown=()):
        self.asked, self.broken, self.unknown = [], broken, unknown

    def prices(self, universe):
        return {}

    def fx(self, base, quote):
        return None

    def company(self, e):
        self.asked.append(e["ticker"])
        if e["ticker"] in self.broken or "*" in self.broken:
            raise DataUnavailable("429")
        if e["ticker"] in self.unknown:
            raise NotOnYahoo(e["ticker"])
        return CompanyFile(ticker=e["ticker"], source="new", fetched_at="2026-12-27T00:00:00+00:00", statement_currency="IDR", version=COMPANY_VERSION)


def test_statement_queue_missing_first_then_seeds(repo):
    (repo / "data/statements/SYN-PUMP.json").unlink()
    p = repo / "data/statements/SYN-BANK.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "seed": True}))
    live = Live()
    assert refresh(repo, live=live) == 0
    assert live.asked[:2] == ["SYN-PUMP", "SYN-BANK"] and len(live.asked) == 6


def test_company_unknown_to_yahoo_is_asked_once_and_the_chain_ends(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    (repo / "data/statements/SYN-PUMP.json").unlink()
    refresh(repo, live=Live(unknown=["SYN-PUMP"]))
    assert "statements_new=1" in (tmp_path / "out").read_text() and "statements_left=0" in (tmp_path / "out").read_text()
    again = Live(unknown=["SYN-PUMP"])
    refresh(repo, live=again)
    assert "SYN-PUMP" not in again.asked, "answered minutes ago"


def test_unknown_is_not_believed_while_yahoo_gives_nothing(repo):
    (repo / "data/statements/SYN-PUMP.json").unlink()
    refresh(repo, live=Live(broken=["*"], unknown=["SYN-PUMP"]))
    assert not (repo / "data/statements/SYN-PUMP.json").exists()


def test_empty_answer_never_erases_statements_and_fx_survives(repo):
    assert refresh(repo, live=Live()) == 0
    assert json.loads((repo / "data/statements/SYN-GOOD.json").read_text())["statements"]
    assert json.loads((repo / "data/prices/_fx.json").read_text()) == {"IDX": {"USD": 16000}}


def test_status_is_reported_to_the_workflow(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    (repo / "data/statements/SYN-PUMP.json").unlink()
    refresh(repo, live=Live(broken=["SYN-PUMP"]))
    assert (tmp_path / "out").read_text().split() == ["prices_ok=0", "statements_ok=5", "statements_new=0", "statements_left=1"]


def test_peer_multiples_are_quartiles():
    rec = lambda s, x, adtv=1e9: {"sector": s, "fx_price_per_usd": 16000, "market_data": {"metrics": {"adtv_20d": adtv}}, "valuation": {"implied": {"ev_ebitda": x}}}  # noqa: E731
    recs = [rec("A", float(x)) for x in range(1, 10)] + [rec("B", 900.0), rec("A", 50.0, adtv=1e6)]  # an outlier and a stock nobody trades
    cfg = {"corporate": {"use_peer_multiples": True, "min_peers": 8, "peer_min_adtv_usd": 50000, "peer_range": [0.5, 60], "multiples": {"default": {}, "B": {}}}}
    c = with_peer_multiples(cfg, recs)["corporate"]
    assert c["multiples"] == {"default": {"bear": 3, "base": 5, "bull": 7}, "A": {"bear": 3, "base": 5, "bull": 7}} and c["peer_counts"]["A"] == 9


def test_override_for_unknown_ticker_is_rejected(repo):
    (repo / "data/overrides/TYPO.json").write_text('{"ticker": "TYPO"}')
    with pytest.raises(ValueError, match="universe"):
        refresh(repo, offline=True)


def test_repo_config_and_overrides_are_valid():
    validate(ROOT)


def test_template_is_valid_but_ignored():
    from research.schema import OverrideFile
    folder = ROOT / "data/overrides"
    OverrideFile.model_validate_json((folder / "_template.json").read_text())
    assert "_template.json" not in [p.name for p in override_files(folder)]


def test_no_synthetic_company_in_the_real_folders():
    assert not list((ROOT / "data").rglob("SYN-*"))
    assert "SYN-" not in (ROOT / "config/universe.json").read_text()


def test_demo(tmp_path):
    assert demo(ROOT, tmp_path / "data") == 0


def test_universe_is_the_whole_exchange():
    rows = json.loads((ROOT / "config/universe.json").read_text())["tickers"]
    assert len(rows) > 900 and {"BBRI", "BRIS", "GOTO", "BRPT", "CDIA", "MTEL"} <= {r["ticker"] for r in rows}


# ---- workflow

@pytest.fixture(scope="module")
def wf():
    return yaml.safe_load((ROOT / ".github/workflows/refresh_research.yml").read_text())


def test_workflow_triggers_and_permissions(wf):
    on = wf[True]  # YAML 1.1 reads the key `on` as true
    assert {"schedule", "workflow_dispatch", "pull_request", "push"} <= set(on)
    assert wf["permissions"] == {"contents": "read"}
    assert wf["jobs"]["build"]["permissions"] == {"contents": "write"}
    assert wf["jobs"]["deploy"]["permissions"] == {"pages": "write", "id-token": "write"}
    assert wf["jobs"]["continue"]["permissions"] == {"actions": "write"}


def test_pull_requests_cannot_publish(wf):
    steps = {s.get("name", ""): s for s in wf["jobs"]["build"]["steps"]}
    for name in ("Fetch, score and export", "Save statements and prices", "Upload site"):
        assert "!= 'pull_request'" in steps[name]["if"], name
    for job in ("deploy", "continue", "report"):
        assert "!= 'pull_request'" in wf["jobs"][job]["if"], job


def test_workflow_commands_exist(wf):
    for cmd in re.findall(r"python -m research (\w+)", json.dumps(wf)):
        assert cmd in ("refresh", "demo", "validate")
