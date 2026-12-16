"""Gemini Flash 이슈 클러스터러 및 결정론적 폴백 클러스터러."""

from __future__ import annotations

import json
import re
import sys
import time
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import quote

import requests

from scripts.trends.models import (
    AXIS_LABELS,
    COMMUNITY_CATEGORIES,
    SOURCE_LABELS,
    VALID_CATEGORIES,
    ClusterCandidate,
    RawItem,
    clean_text,
    normalize_canonical_key,
    safe_http_url,
)

GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
)
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_TIMEOUT_SECONDS = 20.0
MAX_CLUSTERS = 20
# TOP10 불변조건(TOP10_LENGTH): LLM이 9개 이하만 반환해도(2026-12-16 15:00 pc 실측)
# 결정론적 폴백으로 최소 10개까지 보충한다. 중복 canonical 병합으로 줄어드는 경우도 포함.
MIN_CLUSTERS = 10

# 커뮤니티 TOP20 출처 다양성 — 한 커뮤니티가 목록을 독식하지 않도록 코드에서 강제한다.
# 2026-12-12 사용자 지시("커뮤핫글은 탑20까지하자")로 10건 → 20건으로 확장.
COMMUNITY_TOP_LIMIT = 20
# 7개 커뮤니티 × 3건 = 21건이라 상한 3개만으로 20건이 채워지고, 7곳이 거의 균등하게 섞인다.
MAX_POSTS_PER_SOURCE = 3  # 한 커뮤니티당 기본 상한
ABSOLUTE_MAX_POSTS_PER_SOURCE = 4  # 다른 출처가 모자랄 때만 허용하는 절대 상한
MIN_COMMUNITY_SOURCES = 5  # 목표로 하는 최소 출처 수(20건/3 ≈ 7곳이 자연히 섞인다)
# LLM에게는 상한을 적용하기 전에 넉넉히 받아 둔다(출처 상한으로 잘라도 20건이 남도록).
MAX_COMMUNITY_PICKS = 40

_TOKEN_RE = re.compile(r"[가-힣a-zA-Z0-9\u4e00-\u9fff]{2,}")
_PROFANITY_RE = re.compile(
    r"(시발|씨발|병신|지랄|개새끼|미친년|미친놈|페미년|한남충|김치녀|맘충|틀딱|개돼지|존나|좆|창녀)",
    re.IGNORECASE,
)
_NOTICE_TITLE_RE = re.compile(
    r"(필독|공지|이용\s*안내|이용\s*규칙|운영\s*규칙|게시판\s*규정|로그인\s*보안|\[공지\]|◤|◢)",
    re.IGNORECASE,
)
_NOTICE_URL_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?(?:clien\.net/service/board/(?:annonce|rule)|gall\.dcinside\.com/(?:know|notice))",
    re.IGNORECASE,
)
# 커뮤니티 목록에 섮이면 안 되는 판매·광고 글(뽐뿌 [특가]·[핫딜] 같은 할인 공유)
_COMMERCE_AD_RE = re.compile(
    r"^\s*\[(?:특가|핫딜|초특가|무료배송|최저가|공동구매|쿠팡|알리|테무|역대가|할인)\b",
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
        },
        "community_top20": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "item_id": {"type": "INTEGER"},
                    "title": {"type": "STRING"},
                    "one_liner": {"type": "STRING"},
                    "category": {"type": "STRING"},
                },
                "required": ["item_id", "title", "one_liner", "category"],
            },
        },
    },
    "required": ["clusters", "community_top20"],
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


