"""Task 1: 데이터 모델·새니타이저·KST 시각 유틸 단위 테스트."""

from __future__ import annotations

from scripts.trends.models import (
    AXIS_LABELS,
    clean_text,
    normalize_canonical_key,
    parse_iso_kst,
    safe_http_url,
)


def test_clean_text_unescapes_and_strips_controls():
    assert clean_text("  손흥민 &amp;quot;골&amp;quot;\x00\n테스트  ", max_len=20) == '손흥민 "골" 테스트'


def test_safe_http_url_blocks_non_http_schemes():
    assert safe_http_url("https://example.com/a?b=1") == "https://example.com/a?b=1"
    assert safe_http_url("http://example.com/ok") == "http://example.com/ok"
    assert safe_http_url("javascript:alert(1)") == ""
    assert safe_http_url("data:text/html,hi") == ""
    assert safe_http_url("https://") == ""


def test_normalize_canonical_key_collapses_spaces_and_punctuation():
    assert normalize_canonical_key("  기대수명 84세! (역대 최고) ") == "기대수명84세역대최고"
    assert normalize_canonical_key("강금실 “北, 美 압박에 핵 개발”") == "강금실北美압박에핵개발"


def test_parse_iso_kst_handles_valid_and_invalid_values():
    dt = parse_iso_kst("2026-12-09T18:00:00+09:00")
    assert dt is not None and dt.hour == 18
    assert parse_iso_kst("not-a-date") is None
    assert parse_iso_kst("") is None
    assert parse_iso_kst(12345) is None  # type: ignore[arg-type]
    assert parse_iso_kst(["bad"]) is None  # type: ignore[arg-type]
    assert AXIS_LABELS["community"] == "커뮤니티"
