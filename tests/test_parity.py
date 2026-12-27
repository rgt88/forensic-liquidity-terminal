"""The slider recomputes the rules in the browser. Both versions must agree to the last digit that matters."""
import json
import shutil
import subprocess

import pytest

from conftest import ROOT
from research.exporter import analyse  # noqa: F401
from research.microstructure import MarketResult
from research.schema import KillSwitch
from research.scoring import evaluate_ticket

JS = """
const M = require(process.argv[1]); let s = ''; process.stdin.on('data', d => s += d).on('end', () => {
  const { records, tickets, config } = JSON.parse(s);
  console.log(JSON.stringify(records.map(r => tickets.map(t => M.evaluateTicket(r, t, config)))));
});"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_browser_and_python_agree(records, thresholds):
    recs = list(records.values())
    tickets = [1e9, 5e9, 1.7e10, 2.5e10, 6.3e10, 1e11, 5e11]
    p = subprocess.run(["node", "-e", JS, str(ROOT / "docs/assets/model.js")], capture_output=True, text=True, check=True,
                       input=json.dumps({"records": recs, "tickets": tickets, "config": thresholds}))
    js = json.loads(p.stdout)
    for r, row in zip(recs, js):
        md = r["market_data"]
        m = MarketResult(md["ok"], md["reason"], md["metrics"], {}, md["pump_signals"], md["is_pump"])
        up = r["valuation"]["scenarios"]["base"]["upside"] if r["valuation"]["scenarios"] else None
        for t, got in zip(tickets, row):
            want = evaluate_ticket(t, m, md["static"], r["forensic"]["score"], up,
                                   [KillSwitch(**k) for k in r["kill_switches_fixed"]], thresholds)
            for k, v in want.items():
                if isinstance(v, float):
                    assert got[k] == pytest.approx(v, rel=1e-9), (r["ticker"], t, k)
                elif k != "liquidity":
                    assert got[k] == v, (r["ticker"], t, k)
            assert got["liquidity"]["state"] == want["liquidity"]["state"]
            assert len(got["liquidity"]["reasons"]) == len(want["liquidity"]["reasons"])
