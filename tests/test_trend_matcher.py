from tools.trend_matcher import match_trends


def test_match():
    r=match_trends([{"canonical_key":"a","title":"일리 디카페인 원두 1kg"}],[{"id":"d1","title":"일리 디카페인 원두 1000g 특가"}])
    assert r[0]["matched"] is True and r[0]["deal_id"]=="d1"
def test_below():
    r=match_trends([{"canonical_key":"a","title":"게이밍 마우스"}],[{"id":"d1","title":"일리 원두"}])
    assert r[0]["matched"] is False
