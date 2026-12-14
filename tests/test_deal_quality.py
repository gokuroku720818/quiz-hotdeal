import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import deal_quality as dq


def test_unit_mismatch_blocks_merge():
    assert not dq.same_deal("햇반 210g 12입", "햇반 210g 24입", 10000, 11000)


def test_similar_titles_merge():
    assert dq.same_deal("[특가] 무디타 슬라이서 세트", "무디타 슬라이서 세트 무료배송", 12100, 12500)


def test_price_gap_blocks_merge():
    assert not dq.same_deal("무디타 슬라이서 세트", "무디타 슬라이서 세트", 10000, 20000)


def test_freshness_bounds():
    assert dq.freshness_score(0, 50, True, True) == 100
    assert dq.freshness_score(1000, 0, False, False) == 0
    assert dq.freshness_score(0, 95, False, False) == 45  # fake-MSRP outlier zeroed


def test_unit_price():
    assert dq.unit_price("햇반 210g 12입", 12600)[1] == "100g당"
    assert dq.unit_price("물티슈 100매", 5000) == (50, "1매당")
    assert dq.unit_price("그냥 상품", 5000) is None
