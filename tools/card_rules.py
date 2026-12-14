"""카드 전월실적 상태 (Neon Round 16 감독 적용). 미확인 값은 추정하지 않는다."""
from __future__ import annotations

import math

DISCLAIMER_TEXT = (
    "[LEGAL-CHECK] 실적 인정 여부와 혜택 구간은 카드사 공식 약관·앱에서 최종 확인해야 합니다."
)


def _valid(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _tiers(card):
    if not isinstance(card, dict) or not isinstance(card.get("tiers"), list) or not card["tiers"]:
        return None
    out = []
    for entry in card["tiers"]:
        if not isinstance(entry, dict) or not _valid(entry.get("min_spend")) \
                or not isinstance(entry.get("name"), str) or not entry["name"].strip():
            return None
        out.append({"name": entry["name"].strip(), "min_spend": float(entry["min_spend"])})
    return sorted(out, key=lambda t: t["min_spend"])


def min_spend_status(card, spent_this_month, prev_month_spent):
    tiers = _tiers(card)
    reasons = []
    if tiers is None:
        reasons.append("tiers_unknown")
    if not _valid(spent_this_month):
        reasons.append("spent_this_month_unknown")
    if not _valid(prev_month_spent):
        reasons.append("prev_month_spent_unknown")
    result = {"status": "unknown" if reasons else "ok", "met": None, "remaining": None,
              "tier_now": None, "tier_next_at": None, "unknown_reasons": reasons,
              "disclaimer": DISCLAIMER_TEXT}
    if tiers is None:
        return result
    if _valid(spent_this_month):
        spent = float(spent_this_month)
        result["met"] = spent >= tiers[0]["min_spend"]
        result["remaining"] = 0.0 if result["met"] else round(tiers[0]["min_spend"] - spent, 2)
        result["tier_next_at"] = next((t["min_spend"] for t in tiers if spent < t["min_spend"]), None)
    if _valid(prev_month_spent):
        prev = float(prev_month_spent)
        result["tier_now"] = "BELOW_MIN"
        for t in tiers:
            if prev >= t["min_spend"]:
                result["tier_now"] = t["name"]
    return result