def _extract_tokens(text: str) -> set[str]:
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
        "7. 화제성이 높은 순으로 최소 12개, 최대 18개 이슈 클러스터를 `clusters`에 담아라. 10개 미만은 금지다.\n"
        "8. 추가로 목록 중 `(커뮤니티/...)` 항목들에서 게시판 고정 공지(필독/이용안내)·광고·단순 도배를 제외하고, "
        "**정치글은 절대 고르지 마라**: 정치인·정당·선거·국회·정부 정책·정치 논쟁·이념 대립을 다루는 글은 화제성이 높아도 제외한다. "
        "비속어나 직설적 표현이 포함된 글도 그대로 허용해 재밌고 자극적인 썰·논란·폭로·병맛 유머·화제성 높은 인기글 위주로 출처 편중 없이 **정확히 20개** 골라 `community_top20`에 담아라.\n"
        "   - **출처 다양성 최우선**: 같은 커뮤니티(더쿠·디시·엠팍·클리앙 등) 글은 **최대 3개까지만** 넣고, "
        "20개 안에 서로 다른 커뮤니티가 **최소 5곳 이상** 섞이게 골라라. 한 곳에서 4개 이상 고르지 마라.\n"
        "   - 담는 순서는 화제성(반응이 터진 정도·도파민 포인트) 높은 순으로 정렬해라. 이 순서가 그대로 1~20위가 된다.\n"
        "   - `item_id`는 반드시 목록에 있는 `(커뮤니티/...)` 번호만 사용.\n"
        "   - `title`: 원문의 자극적인 맛과 비속어 뉘앙스를 과도하게 순화하지 말고 군더더기(.jpg 등)만 정리한 제목(38자 이내).\n"
        "   - `one_liner`: 왜 화제·도파민 포인트인지 직관적인 1줄 요약(45자 이내).\n"
        "   - `category`: [유머, 연예, 이슈, 생활, IT, 스포츠] 중 하나.\n\n"
        '출력 형식: {"clusters":[...],"community_top20":[{"item_id":3,"title":"...","one_liner":"...","category":"유머"}]}\n\n'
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


