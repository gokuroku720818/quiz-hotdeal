"""Task 3: Gemini Flash 이슈 클러스터러 & 결정론적 폴백 단위 테스트."""

from __future__ import annotations

from scripts.trends.clusterer import cluster_items, parse_llm_clusters_json
from scripts.trends.models import RawItem


def _sample_items():
    return [
        RawItem(1, "portal", "google_trends", "기대수명", "https://ex/1"),
        RawItem(2, "news", "korean_rss", "한국인 기대수명 84세 역대 최고", "https://ex/2", news_source="조선일보"),
        RawItem(3, "community", "fmkorea", "한국 기대수명 84세 돌파 ㄷㄷ", "https://ex/3"),
        RawItem(4, "news", "naver_ranking", "양평군수 주거지 압수수색", "https://ex/4", news_source="KBS"),
    ]


def test_parse_llm_clusters_strips_code_fence_and_filters_hallucinated_ids():
    raw = (
        "```json\n"
        '{"clusters":['
        '{"keyword":"기대수명 84세","canonical_key":"기대수명84세","summary":"한국 기대수명이 84세로 역대 최고를 기록했다.","category":"생활","item_ids":[1,2,999,2]},'
        '{"keyword":"빈클러스터","canonical_key":"빈","summary":"무효","category":"기타","item_ids":[999]}'
        "]}\n"
        "```"
    )
    cands = parse_llm_clusters_json(raw, {1, 2, 3, 4})
    assert len(cands) == 1
    assert cands[0].item_ids == [1, 2]
    assert cands[0].category == "생활"


def test_cluster_items_uses_gemini_when_available():
    def fake_requester(model: str, prompt: str, api_key: str) -> str:
        assert api_key == "test-key"
        assert "기대수명" in prompt
        return (
            '{"clusters":[{"keyword":"기대수명 84세","canonical_key":"기대수명84세",'
            '"summary":"한국 기대수명 84세 돌파 소식","category":"생활","item_ids":[1,2,3]}]}'
        )

    cands, mode = cluster_items(_sample_items(), api_key="test-key", requester=fake_requester)
    assert mode == "gemini_flash"
    assert len(cands) == 1
    assert cands[0].item_ids == [1, 2, 3]


def test_cluster_items_falls_back_deterministically_on_api_failure_or_missing_key():
    def broken_requester(model: str, prompt: str, api_key: str) -> str:
        raise RuntimeError("429 quota exceeded")

    cands1, mode1 = cluster_items(_sample_items(), api_key="k", requester=broken_requester)
    assert mode1 == "fallback_rule"
    assert len(cands1) >= 2
    assert any(set(c.item_ids) >= {1, 2, 3} for c in cands1)

    cands2, mode2 = cluster_items(_sample_items(), api_key="")
    assert mode2 == "fallback_rule" and len(cands2) >= 2


def test_cluster_items_falls_back_on_broken_json_and_empty_clusters():
    cands_bad, mode_bad = cluster_items(_sample_items(), api_key="k", requester=lambda m, p, k: "{broken json")
    assert mode_bad == "fallback_rule" and len(cands_bad) >= 2

    cands_empty, mode_empty = cluster_items(_sample_items(), api_key="k", requester=lambda m, p, k: '{"clusters":[]}')
    assert mode_empty == "fallback_rule" and len(cands_empty) >= 2


def test_fallback_clusterer_avoids_2char_overmerge_and_filters_profanity():
    items = [
        RawItem(1, "portal", "google_trends", "미국", "https://ex/1"),
        RawItem(2, "news", "korean_rss", "미국 국채금리 상승 전망", "https://ex/2"),
        RawItem(3, "community", "theqoo", "커뮤니티 비속어 페미년들 신나겠네 제목", "https://ex/3"),
    ]
    cands, mode = cluster_items(items, api_key="")
    assert mode == "fallback_rule"
    assert not any("페미년" in c.keyword or "페미년" in c.summary for c in cands)
    # 2글자 포털 키워드("미국")가 관련성 낮은 기사와 무작정 1:1 흡수되지 않고 분리되거나 명확히 제어됨
    us_cluster = next((c for c in cands if c.canonical_key == "미국"), None)
    assert us_cluster is not None and us_cluster.item_ids == [1]


def test_default_gemini_request_uses_schema_thinking_budget_and_skips_thought_parts(monkeypatch):
    from scripts.trends import clusterer

    captured = {}

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "internal thinking", "thought": True},
                                {"text": '{"clusters":[]}'},
                            ]
                        }
                    }
                ]
            }

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["headers"] = headers
        captured["json"] = json
        return _FakeResp()

    monkeypatch.setattr(clusterer.requests, "post", fake_post)
    out = clusterer.default_gemini_request("gemini-2.5-flash", "prompt", "secret-k")
    assert out == '{"clusters":[]}'
    assert captured["headers"]["x-goog-api-key"] == "secret-k"
    gen_cfg = captured["json"]["generationConfig"]
    assert "responseSchema" in gen_cfg
    assert gen_cfg["thinkingConfig"]["thinkingBudget"] == 0

