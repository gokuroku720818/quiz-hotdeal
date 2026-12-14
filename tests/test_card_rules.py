from tools.card_rules import min_spend_status

CARD = {"tiers": [{"name": "1구간", "min_spend": 300000},
                  {"name": "2구간", "min_spend": 700000}]}


def test_ok():
    r = min_spend_status(CARD, 200000, 350000)
    assert r["status"] == "ok" and r["met"] is False and r["remaining"] == 100000.0
    assert r["tier_now"] == "1구간" and r["tier_next_at"] == 300000.0


def test_unknown_never_estimates():
    r = min_spend_status(CARD, None, 400000)
    assert r["status"] == "unknown" and r["met"] is None and r["tier_now"] == "1구간"
    r2 = min_spend_status({"tiers": [{"name": "x", "min_spend": None}]}, 5, 5)
    assert r2["status"] == "unknown" and r2["tier_now"] is None