def parse_llm_clusters_json(raw_text: str, valid_ids: set[int], max_clusters: int = MAX_CLUSTERS) -> list[ClusterCandidate]:
    """LLM JSON 응답을 엄격히 검증·정제하고 존재하지 않는 item_ids를 제거한다."""
    data = json.loads(_strip_json_wrapper(raw_text))
    rows = data.get("clusters") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("clusters_array_missing")

    candidates: list[ClusterCandidate] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        keyword = clean_text(row.get("keyword"), max_len=28)
        if not keyword:
            continue
        raw_ids = row.get("item_ids")
        if not isinstance(raw_ids, list):
            continue
        deduped_ids: list[int] = []
        seen_ids: set[int] = set()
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
    generation_config: dict[str, object] = {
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


def fallback_cluster_items(items: Sequence[RawItem], max_clusters: int = MAX_CLUSTERS) -> list[ClusterCandidate]:
    """LLM 불가 시 동작하는 결정론적 시드 토큰 기반 폴백 클러스터러."""
    if not items:
        return []
    safe_items = [it for it in items if not _PROFANITY_RE.search(it.title)]
    if not safe_items:
        safe_items = list(items)
    axis_priority = {"portal": 0, "news": 1, "community": 2, "social": 3}
    ordered = sorted(safe_items, key=lambda it: (axis_priority.get(it.axis, 9), it.id))

    groups: list[dict[str, object]] = []
    for item in ordered:
        tokens = _extract_tokens(item.title)
        norm_title = normalize_canonical_key(item.title, max_len=80)
        matched_group = None

        for grp in groups:
            seed_key: str = grp["seed_key"]  # type: ignore[assignment]
            seed_tokens: set[str] = grp["seed_tokens"]  # type: ignore[assignment]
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

    candidates: list[ClusterCandidate] = []
    for grp in groups[:max_clusters]:
        seed: RawItem = grp["seed"]  # type: ignore[assignment]
        members: list[RawItem] = grp["items"]  # type: ignore[assignment]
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


def _is_community_notice(item: RawItem) -> bool:
    """커뮤니티 고정 공지·게시판 안내·판매광고 글인지 판단한다."""
    return bool(
        _NOTICE_TITLE_RE.search(item.title)
        or _NOTICE_URL_RE.search(item.url or "")
        or _COMMERCE_AD_RE.search(item.title)
    )


# 정치글 제외(2026-12-13 사용자 지시): 커뮤니티 인기글은 재밌고 자극적인 것만.
_POLITICS_TITLE_RE = re.compile(
    r"대통령|국회의원|국회|정당|여당|야당|선거|공천|탄핵|특검|청문회|"
    r"민주당|국민의힘|조국혁신당|개혁신당|진보당|"
    r"이재명|윤석열|한동훈|조국|이준석|김문수|홍준표|오세훈|"
    r"좌파|우파|보수|진보|빨갱이|수구|종북|"
    r"정치|정부|장관|총리|지사|시장후보|대선|총선|지방선거"
)


def _is_politics_post(item: RawItem) -> bool:
    """정치 관련 커뮤니티 글인지 제목으로 판단한다."""
    return bool(_POLITICS_TITLE_RE.search(item.title))


def _build_community_entry(
    item: RawItem,
    title: str,
    one_liner: str,
    category: str,
) -> dict[str, Any]:
    clean_title = clean_text(title or item.title, max_len=60) or clean_text(item.title, max_len=60)
    clean_line = clean_text(one_liner, max_len=90)
    cat = clean_text(category, max_len=12)
    if cat not in COMMUNITY_CATEGORIES:
        cat = "이슈"
    encoded = quote(clean_title)
    return {
        "item_id": item.id,
        "title": clean_title,
        "one_liner": clean_line,
        "category": cat,
        "source": item.source,
        "source_label": SOURCE_LABELS.get(item.source, item.source),
        "url": safe_http_url(item.url),
        "naver_url": f"https://search.naver.com/search.naver?query={encoded}",
    }


def parse_llm_community_json(
    raw_text: str,
    items_by_id: dict[int, RawItem],
    limit: int = COMMUNITY_TOP_LIMIT,
) -> list[dict[str, Any]]:
    """LLM 응답의 community_top20 배열에서 실제 커뮤니티 item_id만 검증해 추출한다.

    이전 프롬프트/저장본과의 호환을 위해 `community_top10` 키도 받아들인다.
    """
    data = json.loads(_strip_json_wrapper(raw_text))
    rows = None
    if isinstance(data, dict):
        rows = data.get("community_top20")
        if not isinstance(rows, list):
            rows = data.get("community_top10")
    if not isinstance(rows, list):
        return []

    selected: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_id = row.get("item_id")
        if isinstance(raw_id, bool):
            continue
        try:
            iid = int(raw_id)
        except (TypeError, ValueError):
            continue
        if iid in seen_ids:
            continue
        orig = items_by_id.get(iid)
        if orig is None or orig.axis != "community":
            continue
        cand_title = clean_text(row.get("title") or orig.title, max_len=60)
        cand_line = clean_text(row.get("one_liner"), max_len=90)
        if (
            _is_community_notice(orig)
            or _is_politics_post(orig)
            or _POLITICS_TITLE_RE.search(cand_title)
            or _NOTICE_TITLE_RE.search(cand_title)
        ):
            continue
        seen_ids.add(iid)
        selected.append(_build_community_entry(orig, cand_title, cand_line, str(row.get("category") or "이슈")))
        if len(selected) >= limit:
            break
    return selected


def fallback_community_top(
    items: Sequence[RawItem],
    exclude_ids: set[int] | None = None,
    limit: int = COMMUNITY_TOP_LIMIT,
    max_per_source: int = MAX_POSTS_PER_SOURCE,
    source_counts: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """커뮤니티 항목에서 고정 공지만 제외하고(비속어 포함 허용) 출처별 라운드로빈으로 TOP 20을 채운다.

    `max_per_source`는 한 커뮤니티가 가져갈 수 있는 최대 건수다(0이면 제한 없음).
    `source_counts`를 주면 이미 뽑힌 출처별 건수를 이어서 세어 상한을 지킨다.
    """
    skip = set(exclude_ids or ())
    counts: dict[str, int] = dict(source_counts or {})
    by_source: dict[str, list[RawItem]] = {}
    source_order: list[str] = []

    for item in items:
        if item.axis != "community" or item.id in skip:
            continue
        if _is_community_notice(item) or _is_politics_post(item):
            continue
        if item.source not in by_source:
            by_source[item.source] = []
            source_order.append(item.source)
        by_source[item.source].append(item)

    picked: list[dict[str, Any]] = []
    cursors = {src: 0 for src in source_order}
    while len(picked) < limit and source_order:
        progressed = False
        for src in source_order:
            if max_per_source > 0 and counts.get(src, 0) >= max_per_source:
                continue
            rows = by_source[src]
            idx = cursors[src]
            if idx < len(rows):
                orig = rows[idx]
                cursors[src] = idx + 1
                picked.append(_build_community_entry(orig, orig.title, "", "이슈"))
                counts[src] = counts.get(src, 0) + 1
                progressed = True
                if len(picked) >= limit:
                    break
        if not progressed:
            break
    return picked


def _finalize_community_top(
    llm_picks: list[dict[str, Any]],
    items: Sequence[RawItem],
    limit: int = COMMUNITY_TOP_LIMIT,
) -> list[dict[str, Any]]:
    """LLM 선별 + 폴백 보충 결과에 출처별 상한을 코드로 강제한다.

    LLM이 특정 커뮤니티 글만 몰아 골라도, 여기서 한 곳당 3개(불가피하면 4개)로 잘라
    여러 커뮤니티가 최소 5곳 이상 섞이게 만든다.
    """
    result: list[dict[str, Any]] = []
    used_ids: set[int] = set()
    counts: dict[str, int] = {}
    for row in llm_picks:
        if len(result) >= limit:
            break
        try:
            iid = int(row.get("item_id"))
        except (TypeError, ValueError):
            continue
        if iid in used_ids:
            continue
        src = str(row.get("source") or "")
        if MAX_POSTS_PER_SOURCE > 0 and counts.get(src, 0) >= MAX_POSTS_PER_SOURCE:
            continue
        result.append(row)
        used_ids.add(iid)
        counts[src] = counts.get(src, 0) + 1

    # 1차 3건 → 2차 4건 → 마지막은 상한 없이(라운드로빈이라 균등하게 퍼진다).
    # 수집이 막힌 커뮤니티가 있어 출처가 4곳뿐인 날에도 20건을 채우기 위한 마지막 단계다.
    for cap in (MAX_POSTS_PER_SOURCE, ABSOLUTE_MAX_POSTS_PER_SOURCE, 0):
        if len(result) >= limit:
            break
        extra = fallback_community_top(
            items,
            exclude_ids=used_ids,
            limit=limit - len(result),
            max_per_source=cap,
            source_counts=counts,
        )
        for row in extra:
            result.append(row)
            used_ids.add(int(row["item_id"]))
            src = str(row.get("source") or "")
            counts[src] = counts.get(src, 0) + 1

    for idx, row in enumerate(result, start=1):
        row["rank"] = idx
    return result


def _ensure_min_clusters(
    candidates: Sequence[ClusterCandidate],
    items: Sequence[RawItem],
    minimum: int = MIN_CLUSTERS,
) -> list[ClusterCandidate]:
    """후보가 minimum 미만이면 미사용 수집 항목의 폴백 클러스터로 보충한다.

    canonical_key 중복은 먼저 병합해 실제 랭킹 개수를 기준으로 센다. 보충 후보는
    LLM 클러스터가 쓰지 않은 항목에서만 만들어 같은 원본을 재사용하지 않으며,
    포털·뉴스·소셜 축을 포함한 후보를 커뮤니티 단독 후보보다 우선한다.
    수집 자체가 부족하면 있는 만큼만 반환하고, 최종 차단은 파이프라인이 한다.
    """
    merged: dict[str, ClusterCandidate] = {}
    order: list[str] = []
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
    result = [merged[k] for k in order]
    if len(result) >= minimum:
        return result

    used_ids = {iid for cand in result for iid in cand.item_ids}
    unused = [
        it
        for it in items
        if it.id not in used_ids and not _PROFANITY_RE.search(it.title) and not _is_community_notice(it)
    ]
    if not unused:
        return result
    items_by_id = {it.id: it for it in items}
    supplements = fallback_cluster_items(unused, max_clusters=MAX_CLUSTERS)

    def _priority(cand: ClusterCandidate) -> tuple[int, int]:
        axes = {items_by_id[iid].axis for iid in cand.item_ids if iid in items_by_id}
        return (0 if axes - {"community"} else 1, -len(cand.item_ids))

    supplements.sort(key=_priority)
    seen = {cand.canonical_key for cand in result}
    for cand in supplements:
        if len(result) >= minimum:
            break
        key = normalize_canonical_key(cand.canonical_key or cand.keyword)
        if not key or key in seen:
            continue
        cand.canonical_key = key
        result.append(cand)
        seen.add(key)
    return result


def _request_with_retry(
    req: LLMRequester,
    model: str,
    prompt: str,
    api_key: str,
    attempts: int = 2,
    pause: float = 1.5,
) -> str:
    """Gemini 503(과부하)·순간 타임아웃이 잦아 같은 모델을 한 번 더 시도한다."""
    last_exc: BaseException | None = None
    for attempt in range(attempts):
        try:
            return req(model, prompt, api_key)
        except Exception as exc:  # noqa: BLE001 - 다음 시도/다음 모델로 넘긴다
            last_exc = exc
            if attempt + 1 < attempts:
                time.sleep(pause)
    raise last_exc if last_exc else RuntimeError("llm_request_failed")


def cluster_and_pick_community(
    items: Sequence[RawItem],
    api_key: str = "",
    requester: LLMRequester | None = None,
) -> tuple[list[ClusterCandidate], list[dict[str, Any]], str]:
    """단일 LLM 호출로 이슈 클러스터와 핫한 커뮤글 TOP 20을 동시에 추출한다."""
    if not items:
        return [], [], "fallback_rule"

    clean_key = (api_key or "").strip()
    items_by_id = {item.id: item for item in items}
    valid_ids = set(items_by_id.keys())

    if clean_key:
        req = requester or default_gemini_request
        prompt = build_clustering_prompt(items)
        for model in GEMINI_MODELS:
            try:
                raw = _request_with_retry(req, model, prompt, clean_key)
                cands = parse_llm_clusters_json(raw, valid_ids)
                if cands:
                    # 상한(출처당 2개) 적용 뒤에도 LLM의 판단을 최대한 살리려고 후보를 넉넉히 받는다.
                    comm_picks = parse_llm_community_json(raw, items_by_id, limit=MAX_COMMUNITY_PICKS)
                    return (
                        _ensure_min_clusters(cands, items),
                        _finalize_community_top(comm_picks, items, limit=COMMUNITY_TOP_LIMIT),
                        "gemini_flash",
                    )
            except Exception as exc:  # noqa: BLE001 - 다음 모델 또는 결정론적 폴백
                print(f"[trends] llm {model} failed: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
                continue

    return (
        _ensure_min_clusters(fallback_cluster_items(items), items),
        _finalize_community_top([], items, limit=COMMUNITY_TOP_LIMIT),
        "fallback_rule",
    )


def cluster_items(
    items: Sequence[RawItem],
    api_key: str = "",
    requester: LLMRequester | None = None,
) -> tuple[list[ClusterCandidate], str]:
    """수집 항목을 Gemini Flash로 클러스터링하고 실패 시 결정론적 폴백을 반환한다."""
    cands, _, mode = cluster_and_pick_community(items, api_key=api_key, requester=requester)
    return cands, mode
