# 실시간 인기검색어 TOP 10 자동화 파이프라인 설계 스펙

- **작성일**: 2026-12-09
- **대상 저장소**: `gokuroku720818/quiz-hotdeal` (파이프라인 + 공개 JSON 피드), 미니앱 `index.html`
- **상태**: 리뷰 대기 (Approved Design → Written Spec)

---

## 1. 목표 및 범위

### 목표
구글 트렌드 단독 RSS의 편향·오매칭 한계를 넘어, **4개 성격의 한국 데이터 소스**를 매시간 수집하고 **경량 LLM(Gemini Flash) 이슈 클러스터링 + 교차 검증 가중치 + 24시간 이력 기반 급상승률(Burst Score)**로 가공한 **실시간 인기검색어 TOP 10**을 자동 발행해 미니앱 `📈 실시간 검색어` 탭에 노출한다.

### 포함 범위
1. 4축 멀티소스 수집기 (`portal`, `community`, `news`, `social`) — 소스별 실패 격리
2. Gemini Flash Structured JSON 이슈 클러스터러 + 결정론적 폴백
3. 24시간 롤링 이력 기반 Burst Score · 교차 검증 가중치 · 고인물 감쇠 랭커
4. 하이브리드 스케줄링: Windows PC 정각 기본 실행(`XX:00`) + GitHub Actions 15분 자동 폴백(`XX:15`)
5. 미니앱 `index.html`의 `📈 실시간 검색어` 탭 업그레이드 (`trends.json` 우선 로드 + `/api/trends` 폴백)

### 제외 범위 (YAGNI)
- 디스코드·카카오톡 메신저 자동 푸시 알림
- 별도 상시 DB 서버(PostgreSQL/SQLite 서버) 구축 — Git 저장소 내 24시간 롤링 `trends_history.json`으로 대체
- Playwright 기반 무거운 브라우저 크롤링 — 경량 HTTP/RSS/HTML 파싱만 사용

---

## 2. 아키텍처 및 하이브리드 실행 전략

```text
[매시 00분 · Windows PC 작업 스케줄러 (한국 IP, mode=pc)]
  git pull --rebase
    → 4축 풀 수집 (에펨코리아·더쿠·디시인사이드 포함)
    → Gemini Flash 1회 클러스터링 (15~20 후보)
    → Burst + 교차 가중치 + 순위 변동 계산 → TOP 10
    → trends.json + trends_history.json 갱신 → git commit & push

[매시 15분 · GitHub Actions (해외 IP, mode=fallback)]
  trends.json의 updated_at 확인
    ├─ 현재 시각 기준 45분 이내 갱신됨 → 즉시 종료 (exit 0, API 호출 0, 커밋 0)
    └─ PC 꺼짐(45분 초과 또는 파일 없음) → 해외 IP 접근 가능 소스들로 동일 파이프라인 실행 → commit & push

[미니앱 index.html (사용자 브라우저)]
  1순위: https://raw.githubusercontent.com/gokuroku720818/quiz-hotdeal/main/trends.json
  2순위(폴백): https://ai-debate-room-us.onrender.com/api/trends?geo=KR&limit=10
```

### 설계 근거
- **동일 코드·동일 이력 공유**: PC와 GitHub Actions가 동일한 `scripts/trends/` 파이프라인과 동일한 `trends_history.json`(24시간 이력)을 사용하므로 PC ↔ Actions 전환 시에도 급상승률(Burst)과 순위 변동 계산이 끊기지 않는다.
- **Render 무료 서버 보호**: 크롤링·LLM 호출을 Render 512MB 인스턴스에서 완전히 분리하고 GitHub Raw CDN으로 서빙해 콜드스타트와 OOM 위험을 제거한다.

---

## 3. 모듈 경계 및 책임

