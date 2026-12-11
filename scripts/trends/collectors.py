"""4축 멀티소스 실시간 이슈 수집기 (포털 · 커뮤니티 · 뉴스 · 소셜).

각 소스는 독립 실행·예외 격리되므로 일부 사이트가 403/타임아웃으로 실패해도
나머지 소스로 정상 수집을 완료한다.
"""

from __future__ import annotations

import json
import os
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from scripts.trends.models import (
    AXES,
    RawItem,
    SourceStatus,
    clean_text,
    normalize_canonical_key,
    safe_http_url,
)

MAX_TOTAL_ITEMS = 240
FETCH_TIMEOUT_SECONDS = 8.0
MAX_RESPONSE_BYTES = 1_500_000
HT_NS = "https://trends.google.com/trending/rss"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}

Fetcher = Callable[[str, float], str]


def decode_response_bytes(
    raw: bytes,
    declared_encoding: Optional[str] = None,
    apparent_encoding: Optional[str] = None,
) -> str:
    """ISO-8859-1 기본 헤더로 인한 UTF-8/CP949 한글 깨짐을 방지해 디코딩한다."""
    declared = (declared_encoding or "").strip().lower()
    if declared and declared not in ("iso-8859-1", "latin-1", "latin1", "ascii"):
        try:
            return raw.decode(declared, errors="replace")
        except LookupError:
            pass
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError as exc:
            # 최대 바이트 상한에서 끝부분 멀티바이트 UTF-8이 잘린 경우만 안전 절단해 복구
            if exc.start >= max(0, len(raw) - 4):
                return raw[: exc.start].decode(enc, errors="replace")
    for enc in ("cp949", "euc-kr", apparent_encoding or ""):
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def default_fetch(url: str, timeout: float = FETCH_TIMEOUT_SECONDS) -> str:
    """HTTP GET 원문 텍스트 조회(크기 상한·컨텍스트 해제·인코딩 보정 포함)."""
    with requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout, stream=True) as resp:
        resp.raise_for_status()
        chunks: List[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=32_768):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_RESPONSE_BYTES:
                break
            chunks.append(chunk)
        raw = b"".join(chunks)
        declared = resp.encoding
    return decode_response_bytes(raw, declared_encoding=declared)


def _safe_xml_root(xml_text: str) -> ET.Element:
    if not xml_text or "<!ENTITY" in xml_text.upper():
        raise ValueError("invalid_or_unsafe_xml")
    return ET.fromstring(xml_text)


def _find_text(elem: ET.Element, tag: str) -> str:
    node = elem.find(tag)
    return node.text if node is not None and node.text else ""


def _parse_traffic_int(text: str) -> int:
    digits = re.sub(r"[^0-9]", "", text or "")
    try:
        return int(digits) if digits else 0
    except ValueError:
        return 0


def parse_google_trends_rss(xml_text: str, limit: int = 20) -> List[RawItem]:
    """구글 트렌드 한국 공식 RSS XML 파싱."""
    root = _safe_xml_root(xml_text)
    ht = f"{{{HT_NS}}}"
    items: List[RawItem] = []
    for node in root.findall("./channel/item"):
        title = clean_text(_find_text(node, "title"), max_len=120)
        if not title:
            continue
        heat = _parse_traffic_int(_find_text(node, f"{ht}approx_traffic"))
        url = ""
        news_source = ""
        for news_node in node.findall(f"{ht}news_item"):
            cand_url = safe_http_url(_find_text(news_node, f"{ht}news_item_url"))
            cand_src = clean_text(_find_text(news_node, f"{ht}news_item_source"), max_len=40)
            if cand_url:
                url = cand_url
                news_source = cand_src
                break
        items.append(
            RawItem(
                id=0,
                axis="portal",
                source="google_trends",
                title=title,
                url=url,
                heat=heat,
                news_source=news_source,
            )
        )
        if len(items) >= limit:
            break
    return items


