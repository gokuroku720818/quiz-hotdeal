# 실시간 인기검색어 TOP 10 파이프라인 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 4축 한국 데이터 수집 → Gemini Flash 이슈 클러스터링 → 교차 검증·24시간 Burst 랭킹으로 매시간 실시간 인기검색어 TOP 10(`trends.json`)을 PC(기본) + GitHub Actions(폴백) 하이브리드로 발행하고 미니앱 `index.html`에 연동한다.

**Architecture:** `gokuroku720818/quiz-hotdeal` 저장소 안에 단일 파이프라인(`scripts/trends/`)과 24시간 롤링 이력(`trends_history.json`)을 두고, Windows PC가 매시 정각(`XX:00`) 한국 IP로 풀 수집해 커밋하며, GitHub Actions가 매시 15분(`XX:15`)에 45분 Freshness Gate를 검사해 PC 꺼짐 시에만 자동 폴백 실행한다. 미니앱 `index.html`은 `raw.githubusercontent.com/.../trends.json`을 우선 로드하고 장애 시 기존 `ai-debate-room /api/trends`로 폴백한다.

**Tech Stack:** Python 3.12, `requests`, `beautifulsoup4`, `pytest`, Gemini Flash REST API, Windows PowerShell Task Scheduler, GitHub Actions, Vanilla HTML/CSS/JS, Playwright (E2E)