| 파일 경로 | 책임 |
|---|---|
| `scripts/trends/models.py` | 데이터 모델(`RawItem`, `ClusterCandidate`, `RankedTrend`), 텍스트·URL(`http/https`만 허용) 정제, KST 시각 유틸 |
| `scripts/trends/collectors.py` | 4개 축 개별 수집기 및 통합 실행(`collect_all(mode)`). 소스별 8초 타임아웃 및 예외 격리, 중복 제거, 총합 250건 상한 |
| `scripts/trends/clusterer.py` | Gemini Flash REST API 1회 호출(`gemini-2.5-flash` → `gemini-flash-latest` 폴백, JSON 스키마 강제) + 실패 시 결정론적 폴백 클러스터러 |
| `scripts/trends/ranker.py` | `item_ids` 기반 객관 출처·축 집계, 교차 검증 가중치, 24시간 이력 Z-score Burst, 장기 정체 감쇠, 순위 변동 및 TOP 10 산출 |
| `scripts/trends/pipeline.py` | CLI 진입점(`--mode`, `--max-age-minutes`, `--dry-run`, `--output`, `--history`), Freshness Gate, 원자적 JSON 저장 |
| `scripts/trends/run_pc_trends.ps1` | PC 실행 래퍼: `.env` 로드 → `git pull --rebase` → `pipeline.py --mode pc` → 변경 시 `git commit & push`(충돌 시 1회 재시도) |
| `scripts/trends/setup_pc_scheduler.ps1` | Windows 작업 스케줄러에 매시 정각(`XX:00`) `run_pc_trends.ps1` 무창 실행 등록 |
| `.github/workflows/trends-fallback.yml` | 매시 15분(`15 * * * *`) 및 수동 실행(`workflow_dispatch`). `--mode fallback --max-age-minutes 45` 실행 후 변경 시에만 커밋·푸시 |

---

## 4. 4축 데이터 소스 명세 (`collectors.py`)

각 수집기는 `(items: list[RawItem], status: SourceStatus)`를 반환하며 실패 시 빈 리스트와 오류 사유 코드만 기록하고 전체 파이프라인을 중단하지 않는다.

| 축 (`axis`) | 소스 (`source`) | 수집 방식 | 실행 모드 | 소스당 상한 |
|---|---|---|---|---|
| `portal` | `google_trends` | `trends.google.com/trending/rss?geo=KR` XML 파싱 | `pc`, `fallback` | 20건 |
| `portal` | `signal_bz` | `api.signal.bz/news/realtime` JSON API | `pc`, `fallback` | 15건 |
| `portal` | `nate_issue` | 네이트 실시간 이슈 공개 API/HTML | `pc`, `fallback` | 15건 |
| `community` | `fmkorea` | 에펨코리아 포텐 (`fmkorea.com/best`) HTML 파싱 | `pc` (fallback은 소프트 시도) | 25건 |
| `community` | `theqoo` | 더쿠 핫게 (`theqoo.net/hot`) HTML 파싱 | `pc` (fallback은 소프트 시도) | 25건 |
| `community` | `dcinside` | 디시인사이드 실베 (`gall.dcinside.com/board/lists/?id=dcbest`) HTML 파싱 | `pc` (fallback은 소프트 시도) | 25건 |
| `community` | `clien_ppomppu` | 클리앙 모두의공원 / 뽐뿌 인기글 HTML·RSS | `pc`, `fallback` | 20건 |
| `news` | `google_news_kr` | 구글 뉴스 한국 탑스토리 RSS | `pc`, `fallback` | 25건 |
| `news` | `korean_rss` | 연합뉴스·KBS·SBS·한겨레 속보/주요뉴스 RSS | `pc`, `fallback` | 30건 |
| `news` | `naver_ranking` | 네이버 언론사별 많이 본 뉴스 HTML 파싱 | `pc`, `fallback` | 25건 |
| `social` | `youtube_kr` | 유튜브 한국 급상승/인기 공개 피드 | `pc`, `fallback` | 20건 |
| `social` | `x_trends_kr` | `trends24.in/korea/` 한국 실시간 트렌드 HTML 파싱 | `pc`, `fallback` | 15건 |

