"""Task 4: 교차 검증 가중치 · 24시간 Burst · 장기 정체 감쇠 랭커 단위 테스트."""

from __future__ import annotations

from scripts.trends.models import ClusterCandidate, RawItem
from scripts.trends.ranker import cross_multiplier, rank_clusters


def test_cross_multiplier_matches_spec():
    assert cross_multiplier({"community"}, {"fmkorea"}) == 0.75
    assert cross_multiplier({"portal"}, {"google_trends"}) == 1.0
    assert cross_multiplier({"community"}, {"fmkorea", "theqoo"}) == 1.3
    assert cross_multiplier({"community", "news"}, {"fmkorea", "korean_rss"}) == 1.8
    assert cross_multiplier({"portal", "community", "news"}, {"g", "f", "k"}) == 2.5
    assert cross_multiplier({"portal", "community", "news", "social"}, {"g", "f", "k", "y"}) == 3.0


def test_rank_clusters_boosts_cross_axis_and_penalizes_stagnant_keywords():
    items = {
        1: RawItem(1, "portal", "google_trends", "신규이슈", "https://ex/1"),
        2: RawItem(2, "community", "fmkorea", "신규이슈 반응", "https://ex/2"),
        3: RawItem(3, "news", "korean_rss", "신규이슈 속보", "https://ex/3", news_source="연합뉴스"),
        4: RawItem(4, "news", "korean_rss", "고인물이슈", "https://ex/4", news_source="KBS"),
        5: RawItem(5, "news", "naver_ranking", "고인물이슈2", "https://ex/5", news_source="SBS"),
        6: RawItem(6, "news", "google_news_kr", "고인물이슈3", "https://ex/6", news_source="MBC"),
    }
    cands = [
        ClusterCandidate("신규 이슈", "신규이슈", "새로 급상승한 이슈", "이슈", [1, 2, 3]),
        ClusterCandidate("고인물 이슈", "고인물이슈", "계속 있던 이슈", "경제", [4, 5, 6]),
    ]
    history = {
        "version": 1,
        "snapshots": [
            {
                "updated_at": f"2026-12-09T1{i}:00:00+09:00",
                "runner": "pc_local",
                "counts": {"고인물이슈": 3},
                "top10": ["고인물이슈"],
            }
            for i in range(6)
        ],
    }
    ranked, next_history = rank_clusters(cands, items, history, "2026-12-09T18:00:00+09:00", "pc_local")
    assert ranked[0]["keyword"] == "신규 이슈"
    assert ranked[0]["rank"] == 1
    assert ranked[0]["rank_change"] == "NEW"
    assert ranked[0]["burst_label"] == "NEW"
    assert ranked[0]["representative_news"]["source"] == "연합뉴스"
    assert ranked[1]["keyword"] == "고인물 이슈"
    assert ranked[1]["rank_change"] == -1
    assert len(next_history["snapshots"]) == 7


def test_rank_clusters_handles_empty_or_single_snapshot_and_caps_history_at_24():
    items = {1: RawItem(1, "portal", "google_trends", "단독이슈", "https://ex/1")}
    cands = [ClusterCandidate("단독 이슈", "단독이슈", "요약", "이슈", [1])]

    ranked_cold, hist1 = rank_clusters(cands, items, None, "2026-12-09T18:00:00+09:00", "pc_local")
    assert ranked_cold[0]["rank"] == 1
    assert len(hist1["snapshots"]) == 1

    ranked_one, _ = rank_clusters(cands, items, hist1, "2026-12-09T19:00:00+09:00", "pc_local")
    assert ranked_one[0]["rank_change"] == 0

    full_hist = {
        "version": 1,
        "snapshots": [{"updated_at": f"t{i}", "runner": "pc_local", "counts": {}, "top10": []} for i in range(30)],
    }
    _, trimmed = rank_clusters(cands, items, full_hist, "2026-12-09T20:00:00+09:00", "pc_local")
    assert len(trimmed["snapshots"]) == 24


def test_rank_clusters_survives_corrupt_non_integer_history_counts():
    items = {1: RawItem(1, "portal", "google_trends", "복구이슈", "https://ex/1")}
    cands = [ClusterCandidate("복구 이슈", "복구이슈", "요약", "이슈", [1])]
    bad_hist = {
        "version": 1,
        "snapshots": [
            {"updated_at": "t1", "runner": "pc_local", "counts": {"복구이슈": "not-an-int"}, "top10": ["복구이슈"]},
            {"updated_at": "t2", "runner": "pc_local", "counts": {"복구이슈": [1, 2]}, "top10": ["복구이슈"]},
        ],
    }
    ranked, _ = rank_clusters(cands, items, bad_hist, "2026-12-09T20:00:00+09:00", "pc_local")
    assert ranked[0]["rank"] == 1

