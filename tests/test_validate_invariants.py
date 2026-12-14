import copy
import json
import random

from tools.validate_invariants import feed_invariants, trends_invariants


def _feed():
    return {"hotdeals": [
        {"id": f"d{i}", "title": f"상품 {i}", "origin_url": "https://example.com/x"}
        for i in range(5)]}


def test_clean_feed():
    assert feed_invariants(_feed()) == []


def test_faults_caught():
    rng = random.Random(42)
    for _ in range(50):
        feed = copy.deepcopy(_feed())
        fault = rng.choice(["dup_id", "bad_url", "dup_title", "no_title"])
        if fault == "dup_id":
            feed["hotdeals"][1]["id"] = feed["hotdeals"][0]["id"]
        elif fault == "bad_url":
            feed["hotdeals"][2]["origin_url"] = "http://example.com"
        elif fault == "dup_title":
            feed["hotdeals"][3]["title"] = feed["hotdeals"][0]["title"]
        else:
            feed["hotdeals"][4]["title"] = ""
        assert feed_invariants(feed), fault


def test_real_files_shape():
    feed = json.load(open("feed.json", encoding="utf-8"))
    assert isinstance(feed_invariants(feed), list)
    trends = json.load(open("trends.json", encoding="utf-8"))
    assert isinstance(trends_invariants(trends), list)