- **정규화 및 상한**: 모든 항목에 1부터 시작하는 정수 `id`를 부여하고, 제목 정규화 후 동일 `(source, normalized_title)` 중복을 제거하며, 축별 균형을 유지한 채 최대 **240건**으로 상한을 맞춘다.

---

## 5. LLM 클러스터링 및 스코어링 수식

### 5.1 LLM 클러스터링 (`clusterer.py`)
- **입력**: 최대 240건의 `[id] (축/출처) 제목` 압축 목록
- **출력 JSON 스키마** (`clusters[]`, 최대 20개):
  - `keyword`: 한국어 대표 검색어 (2~4단어, 최대 24자)
  - `canonical_key`: 이전 24시간 이력 매칭용 정규화 키 (공백·특수문자 제거 소문자/핵심 명사, 최대 24자)
  - `summary`: 핵심 1줄 요약 (20~75자)
  - `category`: `"이슈" | "연예" | "스포츠" | "경제" | "생활" | "IT"` 중 하나
  - `item_ids`: 해당 이슈에 속한 입력 항목 `id` 배열 (최소 1개, 유효 범위 밖 ID는 코드가 필터링)
- **환각 차단**: LLM이 출처 수나 점수를 직접 계산하지 않고, 오직 `item_ids`에 매핑된 실제 `RawItem`들로부터 코드가 `mention_count`, `source_count`, `axes`, `representative_news`를 산출한다.
- **폴백 클러스터러**: `GEMINI_API_KEY` 미설정·API 타임아웃·JSON 파싱 실패 시 포털 실검 항목과 뉴스 헤드라인을 토큰 유사도(Jaccard)로 묶어 동일 스키마의 후보를 생성한다.

### 5.2 스코어링 공식 (`ranker.py`)
각 후보 클러스터에 대해:

1. **객관 지표 집계**
   - `mention_count`: 유효 `item_ids` 개수
   - `sources`: 고유 `source` 집합, `axes`: 고유 `axis` 집합
2. **교차 검증 가중치 (`cross_multiplier`)**
   - `len(axes) >= 4` → `3.0`
   - `len(axes) == 3` → `2.5`
   - `len(axes) == 2` → `1.8`
   - `len(axes) == 1`이고 `len(sources) >= 2` → `1.3`
   - `len(axes) == 1`이고 `axes == {"community"}`이고 `len(sources) == 1` → `0.75` (단일 커뮤니티 쏠림 억제)
   - 그 외 단일 축 단일 소스(`portal`/`news`/`social`) → `1.0`
3. **급상승률 (`burst_bonus`) — 최근 24시간 `trends_history.json` 기준**
   - 최근 6개 스냅샷에 해당 `canonical_key`가 한 번도 없으면: `is_new = True`, `burst_bonus = 2.0`
   - 최근 24개 스냅샷에 이력이 있으면 이전 `mention_count`들의 `mean`, `std`를 계산:
     - `z = (mention_count - mean) / max(std, 1.0)`
     - `burst_bonus = max(-0.5, min(3.0, z))`
4. **장기 정체 감쇠 (`stagnation_factor`)**
   - 최근 6개 스냅샷 연속 등장했고 `mention_count <= mean * 1.05`이면 `0.7`, 그 외 `1.0`
5. **최종 점수 및 TOP 10 선정**
   - `score = round((math.log1p(mention_count) * 10.0 + burst_bonus * 6.0) * cross_multiplier * stagnation_factor, 2)`
   - 내림차순 정렬 후 상위 10개 선정 (`rank`: 1~10)
   - `rank_change`: 직전 스냅샷 TOP 10에 없었으면 `"NEW"`, 있었으면 `prev_rank - curr_rank` (`+3`, `-2`, `0` 정수)
   - `burst_label`: `is_new`이면 `"NEW"`, `burst_bonus >= 1.2`이면 `"급상승"`, 그 외 `""`

---

## 6. JSON 데이터 계약

