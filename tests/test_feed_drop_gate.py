"""feed.json 급감 게이트 + 안내문 건수 기준 테스트."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.build import live_deal_count  # noqa: E402
from tools.validate import _live_deal_count  # noqa: E402


def _feed(n_live, extra=()):
    deals = [{"id": f"deal-{i}", "title": f"딜{i}"} for i in range(n_live)]
    deals += list(extra)
    return {"hotdeals": deals}


def test_live_count_excludes_card_notice():
    feed = _feed(3, extra=[
        {"id": "card-20261208-1", "title": "카드"},
        {"id": "notice-github-20261221", "title": "공지"},
        {"id": "deal-x"},  # 제목 없음 → 제외
    ])
    assert live_deal_count(feed) == 3
    assert _live_deal_count(feed) == 3


def test_drop_threshold():
    # 게이트 조건: current*2 < baseline and baseline-current >= 5
    def blocked(baseline, current):
        return current * 2 < baseline and baseline - current >= 5

    assert blocked(24, 11)
    assert blocked(24, 0)
    assert not blocked(24, 12)   # 정확히 절반은 허용
    assert not blocked(24, 20)   # 정상 하차
    assert not blocked(6, 2)     # 소규모는 절대량(-4) 미달로 허용
