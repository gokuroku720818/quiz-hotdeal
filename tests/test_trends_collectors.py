"""Task 2: 4축 멀티소스 수집기 단위 테스트."""

from __future__ import annotations

from scripts.trends.collectors import (
    collect_all,
    parse_google_trends_rss,
    parse_html_links,
    parse_rss_feed,
    parse_signal_json,
)
from scripts.trends.models import SOURCE_LABELS


def test_parse_google_trends_rss_and_signal_json():
    rss = (
        '<rss xmlns:ht="https://trends.google.com/trending/rss">'
        "<channel><item>"
        "<title>기대수명</title>"
        "<ht:approx_traffic>500+</ht:approx_traffic>"
        "<ht:news_item>"
        "<ht:news_item_title>기대수명 84세</ht:news_item_title>"
        "<ht:news_item_url>https://news.example/1</ht:news_item_url>"
        "<ht:news_item_source>조선일보</ht:news_item_source>"
        "</ht:news_item>"
        "</item></channel></rss>"
    )
    items = parse_google_trends_rss(rss)
    assert len(items) == 1
    assert items[0].axis == "portal"
    assert items[0].title == "기대수명"
    assert items[0].url == "https://news.example/1"
    assert items[0].news_source == "조선일보"

    sig = parse_signal_json({"top10": [{"rank": 1, "keyword": "압수수색"}, {"rank": 2, "keyword": ""}]})
    assert len(sig) == 1
    assert sig[0].title == "압수수색"
    assert sig[0].source == "signal_bz"


def test_parse_html_links_resolves_relative_urls_and_dedupes():
    html = (
        "<div>"
        '<a class="title" href="/best/123">에펨 포텐 글 제목입니다</a>'
        '<a class="title" href="/best/123">에펨 포텐 글 제목입니다</a>'
        '<a class="title" href="javascript:void(0)">무효 링크 글</a>'
        "</div>"
    )
    items = parse_html_links(html, "community", "fmkorea", "https://www.fmkorea.com", ("a.title",), limit=10)
    assert len(items) == 1
    assert items[0].url == "https://www.fmkorea.com/best/123"


def test_parse_rss_feed_extracts_titles_and_sanitizes_links():
    rss = (
        "<rss><channel>"
        "<item><title>한국 속보 뉴스 - 연합뉴스</title><link>https://yna.example/1</link></item>"
        "<item><title>위험 링크 뉴스</title><link>javascript:alert(1)</link></item>"
        "</channel></rss>"
    )
    items = parse_rss_feed(rss, "news", "korean_rss", limit=10)
    assert len(items) == 2
    assert items[0].url == "https://yna.example/1"
    assert items[1].url == ""


def test_collect_all_isolates_403_and_timeout_failures():
    def fake_fetcher(url: str, timeout: float = 8.0) -> str:
        if "fmkorea" in url or "theqoo" in url or "dcinside" in url:
            raise RuntimeError("HTTP 403 blocked")
        if "trends.google.com" in url:
            return (
                '<rss xmlns:ht="https://trends.google.com/trending/rss">'
                "<channel><item><title>테스트키워드</title></item></channel></rss>"
            )
        if "news.google.com" in url:
            return "<rss><channel><item><title>테스트키워드 속보 - 연합뉴스</title><link>https://example.com/n1</link></item></channel></rss>"
        raise TimeoutError("simulated timeout")

    items, statuses = collect_all(mode="fallback", fetcher=fake_fetcher)
    assert len(items) >= 2
    assert [it.id for it in items] == list(range(1, len(items) + 1))
    assert any((not st.ok) and st.source == "fmkorea" for st in statuses)
    assert any(st.ok and st.source == "google_trends" for st in statuses)
    assert any(st.ok and st.source == "google_news_kr" for st in statuses)


def test_decode_response_bytes_fixes_iso8859_utf8_mojibake():
    from scripts.trends.collectors import decode_response_bytes

    utf8_bytes = "한겨레 속보 85세 할머니 첫 주연".encode("utf-8")
    assert decode_response_bytes(utf8_bytes, declared_encoding="ISO-8859-1") == "한겨레 속보 85세 할머니 첫 주연"

    cp949_bytes = "뽐뿌 핫게시글 테스트".encode("cp949")
    assert decode_response_bytes(cp949_bytes, declared_encoding="ISO-8859-1") == "뽐뿌 핫게시글 테스트"

    # 최대 바이트 상한에서 UTF-8 멀티바이트 중간이 잘려도 CP949로 오인해 깨지지 않는다
    truncated_utf8 = ("한겨레 속보 테스트 " * 20).encode("utf-8")[:-1]
    decoded = decode_response_bytes(truncated_utf8, declared_encoding="ISO-8859-1")
    assert "한겨레 속보 테스트" in decoded


