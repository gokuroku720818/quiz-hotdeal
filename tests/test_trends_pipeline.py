"""Task 5: 파이프라인 CLI · Freshness Gate · 원자적 저장 단위 테스트."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from scripts.trends.models import ClusterCandidate, RawItem, SourceStatus
from scripts.trends.pipeline import is_fresh, run_pipeline

KST = timezone(timedelta(hours=9))


def test_is_fresh_skips_within_45_min_and_recovers_on_stale_or_corrupt(tmp_path):
    p = tmp_path / "trends.json"
    now = datetime(2026, 12, 9, 18, 15, tzinfo=KST)
    p.write_text(json.dumps({"updated_at": "2026-12-09T18:00:00+09:00", "items": [{"rank": 1}]}), encoding="utf-8")
    assert is_fresh(p, 45, now=now) is True

    # 정확히 45분 경계 True, 46분 False
    p.write_text(json.dumps({"updated_at": "2026-12-09T17:30:00+09:00", "items": [{"rank": 1}]}), encoding="utf-8")
    assert is_fresh(p, 45, now=now) is True
    p.write_text(json.dumps({"updated_at": "2026-12-09T17:29:00+09:00", "items": [{"rank": 1}]}), encoding="utf-8")
    assert is_fresh(p, 45, now=now) is False

    # items 비어있거나 updated_at이 비문자열이면 False(복구 필요)
    p.write_text(json.dumps({"updated_at": "2026-12-09T18:10:00+09:00", "items": []}), encoding="utf-8")
    assert is_fresh(p, 45, now=now) is False
    p.write_text(json.dumps({"updated_at": 12345, "items": [{"rank": 1}]}), encoding="utf-8")
    assert is_fresh(p, 45, now=now) is False

    p.write_text("{corrupt", encoding="utf-8")
    assert is_fresh(p, 45, now=now) is False


def test_run_pipeline_skips_when_fresh_and_preserves_file_on_empty_collection(tmp_path):
    out = tmp_path / "trends.json"
    hist = tmp_path / "trends_history.json"
    out.write_text(
        json.dumps({"version": 2, "updated_at": "2026-12-09T18:00:00+09:00", "items": [{"rank": 1}]}),
        encoding="utf-8",
    )

    res_skip = run_pipeline(
        mode="fallback",
        output_path=out,
        history_path=hist,
        max_age_minutes=45,
        now_override=datetime(2026, 12, 9, 18, 15, tzinfo=KST),
    )
    assert res_skip["skipped"] is True

    empty_collector = lambda mode: ([], [SourceStatus("portal", "google_trends", False, 0, "err")])
    res_empty = run_pipeline(
        mode="pc",
        output_path=out,
        history_path=hist,
        collector=empty_collector,
    )
    assert res_empty["ok"] is False
    assert json.loads(out.read_text(encoding="utf-8"))["items"][0]["rank"] == 1


def test_run_pipeline_writes_v2_trends_and_history_atomically(tmp_path):
    out = tmp_path / "trends.json"
    hist = tmp_path / "trends_history.json"
    fake_items = [
        RawItem(i, "portal", "google_trends", f"실검테스트{i}", f"https://ex/{i}") for i in range(1, 11)
    ] + [RawItem(11, "community", "theqoo", "커뮤 핫글 테스트", "https://theqoo.net/hot/999")]
    fake_statuses = [
        SourceStatus("portal", "google_trends", True, 10),
        SourceStatus("community", "theqoo", True, 1),
    ]
    res = run_pipeline(
        mode="pc",
        output_path=out,
        history_path=hist,
        collector=lambda mode: (fake_items, fake_statuses),
        clusterer=lambda items, api_key: (
            [ClusterCandidate(f"실검 테스트{i}", f"실검테스트{i}", "요약", "이슈", [i]) for i in range(1, 11)],
            "gemini_flash",
        ),
    )
    assert res["ok"] is True
    assert res["skipped"] is False
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["version"] == 2
    assert payload["runner"] == "pc_local"
    assert len(payload["items"]) == 10
    assert isinstance(payload.get("community_top10"), list)
    assert len(payload["community_top10"]) == 1
    assert payload["community_top10"][0]["source_label"] == "더쿠"
    assert payload["community_top10"][0]["url"] == "https://theqoo.net/hot/999"
    assert len(json.loads(hist.read_text(encoding="utf-8"))["snapshots"]) == 1


def test_run_pipeline_refuses_to_overwrite_with_fewer_than_ten(tmp_path):
    """TOP10_LENGTH: 후보 9개면 기존 정상 파일을 덮지 않고 실패로 끝난다."""
    out = tmp_path / "trends.json"
    hist = tmp_path / "trends_history.json"
    out.write_text(
        json.dumps({"version": 2, "updated_at": "2026-12-16T14:00:00+09:00", "items": [{"rank": i} for i in range(1, 11)]}),
        encoding="utf-8",
    )
    fake_items = [RawItem(i, "portal", "google_trends", f"키워드{i}", f"https://ex/{i}") for i in range(1, 10)]
    res = run_pipeline(
        mode="pc",
        output_path=out,
        history_path=hist,
        collector=lambda mode: (fake_items, [SourceStatus("portal", "google_trends", True, 9)]),
        clusterer=lambda items, api_key: (
            [ClusterCandidate(f"키워드{i}", f"키워드{i}", "요약", "이슈", [i]) for i in range(1, 10)],
            "gemini_flash",
        ),
    )
    assert res["ok"] is False
    assert res["reason"] == "insufficient_top10"
    assert res["top_count"] == 9
    assert len(json.loads(out.read_text(encoding="utf-8"))["items"]) == 10
    assert not hist.exists()
