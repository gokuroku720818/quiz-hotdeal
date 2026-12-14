"""핫딜 품질 순수 함수 — 제목 토큰/단위, 유사도, 신선도 점수 (Neon Round 5 감독 적용).

빌드 타임 전용. 단위(12입 vs 24입) 불일치 시 병합 금지 가드 포함.
"""

from __future__ import annotations

import math
import re

NOISE_RE = re.compile(r"\[[^\]]*\]|\([^)]*(?:무료배송|특가|쿠폰|할인|증정)[^)]*\)|특가|역대가|무배|당일발송", re.I)
UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(kg|g|ml|l|입|개|매|팩|병|캔|정|캡슐)", re.I)


def normalize_title_tokens(title: str) -> tuple[frozenset, frozenset]:
    cleaned = NOISE_RE.sub(" ", title.lower())
    units = frozenset(f"{m.group(1)}{m.group(2).lower()}" for m in UNIT_RE.finditer(cleaned))
    tokens = frozenset(t for t in re.findall(r"[가-힣a-z0-9]{2,}", cleaned))
    return tokens, units


def jaccard(a: frozenset, b: frozenset) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def same_deal(title_a: str, title_b: str, price_a: int, price_b: int) -> bool:
    tokens_a, units_a = normalize_title_tokens(title_a)
    tokens_b, units_b = normalize_title_tokens(title_b)
    if units_a and units_b and units_a != units_b:
        return False
    if price_a > 0 and price_b > 0 and abs(price_a - price_b) / max(price_a, price_b) > 0.20:
        return False
    return jaccard(tokens_a, tokens_b) >= 0.72


def freshness_score(age_hours: float, discount_pct: float, is_30d_low: bool, verified_src: bool) -> int:
    age_part = 45.0 * math.exp(-(math.log(2) / 18.0) * max(0.0, age_hours))
    d_eff = 0.0 if (discount_pct < 0 or discount_pct > 90) else min(1.0, discount_pct / 50.0)
    score = age_part + 35.0 * d_eff + (10.0 if is_30d_low else 0.0) + (10.0 if verified_src else 0.0)
    return max(0, min(100, round(score)))


def unit_price(title: str, price_krw: int):
    """제목 용량/수량으로 단위가격 계산. 파싱 실패 시 None (추정 금지)."""
    if price_krw <= 0:
        return None
    m = UNIT_RE.search(title.lower())
    if not m:
        return None
    qty, unit = float(m.group(1)), m.group(2).lower()
    if qty <= 0:
        return None
    if unit in ("g", "ml"):
        return (round(price_krw / qty * 100), f"100{unit}당")
    if unit == "kg":
        return (round(price_krw / qty / 10), "100g당")
    if unit == "l":
        return (round(price_krw / qty / 10), "100ml당")
    return (round(price_krw / qty), f"1{unit}당")
