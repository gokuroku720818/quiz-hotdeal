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
    # LLM 후보가 1개뿐이면 미사용 항목(4번)으로 최소 개수까지 보충을 시도한다
    assert cands[0].item_ids == [1, 2, 3]
    assert len(cands) >= 2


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
    assert "community_top20" in gen_cfg["responseSchema"]["properties"]


def test_cluster_and_pick_community_extracts_valid_community_posts_and_blocks_non_community_ids():
    from scripts.trends.clusterer import cluster_and_pick_community

    items = [
        RawItem(1, "portal", "google_trends", "기대수명", "https://ex/p1"),
        RawItem(2, "news", "korean_rss", "한국 기대수명 84세", "https://ex/n2", news_source="조선일보"),
        RawItem(3, "community", "theqoo", "오늘자 고양이 레전드 짤.jpg", "https://theqoo.net/hot/101"),
        RawItem(4, "community", "dcinside", "자취생 3천원 꿀팁 정리", "https://gall.dcinside.com/102"),
        RawItem(5, "community", "clien", "맥북 배터리 수명 늘리는 법", "https://www.clien.net/103"),
    ]

    def fake_requester(model: str, prompt: str, api_key: str) -> str:
        return (
            '{"clusters":[{"keyword":"기대수명 84세","canonical_key":"기대수명84세","summary":"기대수명 최고치","category":"생활","item_ids":[1,2]}],'
            '"community_top10":['
            '{"item_id":3,"title":"오늘자 고양이 레전드 짤","one_liner":"귀여운 반응 폭발한 고양이 모음","category":"유머"},'
            '{"item_id":2,"title":"뉴스 아이디 오인","one_liner":"커뮤 아님","category":"이슈"},'
            '{"item_id":999,"title":"환각 아이디","one_liner":"없는 글","category":"이슈"},'
            '{"item_id":4,"title":"자취생 3천원 꿀팁","one_liner":"초간단 절약 레시피 공유","category":"생활"}'
            "]}"
        )

    cands, comm, mode = cluster_and_pick_community(items, api_key="test-k", requester=fake_requester)
    assert mode == "gemini_flash"
    assert cands[0].keyword == "기대수명 84세"
    assert len(cands) > 1  # 10개 미만이라 미사용 항목으로 보충됨
    # 유효한 커뮤 ID(3, 4)는 LLM 결과 반영 + 남은 커뮤 글(5)은 자동 보충되어 3건, 뉴스(2)·환각(999)은 제외
    assert [c["item_id"] for c in comm[:2]] == [3, 4]
    assert all(c["item_id"] in {3, 4, 5} for c in comm)
    assert comm[0]["source"] == "theqoo"
    assert comm[0]["source_label"] == "더쿠"
    assert comm[0]["url"] == "https://theqoo.net/hot/101"
    assert comm[0]["rank"] == 1
    assert comm[0]["naver_url"].startswith("https://search.naver.com/search.naver?query=")


def test_cluster_and_pick_community_fallback_balances_sources_and_caps_per_source():
    from scripts.trends.clusterer import ABSOLUTE_MAX_POSTS_PER_SOURCE, cluster_and_pick_community

    items = [
        RawItem(1, "community", "theqoo", "더쿠 인기 유머글 1", "https://theqoo.net/1"),
        RawItem(2, "community", "theqoo", "더쿠 인기 유머글 2", "https://theqoo.net/2"),
        RawItem(3, "community", "dcinside", "디시 실베 꿀팁 1", "https://gall.dcinside.com/3"),
        RawItem(4, "community", "clien", "클리앙 IT 후기 1", "https://www.clien.net/4"),
        RawItem(5, "community", "dcinside", "디시 실베 꿀팁 2", "https://gall.dcinside.com/5"),
        RawItem(6, "community", "theqoo", "◤필독◢ [로그인 보안 강화]", "https://theqoo.net/6"),
        RawItem(7, "community", "dcinside", "실시간베스트 갤러리 이용 안내", "https://gall.dcinside.com/7"),
    ]
    _, comm, mode = cluster_and_pick_community(items, api_key="")
    assert mode == "fallback_rule"
    # 출처가 3곳뿐이라 절대 상한(3개)까지만 채워지고, 한 곳이 목록을 독식하지 않는다
    assert 0 < len(comm) <= 9
    counts = {}
    for row in comm:
        counts[row["source"]] = counts.get(row["source"], 0) + 1
    assert max(counts.values()) <= ABSOLUTE_MAX_POSTS_PER_SOURCE
    assert not any("필독" in c["title"] or "이용 안내" in c["title"] for c in comm)
    # 라운드로빈으로 초반 3개가 서로 다른 출처에서 골고루 선택됨
    assert len({c["source"] for c in comm[:3]}) == 3


