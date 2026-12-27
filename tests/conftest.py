import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures"
sys.path.insert(0, str(ROOT / "src"))

from research.connectors import apply_override, load_snapshot  # noqa: E402
from research.exporter import analyse  # noqa: E402


def cfg(name):
    return json.loads((ROOT / "config" / f"{name}.json").read_text())


@pytest.fixture(scope="session")
def thresholds():
    return cfg("thresholds")


@pytest.fixture(scope="session")
def markets():
    return cfg("markets")


@pytest.fixture(scope="session")
def records(thresholds, markets):
    out = {}
    for p in FIXTURES.glob("*.json"):
        s = apply_override(load_snapshot(p), FIXTURES / "overrides")
        out[s.ticker] = analyse(s, markets[s.market], thresholds, cfg("valuation"), s.prices[-1].d)
    return out
