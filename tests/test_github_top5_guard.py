"""G1: GitHub TOP5 0건/부분 수집 가드 (2026-12-23 대표님 승인).

Trending 스크래핑이 DOM 변경으로 0건이 되면 기존 15장을 덮어쓰지 않도록
validate가 섹션별 5/5/5를 강제하는지 검증한다.
"""

from tools.validate import github_top5_counts


def _html(trending=5, rising=5, legend=5):
    parts = []
    for name, n in (("trending", trending), ("rising", rising), ("legend", legend)):
        cards = '<article class="gh-card">x</article>' * n
        parts.append(f'<div class="gh-block" id="gh-sec-{name}">{cards}</div>')
    return '<section id="sec-github">' + "".join(parts) + "</section>"


def test_complete_5_5_5():
    assert github_top5_counts(_html()) == {"trending": 5, "rising": 5, "legend": 5}


def test_zero_items_detected():
    counts = github_top5_counts(_html(0, 0, 0))
    assert counts == {"trending": 0, "rising": 0, "legend": 0}


def test_partial_section_detected():
    counts = github_top5_counts(_html(5, 3, 5))
    assert counts["rising"] == 3


def test_missing_section_is_zero():
    assert github_top5_counts("<html></html>") == {
        "trending": 0,
        "rising": 0,
        "legend": 0,
    }