def test_new_community_collectors_parse_mlbpark_bobae_inven():
    """2026-12-12 추가한 엠팍·보배드림·인벤 수집기 — 실제 HTML 구조 그대로의 표본으로 검증."""
    mlbpark_html = (
        '<div class="tit"><a class="txt" href="https://mlbpark.donga.com/mp/b.php?p=1&b=notice&id=202508070000001926">'
        "[필독] 뉴스저작물 인용 관련 유의사항</a></div>"
        '<div class="tit"><a class="txt" href="https://mlbpark.donga.com/mp/b.php?id=202612120120609522&p=1&b=bullpen&m=view">'
        "냉정하게 육휴 폐지하는게 출산율에 더 도움되죠</a></div>"
        '<div class="tit"><a class="txt" onclick="dataLayer.push({click_hotdeal_post})" '
        'href="https://mlbpark.donga.com/mp/b.php?id=202612120120609519&p=1&b=bullpen&m=view">'
        "[생활용품] <span class=\"price\">[21,900원]</span> 카본매트</a></div>"
    )
    bobae_html = (
        '<td class="bsubject"><a class="bsubject" href="/view?code=best&No=1054443&vdate=">'
        "아빠는 마을버스 기사였다.jpg</a></td>"
        '<td class="bsubject"><a class="bsubject" href="/view?code=best&No=1054440&vdate=">'
        "[삭제 재업] 문파들 회식날</a></td>"
    )
    inven_html = (
        '<a href="https://www.inven.co.kr/board/webzine/2097/2762572">'
        '<span class="cate" data-category="계층">계층</span>'
        '<span class="txt">아버지가 오늘 폐암진단 받고오심</span></a>'
        '<a href="https://www.inven.co.kr/board/webzine/2097/2762368">'
        '<span class="cate" data-category="유머">유머</span>'
        '<span class="txt">복싱 15년 하면서 만났던 재밌는 사람들 썰</span></a>'
    )

    def fake_fetcher(url: str, timeout: float = 8.0) -> str:
        if "mlbpark.donga.com" in url:
            return mlbpark_html
        if "bobaedream.co.kr" in url:
            return bobae_html
        if "inven.co.kr" in url:
            return inven_html
        raise RuntimeError("skip")

    items, statuses = collect_all(mode="pc", fetcher=fake_fetcher)
    by_source = {}
    for it in items:
        by_source.setdefault(it.source, []).append(it)

    assert any(st.ok and st.source == "mlbpark" for st in statuses)
    assert any(st.ok and st.source == "bobae" for st in statuses)
    assert any(st.ok and st.source == "inven" for st in statuses)

    # 엠팍: 공지(b=notice)·핫딜 광고글(onclick)은 빠지고 불펜 게시글만 남는다
    assert [it.title for it in by_source["mlbpark"]] == ["냉정하게 육휴 폐지하는게 출산율에 더 도움되죠"]
    assert by_source["mlbpark"][0].url.startswith("https://mlbpark.donga.com/mp/b.php?id=")

    assert [it.title for it in by_source["bobae"]][0] == "아빠는 마을버스 기사였다.jpg"
    assert by_source["bobae"][0].url == "https://www.bobaedream.co.kr/view?code=best&No=1054443&vdate="

    # 인벤: 말머리(span.cate)를 빼고 제목만
    assert [it.title for it in by_source["inven"]] == [
        "아버지가 오늘 폐암진단 받고오심",
        "복싱 15년 하면서 만났던 재밌는 사람들 썰",
    ]

    source_labels = {it.source: SOURCE_LABELS.get(it.source) for it in items}
    assert source_labels["mlbpark"] == "엠팍"
    assert source_labels["bobae"] == "보배드림"
    assert source_labels["inven"] == "인벤"


def test_clien_collector_preserves_anchor_href():
    clien_html = (
        '<div class="list_item">'
        '<a class="list_subject" href="/service/board/park/123456">'
        '<span class="subject_fixed">클리앙 인기글 제목 테스트입니다</span>'
        "</a></div>"
    )

    def fake_fetcher(url: str, timeout: float = 8.0) -> str:
        if "clien.net" in url:
            return clien_html
        raise RuntimeError("skip")

    items, _ = collect_all(mode="pc", fetcher=fake_fetcher)
    clien_items = [it for it in items if it.source == "clien"]
    assert len(clien_items) == 1
    assert clien_items[0].url == "https://www.clien.net/service/board/park/123456"


