#!/usr/bin/env python3
"""Inject trends.json into the web + mini-app HTML files.

The mini-apps run in a network-blocked environment, so each HTML file carries
(a) a static #trendsList card block and (b) a FALLBACK_TRENDS snapshot.
This script regenerates both from trends.json, preserving everything else in
each file (room-specific title/theme/filters stay untouched).

Usage: python tools/apply_static_trends_trends_tab.py [trends.json] [html ...]
Defaults: trends.json and index.html + the two mini-apps/*/index.html files.
"""
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARGETS = [
    ROOT / "index.html",
    ROOT / "mini-apps" / "toss-quiz-hotdeal" / "index.html",
    ROOT / "mini-apps" / "toss-quiz-hotdeal-3" / "index.html",
]


def esc(value):
    return html.escape(str(value or ""), quote=True)


def rank_class(rank):
    if rank == 1:
        return "trend-rank rank1"
    if rank in (2, 3):
        return "trend-rank top3"
    return "trend-rank"


def change_badge(item):
    change = item.get("rank_change")
    if change == "NEW":
        return '<span class="trend-change is-new">NEW</span>'
    try:
        num = int(change)
    except (TypeError, ValueError):
        return '<span class="trend-change is-same">-</span>'
    if num > 0:
        return f'<span class="trend-change is-up">&#9650;{num}</span>'
    if num < 0:
        return f'<span class="trend-change is-down">&#9660;{abs(num)}</span>'
    return '<span class="trend-change is-same">-</span>'


def keyword_card(item):
    rank = int(item.get("rank") or 0)
    naver = esc(item.get("naver_url"))
    google = esc(item.get("google_url"))
    axes = "".join(
        f'\n          <span class="trend-axis-chip">{esc(label)}</span>'
        for label in (item.get("axis_labels") or [])
    )
    source_count = item.get("source_count")
    if source_count:
        axes += f'\n          <span class="trend-axis-chip count">{esc(source_count)}곳 교차</span>'
    news = item.get("representative_news") or {}
    news_html = ""
    if news.get("url") and news.get("title"):
        news_html = (
            f'\n        <a class="trend-news" href="{esc(news.get("url"))}" '
            f'target="_blank" rel="noopener noreferrer">'
            f'<span class="trend-news-src">[{esc(news.get("source"))}]</span>'
            f'{esc(news.get("title"))}</a>'
        )
    return f"""      <article class="trend-card" data-set="keywords">
        <div class="trend-row">
          <div class="trend-main">
            <span class="{rank_class(rank)}">{rank}</span>
            <a class="trend-keyword" href="{naver}" target="_blank" rel="noopener noreferrer">{esc(item.get("keyword"))}</a>
          </div>
          <div class="trend-badges">
            {change_badge(item)}
            <span class="trend-cat">{esc(item.get("category"))}</span>
          </div>
        </div>
        <p class="trend-summary">{esc(item.get("summary"))}</p>
        <div class="trend-axes">{axes}
        </div>{news_html}
        <div class="trend-actions">
          <a class="trend-link-btn primary" href="{naver}" target="_blank" rel="noopener noreferrer">네이버 검색 ↗</a>
          <a class="trend-link-btn" href="{google}" target="_blank" rel="noopener noreferrer">구글 검색 ↗</a>
        </div>
      </article>"""


def community_card(item):
    rank = int(item.get("rank") or 0)
    url = esc(item.get("url"))
    source = re.sub(r"[^a-z0-9_-]", "", str(item.get("source") or "").lower())
    return f"""      <article class="trend-card" data-set="community" hidden>
        <div class="trend-row">
          <div class="trend-main">
            <span class="{rank_class(rank)}">{rank}</span>
            <a class="trend-keyword" href="{url}" target="_blank" rel="noopener noreferrer">{esc(item.get("title"))}</a>
          </div>
          <div class="trend-badges">
            <span class="trend-cat">{esc(item.get("category"))}</span>
          </div>
        </div>
        <p class="trend-summary">{esc(item.get("one_liner"))}</p>
        <div class="trend-axes">
          <span class="comm-src-chip src-{source}">{esc(item.get("source_label"))}</span>
        </div>
        <div class="trend-actions">
          <a class="trend-link-btn primary" href="{url}" target="_blank" rel="noopener noreferrer">원글 보기 ↗</a>
        </div>
      </article>"""


def static_block(data):
    cards = [keyword_card(i) for i in (data.get("items") or [])]
    community = data.get("community_top20") or data.get("community_top10") or []
    cards += [community_card(i) for i in community]
    return (
        "\n    <!-- 실시간 검색어/커뮤글: 피클 앱 안에서도 눌리도록 정적 <a href> 카드로 직접 써 둔다.\n"
        "         FALLBACK_TRENDS(스크립트)와 이 블록은 같은 trends.json 스냅샷에서 만든다.\n"
        "         tools/apply_static_trends_trends_tab.py 가 자동 생성하므로 직접 편집하지 않는다. -->\n"
        + "\n".join(cards)
        + "\n"
    )


def apply_to(path, data):
    text = path.read_text(encoding="utf-8")

    compact = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    compact = compact.replace("</", "<\\/")
    text, n = re.subn(
        r"var FALLBACK_TRENDS = \{.*\};",
        lambda _m: f"var FALLBACK_TRENDS = {compact};",
        text,
        count=1,
    )
    if n != 1:
        raise SystemExit(f"{path}: FALLBACK_TRENDS assignment not found")

    start_marker = '<div class="trends-list" id="trendsList" aria-live="polite">'
    start = text.find(start_marker)
    if start < 0:
        raise SystemExit(f"{path}: #trendsList not found")
    inner_start = start + len(start_marker)
    end = text.find("\n    </div>\n  </section>", inner_start)
    if end < 0:
        raise SystemExit(f"{path}: #trendsList closing block not found")
    text = text[:inner_start] + static_block(data) + text[end:]

    path.write_text(text, encoding="utf-8")
    print(f"updated {path}")


def main(argv):
    trends_path = Path(argv[1]) if len(argv) > 1 else ROOT / "trends.json"
    targets = [Path(p) for p in argv[2:]] or DEFAULT_TARGETS
    data = json.loads(trends_path.read_text(encoding="utf-8"))
    if not data.get("items"):
        raise SystemExit(f"{trends_path}: no items; refusing to blank the trends tab")
    for target in targets:
        apply_to(target, data)


if __name__ == "__main__":
    main(sys.argv)
