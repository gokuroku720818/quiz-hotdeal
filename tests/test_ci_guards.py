import pytest

from tools.build import quarantine_invalid_deals
from tools.validate_invariants import feed_invariants, main, trends_invariants


def _deal(i, url="https://example.com/x", **kw):
    return {"id": f"d{i}", "title": f"상품 {i}", "origin_url": url, **kw}


def test_single_bad_url_quarantined_feed_unchanged():
    feed = {"hotdeals": [_deal(0), _deal(1, ""), _deal(2, "http://example.com"), _deal(3), _deal(4)]}
    cleaned, dropped = quarantine_invalid_deals(feed)
    assert dropped == ["d1", "d2"]
    assert [d["id"] for d in cleaned["hotdeals"]] == ["d0", "d3", "d4"]
    assert len(feed["hotdeals"]) == 5  # 원본 무변경


def test_excluded_deal_kept_despite_bad_url():
    feed = {"hotdeals": [_deal(0, None, render_exclude_reason="card_reward_non_coupang"), _deal(1)]}
    cleaned, dropped = quarantine_invalid_deals(feed)
    assert dropped == [] and cleaned is feed


def test_collapse_fails():
    feed = {"hotdeals": [_deal(0, ""), _deal(1, "http://x.com"), _deal(2)]}
    with pytest.raises(SystemExit):
        quarantine_invalid_deals(feed)


def test_invariant_single_bad_url_is_warning_only(tmp_path):
    feed = {"hotdeals": [_deal(0), _deal(1, ""), _deal(2), _deal(3)]}
    violations = feed_invariants(feed)
    assert violations and all(v.get("severity") == "warning" for v in violations)
    path = tmp_path / "feed.json"
    path.write_text(__import__("json").dumps(feed), encoding="utf-8")
    assert main(["--feed", str(path)]) == 0


def test_invariant_collapse_fails(tmp_path):
    feed = {"hotdeals": [_deal(0, ""), _deal(1, ""), _deal(2)]}
    assert any(v.get("severity") != "warning" for v in feed_invariants(feed))
    path = tmp_path / "feed.json"
    path.write_text(__import__("json").dumps(feed), encoding="utf-8")
    assert main(["--feed", str(path)]) == 1


@pytest.mark.parametrize("n,severity", [(9, "warning"), (8, "warning"), (7, None), (11, None)])
def test_top10_length_severity(n, severity):
    trends = {"items": [{"canonical_key": f"k{i}"} for i in range(n)]}
    violations = trends_invariants(trends)
    assert len(violations) == 1
    assert violations[0].get("severity") == severity
