"""Gemini Flash 이슈 클러스터러 및 결정론적 폴백 클러스터러."""

from __future__ import annotations

import json
import re
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

import requests

from scripts.trends.models import (
    AXIS_LABELS,
    VALID_CATEGORIES,
    ClusterCandidate,
    RawItem,
    clean_text,
    normalize_canonical_key,
)

GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
)
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_TIMEOUT_SECONDS = 20.0
MAX_CLUSTERS = 20

_TOKEN_RE = re.compile(r"[가-힣a-zA-Z0-9\u4e00-\u9fff]{2,}")
_PROFANITY_RE = re.compile(
    r"(시발|씨발|병신|지랄|개새끼|미친년|미친놈|페미년|한남충|김치녀|맘충|틀딱|개돼지|존나|좆|창녀)",
    re.IGNORECASE,
)
_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "clusters": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "keyword": {"type": "STRING"},
                    "canonical_key": {"type": "STRING"},
                    "summary": {"type": "STRING"},
                    "category": {"type": "STRING"},
                    "item_ids": {"type": "ARRAY", "items": {"type": "INTEGER"}},
                },
                "required": ["keyword", "canonical_key", "summary", "category", "item_ids"],
            },
        }
    },
    "required": ["clusters"],
}
_STOPWORDS = frozenset(
    {
        "오늘",
        "내일",
        "어제",
        "속보",
        "단독",
        "종합",
        "영상",
        "뉴스",
        "포토",
        "이유",
        "근황",
        "반응",
        "논란",
        "화제",
        "실시간",
        "한국",
        "대한민국",
        "관련",
        "발표",
        "공개",
        "최근",
        "현재",
        "결국",
        "진짜",
        "레전드",
    }
)

LLMRequester = Callable[[str, str, str], str]


def _extract_tokens(text: str) -> Set[str]:
    tokens = {tok.lower() for tok in _TOKEN_RE.findall(clean_text(text, max_len=160))}
    return {t for t in tokens if t not in _STOPWORDS}


def build_clustering_prompt(items: Sequence[RawItem]) -> str:
    """수집된 원본 제목 목록을 1회 LLM 클러스터링 프롬프트로 구성한다."""
    lines = []
    for item in items:
        axis_kor = AXIS_LABELS.get(item.axis, item.axis)
        lines.append(f"[{item.id}] ({axis_kor}/{item.source}) {item.title}")
    joined = "\n".join(lines)
    return (
        "너는 한국 실시간 인기검색어(실검) 편집장이다.\n"
        "아래 번호가 붙은 최신 포털·커뮤니티·뉴스·소셜 제목 목록을 분석해, "
        "동일한 사건·인물·제품·작품·밈을 다루는 항목들을 하나의 이슈로 묶어라.\n\n"
        "규칙:\n"
        "1. 대중이 실제로 검색창에 입력할 법한 자연스러운 한국어 대표 키워드(2~4단어, 24자 이내)로 작성.\n"
        "2. '오늘 날씨', '유튜브', '속보' 같은 뭉뚱그린 상시 단어는 피하고 구체적 사건/인물명으로 뽑아라.\n"
        "3. `canonical_key`는 이전 시간대 동일 이슈 매칭용 짧은 핵심어(공백 제거, 2~16자).\n"
        "4. `summary`는 배경을 모르는 사람도 이해하는 핵심 1줄 요약(25~70자, 존댓말 대신 깔끔한 뉴스체).\n"
        "5. `category`는 반드시 [이슈, 연예, 스포츠, 경제, 생활, IT] 중 하나.\n"
        "6. `item_ids`에는 반드시 목록에 실제로 존재하는 번호만 넣어라. 없는 번호를 지어내지 마라.\n"
        "7. 화제성이 높은 순으로 최대 18개 클러스터를 아래 JSON 객체 형식으로만 반환하라.\n\n"
        '출력 형식: {"clusters":[{"keyword":"...","canonical_key":"...","summary":"...","category":"이슈","item_ids":[1,2]}]}\n\n'
        f"수집 목록:\n{joined}"
    )