def parse_signal_json(payload: object, limit: int = 15) -> List[RawItem]:
    """시그널(api.signal.bz/news/realtime) JSON 응답 파싱."""
    if not isinstance(payload, dict):
        return []
    rows = payload.get("top10") or payload.get("keywords") or []
    if not isinstance(rows, list):
        return []
    items: List[RawItem] = []
    for idx, row in enumerate(rows):
        if isinstance(row, dict):
            kw = clean_text(row.get("keyword") or row.get("title"), max_len=80)
        else:
            kw = clean_text(str(row), max_len=80)
        if not kw:
            continue
        items.append(
            RawItem(
                id=0,
                axis="portal",
                source="signal_bz",
                title=kw,
                url="",
                heat=max(1, 20 - idx),
            )
        )
        if len(items) >= limit:
            break
    return items


def parse_nate_json_or_html(text: str, limit: int = 15) -> List[RawItem]:
    """네이트 실시간 이슈 키워드 JSON/JSONP 파싱."""
    raw = (text or "").strip()
    if not raw:
        return []
    start = raw.find("[")
    end = raw.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        rows = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return []
    if not isinstance(rows, list):
        return []
    items: List[RawItem] = []
    for idx, row in enumerate(rows):
        kw = ""
        if isinstance(row, list) and len(row) >= 2:
            kw = clean_text(str(row[1]), max_len=80)
        elif isinstance(row, dict):
            kw = clean_text(row.get("keyword") or row.get("title"), max_len=80)
        if not kw:
            continue
        items.append(
            RawItem(
                id=0,
                axis="portal",
                source="nate_issue",
                title=kw,
                url="",
                heat=max(1, 20 - idx),
            )
        )
        if len(items) >= limit:
            break
    return items


def parse_rss_feed(
    xml_text: str,
    axis: str,
    source: str,
    limit: int = 25,
    default_news_source: str = "",
) -> List[RawItem]:
    """표준 RSS 2.0 / Atom 피드에서 제목·링크·언론사를 추출한다."""
    root = _safe_xml_root(xml_text)
    items: List[RawItem] = []
    nodes = root.findall("./channel/item")
    if not nodes:
        nodes = root.findall(".//{http://www.w3.org/2005/Atom}entry")

    for node in nodes:
        raw_title = _find_text(node, "title") or _find_text(node, "{http://www.w3.org/2005/Atom}title")
        title = clean_text(raw_title, max_len=160)
        if not title:
            continue
        news_source = default_news_source
        if source == "google_news_kr" and " - " in title:
            head, tail = title.rsplit(" - ", 1)
            if head.strip() and len(tail.strip()) <= 30:
                title = head.strip()
                news_source = tail.strip()
        raw_link = _find_text(node, "link")
        if not raw_link:
            atom_link = node.find("{http://www.w3.org/2005/Atom}link")
            if atom_link is not None:
                raw_link = atom_link.attrib.get("href", "")
        url = safe_http_url(raw_link)
        items.append(
            RawItem(
                id=0,
                axis=axis,
                source=source,
                title=title,
                url=url,
                news_source=news_source,
            )
        )
        if len(items) >= limit:
            break
    return items


def parse_html_links(
    html_text: str,
    axis: str,
    source: str,
    base_url: str,
    selectors: Sequence[str],
    limit: int = 25,
    min_title_len: int = 2,
    require_url: bool = True,
    title_child_selector: Optional[str] = None,
) -> List[RawItem]:
    """CSS 셀렉터 목록에서 제목·링크를 추출하고 중복을 제거한다.

    `title_child_selector`를 주면 링크 안의 그 자식 요소 글자만 제목으로 쓴다
    (예: 인벤은 `<a><span class="cate">유머</span><span class="txt">제목</span></a>`).
    """
    if not html_text:
        return []
    soup = BeautifulSoup(html_text, "html.parser")
    seen_keys = set()
    items: List[RawItem] = []

    for selector in selectors:
        for anchor in soup.select(selector):
            title_node = anchor
            if title_child_selector:
                child = anchor.select_one(title_child_selector)
                if child is not None:
                    title_node = child
            title = clean_text(title_node.get_text(" ", strip=True), max_len=150)
            # 말미 댓글 수 표기 `[123]`, `(45)` 제거
            title = re.sub(r"\s*[\[(]\d+[\])]\s*$", "", title).strip()
            if len(title) < min_title_len:
                continue
            href = (anchor.get("href") or "").strip()
            if href and not href.lower().startswith(("http://", "https://", "javascript:", "data:", "mailto:", "#")):
                href = urljoin(base_url, href)
            url = safe_http_url(href)
            if require_url and not url:
                continue
            key = normalize_canonical_key(title)
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            items.append(RawItem(id=0, axis=axis, source=source, title=title, url=url))
            if len(items) >= limit:
                return items
    return items


