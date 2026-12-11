"""실시간 인기검색어 TOP 10 파이프라인 공통 데이터 모델·정제 유틸."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from urllib.parse import urlparse

KST = timezone(timedelta(hours=9))

AXES = ("portal", "community", "news", "social")
AXIS_LABELS = {
    "portal": "포털",
    "community": "커뮤니티",
    "news": "뉴스",
    "social": "소셜",
}
VALID_CATEGORIES = ("이슈", "연예", "스포츠", "경제", "생활", "IT")
COMMUNITY_CATEGORIES = ("유머", "연예", "이슈", "생활", "IT", "스포츠")
SOURCE_LABELS = {
    "google_trends": "구글 트렌드",
    "signal_bz": "시그널",
    "nate_issue": "네이트",
    "fmkorea": "에펨코리아",
    "theqoo": "더쿠",
    "dcinside": "디시인사이드",
    "clien": "클리앙",
    "ppomppu": "뽐뿌",
    "mlbpark": "엠팍",
    "bobae": "보배드림",
    "inven": "인벤",
    "dogdrip": "개드립",
    "clien_ppomppu": "클리앙·뽐뿌",
    "google_news_kr": "구글 뉴스",
    "korean_rss": "주요 언론사",
    "naver_ranking": "네이버 뉴스",
    "youtube_kr": "유튜브",
    "x_trends_kr": "X 트렌드",
}

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CANONICAL_STRIP_RE = re.compile(r"[^0-9a-zA-Z가-힣\u4e00-\u9fff]+")


@dataclass
class RawItem:
    """개별 소스에서 수집된 정규화 원본 항목."""

    id: int
    axis: str
    source: str
    title: str
    url: str = ""
    heat: int = 0
    news_source: str = ""


@dataclass
class SourceStatus:
    """소스별 수집 성공·실패 진단 기록."""

    axis: str
    source: str
    ok: bool
    count: int
    error: str = ""


@dataclass
class ClusterCandidate:
    """LLM(또는 폴백)이 묶은 단일 이슈 클러스터 후보."""

    keyword: str
    canonical_key: str
    summary: str
    category: str
    item_ids: List[int] = field(default_factory=list)


def clean_text(value: Optional[str], max_len: int = 200) -> str:
    """HTML 엔티티(이중 이스케이프 포함) 복원·제어문자 제거·공백 축약 후 길이 제한."""
    if not value:
        return ""
    text = html.unescape(html.unescape(str(value)))
    text = _CONTROL_CHARS_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def safe_http_url(value: Optional[str]) -> str:
    """http/https 스킴과 유효 호스트가 있는 URL만 허용한다."""
    raw = (value or "").strip()
    if not raw or len(raw) > 2048:
        return ""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return raw


def normalize_canonical_key(text: Optional[str], max_len: int = 24) -> str:
    """이전 24시간 이력 매칭용 정규화 키(공백·기호 제거, 영문 소문자)."""
    cleaned = clean_text(text, max_len=120).lower()
    collapsed = _CANONICAL_STRIP_RE.sub("", cleaned)
    return collapsed[:max_len]


def now_kst_iso(now: Optional[datetime] = None) -> str:
    """현재(또는 지정) 시각을 KST ISO 8601 초 단위 문자열로 반환한다."""
    dt = now if now is not None else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(KST).isoformat(timespec="seconds")


def parse_iso_kst(value: Optional[str]) -> Optional[datetime]:
    """ISO 8601 문자열을 KST aware datetime으로 파싱한다. 실패 시 None."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)
