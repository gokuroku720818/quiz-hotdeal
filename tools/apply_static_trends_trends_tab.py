#!/usr/bin/env python3
"""Inject trends.json snapshot into mini-app index.html files.

Replaces the FALLBACK_TRENDS JS object and regenerates the static
trend-card HTML inside #trendsList (keywords top10 + community top20),
so the mini-apps (network-blocked sandbox) show fresh trends and the
static <a> cards stay clickable. Idempotent: running twice with the
same trends.json produces no further change.
"""
import argparse
import html
import json
import re
import sys
from pathlib import Path

DEFAULT_TARGETS = [
    "mini-apps/toss-quiz-hotdeal/index.html",
    "mini-apps/toss-quiz-hotdeal-3/index.html",
]


def esc(text):
    return html.escape(str(text or ""), quote=True)


def esc_attr(text):
    return html.escape(str(text or ""), quote=True)


def rank_span(rank):
    cls = "trend-rank"
    if rank == 1:
        cls += " rank1"
    elif rank in (2, 3):
        cls += " top3"
    return f'<span class="{cls}">{rank}</span>'


def change_badge(item):
    rc = item.get("rank_change")
    if rc is None:
        return ""
    if rc == "NEW":
        return '<span class="trend-change is-new">NEW</span>\n            '
    try:
        n = int(rc)
    except (TypeError, ValueError):
        return ""
    if n > 0:
        return f'<span class="trend-change is-up">&#9650;{n}</span>\n            '
    if n < 0:
        return f'<span class="trend-change is-down">&#9660;{abs(n)}</span>\n            '
    return '<span class="trend-change is-same">-</span>\n            '


def keyword_card(item):
    rank = int(item.get("rank") or 0)
    naver = esc_attr(item.get("naver_url"))
    google = esc_attr(item.get("google_url"))
    lines = [
        '      <article class="trend-card" data-set="keywords">',
        '        <div class="trend-row">',
        '          <div class="trend-main">',
        f'            {rank_span(rank)}',
        f'            <a class="trend-keyword" href="{naver}" target="_blank" rel="noopener noreferrer">{esc(item.get("keyword"))}</a>',
        '          </div>',
        '          <div class="trend-badges">',
        f'            {change_badge(item)}<span class="trend-cat">{esc(item.get("category"))}</span>',
        '          </div>',
        '        </div>',
    ]
    if item.get("summary"):
        lines.append(f'        <p class="trend-summary">{esc(item["summary"])}</p>')
    axes = item.get("axis_labels") or []
    if axes or item.get("source_count"):
        lines.append('        <div class="trend-axes">')
        for label in axes:
            lines.append(f'          <span class="trend-axis-chip">{esc(label)}</span>')
        if item.get("source_count"):
            lines.append(
                f'          <span class="trend-axis-chip count">{int(item["source_count"])}곳 교차</span>'
            )
        lines.append('        </div>')
    news = item.get("representative_news") or {}
    if news.get("url") and news.get("title"):
        src = f'<span class="trend-news-src">[{esc(news.get("source"))}]</span>' if news.get("source") else ""
        lines.append(
            f'        <a class="trend-news" href="{esc_attr(news["url"])}" target="_blank" rel="noopener noreferrer">{src}{esc(news["title"])}</a>'
        )
    lines += [
        '        <div class="trend-actions">',
        f'          <a class="trend-link-btn primary" href="{naver}" target="_blank" rel="noopener noreferrer">네이버 검색 ↗</a>',
        f'          <a class="trend-link-btn" href="{google}" target="_blank" rel="noopener noreferrer">구글 검색 ↗</a>',
        '        </div>',
        '      </article>',
    ]
    return "\n".join(lines)


def community_card(item):
    rank = int(item.get("rank") or 0)
    url = esc_attr(item.get("url"))
    lines = [
        '      <article class="trend-card" data-set="community" hidden>',
        '        <div class="trend-row">',
        '          <div class="trend-main">',
        f'            {rank_span(rank)}',
        f'            <a class="trend-keyword" href="{url}" target="_blank" rel="noopener noreferrer">{esc(item.get("title"))}</a>',
        '          </div>',
        '          <div class="trend-badges">',
        f'            <span class="trend-cat">{esc(item.get("category"))}</span>',
        '          </div>',
        '        </div>',
    ]
    if item.get("one_liner"):
        lines.append(f'        <p class="trend-summary">{esc(item["one_liner"])}</p>')
    lines += [
        '        <div class="trend-axes">',
        f'          <span class="comm-src-chip src-{esc_attr(item.get("source"))}">{esc(item.get("source_label") or item.get("source"))}</span>',
        '        </div>',
        '        <div class="trend-actions">',
        f'          <a class="trend-link-btn primary" href="{url}" target="_blank" rel="noopener noreferrer">원글 보기 ↗</a>',
        '        </div>',
        '      </article>',
    ]
    return "\n".join(lines)


def build_static_block(data):
    cards = [keyword_card(i) for i in data.get("items", [])]
    community = data.get("community_top20") or data.get("community_top10") or []
    cards += [community_card(i) for i in community]
    return "\n".join(cards) + "\n"


def apply_to_html(text, data):
    # 1) FALLBACK_TRENDS object replacement (parse exact JSON span).
    marker = "var FALLBACK_TRENDS = "
    start = text.find(marker)
    if start < 0:
        raise ValueError("FALLBACK_TRENDS assignment not found")
    json_start = start + len(marker)
    _, json_end = json.JSONDecoder().raw_decode(text[json_start:])
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    # Keep the payload safe inside an inline <script>.
    payload = payload.replace("</", "<\\/")
    text = text[:json_start] + payload + text[json_start + json_end:]

    # 2) Static cards: replace the first run of trend-card articles.
    pattern = re.compile(
        r'(?:      <article class="trend-card"[^>]*>.*?      </article>\n\n?)+',
        re.S,
    )
    new_text, n = pattern.subn(build_static_block(data), text, count=1)
    if n != 1:
        raise ValueError("static trend-card block not found")
    return new_text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trends", default="trends.json")
    ap.add_argument("targets", nargs="*", default=DEFAULT_TARGETS)
    args = ap.parse_args()

    data = json.loads(Path(args.trends).read_text(encoding="utf-8"))
    if not data.get("items"):
        print("trends.json has no items; skipping injection", file=sys.stderr)
        return 1
    for target in args.targets:
        path = Path(target)
        original = path.read_text(encoding="utf-8")
        updated = apply_to_html(original, data)
        if updated != original:
            path.write_text(updated, encoding="utf-8")
            print(f"updated {target}")
        else:
            print(f"unchanged {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