def parse_youtube_trending_html(html_text: str, limit: int = 20) -> List[RawItem]:
    """유튜브 한국 급상승 페이지의 ytInitialData에서 영상 제목·링크를 추출한다."""
    if not html_text:
        return []
    pattern = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})".{0,300}?"title":\{"runs":\[\{"text":"([^"\\]{2,140})"')
    seen = set()
    items: List[RawItem] = []
    for match in pattern.finditer(html_text):
        vid, raw_title = match.group(1), match.group(2)
        if vid in seen:
            continue
        title = clean_text(raw_title, max_len=140)
        if len(title) < 2:
            continue
        seen.add(vid)
        items.append(
            RawItem(
                id=0,
                axis="social",
                source="youtube_kr",
                title=title,
                url=f"https://www.youtube.com/watch?v={vid}",
            )
        )
        if len(items) >= limit:
            break
    return items


def _fetch_retry(fetch: Fetcher, url: str, attempts: int = 2, pause: float = 1.2) -> str:
    """느리거나 순간적으로 끊기는 사이트(엠팍 등)를 위해 한 번 더 시도한다."""
    last_exc: Optional[BaseException] = None
    for attempt in range(attempts):
        try:
            return fetch(url, FETCH_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001 - 마지막 예외만 올린다
            last_exc = exc
            if attempt + 1 < attempts:
                time.sleep(pause)
    raise last_exc if last_exc else RuntimeError("fetch_failed")


def _collect_single(
    axis: str,
    source: str,
    fn: Callable[[], List[RawItem]],
) -> Tuple[List[RawItem], SourceStatus]:
    try:
        items = fn()
        return items, SourceStatus(axis=axis, source=source, ok=bool(items), count=len(items), error="" if items else "empty")
    except Exception as exc:  # noqa: BLE001 - 개별 소스 장애 격리
        return [], SourceStatus(axis=axis, source=source, ok=False, count=0, error=type(exc).__name__)


def _build_tasks(fetch: Fetcher) -> List[Tuple[str, str, Callable[[], List[RawItem]]]]:
    def _google_trends() -> List[RawItem]:
        return parse_google_trends_rss(fetch("https://trends.google.com/trending/rss?geo=KR", FETCH_TIMEOUT_SECONDS), 20)

    def _signal() -> List[RawItem]:
        raw = fetch("https://api.signal.bz/news/realtime", FETCH_TIMEOUT_SECONDS)
        return parse_signal_json(json.loads(raw), 15)

    def _nate() -> List[RawItem]:
        raw = fetch("https://www.nate.com/js/data/jsonLiveKeywordDataV1.js", FETCH_TIMEOUT_SECONDS)
        return parse_nate_json_or_html(raw, 15)

    def _fmkorea() -> List[RawItem]:
        html_text = fetch("https://www.fmkorea.com/best", FETCH_TIMEOUT_SECONDS)
        return parse_html_links(
            html_text,
            "community",
            "fmkorea",
            "https://www.fmkorea.com",
            ("h3.title a", "a.hotdeal_var8", "li.li_best2_pop0 a"),
            limit=25,
            min_title_len=4,
        )

    def _theqoo() -> List[RawItem]:
        html_text = fetch("https://theqoo.net/hot", FETCH_TIMEOUT_SECONDS)
        return parse_html_links(
            html_text,
            "community",
            "theqoo",
            "https://theqoo.net",
            ("td.title a:first-of-type", "a.title"),
            limit=25,
            min_title_len=4,
        )

    def _dcinside() -> List[RawItem]:
        html_text = fetch("https://gall.dcinside.com/board/lists/?id=dcbest", FETCH_TIMEOUT_SECONDS)
        return parse_html_links(
            html_text,
            "community",
            "dcinside",
            "https://gall.dcinside.com",
            ("td.gall_tit a:first-of-type",),
            limit=25,
            min_title_len=4,
        )

    def _clien() -> List[RawItem]:
        clien_html = fetch("https://www.clien.net/service/board/park", FETCH_TIMEOUT_SECONDS)
        return parse_html_links(
            clien_html,
            "community",
            "clien",
            "https://www.clien.net",
            ("a.list_subject",),
            limit=15,
            min_title_len=4,
            require_url=True,
        )

    def _ppomppu() -> List[RawItem]:
        ppom_html = fetch("https://www.ppomppu.co.kr/hot.php", FETCH_TIMEOUT_SECONDS)
        return parse_html_links(
            ppom_html,
            "community",
            "ppomppu",
            "https://www.ppomppu.co.kr",
            ("a.baseList-title", "td.title a"),
            limit=15,
            min_title_len=4,
        )

    def _mlbpark() -> List[RawItem]:
        # 엠팍 불펜(자유게시판) — 목록의 `a.txt`가 게시글 제목, 공지·광고는 b=notice 링크라 걸러진다.
        # 핫딜 광고글은 `onclick`(click_hotdeal_post)이 달려 있어 `:not([onclick])`으로 뺀다.
        html_text = _fetch_retry(fetch, "https://mlbpark.donga.com/mp/b.php?b=bullpen")
        rows = parse_html_links(
            html_text,
            "community",
            "mlbpark",
            "https://mlbpark.donga.com",
            ('a.txt:not([onclick])',),
            limit=30,
            min_title_len=4,
        )
        return [row for row in rows if "b=bullpen" in row.url][:20]

    def _bobae() -> List[RawItem]:
        # 보배드림 베스트글 — `a.bsubject`가 게시글 제목 링크다.
        html_text = fetch("https://www.bobaedream.co.kr/list?code=best", FETCH_TIMEOUT_SECONDS)
        return parse_html_links(
            html_text,
            "community",
            "bobae",
            "https://www.bobaedream.co.kr",
            ("a.bsubject",),
            limit=25,
            min_title_len=4,
        )[:20]

    def _inven() -> List[RawItem]:
        # 인벤 오픈이슈갤러리 — 제목 링크 안의 `span.txt`만 제목(앞의 `span.cate` 말머리 제외).
        html_text = fetch("https://www.inven.co.kr/board/webzine/2097", FETCH_TIMEOUT_SECONDS)
        return parse_html_links(
            html_text,
            "community",
            "inven",
            "https://www.inven.co.kr",
            ('a[href*="/board/webzine/2097/"]',),
            limit=30,
            min_title_len=4,
            title_child_selector="span.txt",
        )[:20]

    def _google_news() -> List[RawItem]:
        xml = fetch("https://news.google.com/rss?hl=ko&gl=KR&ceid=KR:ko", FETCH_TIMEOUT_SECONDS)
        return parse_rss_feed(xml, "news", "google_news_kr", limit=25)

    def _korean_rss() -> List[RawItem]:
        feeds = (
            ("https://www.yna.co.kr/rss/news.xml", "연합뉴스"),
            ("https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=01&plink=RSSREADER", "SBS"),
            ("https://www.hani.co.kr/rss/", "한겨레"),
        )
        out: List[RawItem] = []
        for url, press in feeds:
            try:
                out.extend(parse_rss_feed(fetch(url, FETCH_TIMEOUT_SECONDS), "news", "korean_rss", limit=12, default_news_source=press))
            except Exception:  # noqa: BLE001
                continue
        return out[:30]

    def _naver_ranking() -> List[RawItem]:
        html_text = fetch("https://news.naver.com/main/ranking/popularDay.naver", FETCH_TIMEOUT_SECONDS)
        return parse_html_links(
            html_text,
            "news",
            "naver_ranking",
            "https://news.naver.com",
            ("a.list_title",),
            limit=25,
            min_title_len=6,
        )

    def _youtube_kr() -> List[RawItem]:
        api_key = os.getenv("YOUTUBE_API_KEY", "").strip()
        if api_key and fetch is default_fetch:
            url = (
                "https://www.googleapis.com/youtube/v3/videos"
                "?part=snippet&chart=mostPopular&regionCode=KR&maxResults=20"
            )
            with requests.get(
                url,
                headers={**DEFAULT_HEADERS, "X-Goog-Api-Key": api_key},
                timeout=FETCH_TIMEOUT_SECONDS,
            ) as resp:
                resp.raise_for_status()
                data = resp.json()
            out: List[RawItem] = []
            for row in data.get("items", []):
                vid = row.get("id", "")
                title = clean_text((row.get("snippet") or {}).get("title"), max_len=140)
                if vid and title:
                    out.append(RawItem(0, "social", "youtube_kr", title, f"https://www.youtube.com/watch?v={vid}"))
            if out:
                return out[:20]
        html_text = fetch("https://www.youtube.com/feed/trending?gl=KR&hl=ko", FETCH_TIMEOUT_SECONDS)
        return parse_youtube_trending_html(html_text, limit=20)

    def _x_trends() -> List[RawItem]:
        html_text = fetch("https://trends24.in/korea/", FETCH_TIMEOUT_SECONDS)
        return parse_html_links(
            html_text,
            "social",
            "x_trends_kr",
            "https://trends24.in",
            ("ol.trend-card__list a", ".trend-name a"),
            limit=15,
            min_title_len=2,
            require_url=False,
        )

    return [
        ("portal", "google_trends", _google_trends),
        ("portal", "signal_bz", _signal),
        ("portal", "nate_issue", _nate),
        ("community", "fmkorea", _fmkorea),
        ("community", "theqoo", _theqoo),
        ("community", "dcinside", _dcinside),
        ("community", "clien", _clien),
        ("community", "ppomppu", _ppomppu),
        ("community", "mlbpark", _mlbpark),
        ("community", "bobae", _bobae),
        ("community", "inven", _inven),
        ("news", "google_news_kr", _google_news),
        ("news", "korean_rss", _korean_rss),
        ("news", "naver_ranking", _naver_ranking),
        ("social", "youtube_kr", _youtube_kr),
        ("social", "x_trends_kr", _x_trends),
    ]


def collect_all(
    mode: str = "pc",
    fetcher: Optional[Fetcher] = None,
) -> Tuple[List[RawItem], List[SourceStatus]]:
    """4축 전체 소스를 병렬 수집해 중복 제거·축 균형 상한(240건) 적용 후 반환한다."""
    _ = mode  # pc/fallback 모두 동일 소스 시도하되 실패는 격리
    fetch = fetcher or default_fetch
    tasks = _build_tasks(fetch)

    by_axis: Dict[str, List[RawItem]] = {axis: [] for axis in AXES}
    statuses: List[SourceStatus] = []

    with ThreadPoolExecutor(max_workers=6) as pool:
        future_map = {
            pool.submit(_collect_single, axis, source, fn): (axis, source)
            for axis, source, fn in tasks
        }
        for future in as_completed(future_map):
            items, status = future.result()
            statuses.append(status)
            by_axis.setdefault(status.axis, []).extend(items)

    # 소스명 정렬로 결정론적 순서 유지
    statuses.sort(key=lambda s: (AXES.index(s.axis) if s.axis in AXES else 99, s.source))

    # 소스+제목 정규화 중복 제거
    deduped_by_axis: Dict[str, List[RawItem]] = {}
    for axis in AXES:
        seen = set()
        clean_list: List[RawItem] = []
        for item in by_axis.get(axis, []):
            key = (item.source, normalize_canonical_key(item.title))
            if not key[1] or key in seen:
                continue
            seen.add(key)
            clean_list.append(item)
        deduped_by_axis[axis] = clean_list

    # 축별 라운드로빈으로 균형 있게 최대 240건 선택
    selected: List[RawItem] = []
    cursors = {axis: 0 for axis in AXES}
    while len(selected) < MAX_TOTAL_ITEMS:
        progressed = False
        for axis in AXES:
            rows = deduped_by_axis.get(axis, [])
            idx = cursors[axis]
            if idx < len(rows):
                selected.append(rows[idx])
                cursors[axis] = idx + 1
                progressed = True
                if len(selected) >= MAX_TOTAL_ITEMS:
                    break
        if not progressed:
            break

    for idx, item in enumerate(selected, start=1):
        item.id = idx

    return selected, statuses