def test_community_top20_caps_one_source_even_when_llm_picks_are_skewed():
    """더쿠 1곳이 목록을 독식하던 문제 — LLM이 몰아 골라도 코드가 출처 상한을 강제한다(TOP20)."""
    from scripts.trends.clusterer import MAX_POSTS_PER_SOURCE, cluster_and_pick_community

    sources = ("theqoo", "dcinside", "clien", "ppomppu", "mlbpark", "bobae", "inven")
    items = []
    iid = 1
    for src in sources:
        # 더쿠만 9건, 나머지는 5건씩 — 실제 수집처럼 한 곳이 물량으로 앞서는 상황
        for n in range(1, (10 if src == "theqoo" else 6)):
            items.append(RawItem(iid, "community", src, f"{src} 화제글 {n} 제목", f"https://ex/{src}/{n}"))
            iid += 1

    # LLM이 더쿠 글만 9개(1~9번) 골랐다고 가정한 응답
    skew_picks = ",".join(
        f'{{"item_id":{n},"title":"더쿠 화제글 {n}","one_liner":"몰아 고른 글","category":"유머"}}'
        for n in range(1, 10)
    )

    def fake_requester(model: str, prompt: str, api_key: str) -> str:
        return '{"clusters":[{"keyword":"테스트","canonical_key":"테스트","summary":"요약","category":"이슈","item_ids":[1]}],"community_top20":[' + skew_picks + "]}"

    _, comm, mode = cluster_and_pick_community(items, api_key="test-k", requester=fake_requester)
    assert mode == "gemini_flash"
    assert len(comm) == 20
    counts = {}
    for row in comm:
        counts[row["source"]] = counts.get(row["source"], 0) + 1
    assert counts.get("theqoo", 0) <= MAX_POSTS_PER_SOURCE
    assert max(counts.values()) <= MAX_POSTS_PER_SOURCE
    assert len(counts) >= 5
    assert [row["rank"] for row in comm] == list(range(1, 21))
    assert len({row["item_id"] for row in comm}) == 20

def test_community_top20_fills_20_even_when_only_three_sources_collect():
    """수집이 막힌 날(출처 3곳)에도 커뮤 20건을 채우고, 한 곳이 독식하지 않게 라운드로빈으로 퍼뜨린다."""
    from scripts.trends.clusterer import cluster_and_pick_community

    items = []
    iid = 1
    for src in ("theqoo", "dcinside", "clien"):
        for n in range(1, 9):
            items.append(RawItem(iid, "community", src, f"{src} 화제글 {n}", f"https://ex/{src}/{n}"))
            iid += 1

    _, comm, mode = cluster_and_pick_community(items, api_key="")
    assert mode == "fallback_rule"
    assert len(comm) == 20
    counts = {}
    for row in comm:
        counts[row["source"]] = counts.get(row["source"], 0) + 1
    assert set(counts) == {"theqoo", "dcinside", "clien"}
    assert max(counts.values()) - min(counts.values()) <= 1


def test_llm_nine_clusters_are_supplemented_to_at_least_ten():
    """2026-12-16 15:00 pc 회차 재발 방지: LLM 9개 반환 시 폴백 보충으로 10개 보장."""
    import json

    from scripts.trends.clusterer import cluster_and_pick_community

    items = [
        RawItem(i, "portal", "google_trends", f"이슈키워드{i} 속보", f"https://ex/{i}")
        for i in range(1, 31)
    ]
    clusters = [
        {
            "keyword": f"이슈 {i}",
            "canonical_key": f"이슈{i}",
            "summary": f"이슈 {i} 요약",
            "category": "이슈",
            "item_ids": [i],
        }
        for i in range(1, 10)
    ]

    def fake_requester(model: str, prompt: str, api_key: str) -> str:
        assert "최소 12개" in prompt
        return json.dumps({"clusters": clusters, "community_top20": []}, ensure_ascii=False)

    cands, _, mode = cluster_and_pick_community(items, api_key="test-key", requester=fake_requester)
    assert mode == "gemini_flash"
    assert len(cands) >= 10
    assert len({c.canonical_key for c in cands}) == len(cands)
    # 보충 후보는 LLM이 쓰지 않은 항목에서만 온다
    supplemented = cands[9:]
    assert supplemented and all(all(iid > 9 for iid in c.item_ids) for c in supplemented)
