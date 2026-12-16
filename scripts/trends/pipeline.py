"""실시간 인기검색어 TOP 10 파이프라인 CLI 진입점.

Windows PC(기본, `--mode pc`, 매시 정각)와 GitHub Actions(정각·30분, `--mode fallback --max-age-minutes 20`)가
동일한 코드를 공유하며 `trends.json` + `trends_history.json`을 원자적으로 갱신한다.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from scripts.trends.clusterer import (
    COMMUNITY_TOP_LIMIT,
    cluster_and_pick_community,
    fallback_community_top,
)
from scripts.trends.collectors import collect_all
from scripts.trends.models import (
    KST,
    ClusterCandidate,
    RawItem,
    SourceStatus,
    now_kst_iso,
    parse_iso_kst,
)
from scripts.trends.ranker import rank_clusters

CollectorFn = Callable[[str], tuple[list[RawItem], list[SourceStatus]]]
ClustererFn = Callable[[Sequence[RawItem], str], tuple[list[ClusterCandidate], str]]


def load_dotenv(env_path: Path) -> None:
    """간단한 .env 로더 — 이미 설정된 프로세스 환경변수는 덮어쓰지 않는다."""
    if not env_path.is_file():
        return
    try:
        lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def is_fresh(trends_path: Path, max_age_minutes: int, now: datetime | None = None) -> bool:
    """trends.json이 max_age_minutes 이내에 정상 갱신되었는지 판정한다."""
    if max_age_minutes <= 0 or not trends_path.is_file():
        return False
    try:
        data = json.loads(trends_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return False
    updated_dt = parse_iso_kst(data.get("updated_at"))
    if updated_dt is None:
        return False
    ref_now = (now if now is not None else datetime.now(UTC)).astimezone(KST)
    age = ref_now - updated_dt
    return timedelta(minutes=-5) <= age <= timedelta(minutes=max_age_minutes)


def _read_json_optional(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, path)


def run_pipeline(
    mode: str = "pc",
    output_path: Path = Path("trends.json"),
    history_path: Path = Path("trends_history.json"),
    max_age_minutes: int = 0,
    dry_run: bool = False,
    api_key: str | None = None,
    collector: CollectorFn | None = None,
    clusterer: ClustererFn | None = None,
    now_override: datetime | None = None,
) -> dict[str, Any]:
    """수집 → 클러스터링 → 랭킹 → 원자 저장 전체 파이프라인을 1회 실행한다."""
    runner = "pc_local" if mode == "pc" else "github_actions"

    if max_age_minutes > 0 and is_fresh(output_path, max_age_minutes, now=now_override):
        return {"ok": True, "skipped": True, "reason": "fresh", "runner": runner}

    collect_fn = collector or collect_all
    items, statuses = collect_fn(mode)
    if not items:
        return {
            "ok": False,
            "skipped": False,
            "reason": "no_items_collected",
            "runner": runner,
            "sources_failed": [s.source for s in statuses if not s.ok],
        }

    resolved_key = api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "").strip()
    if clusterer is None:
        candidates, community_top20, clustering_mode = cluster_and_pick_community(items, resolved_key)
    else:
        candidates, clustering_mode = clusterer(items, resolved_key)
        community_top20 = fallback_community_top(items, limit=COMMUNITY_TOP_LIMIT)
        for idx, row in enumerate(community_top20, start=1):
            row["rank"] = idx
    if not candidates:
        return {
            "ok": False,
            "skipped": False,
            "reason": "no_clusters",
            "runner": runner,
        }

    now_iso = now_kst_iso(now_override)
    items_by_id = {it.id: it for it in items}
    prev_history = _read_json_optional(history_path)
    top10, next_history = rank_clusters(candidates, items_by_id, prev_history, now_iso, runner)

    if len(top10) < 10:
        # TOP10_LENGTH 불변조건: 10개 미만이면 기존 정상 trends.json을 덮지 않는다.
        # (2026-12-16 15:00 pc 회차가 9개로 저장돼 CI가 깨진 재발 방지)
        return {
            "ok": False,
            "skipped": False,
            "reason": "insufficient_top10",
            "top_count": len(top10),
            "runner": runner,
        }

    payload = {
        "version": 2,
        "updated_at": now_iso,
        "runner": runner,
        "clustering_mode": clustering_mode,
        "collected_count": len(items),
        "sources_ok": [s.source for s in statuses if s.ok],
        "sources_failed": [s.source for s in statuses if not s.ok],
        "items": top10,
        # 2026-12-12: 커뮤 핫글을 10건 → 20건으로 확장. 옛 소비처(웹·다른 스크립트·피드)가
        # 깨지지 않도록 상위 10건은 `community_top10`에도 그대로 같이 실어 보낸다.
        "community_top20": community_top20,
        "community_top10": community_top20[:10],
    }

    if not dry_run:
        _atomic_write_json(output_path, payload)
        _atomic_write_json(history_path, next_history)

    return {
        "ok": True,
        "skipped": False,
        "runner": runner,
        "clustering_mode": clustering_mode,
        "collected_count": len(items),
        "top_count": len(top10),
        "sources_ok": payload["sources_ok"],
        "sources_failed": payload["sources_failed"],
        "updated_at": now_iso,
        "payload": payload,
    }


def main(argv: Sequence[str] | None = None) -> int:
    load_dotenv(Path(".env"))
    parser = argparse.ArgumentParser(description="실시간 인기검색어 TOP 10 자동화 파이프라인")
    parser.add_argument("--mode", choices=("pc", "fallback"), default="pc")
    parser.add_argument("--max-age-minutes", type=int, default=0)
    parser.add_argument("--output", type=Path, default=Path("trends.json"))
    parser.add_argument("--history", type=Path, default=Path("trends_history.json"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    result = run_pipeline(
        mode=args.mode,
        output_path=args.output,
        history_path=args.history,
        max_age_minutes=args.max_age_minutes,
        dry_run=args.dry_run,
    )
    summary = {k: v for k, v in result.items() if k != "payload"}
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
