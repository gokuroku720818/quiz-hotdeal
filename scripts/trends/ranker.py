"""교차 검증 가중치 · 24시간 Burst Score · 장기 정체 감쇠 랭커."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import quote

from scripts.trends.models import (
    AXES,
    AXIS_LABELS,
    ClusterCandidate,
    RawItem,
    normalize_canonical_key,
    safe_http_url,
)

HISTORY_MAX_SNAPSHOTS = 24
STAGNATION_WINDOW = 6
TOP_N = 10

SOURCE_LABELS = {
    "google_trends": "구글 트렌드",
    "signal_bz": "시그널",
    "nate_issue": "네이트",
    "fmkorea": "에펨코리아",
    "theqoo": "더쿠",
    "dcinside": "디시인사이드",
    "clien_ppomppu": "클리앙·뽐뿌",
    "google_news_kr": "구글 뉴스",
    "korean_rss": "주요 언론사",
    "naver_ranking": "네이버 뉴스",
    "youtube_kr": "유튜브",
    "x_trends_kr": "X 트렌드",
}


def cross_multiplier(axes: Set[str], sources: Set[str]) -> float:
    """교차 검증 가중치: 복수 축 동시 등장은 가산, 단일 커뮤니티 단독 쏠림은 억제."""
    axis_count = len(axes)
    if axis_count >= 4:
        return 3.0
    if axis_count == 3:
        return 2.5
    if axis_count == 2:
        return 1.8
    if axis_count == 1:
        if len(sources) >= 2:
            return 1.3
        if axes == {"community"}:
            return 0.75
        return 1.0
    return 1.0


def _safe_int(val: Any) -> int:
    if isinstance(val, bool):
        return 0
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def _sanitize_snapshots(history: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(history, dict):
        return []
    rows = history.get("snapshots")
    if not isinstance(rows, list):
        return []
    valid: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        counts = row.get("counts")
        top10 = row.get("top10")
        valid.append(
            {
                "updated_at": str(row.get("updated_at") or ""),
                "runner": str(row.get("runner") or ""),
                "counts": counts if isinstance(counts, dict) else {},
                "top10": [str(k) for k in top10] if isinstance(top10, list) else [],
            }
        )
    return valid[-HISTORY_MAX_SNAPSHOTS:]


def _pick_representative_news(members: Sequence[RawItem]) -> Optional[Dict[str, str]]:
    """대표 기사 선정: news 축(URL 보유) → portal 축(URL 보유) → 기타(URL 보유)."""
    priorities = (
        [m for m in members if m.axis == "news" and safe_http_url(m.url)],
        [m for m in members if m.axis == "portal" and safe_http_url(m.url)],
        [m for m in members if safe_http_url(m.url)],
    )
    for bucket in priorities:
        if bucket:
            pick = bucket[0]
            return {
                "title": pick.title,
                "url": safe_http_url(pick.url),
                "source": pick.news_source or SOURCE_LABELS.get(pick.source, pick.source),
            }
    return None


def _merge_duplicate_candidates(candidates: Sequence[ClusterCandidate]) -> List[ClusterCandidate]:
    merged: Dict[str, ClusterCandidate] = {}
    order: List[str] = []
    for cand in candidates:
        key = normalize_canonical_key(cand.canonical_key or cand.keyword)
        if not key:
            continue
        if key not in merged:
            merged[key] = ClusterCandidate(
                keyword=cand.keyword,
                canonical_key=key,
                summary=cand.summary,
                category=cand.category,
                item_ids=list(dict.fromkeys(cand.item_ids)),
            )
            order.append(key)
        else:
            existing = merged[key]
            existing.item_ids = list(dict.fromkeys([*existing.item_ids, *cand.item_ids]))
    return [merged[k] for k in order]


def rank_clusters(
    candidates: Sequence[ClusterCandidate],
    items_by_id: Dict[int, RawItem],
    history: Optional[Dict[str, Any]],
    now_iso: str,
    runner: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """클러스터 후보를 채점·정렬해 TOP 10 목록과 갱신된 24시간 이력을 반환한다."""
    snapshots = _sanitize_snapshots(history)
    recent_window = snapshots[-STAGNATION_WINDOW:]
    prev_top10 = snapshots[-1]["top10"] if snapshots else []
    prev_rank_map = {key: idx + 1 for idx, key in enumerate(prev_top10)}

    deduped = _merge_duplicate_candidates(candidates)
    scored: List[Dict[str, Any]] = []
    current_counts: Dict[str, int] = {}

    for cand in deduped:
        members = [items_by_id[iid] for iid in cand.item_ids if iid in items_by_id]
        if not members:
            continue

        mention_count = len(members)
        key = cand.canonical_key
        current_counts[key] = mention_count

        sources = {m.source for m in members}
        axes_set = {m.axis for m in members}
        ordered_axes = [a for a in AXES if a in axes_set]
        axis_labels = [AXIS_LABELS.get(a, a) for a in ordered_axes]

        # 최근 6스냅샷 등장 여부 및 24시간 이력 통계
        recent_hits = sum(1 for snap in recent_window if _safe_int(snap["counts"].get(key)) > 0)
        past_values = [_safe_int(snap["counts"].get(key)) for snap in snapshots if _safe_int(snap["counts"].get(key)) > 0]

        is_new = recent_hits == 0
        if is_new:
            burst_bonus = 2.0
            mean_val = 0.0
        else:
            mean_val = sum(past_values) / len(past_values)
            variance = sum((v - mean_val) ** 2 for v in past_values) / len(past_values)
            std_val = math.sqrt(variance)
            z_score = (mention_count - mean_val) / max(std_val, 1.0)
            burst_bonus = max(-0.5, min(3.0, z_score))

        # 최근 6스냅샷 연속 등장 & 증가세 없음 → 고인물 감쇠
        stagnant = (
            len(recent_window) >= STAGNATION_WINDOW
            and recent_hits >= STAGNATION_WINDOW
            and mean_val > 0.0
            and mention_count <= mean_val * 1.05
        )
        stagnation_factor = 0.7 if stagnant else 1.0

        mult = cross_multiplier(axes_set, sources)
        score = round((math.log1p(mention_count) * 10.0 + burst_bonus * 6.0) * mult * stagnation_factor, 2)

        if is_new:
            burst_label = "NEW"
        elif burst_bonus >= 1.2:
            burst_label = "급상승"
        else:
            burst_label = ""

        encoded = quote(cand.keyword)
        scored.append(
            {
                "keyword": cand.keyword,
                "canonical_key": key,
                "summary": cand.summary,
                "category": cand.category,
                "score": score,
                "burst_label": burst_label,
                "axes": ordered_axes,
                "axis_labels": axis_labels,
                "source_count": len(sources),
                "mention_count": mention_count,
                "representative_news": _pick_representative_news(members),
                "naver_url": f"https://search.naver.com/search.naver?query={encoded}",
                "google_url": f"https://www.google.com/search?q={encoded}",
            }
        )

    scored.sort(key=lambda row: (-row["score"], -row["source_count"], -row["mention_count"], row["keyword"]))
    top10 = scored[:TOP_N]

    for idx, row in enumerate(top10, start=1):
        row["rank"] = idx
        prev_rank = prev_rank_map.get(row["canonical_key"])
        row["rank_change"] = "NEW" if prev_rank is None else (prev_rank - idx)

    next_snapshot = {
        "updated_at": now_iso,
        "runner": runner,
        "counts": current_counts,
        "top10": [row["canonical_key"] for row in top10],
    }
    next_history = {
        "version": 1,
        "snapshots": [*snapshots, next_snapshot][-HISTORY_MAX_SNAPSHOTS:],
    }
    return top10, next_history
