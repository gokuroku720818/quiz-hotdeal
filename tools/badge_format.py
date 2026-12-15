"""단위가격·신선도 배지 포맷 (Neon Round 23 감독 적용, 미연결). 불확실하면 숨김."""
from __future__ import annotations

import html
import re

from tools.deal_quality import unit_price


def parse_price_krw(price_text):
    if not isinstance(price_text, str) or "~" in price_text:
        return None
    m = re.search(r"([\d,]{3,})\s*원", price_text)
    if not m:
        return None
    return int(m.group(1).replace(",", ""))


def unit_badge_text(title, price_text):
    price = parse_price_krw(price_text)
    if price is None or not isinstance(title, str):
        return None
    parsed = unit_price(title, price)
    if not parsed:
        return None
    value, label = parsed
    ranges = {"100g당": (50, 15000), "100ml당": (20, 10000)}
    lo, hi = ranges.get(label, (5, 50000))
    if value < lo or value > hi:
        return None
    return f"{value:,}원/{label}"


def freshness_bucket(age_hours):
    if age_hours is None or age_hours < 0:
        return {"bucket": "unknown", "label": "", "demote_rank": 1}
    if age_hours >= 72:
        return {"bucket": "stale", "label": f"오래됨 ({max(1, int(age_hours // 24))}일 전)",
                "demote_rank": 2}
    if age_hours >= 24:
        return {"bucket": "aging", "label": f"{int(age_hours // 24)}일 전", "demote_rank": 1}
    if age_hours < 1:
        return {"bucket": "fresh", "label": "방금", "demote_rank": 0}
    return {"bucket": "fresh" if age_hours < 6 else "normal",
            "label": f"{int(age_hours)}시간 전", "demote_rank": 0}


def render_badges_html(title, price_text, age_hours=None):
    specs = []
    unit = unit_badge_text(title, price_text)
    if unit:
        specs.append(("dq-badge dq-badge-unit", unit))
    fresh = freshness_bucket(age_hours)
    if fresh["label"]:
        specs.append((f"dq-badge dq-badge-{fresh['bucket']}", fresh["label"]))
    if not specs:
        return ""
    parts = ['<span class="dq-badges">']
    for cls, text in specs:
        parts.append(f'<span class="{html.escape(cls, quote=True)}">'
                     f'{html.escape(text)}</span>')
    parts.append("</span>")
    return "".join(parts)