### `trends.json` (공개 피드 — 루트 저장)
```json
{
  "version": 2,
  "updated_at": "2026-12-09T18:00:00+09:00",
  "runner": "pc_local",
  "clustering_mode": "gemini_flash",
  "collected_count": 198,
  "sources_ok": ["google_trends", "fmkorea", "theqoo", "dcinside", "google_news_kr"],
  "sources_failed": [],
  "items": [
    {
      "rank": 1,
      "rank_change": "NEW",
      "keyword": "기대수명 84세",
      "canonical_key": "기대수명84세",
      "summary": "한국인 기대수명이 84세로 역대 최고치를 경신하며 OECD 상위권을 기록했다.",
      "category": "생활",
      "score": 48.2,
      "burst_label": "NEW",
      "axes": ["portal", "community", "news"],
      "axis_labels": ["포털", "커뮤니티", "뉴스"],
      "source_count": 5,
      "mention_count": 9,
      "representative_news": {
        "title": "韓 기대수명 84세로 역대 최고... OECD 평균보다 길어",
        "url": "https://example.com/article",
        "source": "조선일보"
      },
      "naver_url": "https://search.naver.com/search.naver?query=...",
      "google_url": "https://www.google.com/search?q=..."
    }
  ]
}
```

### `trends_history.json` (최근 24시간 롤링 로그)
```json
{
  "version": 1,
  "snapshots": [
    {
      "updated_at": "2026-12-09T18:00:00+09:00",
      "runner": "pc_local",
      "counts": { "기대수명84세": 9 },
      "top10": ["기대수명84세"]
    }
  ]
}
```
- `snapshots` 배열은 최대 **24개**만 유지(오래된 스냅샷 자동 삭제).

---

## 7. 미니앱 `index.html` UI 연동

- 데이터 로드 우선순위:
  1. `https://raw.githubusercontent.com/gokuroku720818/quiz-hotdeal/main/trends.json` (캐시 우회 `?t=<분 단위>`)
  2. 실패 또는 항목 0건 시 `https://ai-debate-room-us.onrender.com/api/trends?geo=KR&limit=10` 폴백 (v1 스키마도 자동 호환 렌더링)
- 카드 렌더링 요소 (`createElement` + `textContent` + `http/https` 검증):
  - 순위(`1~10`, 1위 빨강·2~3위 파랑 강조) + 순위 변동 배지(`NEW`, `▲3`, `▼1`, `-`) + 대표 키워드(네이버 검색 직링크) + 카테고리/급상승 배지
  - 핵심 **1줄 요약**
  - 교차 출처 칩 (`포털 · 커뮤니티 · 뉴스 · 5곳`)
  - 대표 관련 기사 1줄 (`[언론사] 제목`)
  - 하단 `네이버 검색 ↗` · `구글 검색 ↗` 버튼

---

## 8. 보안·장애 격리 및 테스트 전략

- **보안**: `GEMINI_API_KEY`는 로컬 `.env`(`.gitignore` 등록) 및 GitHub Actions Secret에만 보관한다. 예외 메시지·키 값·내부 경로는 `trends.json`이나 로그에 출력하지 않는다. 모든 외부 링크는 `http/https` 스킴만 통과시킨다.
- **장애 격리**: 개별 수집기 실패 시 스킵, 수집 총합 0건 시 기존 `trends.json` 보존 후 non-zero 종료, LLM 실패 시 결정론적 폴백 클러스터러 동작.
- **검증 계획**:
  1. 단위 테스트 (`pytest`): 수집기 파싱/차단 격리, 클러스터러 JSON 검증/환각 ID 필터링/폴백, 랭커 교차 가중치/Z-score/신규 보너스/장기 정체 감쇠/순위 변동/24개 롤링 상한, Freshness Gate 스킵 판정.
  2. 실수집 드라이런: 로컬 한국 IP에서 실제 4축 수집 + Gemini Flash 클러스터링 실행해 `trends.json` TOP 10 품질 실측.
  3. 미니앱 E2E 검증: Playwright 모바일(390×844)·데스크톱(1280×800)에서 v2 `trends.json` 및 v1 폴백 양쪽 렌더링·콘솔 에러 0건 확인.
