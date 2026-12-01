import json
from pathlib import Path

from cost_check import estimate, evaluate
from tfparse import load

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
PRICES = json.loads((ROOT / "docs" / "cost-prices.json").read_text())


def repo_estimate():
    return estimate(load(ROOT / "persistent", ROOT / "ephemeral"), PRICES)


def test_every_billable_resource_in_the_repo_has_a_price():
    assert repo_estimate().problems == []


def test_under_the_ceiling_passes():
    est = repo_estimate()
    passed, message = evaluate(est, est.total + 1)
    assert passed, message


def test_over_the_ceiling_fails():
    est = repo_estimate()
    passed, message = evaluate(est, est.total - 1)
    assert not passed
    assert "over the approved ceiling" in message


def test_missing_price_fails_with_a_clear_message():
    est = estimate(load(FIXTURES / "cost_nat"), PRICES)
    passed, message = evaluate(est, 1000)
    assert not passed
    assert "no price for 'nat_gateway.hour'" in message
    assert "docs/cost-prices.json" in message


def test_missing_ceiling_fails():
    passed, message = evaluate(repo_estimate(), None)
    assert not passed and "No approved ceiling" in message


def test_every_price_has_a_source_and_date():
    for key, price in PRICES["prices"].items():
        assert price.get("source", "").startswith("https://"), key
        assert len(price.get("date", "")) == 10, key