def _strip_json_wrapper(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return text[start : end + 1]
    return text


def parse_llm_clusters_json(raw_text: str, valid_ids: Set[int], max_clusters: int = MAX_CLUSTERS) -> List[ClusterCandidate]:
    """LLM JSON 응답을 엄격히 검증·정제하고 존재하지 않는 item_ids를 제거한다."""
    data = json.loads(_strip_json_wrapper(raw_text))
    rows = data.get("clusters") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("clusters_array_missing")

    candidates: List[ClusterCandidate] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        keyword = clean_text(row.get("keyword"), max_len=28)
        if not keyword:
            continue
        raw_ids = row.get("item_ids")
        if not isinstance(raw_ids, list):
            continue
        deduped_ids: List[int] = []
        seen_ids: Set[int] = set()
        for val in raw_ids:
            try:
                num = int(val)
            except (TypeError, ValueError):
                continue
            if num in valid_ids and num not in seen_ids:
                seen_ids.add(num)
                deduped_ids.append(num)
        if not deduped_ids:
            continue
        canonical = normalize_canonical_key(row.get("canonical_key") or keyword)
        if not canonical:
            continue
        summary = clean_text(row.get("summary"), max_len=100) or keyword
        category = clean_text(row.get("category"), max_len=12)
        if category not in VALID_CATEGORIES:
            category = "이슈"
        candidates.append(
            ClusterCandidate(
                keyword=keyword,
                canonical_key=canonical,
                summary=summary,
                category=category,
                item_ids=deduped_ids,
            )
        )
        if len(candidates) >= max_clusters:
            break
    return candidates


def default_gemini_request(model: str, prompt: str, api_key: str) -> str:
    """Gemini Flash REST API 호출 (키는 헤더로만 전달해 URL 로그 노출 차단)."""
    url = GEMINI_ENDPOINT.format(model=model)
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    generation_config: Dict[str, object] = {
        "temperature": 0.2,
        "responseMimeType": "application/json",
        "responseSchema": _RESPONSE_SCHEMA,
    }
    if "2.5" in model:
        generation_config["thinkingConfig"] = {"thinkingBudget": 0}
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": generation_config,
    }
    resp = requests.post(url, headers=headers, json=body, timeout=GEMINI_TIMEOUT_SECONDS)
    resp.raise_for_status()
    payload = resp.json()
    cands = payload.get("candidates") or []
    if not cands:
        raise RuntimeError("gemini_empty_candidates")
    parts = ((cands[0].get("content") or {}).get("parts")) or []
    texts = [str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought")]
    joined = "".join(texts).strip()
    if not joined:
        raise RuntimeError("gemini_empty_text")
    return joined


def _tidy_keyword(text: str, max_len: int = 26) -> str:
    cleaned = clean_text(text, max_len=80)
    if len(cleaned) <= max_len:
        return cleaned.rstrip(",.;:…·\"'“”‘’ ")
    cut = cleaned[:max_len]
    if " " in cut and len(cut.rsplit(" ", 1)[0]) >= 10:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(",.;:…·\"'“”‘’ ")


def fallback_cluster_items(items: Sequence[RawItem], max_clusters: int = MAX_CLUSTERS) -> List[ClusterCandidate]:
    """LLM 불가 시 동작하는 결정론적 시드 토큰 기반 폴백 클러스터러."""
    if not items:
        return []
    safe_items = [it for it in items if not _PROFANITY_RE.search(it.title)]
    if not safe_items:
        safe_items = list(items)
    axis_priority = {"portal": 0, "news": 1, "community": 2, "social": 3}
    ordered = sorted(safe_items, key=lambda it: (axis_priority.get(it.axis, 9), it.id))

    groups: List[Dict[str, object]] = []
    for item in ordered:
        tokens = _extract_tokens(item.title)
        norm_title = normalize_canonical_key(item.title, max_len=80)
        matched_group = None

        for grp in groups:
            seed_key: str = grp["seed_key"]  # type: ignore[assignment]
            seed_tokens: Set[str] = grp["seed_tokens"]  # type: ignore[assignment]
            if len(seed_key) >= 3 and seed_key in norm_title:
                matched_group = grp
                break
            if tokens and seed_tokens:
                overlap = tokens & seed_tokens
                union = tokens | seed_tokens
                if len(overlap) >= 2 or (len(seed_tokens) >= 2 and len(overlap) >= 1 and (len(overlap) / len(union)) >= 0.4):
                    matched_group = grp
                    break

        if matched_group is not None:
            matched_group["items"].append(item)  # type: ignore[union-attr]
        else:
            groups.append(
                {
                    "seed": item,
                    "seed_key": normalize_canonical_key(item.title, max_len=24),
                    "seed_tokens": set(tokens),
                    "items": [item],
                }
            )

    groups.sort(key=lambda g: len(g["items"]), reverse=True)  # type: ignore[arg-type]

    candidates: List[ClusterCandidate] = []
    for grp in groups[:max_clusters]:
        seed: RawItem = grp["seed"]  # type: ignore[assignment]
        members: List[RawItem] = grp["items"]  # type: ignore[assignment]
        portal_member = next((m for m in members if m.axis == "portal"), None)
        news_member = next((m for m in members if m.axis == "news"), None)
        kw_src = portal_member.title if portal_member else (news_member.title if news_member else seed.title)
        keyword = _tidy_keyword(kw_src, max_len=26)
        canonical = normalize_canonical_key(keyword)
        if not canonical:
            continue
        summary_src = news_member.title if news_member else members[0].title
        summary = clean_text(summary_src, max_len=80)
        candidates.append(
            ClusterCandidate(
                keyword=keyword,
                canonical_key=canonical,
                summary=summary,
                category="이슈",
                item_ids=[m.id for m in members],
            )
        )
    return candidates


def cluster_items(
    items: Sequence[RawItem],
    api_key: str = "",
    requester: Optional[LLMRequester] = None,
) -> Tuple[List[ClusterCandidate], str]:
    """수집 항목을 Gemini Flash로 클러스터링하고 실패 시 결정론적 폴백을 반환한다."""
    if not items:
        return [], "fallback_rule"

    clean_key = (api_key or "").strip()
    valid_ids = {item.id for item in items}

    if clean_key:
        req = requester or default_gemini_request
        prompt = build_clustering_prompt(items)
        for model in GEMINI_MODELS:
            try:
                raw = req(model, prompt, clean_key)
                cands = parse_llm_clusters_json(raw, valid_ids)
                if cands:
                    return cands, "gemini_flash"
            except Exception:  # noqa: BLE001 - 다음 모델 또는 결정론적 폴백
                continue

    return fallback_cluster_items(items), "fallback_rule"
