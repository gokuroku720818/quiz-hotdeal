#!/usr/bin/env python3
"""Single-source-of-truth HTML builder for quiz-hotdeal.

Rebuilds generated regions inside root index.html and the two self-contained
mini-app HTML files from trends.json, feed.json, and cards.json while strictly
preserving room-specific markup/theme/filters outside generated markers.

Constraints enforced:
- C1: Static <a href> markup for mini-apps (no JS-only clickable links).
- C2: Room 1 / Room 2 differences outside markers remain untouched.
- C4: Canonical mini-app paths are updated atomically via os.replace().
- C6: cards.json null fields (annual_fee, prev_month_min) are never coerced.
- G1: Deterministic, idempotent output (second run produces 0 diff).

Designed with Gemini 4 Neon (2026-12-12), supervisor-verified against the
live repo. Feed/cards renderers are marker-gated and dormant until their
DOM templates are verified (Phase 2); trends is the active section.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.badge_format import unit_badge_text  # noqa: E402

TRENDS_PATH = ROOT / "trends.json"
FEED_PATH = ROOT / "feed.json"
CARDS_PATH = ROOT / "cards.json"

HTML_MARKERS = {
    "TRENDS_LIST": ("<!-- GEN:TRENDS_LIST:START -->", "<!-- GEN:TRENDS_LIST:END -->"),
    "DEALS_LIST": ("<!-- GEN:DEALS_LIST:START -->", "<!-- GEN:DEALS_LIST:END -->"),
    "CARDS_LIST": ("<!-- GEN:CARDS_LIST:START -->", "<!-- GEN:CARDS_LIST:END -->"),
}

JS_MARKERS = {
    "FALLBACK_TRENDS": ("/* GEN:FALLBACK_TRENDS:START */", "/* GEN:FALLBACK_TRENDS:END */"),
    "FALLBACK_FEED": ("/* GEN:FALLBACK_FEED:START */", "/* GEN:FALLBACK_FEED:END */"),
}

FALLBACK_TRENDS_DROP_TOP: frozenset[str] = frozenset({
    "clustering_mode", "collected_count", "sources_ok", "sources_failed",
})
FALLBACK_TRENDS_DROP_ITEM: frozenset[str] = frozenset({
    "canonical_key", "score", "axes", "mention_count",
})

LEGACY_TRENDS_START = '<div class="trends-list" id="trendsList" aria-live="polite">'
LEGACY_TRENDS_END = "\n    </div>\n  </section>"
LEGACY_FALLBACK_TRENDS_RE = re.compile(r"var FALLBACK_TRENDS = \{.*\};")


@dataclass(frozen=True)
class TargetSpec:
    name: str
    path: Path
    kind: str  # "web" | "mini-app"
    trends_required: bool
    include_deal_id: bool = False
    include_gauge_src: bool = False
    wrap_deal_detail: bool = True
    deal_title_tag: str = "div"


DEFAULT_TARGETS: tuple[TargetSpec, ...] = (
    TargetSpec(
        name="mini-room1",
        path=ROOT / "mini-apps" / "toss-quiz-hotdeal" / "index.html",
        kind="mini-app",
        trends_required=True,
        include_deal_id=False,
        include_gauge_src=False,
        wrap_deal_detail=True,
        deal_title_tag="div",
    ),
    TargetSpec(
        name="mini-room2",
        path=ROOT / "mini-apps" / "toss-quiz-hotdeal-3" / "index.html",
        kind="mini-app",
        trends_required=True,
        include_deal_id=False,
        include_gauge_src=False,
        wrap_deal_detail=True,
        deal_title_tag="div",
    ),
    TargetSpec(
        name="web-root",
        path=ROOT / "index.html",
        kind="web",
        # Supervisor-verified 2026-12-12: root index.html matches the legacy
        # trends pattern exactly, so drift must fail loudly like the rooms.
        trends_required=True,
        include_deal_id=True,
        include_gauge_src=True,
        wrap_deal_detail=False,
        deal_title_tag="div",
    ),
)


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def safe_url(value: object) -> str:
    """href 에 넣을 URL 은 https 만 허용한다 — feed/trends 오염 시 javascript: 클릭 XSS 차단."""
    url = str(value or "").strip()
    return esc(url) if url.lower().startswith("https://") else ""


def compact_json_for_script(data: object) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return raw.replace("</", "<\\/")


def slim_fallback_trends(trends: dict) -> dict:
    """인라인 FALLBACK_TRENDS 전용 슬림화: UI 미사용 필드만 제거 (실측 2026-12-12).

    runner는 라이브 fetch 응답에서 쓰이므로 보존하고, community_top20이
    비어 있으면 community_top10을 폴백으로 보존한다. trends.json 원본과
    정적 #trendsList 렌더는 건드리지 않는다.
    """
    comm20 = trends.get("community_top20")
    has_comm20 = isinstance(comm20, list) and len(comm20) > 0
    slim: dict = {}
    for k, val in trends.items():
        if k in FALLBACK_TRENDS_DROP_TOP:
            continue
        if k == "community_top10" and has_comm20:
            continue
        if k == "items" and isinstance(val, list):
            slim[k] = [
                {ik: iv for ik, iv in item.items() if ik not in FALLBACK_TRENDS_DROP_ITEM}
                if isinstance(item, dict) else item
                for item in val
            ]
        else:
            slim[k] = val
    return slim


def detect_newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------------------
# Trends Renderers (Verified against tools/apply_static_trends_trends_tab.py)
# ---------------------------------------------------------------------------
def rank_class(rank: int) -> str:
    if rank == 1:
        return "trend-rank rank1"
    if rank in (2, 3):
        return "trend-rank top3"
    return "trend-rank"


def change_badge(item: dict) -> str:
    change = item.get("rank_change")
    if change == "NEW":
        return '<span class="trend-change is-new">NEW</span>'
    try:
        num = int(change)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return '<span class="trend-change is-same">-</span>'
    if num > 0:
        return f'<span class="trend-change is-up">&#9650;{num}</span>'
    if num < 0:
        return f'<span class="trend-change is-down">&#9660;{abs(num)}</span>'
    return '<span class="trend-change is-same">-</span>'


def render_keyword_card(item: dict) -> str:
    rank = int(item.get("rank") or 0)
    keyword = str(item.get("keyword") or "")
    naver = safe_url(item.get("naver_url")) or esc(
        f"https://search.naver.com/search.naver?query={quote_plus(keyword)}"
    )
    google = safe_url(item.get("google_url")) or esc(
        f"https://www.google.com/search?q={quote_plus(keyword)}"
    )
    axes = "".join(
        f'\n          <span class="trend-axis-chip">{esc(label)}</span>'
        for label in (item.get("axis_labels") or [])
    )
    source_count = item.get("source_count")
    if source_count:
        axes += f'\n          <span class="trend-axis-chip count">{esc(source_count)}곳 교차</span>'
    news = item.get("representative_news") or {}
    news_html = ""
    if safe_url(news.get("url")) and news.get("title"):
        news_html = (
            f'\n        <a class="trend-news" href="{safe_url(news.get("url"))}" '
            f'target="_blank" rel="noopener noreferrer">'
            f'<span class="trend-news-src">[{esc(news.get("source"))}]</span>'
            f'{esc(news.get("title"))}</a>'
        )
    return (
        f'      <article class="trend-card" data-set="keywords">\n'
        f'        <div class="trend-row">\n'
        f'          <div class="trend-main">\n'
        f'            <span class="{rank_class(rank)}">{rank}</span>\n'
        f'            <a class="trend-keyword" href="{naver}" target="_blank" rel="noopener noreferrer">{esc(item.get("keyword"))}</a>\n'
        f'          </div>\n'
        f'          <div class="trend-badges">\n'
        f'            {change_badge(item)}\n'
        f'            <span class="trend-cat">{esc(item.get("category"))}</span>\n'
        f'          </div>\n'
        f'        </div>\n'
        f'        <p class="trend-summary">{esc(item.get("summary"))}</p>\n'
        f'        <div class="trend-axes">{axes}\n'
        f'        </div>{news_html}\n'
        f'        <div class="trend-actions">\n'
        f'          <a class="trend-link-btn primary" href="{naver}" target="_blank" rel="noopener noreferrer">네이버 검색 ↗</a>\n'
        f'          <a class="trend-link-btn" href="{google}" target="_blank" rel="noopener noreferrer">구글 검색 ↗</a>\n'
        f'        </div>\n'
        f'      </article>'
    )


def render_community_card(item: dict) -> str:
    rank = int(item.get("rank") or 0)
    url = safe_url(item.get("url"))
    source = re.sub(r"[^a-z0-9_-]", "", str(item.get("source") or "").lower())
    return (
        f'      <article class="trend-card" data-set="community" hidden>\n'
        f'        <div class="trend-row">\n'
        f'          <div class="trend-main">\n'
        f'            <span class="{rank_class(rank)}">{rank}</span>\n'
        + (
            f'            <a class="trend-keyword" href="{url}" target="_blank" rel="noopener noreferrer">{esc(item.get("title"))}</a>\n'
            if url else
            f'            <span class="trend-keyword">{esc(item.get("title"))}</span>\n'
        )
        + f'          </div>\n'
        f'          <div class="trend-badges">\n'
        f'            <span class="trend-cat">{esc(item.get("category"))}</span>\n'
        f'          </div>\n'
        f'        </div>\n'
        f'        <p class="trend-summary">{esc(item.get("one_liner"))}</p>\n'
        f'        <div class="trend-axes">\n'
        f'          <span class="comm-src-chip src-{source}">{esc(item.get("source_label"))}</span>\n'
        f'        </div>\n'
        + (
            f'        <div class="trend-actions">\n'
            f'          <a class="trend-link-btn primary" href="{url}" target="_blank" rel="noopener noreferrer">원글 보기 ↗</a>\n'
            f'        </div>\n'
            if url else ""
        )
        + '      </article>'
    )


def render_trends_block(data: dict) -> str:
    cards = [render_keyword_card(i) for i in (data.get("items") or [])]
    community = data.get("community_top20") or data.get("community_top10") or []
    cards += [render_community_card(i) for i in community]
    header = (
        "    <!-- 실시간 검색어/커뮤글: 피클 앱 안에서도 눌리도록 정적 <a href> 카드로 직접 써 둔다.\n"
        "         FALLBACK_TRENDS(스크립트)와 이 블록은 같은 trends.json 스냅샷에서 만든다.\n"
        "         tools/build.py 가 자동 생성하므로 직접 편집하지 않는다. -->\n"
    )
    return "\n" + header + "\n".join(cards) + "\n"


# ---------------------------------------------------------------------------
# Feed & Cards Renderers (Phase 2: Marker-gated; DOM classes require verification)
# ---------------------------------------------------------------------------
def render_price_gauge(gauge: dict, *, include_src: bool) -> str:
    head_title = esc(gauge.get("head_title"))
    head_now = esc(gauge.get("head_now"))
    aria_label = esc(gauge.get("aria_label"))
    pin_left = esc(gauge.get("pin_left"))
    pin_extra = str(gauge.get("pin_class") or "").strip()
    pin_cls = f"gauge-pin {esc(pin_extra)}" if pin_extra else "gauge-pin"
    labels = gauge.get("labels") or []
    labels_html = "".join(f"<span>{esc(lb)}</span>" for lb in labels)

    lines = [
        '        <div class="price-gauge">',
        f'          <div class="gauge-head"><span>{head_title}</span><span class="gauge-now">{head_now}</span></div>',
        f'          <div class="gauge-track" role="img" aria-label="{aria_label}"><span class="{pin_cls}" style="left: {pin_left}"></span></div>',
        f'          <div class="gauge-labels">{labels_html}</div>',
    ]
    src_text = gauge.get("src")
    if include_src and src_text:
        lines.append(f'          <div class="gauge-src">{esc(src_text)}</div>')
    lines.append("        </div>")
    return "\n".join(lines)


def render_deal_card(deal: dict, *, spec: TargetSpec) -> str:
    """Render a single static hotdeal card matching verified article.card DOM.

    Phase 2 (2026-12-12): feed.json render object is the SSOT for badge/flame/
    gauge/hint/ship fields. Supervisor extension: render.title overrides the
    feed title when the static card title differs (5 deals, spaced "x" form).
    """
    r = deal.get("render")
    if not isinstance(r, dict):
        raise SystemExit(
            f"feed.json: deal {deal.get('id')!r} has render_static=True but missing 'render' object"
        )

    deal_id = str(deal.get("id") or "")
    title = esc(r.get("title") or deal.get("title"))
    price = esc(deal.get("price"))
    origin_price = deal.get("originPrice")
    discount = deal.get("discount")
    partners_url = safe_url(deal.get("partners_url"))
    if not partners_url:
        raise SystemExit(f"feed.json: static deal {deal_id!r} missing partners_url")

    tags_list = r.get("tags") or (["hot"] if deal.get("hot") else [])
    data_tags = esc(" ".join(str(t) for t in tags_list if t))
    deal_id_attr = f' data-deal-id="{esc(deal_id)}"' if spec.include_deal_id else ""

    tier_cls = esc(r.get("badge_tier_class") or "t1")
    tier_txt = esc(r.get("badge_tier_text"))
    deal_badge = esc(r.get("badge_deal"))

    title_tag = spec.deal_title_tag

    price_parts: list[str] = []
    if discount:
        price_parts.append(f'<span class="deal-discount">{esc(discount)}</span>')
    price_label = r.get("price_label")
    if price_label:
        price_parts.append(
            f'<span class="deal-price-label">{esc(price_label)}</span>',
        )
    price_parts.append(f'<span class="deal-price">{price}</span>')
    if origin_price:
        price_parts.append(f'<span class="deal-origin">{esc(origin_price)}</span>')
    if os.environ.get("DISABLE_BADGES") != "1":
        try:
            unit_badge = unit_badge_text(r.get("title") or deal.get("title"), deal.get("price"))
        except Exception:
            unit_badge = None
        if unit_badge:
            price_parts.append(f'<span class="deal-price-label">{esc(unit_badge)}</span>')
    lowest_flame = r.get("lowest_flame")
    if lowest_flame:
        price_parts.append(f'<span class="lowest-flame">{esc(lowest_flame)}</span>')
    price_row_html = "".join(price_parts)

    fire_cls = " card-fire" if deal.get("pin_top") is True else ""
    lines = [
        f'      <article class="card{fire_cls}" data-tags="{data_tags}"{deal_id_attr}>',
        f'        <div class="card-head"><div><span class="badge badge-tier {tier_cls}">{tier_txt}</span><span class="badge badge-deal">{deal_badge}</span></div></div>',
        f'        <{title_tag} class="q-title">{title}</{title_tag}>',
        f'        <div class="deal-price-row">{price_row_html}</div>',
    ]

    gauge = r.get("gauge")
    if isinstance(gauge, dict):
        lines.append(render_price_gauge(gauge, include_src=spec.include_gauge_src))

    hint_text = r.get("hint") if r.get("hint") is not None else (deal.get("note") or "")
    # Supervisor: mini-apps only wrap long-hint cards in the detail toggle
    # (cards 0-2 unwrapped in both rooms); explicit per-deal flag, no guessing.
    if spec.wrap_deal_detail and r.get("detail_toggle", True):
        lines.extend([
            '        <div class="deal-detail">',
            f'          <div class="q-hint">{esc(hint_text)}</div>',
            '          <button type="button" class="deal-more" aria-expanded="false">상세 보기</button>',
            '        </div>',
        ])
    else:
        lines.append(f'        <div class="q-hint">{esc(hint_text)}</div>')

    ship_note = r.get("ship_note")
    if ship_note:
        lines.append(f'        <div class="ship-note">{esc(ship_note)}</div>')

    lines.extend([
        '        <div class="deal-actions">',
        f'          <a class="deal-link" href="{partners_url}" target="_blank" rel="noopener noreferrer">🛒 쿠팡 특가 보러가기</a>',
        f'          <button type="button" class="deal-copy-btn" data-url="{partners_url}">🔗 복사</button>',
        '        </div>',
        '      </article>',
    ])
    return "\n".join(lines)


def _is_https_url(url: object) -> bool:
    if not isinstance(url, str) or not url.strip() or re.search(r"\s", url):
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme == "https" and bool(parsed.hostname)


def quarantine_invalid_deals(feed: dict) -> tuple[dict, list[str]]:
    """origin_url이 비었거나 https가 아닌 딜을 렌더/임베드에서 격리한다.

    feed.json 원본은 건드리지 않는다(SSOT 무변경). render_exclude_reason이
    있는 딜은 의도적 제외라 그대로 둔다. 절반 초과가 깨졌으면 feed 붕괴로
    보고 빌드를 실패시킨다.
    """
    deals = feed.get("hotdeals") or []
    kept, dropped = [], []
    for deal in deals:
        if (
            isinstance(deal, dict)
            and not deal.get("render_exclude_reason")
            and not _is_https_url(deal.get("origin_url"))
        ):
            dropped.append(str(deal.get("id") or "<no-id>"))
        else:
            kept.append(deal)
    if dropped and len(dropped) * 2 > len(deals):
        raise SystemExit(
            f"feed quarantine collapse: {len(dropped)}/{len(deals)} deals have invalid origin_url"
        )
    if not dropped:
        return feed, []
    cleaned = dict(feed)
    cleaned["hotdeals"] = kept
    return cleaned, dropped


# --- 핫딜 정렬 (2026-12-19 대표님 지시) -----------------------------------
# 잘 눌리게: 1) 저렴한 식품류(3만원 이하)를 맨 위 티어로, 2) 그 안과
# 나머지는 할인율 큰 순. feed.json에 카테고리 필드가 없어 제목 키워드로
# 식품을 판정하되, 화장품·펫용품 등 식품 단어가 섞인 비식품은 제외한다.
CHEAP_FOOD_MAX_PRICE = 30000
FOOD_KEYWORDS = (
    "과일", "사과", "배즙", "귤", "오렌지", "바나나", "포도", "딸기", "수박",
    "참외", "복숭아", "망고", "키위", "토마토", "채소", "야채", "감자",
    "고구마", "양파", "마늘", "김치", "쌀", "잡곡", "현미", "귀리", "보리",
    "한돈", "소고기", "돼지고기", "닭고기", "삼겹살", "목살", "등뼈",
    "고등어", "연어", "새우", "오징어", "생선", "커피", "아메리카노",
    "원두", "음료", "주스", "우유", "요거트", "치즈", "계란", "달걀",
    "식빵", "떡볶이", "라면", "국수", "파스타", "피자", "치킨", "만두",
    "간편식", "도시락", "샐러드", "견과", "과자", "쿠키", "초콜릿",
    "사탕", "젤리", "시리얼", "오트밀", "두부", "된장", "고추장",
    "식용유", "참기름", "올리브유", "밀가루", "식재료", "반찬", "국물",
    "찌개", "햄", "소시지", "베이컨", "버터", "잼", "꿀",
)
NON_FOOD_KEYWORDS = (
    "크림", "클렌저", "클렌징", "바디워시", "샴푸", "치약", "티슈",
    "고양이", "강아지", "모래", "사료", "정리용기", "용기", "세제",
    "화장품", "스킨", "로션", "향수", "마스크팩", "선크림",
)


def _deal_price(deal: dict) -> int:
    digits = re.sub(r"[^0-9]", "", str(deal.get("price") or ""))
    return int(digits) if digits else 0


def _deal_discount(deal: dict) -> float:
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", str(deal.get("discount") or ""))
    return float(m.group(1)) if m else 0.0


def is_cheap_food(deal: dict) -> bool:
    title = str(deal.get("title") or "")
    if any(k in title for k in NON_FOOD_KEYWORDS):
        return False
    price = _deal_price(deal)
    return 0 < price <= CHEAP_FOOD_MAX_PRICE and any(
        k in title for k in FOOD_KEYWORDS
    )


def sort_deals(deals: list) -> list:
    """pin_top(개꿀 핫딜) 최상단, 그다음 저렴한 식품 티어, 할인율 내림차순."""
    return sorted(
        deals,
        key=lambda d: (
            0 if d.get("pin_top") is True else 1,
            0 if is_cheap_food(d) else 1,
            -_deal_discount(d),
            _deal_price(d),
        ),
    )


def render_deals_block(feed: dict, *, spec: TargetSpec) -> str:
    deals = sort_deals([
        d for d in (feed.get("hotdeals") or [])
        if d.get("render_static") is True
    ])
    if not deals:
        # 골드박스 교체 등으로 라이브 딜이 전부 종료된 정상 상태.
        # 빈 목록으로 두면 프론트 JS가 localStorage 옛 딜을 되살리므로
        # .deal-empty 안내를 정적으로 박아 둔다 (CSS·JS 가드 기존재).
        return "\n" + "\n".join([
            '      <div class="deal-empty">',
            '        <div class="deal-empty-ico" aria-hidden="true">🛒</div>',
            '        <p class="deal-empty-title">지금은 진행 중인 핫딜이 없어요</p>',
            '        <p class="deal-empty-desc">새 골드박스·특가가 검증되면 여기에 바로 올라옵니다.<br>잠시 뒤 다시 확인해 주세요.</p>',
            '      </div>',
        ]) + "\n"
    return "\n" + "\n".join(render_deal_card(d, spec=spec) for d in deals) + "\n"


# ---------------------------------------------------------------------------
# Region Replacement Engine
# ---------------------------------------------------------------------------
def replace_between_markers(text: str, start_marker: str, end_marker: str, body: str, path: Path) -> tuple[str, bool]:
    s_count = text.count(start_marker)
    e_count = text.count(end_marker)
    if s_count == 0 and e_count == 0:
        return text, False
    if s_count != 1 or e_count != 1:
        raise SystemExit(
            f"{path}: malformed marker count for {start_marker!r} (start={s_count}, end={e_count})"
        )
    s_idx = text.index(start_marker)
    e_idx = text.index(end_marker)
    if e_idx < s_idx:
        raise SystemExit(f"{path}: end marker precedes start marker for {start_marker!r}")
    inner_start = s_idx + len(start_marker)
    updated = text[:inner_start] + body + text[e_idx:]
    return updated, True


def apply_trends_to_text(
    text: str,
    trends: dict,
    path: Path,
    *,
    required: bool,
    bootstrap_markers: bool,
) -> tuple[str, list[str]]:
    notes: list[str] = []
    compact = compact_json_for_script(slim_fallback_trends(trends))
    js_assign = f"var FALLBACK_TRENDS = {compact};"

    # 1) FALLBACK_TRENDS
    js_start, js_end = JS_MARKERS["FALLBACK_TRENDS"]
    text, matched_js = replace_between_markers(text, js_start, js_end, js_assign, path)
    if matched_js:
        notes.append("FALLBACK_TRENDS(marker)")
    else:
        replacement = f"{js_start}{js_assign}{js_end}" if bootstrap_markers else js_assign
        text, n = LEGACY_FALLBACK_TRENDS_RE.subn(lambda _m: replacement, text, count=1)
        if n == 1:
            notes.append("FALLBACK_TRENDS(bootstrap)" if bootstrap_markers else "FALLBACK_TRENDS(legacy)")
        elif required:
            raise SystemExit(f"{path}: FALLBACK_TRENDS marker/assignment not found")
        else:
            notes.append("SKIP:FALLBACK_TRENDS(no_marker)")

    # 2) #trendsList static HTML block
    html_start, html_end = HTML_MARKERS["TRENDS_LIST"]
    block = render_trends_block(trends)
    # Supervisor fix (2026-12-12): marker-mode body must byte-match the
    # bootstrap inner content (block + indent before END marker), otherwise
    # build --check reports drift forever after bootstrapping.
    text, matched_html = replace_between_markers(text, html_start, html_end, block + "    ", path)
    if matched_html:
        notes.append("TRENDS_LIST(marker)")
    else:
        pos = text.find(LEGACY_TRENDS_START)
        if pos >= 0:
            inner_start = pos + len(LEGACY_TRENDS_START)
            end = text.find(LEGACY_TRENDS_END, inner_start)
            if end < 0:
                if required:
                    raise SystemExit(f"{path}: #trendsList closing block not found")
                notes.append("SKIP:TRENDS_LIST(legacy_end_not_found)")
            else:
                injected = (
                    f"\n    {html_start}{block}    {html_end}\n"
                    if bootstrap_markers
                    else block
                )
                text = text[:inner_start] + injected + text[end:]
                notes.append("TRENDS_LIST(bootstrap)" if bootstrap_markers else "TRENDS_LIST(legacy)")
        elif required:
            raise SystemExit(f"{path}: #trendsList marker/container not found")
        else:
            notes.append("SKIP:TRENDS_LIST(no_marker)")

    return text, notes


DEAL_NOTICE_RE = re.compile(r"(<strong>)오늘 검증을 통과한 \d+건(</strong>)")


def live_deal_count(feed: dict) -> int:
    """상단 안내문 건수 = web.js feedDeals()와 동일 기준의 라이브 딜 수.

    card-/notice- 접두 항목은 딜이 아니므로 제외하고, 제목 있는 항목만 센다.
    정적 HTML 안내문이 이 값으로 렌더돼 JS 동적 렌더 전에도 feed.json과 일치한다.
    """
    count = 0
    for deal in feed.get("hotdeals") or []:
        if not isinstance(deal, dict):
            continue
        deal_id = str(deal.get("id") or "")
        if deal_id.startswith(("card-", "notice-")):
            continue
        if deal.get("title") or deal.get("name"):
            count += 1
    return count


LEGACY_DEALS_RE = re.compile(
    r'(<div class="grid two-col" id="dealList">)\n'
    r"(      <article class=\"card\".*?</article>)"
    r"(\n      <button type=\"button\" class=\"feed-banner\")",
    re.DOTALL,
)


def apply_feed_to_text(
    text: str,
    feed: dict,
    spec: TargetSpec,
    *,
    strict_markers: bool,
    bootstrap_markers: bool = False,
) -> tuple[str, list[str]]:
    path = spec.path
    notes: list[str] = []
    compact = compact_json_for_script(feed)

    js_start, js_end = JS_MARKERS["FALLBACK_FEED"]
    text, ok_js = replace_between_markers(text, js_start, js_end, f"var FALLBACK_FEED = {compact};", path)
    notes.append("FALLBACK_FEED(marker)" if ok_js else "SKIP:FALLBACK_FEED(no_marker)")

    d_start, d_end = HTML_MARKERS["DEALS_LIST"]
    deals_body = render_deals_block(feed, spec=spec) + "    "
    text, ok_deals = replace_between_markers(text, d_start, d_end, deals_body, path)
    if ok_deals:
        notes.append("DEALS_LIST(marker)")
    elif bootstrap_markers:
        # Wrap existing static cards with GEN markers (feed-banner stays
        # outside), then let marker mode normalize content in the same pass.
        text, n = LEGACY_DEALS_RE.subn(
            lambda m: f"{m.group(1)}\n    {d_start}\n{m.group(2)}\n    {d_end}{m.group(3)}",
            text,
            count=1,
        )
        if n != 1:
            raise SystemExit(f"{path}: #dealList legacy block not found for bootstrap")
        text, ok_deals = replace_between_markers(text, d_start, d_end, deals_body, path)
        notes.append("DEALS_LIST(bootstrap)")
    else:
        notes.append("SKIP:DEALS_LIST(no_marker)")

    # 상단 안내문 건수를 feed.json 라이브 건수로 동기화 (웹·미니앱 동일).
    # JS 동적 렌더(web.js renderDealList)가 같은 값으로 덮으므로 정적/동적 일치.
    notice_count = live_deal_count(feed)
    text, n_notice = DEAL_NOTICE_RE.subn(
        lambda m: f"{m.group(1)}오늘 검증을 통과한 {notice_count}건{m.group(2)}",
        text,
        count=1,
    )
    notes.append(
        f"DEAL_NOTICE({notice_count}건)" if n_notice == 1 else "SKIP:DEAL_NOTICE(not_found)"
    )

    if strict_markers and not (ok_deals or ok_js):
        raise SystemExit(f"{path}: strict-markers enabled but no feed markers found")
    return text, notes


# Phase 2: inline cards.json injection removed; mini-apps load slimmed
# sibling cards-data.js via tools/build_cards_data.py (--sections cards delegates).


def load_json(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"missing source file: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


# --- feed 타임스탬프 자동 갱신 (2026-12-19 피클 점검 지적) -----------------
# feed 내용(핫딜 추가·하차·정렬 등)이 바뀌었는데 updated_at이 옛 값으로
# 남으면 시간 필드 기반 감시가 변경을 놓친다. 빌드 시점에 기준본(HTML에
# 임베드된 FALLBACK_FEED, git HEAD의 feed.json)과 내용을 비교해, 내용이
# 달라졌는데 타임스탬프가 기준본보다 새것이 아니면 지금(KST)으로 찍는다.
# 이미 새 타임스탬프가 찍혀 있으면 건드리지 않으므로 재실행 diff 0(멱등).
KST = timezone(timedelta(hours=9))
FEED_STAMP_KEYS = ("updated_at", "data_updated_at")


def _now_kst() -> datetime:
    return datetime.now(KST)


def _parse_iso(value: object) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=KST)


def _feed_without_stamps(feed: dict) -> dict:
    return {k: v for k, v in feed.items() if k not in FEED_STAMP_KEYS}


def feed_needs_stamp(
    feed: dict,
    baselines: Sequence[dict],
    *,
    feed_mtime: datetime | None = None,
) -> bool:
    """내용이 기준본과 달라졌는데 타임스탬프가 그만큼 새것이 아니면 True.

    스탬프 이후에 파일이 다시 수정됐으면(mtime이 스탬프보다 1초 넘게 뒤)
    그 수정분은 스탬프에 반영되지 않은 것으로 보고 다시 찍는다. 빌드가
    스탬프를 쓸 때 mtime도 함께 갱신되므로 재실행은 여전히 멱등하다.
    """
    current_stamp = _parse_iso(feed.get("updated_at"))
    if current_stamp is None:
        return True
    edited_after_stamp = (
        feed_mtime is not None
        and feed_mtime > current_stamp + timedelta(seconds=1)
    )
    content = _feed_without_stamps(feed)
    for base in baselines:
        if _feed_without_stamps(base) == content:
            continue
        base_stamp = _parse_iso(base.get("updated_at"))
        if base_stamp is None or current_stamp <= base_stamp or edited_after_stamp:
            return True
    return False


def _embedded_feed_baselines(targets: Sequence[TargetSpec]) -> list[dict]:
    """HTML 타깃에 임베드된 FALLBACK_FEED를 기준본으로 읽는다."""
    start_marker, _ = JS_MARKERS["FALLBACK_FEED"]
    baselines: list[dict] = []
    for spec in targets:
        if not spec.path.exists():
            continue
        text = spec.path.read_text(encoding="utf-8")
        idx = text.find(start_marker)
        if idx < 0:
            continue
        brace = text.find("{", idx)
        if brace < 0:
            continue
        try:
            data, _ = json.JSONDecoder().raw_decode(text[brace:])
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            baselines.append(data)
    return baselines


def _git_head_feed_baseline(feed_path: Path) -> dict | None:
    try:
        rel = feed_path.resolve().relative_to(ROOT.resolve())
    except ValueError:
        return None
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "show", f"HEAD:{rel.as_posix()}"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    try:
        data = json.loads(out.stdout)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def stamp_feed_file(feed_path: Path, stamp: str) -> None:
    """feed.json 원본의 타임스탬프 값만 교체해 나머지 서식을 보존한다."""
    raw = feed_path.read_text(encoding="utf-8")
    for key in FEED_STAMP_KEYS:
        raw, n = re.subn(
            rf'("{key}"\s*:\s*")[^"]*(")', rf"\g<1>{stamp}\g<2>", raw, count=1,
        )
        if n == 0 and key == "updated_at":
            raise SystemExit(f"{feed_path}: updated_at field not found")
    atomic_write_text(feed_path, raw)


def parse_sections(raw: str) -> set[str]:
    parts = {p.strip().lower() for p in raw.split(",") if p.strip()}
    if "all" in parts:
        return {"trends", "feed", "cards"}
    valid = {"trends", "feed", "cards"}
    unknown = parts - valid
    if unknown:
        raise SystemExit(f"unknown sections: {sorted(unknown)}")
    return parts


def resolve_targets(custom_paths: Sequence[str] | None) -> list[TargetSpec]:
    if not custom_paths:
        return list(DEFAULT_TARGETS)
    resolved: list[TargetSpec] = []
    for idx, p in enumerate(custom_paths):
        path = Path(p)
        if not path.is_absolute():
            path = (ROOT / path).resolve()
        is_mini = "mini-apps" in path.parts
        resolved.append(
            TargetSpec(
                name=f"custom-{idx}",
                path=path,
                kind="mini-app" if is_mini else "web",
                trends_required=True,
                include_deal_id=not is_mini,
                include_gauge_src=not is_mini,
                wrap_deal_detail=is_mini,
                deal_title_tag="div",
            )
        )
    return resolved


def run_build(
    *,
    sections: set[str],
    trends_path: Path = TRENDS_PATH,
    feed_path: Path = FEED_PATH,
    cards_path: Path = CARDS_PATH,
    targets: Sequence[TargetSpec] = DEFAULT_TARGETS,
    check_only: bool = False,
    bootstrap_markers: bool = False,
    strict_markers: bool = False,
) -> int:
    trends_data: dict | None = None
    feed_data: dict | None = None
    changed_files: list[Path] = []

    if "trends" in sections:
        trends_data = load_json(trends_path)
        if not trends_data.get("items"):
            raise SystemExit(f"{trends_path}: no items; refusing to blank trends")
    if "feed" in sections:
        feed_data = load_json(feed_path)
        if not feed_data.get("hotdeals"):
            raise SystemExit(f"{feed_path}: no hotdeals; refusing to blank deals")
        feed_data, dropped = quarantine_invalid_deals(feed_data)
        for deal_id in dropped:
            print(f"[WARN] quarantined deal with invalid origin_url: {deal_id}", file=sys.stderr)
        baselines = _embedded_feed_baselines(targets)
        git_base = _git_head_feed_baseline(feed_path)
        if git_base is not None:
            try:
                git_base, _ = quarantine_invalid_deals(git_base)
            except SystemExit:
                git_base = None
            if git_base is not None:
                baselines.append(git_base)
        feed_mtime = datetime.fromtimestamp(feed_path.stat().st_mtime, KST)
        if baselines and feed_needs_stamp(feed_data, baselines, feed_mtime=feed_mtime):
            if check_only:
                changed_files.append(feed_path)
                print(f"[DRIFT] {display_path(feed_path)} :: updated_at stale for changed feed content")
            else:
                stamp = _now_kst().strftime("%Y-%m-%dT%H:%M:%S+09:00")
                stamp_feed_file(feed_path, stamp)
                for key in FEED_STAMP_KEYS:
                    feed_data[key] = stamp
                print(f"[STAMPED] {display_path(feed_path)} :: updated_at={stamp}")
    # cards section delegates to tools/build_cards_data.py after HTML targets
    # (mini-apps load slimmed sibling cards-data.js; no inline injection).
    for spec in targets:
        if not spec.path.exists():
            raise SystemExit(f"target HTML missing: {spec.path}")
        raw_text = spec.path.read_text(encoding="utf-8")
        nl = detect_newline(raw_text)
        work = raw_text.replace("\r\n", "\n")
        all_notes: list[str] = []

        if trends_data is not None:
            work, notes = apply_trends_to_text(
                work,
                trends_data,
                spec.path,
                required=spec.trends_required or strict_markers,
                bootstrap_markers=bootstrap_markers,
            )
            all_notes.extend(notes)

        if feed_data is not None:
            work, notes = apply_feed_to_text(
                work,
                feed_data,
                spec,
                strict_markers=strict_markers,
                bootstrap_markers=bootstrap_markers,
            )
            all_notes.extend(notes)

        work = apply_csp(work, spec)

        final_text = work.replace("\n", nl) if nl != "\n" else work
        if final_text != raw_text:
            changed_files.append(spec.path)
            if check_only:
                print(f"[DRIFT] {display_path(spec.path)} :: {', '.join(all_notes)}")
            else:
                atomic_write_text(spec.path, final_text)
                print(f"[UPDATED] {display_path(spec.path)} :: {', '.join(all_notes)}")
        else:
            print(f"[UNCHANGED] {display_path(spec.path)} :: {', '.join(all_notes)}")

    cards_rc = 0
    if "cards" in sections:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from tools import build_cards_data

        # build_cards_data uses fixed repo paths (cards.json -> both mini-app
        # folders); custom --targets/--cards do not apply to this section.
        cards_rc = build_cards_data.main(["--check"] if check_only else [])

    if check_only and changed_files:
        print(f"build --check failed: {len(changed_files)} file(s) out of sync", file=sys.stderr)
        return 1
    return cards_rc


CSP_META_RE = re.compile(r'<meta http-equiv="Content-Security-Policy" content="[^"]*" />')
INLINE_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.S)


def apply_csp(text: str, spec: TargetSpec) -> str:
    """CSP meta 를 인라인 스크립트 해시와 함께 재생성한다.

    인라인 스크립트(FALLBACK 데이터 포함)가 빌드마다 바뀌므로 해시는 빌드가
    계산해야 한다. meta 가 없으면 <head> 바로 뒤에 넣는다. 멱등하다.
    """
    hashes = []
    for body in INLINE_SCRIPT_RE.findall(text):
        digest = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode()
        hashes.append(f"'sha256-{digest}'")
    connect = "'self' https://raw.githubusercontent.com https://ai-debate-room-sub.onrender.com https://ai-debate-room-us.onrender.com"
    policy = (
        "default-src 'self'; "
        f"script-src 'self' {' '.join(hashes)}; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https:; "
        f"connect-src {connect}; "
        "object-src 'none'; base-uri 'self'; form-action 'self'"
    )
    meta = f'<meta http-equiv="Content-Security-Policy" content="{policy}" />'
    if CSP_META_RE.search(text):
        return CSP_META_RE.sub(meta, text, count=1)
    return text.replace("<head>", "<head>\n" + meta, 1)


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Build quiz-hotdeal HTML targets from SSOT JSON.")
    p.add_argument(
        "--sections",
        default="trends",
        help="Comma-separated sections to build: trends,feed,cards,all (default: trends)",
    )
    p.add_argument("--trends", type=Path, default=TRENDS_PATH, help="Path to trends.json")
    p.add_argument("--feed", type=Path, default=FEED_PATH, help="Path to feed.json")
    p.add_argument("--cards", type=Path, default=CARDS_PATH, help="Path to cards.json")
    p.add_argument("--targets", nargs="*", help="Optional explicit HTML target paths")
    p.add_argument(
        "--check",
        action="store_true",
        help="Dry-run idempotency check; exit 1 if any target would change",
    )
    p.add_argument(
        "--bootstrap-markers",
        action="store_true",
        help="Wrap legacy trends blocks with explicit GEN:* markers on update",
    )
    p.add_argument(
        "--strict-markers",
        action="store_true",
        help="Fail if expected markers are missing on any target",
    )
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    return run_build(
        sections=parse_sections(args.sections),
        trends_path=args.trends,
        feed_path=args.feed,
        cards_path=args.cards,
        targets=resolve_targets(args.targets),
        check_only=args.check,
        bootstrap_markers=args.bootstrap_markers,
        strict_markers=args.strict_markers,
    )


if __name__ == "__main__":
    raise SystemExit(main())