**Spec:** [2026-12-09-realtime-trends-top10-design.md](file:///C:/Users/user/.gemini/antigravity/scratch/quiz-hotdeal/docs/superpowers/specs/2026-12-09-realtime-trends-top10-design.md)

## Global Constraints

- Python 3.12 호환, 외부 의존성은 `requests`와 `beautifulsoup4`만 사용(Playwright 크롤링·별도 DB 서버 금지).
- `GEMINI_API_KEY`는 로컬 `.env`(`.gitignore` 포함)와 GitHub Actions Secret에만 두고 코드·JSON·로그에 절대 노출하지 않는다.
- 모든 외부 URL은 `http://` 또는 `https://` 스킴과 유효 `netloc`만 허용한다.
- 단일 소스 실패/타임아웃(8초)이 전체 파이프라인을 중단시켜서는 안 되며, 총 수집 0건 시에는 기존 `trends.json`을 덮어쓰지 않고 non-zero 종료한다.
- `trends_history.json`의 `snapshots` 배열은 최대 24개만 유지한다.
- 미니앱 DOM 렌더링은 `createElement` + `textContent`만 사용해 XSS를 원천 차단한다.

## Review Focus

1. **커뮤니티 차단·부분 장애**: 해외 IP(Actions)나 일시 장애로 에펨코리아·더쿠·디시가 403/타임아웃을 반환할 때 파이프라인이 죽지 않고 `sources_failed`에만 기록한 채 나머지 축으로 TOP 10을 생성해야 한다. (Task 2 테스트로 고정)
2. **LLM 환각 ID 및 비정형 JSON**: Gemini가 범위 밖 `item_ids`를 섞거나 마크다운 코드펜스로 감싼 JSON·깨진 JSON을 반환할 때 유효 ID만 추리거나 결정론적 폴백 클러스터러로 안전 전환해야 한다. (Task 3 테스트로 고정)
3. **콜드 스타트·단일 이력 0 나누기**: `trends_history.json`이 없거나 스냅샷 1개뿐(`std == 0`)이거나 파일이 손상되었을 때 `ZeroDivisionError`/크래시 없이 정상 스코어를 계산해야 한다. (Task 4 테스트로 고정)
4. **Freshness Gate 경계·손상 파일**: `trends.json`이 45분 이내면 Actions 폴백이 즉시 스킵하고, 45분 초과거나 JSON이 깨졌으면 자동 복구 실행해야 한다. (Task 5 테스트로 고정)
5. **미니앱 v2/v1 스키마 이중 호환**: `trends.json`(v2) 로드 실패 시 Render `/api/trends`(v1) 폴백 응답을 콘솔 에러 없이 정상 카드로 렌더링해야 한다. (Task 6 테스트로 고정)

---

### Task 1: 데이터 모델·새니타이저 및 저장소 스캐폴딩

**Files:**
- Create: `scripts/trends/__init__.py`
- Create: `scripts/trends/models.py`
- Create: `requirements-trends.txt`
- Create: `.gitignore`
- Test: `tests/test_trends_models.py`

**Interfaces:**
- Consumes: Python 표준 라이브러리만 사용
- Produces:
  - `AXES = ("portal", "community", "news", "social")`
  - `AXIS_LABELS: dict[str, str]` (`portal→포털`, `community→커뮤니티`, `news→뉴스`, `social→소셜`)
  - `VALID_CATEGORIES = ("이슈", "연예", "스포츠", "경제", "생활", "IT")`
  - `@dataclass RawItem(id: int, axis: str, source: str, title: str, url: str, heat: int = 0, news_source: str = "")`
  - `@dataclass SourceStatus(axis: str, source: str, ok: bool, count: int, error: str = "")`
  - `@dataclass ClusterCandidate(keyword: str, canonical_key: str, summary: str, category: str, item_ids: list[int])`
  - `clean_text(value: str | None, max_len: int = 200) -> str`
  - `safe_http_url(value: str | None) -> str`
  - `normalize_canonical_key(text: str) -> str`
  - `now_kst_iso() -> str`
  - `parse_iso_kst(value: str | None) -> datetime | None`

- [ ] **Step 1: Write failing tests in `tests/test_trends_models.py`**

```python
from scripts.trends.models import (
    AXIS_LABELS,
    clean_text,
    normalize_canonical_key,
    parse_iso_kst,
    safe_http_url,
)

def test_clean_text_unescapes_and_strips_controls():
    assert clean_text("  손흥민 &amp;quot;골&amp;quot;\x00\n테스트  ", max_len=20) == '손흥민 "골" 테스트'

def test_safe_http_url_blocks_non_http_schemes():
    assert safe_http_url("https://example.com/a?b=1") == "https://example.com/a?b=1"
    assert safe_http_url("javascript:alert(1)") == ""
    assert safe_http_url("data:text/html,hi") == ""
    assert safe_http_url("https://") == ""

def test_normalize_canonical_key_collapses_spaces_and_punctuation():
    assert normalize_canonical_key("  기대수명 84세! (역대 최고) ") == "기대수명84세역대최고"

def test_parse_iso_kst_handles_valid_and_invalid_values():
    dt = parse_iso_kst("2026-12-09T18:00:00+09:00")
    assert dt is not None and dt.hour == 18
    assert parse_iso_kst("not-a-date") is None
    assert AXIS_LABELS["community"] == "커뮤니티"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_trends_models.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts'`

- [ ] **Step 3: Implement `scripts/trends/__init__.py`, `scripts/trends/models.py`, `requirements-trends.txt`, `.gitignore`**

`requirements-trends.txt`에는 `requests>=2.31.0`, `beautifulsoup4>=4.12.0`만 적고 `.gitignore`에 `.env`, `__pycache__/`, `.pytest_cache/`, `*.pyc`를 등록한다. `models.py`는 `html.unescape` 2회(이중 이스케이프 대응) + 제어문자 제거 + 공백 축약, `urlparse`로 `http/https` 및 `netloc` 검증을 구현한다.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_trends_models.py -v`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add .gitignore requirements-trends.txt scripts/trends/__init__.py scripts/trends/models.py tests/test_trends_models.py
git commit -m "feat(trends): add data models, sanitizers, and scaffolding"
```

---

### Task 2: 4축 멀티소스 수집기 (`scripts/trends/collectors.py`)

**Files:**
- Create: `scripts/trends/collectors.py`
- Test: `tests/test_trends_collectors.py`

**Interfaces:**
- Consumes: `scripts.trends.models` (`RawItem`, `SourceStatus`, `clean_text`, `safe_http_url`)
- Produces:
  - `MAX_TOTAL_ITEMS = 240`
  - `FETCH_TIMEOUT_SECONDS = 8.0`
  - `parse_google_trends_rss(xml_text: str, limit: int = 20) -> list[RawItem]`
  - `parse_signal_json(payload: dict, limit: int = 15) -> list[RawItem]`
  - `parse_nate_json_or_html(text: str, limit: int = 15) -> list[RawItem]`
  - `parse_rss_feed(xml_text: str, axis: str, source: str, limit: int = 25) -> list[RawItem]`
  - `parse_html_links(html_text: str, axis: str, source: str, base_url: str, selectors: tuple[str, ...], limit: int = 25) -> list[RawItem]`
  - `collect_all(mode: str = "pc", fetcher=None) -> tuple[list[RawItem], list[SourceStatus]]`

- [ ] **Step 1: Write failing tests in `tests/test_trends_collectors.py`**

```python
from scripts.trends.collectors import (
    collect_all,
    parse_google_trends_rss,
    parse_html_links,
    parse_rss_feed,
    parse_signal_json,
)

def test_parse_google_trends_rss_and_signal_json():
    rss = '<rss xmlns:ht="https://trends.google.com/trending/rss"><channel><item><title>기대수명</title><ht:approx_traffic>500+</ht:approx_traffic><ht:news_item><ht:news_item_title>기대수명 84세</ht:news_item_title><ht:news_item_url>https://news.example/1</ht:news_item_url><ht:news_item_source>조선일보</ht:news_item_source></ht:news_item></item></channel></rss>'
    items = parse_google_trends_rss(rss)
    assert len(items) == 1 and items[0].axis == "portal" and items[0].title == "기대수명"

    sig = parse_signal_json({"top10": [{"rank": 1, "keyword": "압수수색"}, {"rank": 2, "keyword": ""}]})
    assert len(sig) == 1 and sig[0].title == "압수수색" and sig[0].source == "signal_bz"

def test_parse_html_links_resolves_relative_urls_and_dedupes():
    html = '<div><a class="title" href="/best/123">에펨 포텐 글 제목입니다</a><a class="title" href="/best/123">에펨 포텐 글 제목입니다</a></div>'
    items = parse_html_links(html, "community", "fmkorea", "https://www.fmkorea.com", ("a.title",), limit=10)
    assert len(items) == 1 and items[0].url == "https://www.fmkorea.com/best/123"

def test_collect_all_isolates_403_and_timeout_failures():
    def fake_fetcher(url: str, timeout: float = 8.0) -> str:
        if "fmkorea" in url or "theqoo" in url or "dcinside" in url:
            raise RuntimeError("HTTP 403 blocked")
        if "trends.google.com" in url:
            return '<rss xmlns:ht="https://trends.google.com/trending/rss"><channel><item><title>테스트키워드</title></item></channel></rss>'
        if "news.google.com" in url:
            return '<rss><channel><item><title>테스트키워드 속보 - 연합뉴스</title><link>https://example.com/n1</link></item></channel></rss>'
        raise TimeoutError("simulated timeout")

    items, statuses = collect_all(mode="fallback", fetcher=fake_fetcher)
    assert len(items) >= 2
    assert [it.id for it in items] == list(range(1, len(items) + 1))
    assert any((not st.ok) and st.source == "fmkorea" for st in statuses)
    assert any(st.ok and st.source == "google_trends" for st in statuses)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_trends_collectors.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.trends.collectors'`

- [ ] **Step 3: Implement `scripts/trends/collectors.py`**

`concurrent.futures.ThreadPoolExecutor(max_workers=6)`로 스펙 4절의 4개 축 12개 소스를 병렬 수집하되 각 소스별 예외를 격리해 `SourceStatus`에 기록한다. 수집 완료 후 `(source, normalized_title)` 기준 중복을 제거하고 축별 라운드로빈 상한으로 최대 240건을 선택해 1-based 정수 `id`를 부여한다.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_trends_collectors.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add scripts/trends/collectors.py tests/test_trends_collectors.py
git commit -m "feat(trends): implement 4-axis fault-isolated collectors"
```

---

### Task 3: Gemini Flash 이슈 클러스터러 & 결정론적 폴백 (`scripts/trends/clusterer.py`)

**Files:**
- Create: `scripts/trends/clusterer.py`
- Test: `tests/test_trends_clusterer.py`

**Interfaces:**
- Consumes: `scripts.trends.models` (`RawItem`, `ClusterCandidate`, `VALID_CATEGORIES`, `clean_text`, `normalize_canonical_key`)
- Produces:
  - `GEMINI_MODELS = ("gemini-2.5-flash", "gemini-flash-latest")`
  - `parse_llm_clusters_json(raw_text: str, valid_ids: set[int]) -> list[ClusterCandidate]`
  - `fallback_cluster_items(items: list[RawItem], max_clusters: int = 20) -> list[ClusterCandidate]`
  - `cluster_items(items: list[RawItem], api_key: str = "", requester=None) -> tuple[list[ClusterCandidate], str]` (`clustering_mode`: `"gemini_flash"` | `"fallback_rule"`)

- [ ] **Step 1: Write failing tests in `tests/test_trends_clusterer.py`**

```python
from scripts.trends.clusterer import cluster_items, parse_llm_clusters_json
from scripts.trends.models import RawItem

def _sample_items():
    return [
        RawItem(1, "portal", "google_trends", "기대수명", "https://ex/1"),
        RawItem(2, "news", "korean_rss", "한국인 기대수명 84세 역대 최고", "https://ex/2", news_source="조선일보"),
        RawItem(3, "community", "fmkorea", "한국 기대수명 84세 돌파 ㄷㄷ", "https://ex/3"),
        RawItem(4, "news", "naver_ranking", "양평군수 주거지 압수수색", "https://ex/4", news_source="KBS"),
    ]

def test_parse_llm_clusters_strips_code_fence_and_filters_hallucinated_ids():
    raw = '```json\n{"clusters":[{"keyword":"기대수명 84세","canonical_key":"기대수명84세","summary":"한국 기대수명이 84세로 역대 최고를 기록했다.","category":"생활","item_ids":[1,2,999,2]},{"keyword":"빈클러스터","canonical_key":"빈","summary":"무효","category":"기타","item_ids":[999]}]}\n```'
    cands = parse_llm_clusters_json(raw, {1, 2, 3, 4})
    assert len(cands) == 1
    assert cands[0].item_ids == [1, 2]
    assert cands[0].category == "생활"

def test_cluster_items_uses_gemini_when_available():
    def fake_requester(model: str, prompt: str, api_key: str) -> str:
        assert api_key == "test-key"
        return '{"clusters":[{"keyword":"기대수명 84세","canonical_key":"기대수명84세","summary":"한국 기대수명 84세 돌파 소식","category":"생활","item_ids":[1,2,3]}]}'

    cands, mode = cluster_items(_sample_items(), api_key="test-key", requester=fake_requester)
    assert mode == "gemini_flash" and len(cands) == 1 and cands[0].item_ids == [1, 2, 3]

def test_cluster_items_falls_back_deterministically_on_api_failure_or_missing_key():
    def broken_requester(model: str, prompt: str, api_key: str) -> str:
        raise RuntimeError("429 quota exceeded")

    cands1, mode1 = cluster_items(_sample_items(), api_key="k", requester=broken_requester)
    assert mode1 == "fallback_rule" and len(cands1) >= 2
    assert any(set(c.item_ids) >= {1, 2, 3} for c in cands1)

    cands2, mode2 = cluster_items(_sample_items(), api_key="")
    assert mode2 == "fallback_rule" and len(cands2) >= 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_trends_clusterer.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.trends.clusterer'`

- [ ] **Step 3: Implement `scripts/trends/clusterer.py`**

Gemini Generative Language REST API (`https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`)에 `responseMimeType: "application/json"`과 간결한 한국어 클러스터링 프롬프트를 보내고, 모델 폴백 리스트(`gemini-2.5-flash` → `gemini-flash-latest`)를 순회한다. 실패 시 한국어 2글자 이상 토큰 Jaccard/포함도 기반 결정론적 폴백 클러스터러로 동일 형태 후보를 반환한다.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_trends_clusterer.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add scripts/trends/clusterer.py tests/test_trends_clusterer.py
git commit -m "feat(trends): add Gemini Flash issue clusterer with deterministic fallback"
```

---

### Task 4: 교차 검증 가중치 · Burst Score · 장기 정체 감쇠 랭커 (`scripts/trends/ranker.py`)

**Files:**
- Create: `scripts/trends/ranker.py`
- Test: `tests/test_trends_ranker.py`

**Interfaces:**
- Consumes: `scripts.trends.models` (`RawItem`, `ClusterCandidate`, `AXIS_LABELS`)
- Produces:
  - `HISTORY_MAX_SNAPSHOTS = 24`
  - `TOP_N = 10`
  - `cross_multiplier(axes: set[str], sources: set[str]) -> float`
  - `rank_clusters(candidates: list[ClusterCandidate], items_by_id: dict[int, RawItem], history: dict | None, now_iso: str, runner: str) -> tuple[list[dict], dict]`

- [ ] **Step 1: Write failing tests in `tests/test_trends_ranker.py`**

```python
from scripts.trends.models import ClusterCandidate, RawItem
from scripts.trends.ranker import cross_multiplier, rank_clusters

def test_cross_multiplier_matches_spec():
    assert cross_multiplier({"community"}, {"fmkorea"}) == 0.75
    assert cross_multiplier({"portal"}, {"google_trends"}) == 1.0
    assert cross_multiplier({"community"}, {"fmkorea", "theqoo"}) == 1.3
    assert cross_multiplier({"community", "news"}, {"fmkorea", "korean_rss"}) == 1.8
    assert cross_multiplier({"portal", "community", "news"}, {"g", "f", "k"}) == 2.5
    assert cross_multiplier({"portal", "community", "news", "social"}, {"g", "f", "k", "y"}) == 3.0

def test_rank_clusters_boosts_cross_axis_and_penalizes_stagnant_keywords():
    items = {
        1: RawItem(1, "portal", "google_trends", "신규이슈", "https://ex/1"),
        2: RawItem(2, "community", "fmkorea", "신규이슈 반응", "https://ex/2"),
        3: RawItem(3, "news", "korean_rss", "신규이슈 속보", "https://ex/3", news_source="연합뉴스"),
        4: RawItem(4, "news", "korean_rss", "고인물이슈", "https://ex/4", news_source="KBS"),
        5: RawItem(5, "news", "naver_ranking", "고인물이슈2", "https://ex/5", news_source="SBS"),
        6: RawItem(6, "news", "google_news_kr", "고인물이슈3", "https://ex/6", news_source="MBC"),
    }
    cands = [
        ClusterCandidate("신규 이슈", "신규이슈", "새로 급상승한 이슈", "이슈", [1, 2, 3]),
        ClusterCandidate("고인물 이슈", "고인물이슈", "계속 있던 이슈", "경제", [4, 5, 6]),
    ]
    history = {
        "version": 1,
        "snapshots": [
            {"updated_at": f"2026-12-09T1{i}:00:00+09:00", "runner": "pc_local", "counts": {"고인물이슈": 3}, "top10": ["고인물이슈"]}
            for i in range(6)
        ],
    }
    ranked, next_history = rank_clusters(cands, items, history, "2026-12-09T18:00:00+09:00", "pc_local")
    assert ranked[0]["keyword"] == "신규 이슈"
    assert ranked[0]["rank"] == 1 and ranked[0]["rank_change"] == "NEW" and ranked[0]["burst_label"] == "NEW"
    assert ranked[0]["representative_news"]["source"] == "연합뉴스"
    assert ranked[1]["keyword"] == "고인물 이슈" and ranked[1]["rank_change"] == -1
    assert len(next_history["snapshots"]) == 7

def test_rank_clusters_handles_empty_or_single_snapshot_and_caps_history_at_24():
    items = {1: RawItem(1, "portal", "google_trends", "단독이슈", "https://ex/1")}
    cands = [ClusterCandidate("단독 이슈", "단독이슈", "요약", "이슈", [1])]
    ranked_cold, hist1 = rank_clusters(cands, items, None, "2026-12-09T18:00:00+09:00", "pc_local")
    assert ranked_cold[0]["rank"] == 1 and len(hist1["snapshots"]) == 1

    ranked_one, _ = rank_clusters(cands, items, hist1, "2026-12-09T19:00:00+09:00", "pc_local")
    assert ranked_one[0]["rank_change"] == 0

    full_hist = {"version": 1, "snapshots": [{"updated_at": f"t{i}", "runner": "pc_local", "counts": {}, "top10": []} for i in range(30)]}
    _, trimmed = rank_clusters(cands, items, full_hist, "2026-12-09T20:00:00+09:00", "pc_local")
    assert len(trimmed["snapshots"]) == 24
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_trends_ranker.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.trends.ranker'`

- [ ] **Step 3: Implement `scripts/trends/ranker.py`**

스펙 5.2절의 공식(`cross_multiplier`, `burst_bonus`, `stagnation_factor`, `final_score`, `rank_change`, `burst_label`)과 대표 기사 선정(우선순위: `news` 축 항목 → URL 있는 `portal` 항목 → URL 있는 첫 항목)을 정확히 구현한다. `canonical_key`가 중복되는 후보가 들어오면 `item_ids`를 합집합으로 병합해 중복 순위를 방지한다.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_trends_ranker.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add scripts/trends/ranker.py tests/test_trends_ranker.py
git commit -m "feat(trends): implement cross-axis weighting and 24h burst ranker"
```

---

### Task 5: CLI 파이프라인 · Freshness Gate · PC 스케줄러 · GitHub Actions 폴백

**Files:**
- Create: `scripts/trends/pipeline.py`
- Create: `scripts/trends/run_pc_trends.ps1`
- Create: `scripts/trends/setup_pc_scheduler.ps1`
- Create: `.github/workflows/trends-fallback.yml`
- Test: `tests/test_trends_pipeline.py`

**Interfaces:**
- Consumes: `collect_all`, `cluster_items`, `rank_clusters`, `now_kst_iso`, `parse_iso_kst`
- Produces:
  - `is_fresh(trends_path: Path, max_age_minutes: int, now: datetime | None = None) -> bool`
  - `run_pipeline(mode: str, output_path: Path, history_path: Path, max_age_minutes: int = 0, dry_run: bool = False, api_key: str = "", collector=None, clusterer=None) -> dict`
  - CLI: `python -m scripts.trends.pipeline --mode pc|fallback --max-age-minutes 45 --output trends.json --history trends_history.json [--dry-run]`

- [ ] **Step 1: Write failing tests in `tests/test_trends_pipeline.py`**

```python
import json
from datetime import datetime, timedelta, timezone
from scripts.trends.models import ClusterCandidate, RawItem, SourceStatus
from scripts.trends.pipeline import is_fresh, run_pipeline

KST = timezone(timedelta(hours=9))

def test_is_fresh_skips_within_45_min_and_recovers_on_stale_or_corrupt(tmp_path):
    p = tmp_path / "trends.json"
    now = datetime(2026, 12, 9, 18, 15, tzinfo=KST)
    p.write_text(json.dumps({"updated_at": "2026-12-09T18:00:00+09:00"}), encoding="utf-8")
    assert is_fresh(p, 45, now=now) is True

    p.write_text(json.dumps({"updated_at": "2026-12-09T17:10:00+09:00"}), encoding="utf-8")
    assert is_fresh(p, 45, now=now) is False

    p.write_text("{corrupt", encoding="utf-8")
    assert is_fresh(p, 45, now=now) is False

def test_run_pipeline_skips_when_fresh_and_preserves_file_on_empty_collection(tmp_path):
    out = tmp_path / "trends.json"
    hist = tmp_path / "trends_history.json"
    out.write_text(json.dumps({"version": 2, "updated_at": "2026-12-09T18:00:00+09:00", "items": [{"rank": 1}]}), encoding="utf-8")

    # 1) fresh skip (max_age_minutes=45)
    res_skip = run_pipeline(
        mode="fallback",
        output_path=out,
        history_path=hist,
        max_age_minutes=45,
        now_override=datetime(2026, 12, 9, 18, 15, tzinfo=KST),
    )
    assert res_skip["skipped"] is True

    # 2) empty collection preserves existing file
    empty_collector = lambda mode: ([], [SourceStatus("portal", "google_trends", False, 0, "err")])
    res_empty = run_pipeline(
        mode="pc",
        output_path=out,
        history_path=hist,
        collector=empty_collector,
    )
    assert res_empty["ok"] is False
    assert json.loads(out.read_text(encoding="utf-8"))["items"][0]["rank"] == 1

def test_run_pipeline_writes_v2_trends_and_history_atomically(tmp_path):
    out = tmp_path / "trends.json"
    hist = tmp_path / "trends_history.json"
    fake_items = [RawItem(1, "portal", "google_trends", "실검테스트", "https://ex/1")]
    fake_statuses = [SourceStatus("portal", "google_trends", True, 1)]
    res = run_pipeline(
        mode="pc",
        output_path=out,
        history_path=hist,
        collector=lambda mode: (fake_items, fake_statuses),
        clusterer=lambda items, api_key: ([ClusterCandidate("실검 테스트", "실검테스트", "요약", "이슈", [1])], "gemini_flash"),
    )
    assert res["ok"] is True and res["skipped"] is False
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["version"] == 2 and payload["runner"] == "pc_local" and len(payload["items"]) == 1
    assert len(json.loads(hist.read_text(encoding="utf-8"))["snapshots"]) == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_trends_pipeline.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.trends.pipeline'`

- [ ] **Step 3: Implement `pipeline.py`, `run_pc_trends.ps1`, `setup_pc_scheduler.ps1`, `.github/workflows/trends-fallback.yml`**

- `pipeline.py`: `os.replace` 원자 저장, `.env` 자동 로드(환경변수 우선), `sources_ok` / `sources_failed` 기록.
- `.github/workflows/trends-fallback.yml`: `schedule: cron: '15 * * * *'` + `workflow_dispatch`, `permissions: contents: write`, `GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}`, `trends.json`/`trends_history.json` 변경이 있을 때만 커밋·푸시.
- `run_pc_trends.ps1`: `git -c http.schannelCheckRevoke=false pull --rebase` → `python -m scripts.trends.pipeline --mode pc` → 변경 시 커밋·푸시(1회 rebase 재시도).
- `setup_pc_scheduler.ps1`: Windows 작업 스케줄러(`QuizHotdealRealtimeTrends`)를 매시 정각 무창 실행으로 등록/갱신.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/ -v`
Expected: All tests pass

- [ ] **Step 5: Commit**

```bash
git add scripts/trends/pipeline.py scripts/trends/run_pc_trends.ps1 scripts/trends/setup_pc_scheduler.ps1 .github/workflows/trends-fallback.yml tests/test_trends_pipeline.py
git commit -m "feat(trends): add pipeline CLI, freshness gate, PC scheduler, and Actions fallback"
```

---

### Task 6: 미니앱 `index.html` v2 TOP 10 UI 업그레이드 · 실수집 드라이런 · E2E 검증

**Files:**
- Modify: `C:\Users\user\.gemini\antigravity\scratch\quiz-hotdeal-miniapp\index.html`
- Test: 실수집 드라이런 + Playwright E2E 검증 스크립트

**Interfaces:**
- Consumes: `trends.json` (v2 스키마) 및 폴백 `https://ai-debate-room-us.onrender.com/api/trends?geo=KR&limit=10` (v1 스키마)
- Produces: 미니앱 `📈 실시간 인기검색어 TOP 10` UI (순위 변동 배지 · 1줄 요약 · 교차 출처 축 칩 · 대표 기사 · 네이버/구글 검색)

- [ ] **Step 1: Update `index.html` trends loader and card renderer**

`resolveTrendsFeedUrl()`가 `https://raw.githubusercontent.com/gokuroku720818/quiz-hotdeal/main/trends.json`을 1순위로 조회하고, 실패·빈 목록이면 기존 Render `/api/trends`로 자동 폴백하도록 수정한다. 카드 렌더러는 v2 필드(`keyword`, `summary`, `category`, `rank_change`, `burst_label`, `axis_labels`, `source_count`, `representative_news`)와 v1 필드(`title`, `traffic`, `news`)를 모두 안전하게 렌더링한다.

- [ ] **Step 2: Run live PC collection dry-run and verify actual `trends.json` output**

Run: `python -m scripts.trends.pipeline --mode pc --output trends.json --history trends_history.json`
Expected: `ok=True`, 4개 축 중 복수 축 수집 성공, `trends.json`에 TOP 10 생성

- [ ] **Step 3: Run Playwright E2E verification on both v2 `trends.json` and v1 fallback**

모바일(390×844)·데스크톱(1280×800)에서:
- v2 `trends.json` 로드 → 순위 변동 배지(`NEW`), 1줄 요약, 교차 축 칩, 네이버/구글 링크 렌더링, 가로 스크롤 0, 콘솔 에러 0
- v2 의도적 404 → v1 `/api/trends` 폴백 정상 렌더링, 콘솔 에러 0

- [ ] **Step 4: Commit generated/updated assets as needed and refresh preview server**

`quiz-hotdeal` 테스트 전체 통과 확인 후 로컬 프리뷰 브라우저를 갱신해 최종 결과물을 확인할 수 있게 한다.
