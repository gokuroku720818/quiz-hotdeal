# quiz-hotdeal 운영 프로토콜 (SSOT 빌드 체계)

> 2026-12-12 제정. Gemini 4 Neon 설계 + Muse 감독 검증.
> 목표: 데이터만 고치면 HTML이 따라오고, 승인 카드 없이, 충돌 없이 푸시한다.

## 1. 단일 진실 공급원 (SSOT)

| 원본 (사람/파이프라인이 고치는 것) | 생성물 (직접 편집 금지) | 생성기 | 상태 |
|---|---|---|---|
| `trends.json` | `index.html`·미니앱 2종의 `GEN:TRENDS_LIST` + `GEN:FALLBACK_TRENDS` 구역 | `tools/build.py --sections trends` | **가동 중** (30분 주기: Actions 정각·30분 본 슬롯 항상 수집(PC 무관) + 5·35분 백업 슬롯(게이트 20분)) |
| `feed.json` (`render_static`+`render`) | HTML 3종 `#dealList` 정적 카드 (`GEN:DEALS_LIST`) | `tools/build.py --sections feed` | **가동 중** (2026-12-12 Phase 2, 바이트 대조 통과) |
| `cards.json` | 루트 정적 카드 55장 | (미구현) | Phase 3 후보 (DOM 실측 필요) |
| `cards.json` | 미니앱 2종 `cards-data.js` (`CARDS_META`·`CARD_DATA`, 약 0.8MB) | `tools/build_cards_data.py` | **가동 중** (2026-12-12, validate.py가 동기화 강제) |

### 생성 구역 마커 규약
- HTML: `<!-- GEN:<ID>:START -->` ~ `<!-- GEN:<ID>:END -->`
- JS: `/* GEN:<ID>:START */` ~ `/* GEN:<ID>:END */`
- 생성기는 마커 내부만 치환한다. 마커 밖(테마·필터·title·JS 로직)은 1바이트도 안 건드린다.
- 마커는 파일당 각 1회. 개수 불일치 시 빌드 즉시 중단.
- 타임스탬프는 원본 JSON `updated_at`만 쓴다 → 재실행 diff 0 (멱등). 단, `feed.json` 내용이 기준본(임베드된 `FALLBACK_FEED`·git HEAD)과 달라졌는데 `updated_at`/`data_updated_at`이 그만큼 새것이 아니면 `tools/build.py --sections feed`가 빌드 시점(KST)으로 자동 갱신한다 (2026-12-19, 시간 필드 감시 누락 방지). 이미 새 스탬프가 있으면 건드리지 않아 멱등성은 유지된다.
- 파일 기록은 임시 파일 + `os.replace()` 원자 교체 (피클 5분 감시가 반쪽 파일을 읽지 않음).

### Phase 2 완료 기록 (2026-12-12)
1. **feed**: `render_static`(bool)+`render` 객체(배지·flame·gauge 구조화 필드·hint·ship_note·detail_toggle·title 오버라이드)를 feed.json에 역추출 마이그레이션 완료. 렌더러 vs 기존 48장 바이트 대조: 루트·1번방은 엔티티 정규화(`'`·`&`)만, 2번방은 구형 마크업(h3.q-title·del.deal-origin) 정규화 추가 — 전부 보이는 차이 없음(CSS 실측). card-* 3건은 `render_static: false`+제외 사유 명시. 핫딜 추가·수정·하차는 feed.json만 고치고 `python3 tools/build.py --sections feed` 실행 후 validate 통과시켜 한 커밋으로 푸시한다. FALLBACK_FEED는 DOM 미실측이라 휴면 유지. 퀴즈 기능은 2026-12-12 제거됨(feed.json quizzes 키·빌드/검증 퀴즈 코드 삭제, validate가 재유입 차단).
2. **cards**: 미니앱 cards-data는 별도 파일 `cards-data.js`로 분리됐다(2026-12-12, `tools/build_cards_data.py`가 `cards.json`에서 생성, 위치 배열 레코드·URL 필드 제외로 1.6MB→약 0.8MB, 카드 탭 첫 진입 시 지연 로딩). HTML 인라인 `GEN:CARDS_DATA` 마커는 여전히 삽입 금지. `cards.json` 수정 시 생성기를 다시 돌려 두 `cards-data.js`를 같은 커밋에 포함한다(validate.py가 불일치 시 푸시 차단). 루트 정적 카드 55장 빌드는 Phase 2 유지.
3. 연회비/전월실적 미확인 값은 `null` 유지. 추정 금지 (validate.py가 타입·플레이스홀더 검사).
4. **시세 그래프 필수 (2026-12-12 대표님 지시)**: 게시되는 모든 핫딜(`render_static: true`)은 시세 그래프 데이터(최저·평균·최고 라벨 + `render.gauge`의 head_title/head_now/aria_label/pin_left/labels[3]/src)를 반드시 단다. `gauge: null` 게시는 금지하며 validate.py가 누락 시 푸시를 차단한다. 시세 실측이 안 되면 게시하지 않는다(추정 금지). 카드 리워드 등 `render_static: false` 제외 건은 대상이 아니다.
5. **파트너스 링크 불가 상품 완전 제외 (2026-12-12 대표님 지시)**: 쿠팡 파트너스 딥링크 발급이 불가한 상품은 보류·후보군에 넣지 말고 즉시 폐기한다(고려 대상 완전 제외). 게시되는 모든 딜은 실제 `link.coupang.com/a/...` 형태의 `partners_url`을 가져야 하며, validate.py가 그 외 형태(빈 값·원본 URL 등)를 푸시 차단한다.

## 2. 푸시 경로 (승인 카드 0회)

| 작업 | 경로 | 금지 |
|---|---|---|
| 전부 (데이터·HTML·스크립트·workflow) | 로컬 git + gh CLI | GitHub 커넥터 쓰기 (매번 승인 카드) |
| Secrets | Repo Settings → Secrets 직접 등록 | 코드·문서·커밋 평문 (validate.py C8 스캔) |

- gh 토큰 스코프: `gist, read:org, repo, workflow` (2026-12-12 사용자 승인으로 workflow 추가).
- **최소 권한 유지**: workflow 파일은 필요할 때만 수정하고, 수정 시 `sync_only=true` 디스패치로 즉시 검증한다.
- 향후 조이기 (사용자 결정 사항): quiz-hotdeal 단일 레포 한정 Fine-grained PAT(Contents RW + Workflows RW, 90일 만료)로 교체하면 계정 전체 접근을 단일 레포로 축소할 수 있다. 현 토큰 폐기와 세트로만 의미 있음.

## 3. 커밋 묶음 규칙

| ID | 규칙 |
|---|---|
| B1 | 원본 JSON 변경 + 빌드된 HTML 변경은 **단일 커밋**. "sync mini-apps HTML" 류 수동 동기화 커밋 금지 |
| B2 | 코드/인프라(`tools/*`, `web/*`, `scripts/*`, workflow)와 데이터 갱신은 커밋 분리 (롤백 격리) |
| B3 | 핫딜 다건은 로컬에서 전건 수정 후 1회 빌드·검증·푸시 (피클 배포 폭주 방지) |
| B4 | 메시지: `<type>(<scope>): <summary>` — `feat(deals):` `chore(trends):` `feat(cards):` `fix(tools):` `chore(ops):` |

## 4. 푸시 전 검증 (자동)

```bash
git config core.hooksPath .githooks   # 최초 1회 활성화
python3 tools/validate.py --scope all --check-idempotent   # 수동 실행도 가능
```

validate.py 검사: JSON 스키마(feed/trends/cards), C1 미니앱 자급자족, C2 방별 차이(title·해시),
C4 경로, 마커 균형, FALLBACK_TRENDS 동기화(웹+2방), 정적 카드 카운트, C6 null 보존,
C8 비밀 스캔, 빌드 멱등성, G1 GitHub TOP5 카드 수(웹+2방 각 섹션 5/5/5). pre-push 훅이 실패 시 푸시를 차단한다.
GitHub TOP5(월요일): Trending은 공식 API가 없어 DOM 변경 시 스크래핑 0건이 될 수 있다(2026-12-23 대표님 승인).
수집 결과가 0건이거나 섹션별 5개가 아니면 기존 데이터를 덮어쓰지 말고 유지한 채 3자 방에 알린다. G1이 빈/부분 반영 푸시를 차단한다.
`scripts/trends/` 변경 시 trends 테스트 27종도 실행 (pytest 있을 때).

## 5. 동시 작업 충돌 방지

| 주체 | 쓰기 소유권 |
|---|---|
| PC 정각 full run (보조, 비활성화 권장) | `trends.json`, `trends_history.json` + HTML trends 구역 (build.py 경유). 본 슬롯은 Actions가 보장하므로 PC 수집은 없어도 되며, 남아 있어도 Actions 본 슬롯이 덮어쓴다 |
| Actions 다중 시도 슬롯(2·7·12·32·37·42분) | GitHub schedule 정각·30분 혼잡 슬롯 누락 실측(2026-12-12 20:30·20:35 미생성)으로 혼잡 시간대를 피한 5분 간격 다중 시도로 전환. freshness gate 25분이 중복 수집을 스킵해 실제 수집은 마지막 갱신 25분 후 첫 시도에서만 일어나며, PC 상태와 무관하게 약 30분 주기를 보장한다 (2026-12-12 사용자 지시) |
| Muse | `feed.json`, `cards.json`, `web/*`, `tools/*`, workflow + 해당 HTML 구역 |
| 피클 | 읽기 전용 감시 (5분, mini-apps 2종 변경 시 자동 배포) |

- 작업 전: `git pull --rebase origin main`
- HTML 충돌 시 수동 3-way 병합 금지: 원본 JSON 충돌만 해소 → HTML은 한쪽 선택 →
  `python3 tools/build.py --sections trends` 재생성 → validate 통과 후 continue.
- Actions push 충돌: 원격 trends.json이 바뀌었으면(PC 우선) 스킵, 비-trends 충돌이면
  origin/main 기준 재빌드·재검증 후 최대 2회 재시도.
- **중복 구현 방지**: 신규 스크립트 전 `git log -n 10` + `ls tools/ scripts/` 확인.
  HTML 주입·빌드는 `tools/build.py` 단일 진입점에만 추가. 독립 주입 스크립트 신설 금지.
  (`apply_static_trends_trends_tab.py`는 build.py 위임 shim으로만 유지)

## 6. 롤백

| 상황 | 절차 | 금지 |
|---|---|---|
| 직전 커밋 깨짐 | `git revert --no-edit <bad_sha>` → validate → push (피클 반영 ≤5분) | `git push --force` |
| 원본 JSON만 복원 | `git checkout <good_sha> -- feed.json` → build → validate → 커밋·푸시 | HTML만 되돌리고 원본 방치 |
| workflow 장애 | 직전 정상 커밋으로 workflow 복원 또는 Actions 탭에서 임시 Disable (PC 정각은 독립 작동) | 장애 cron 방치 |

## 7. Actions 운영 규칙

- concurrency `quiz-hotdeal-trends`, cancel-in-progress false (순차 대기).
- 빈 커밋 방지: 대상 파일 무변경이면 커밋 없이 종료.
- 실패 시: 푸시 미수행(원격 무손상) + Step Summary 기록. `ALERT_WEBHOOK_URL` secret
  등록 시 웹훅 알림 자동 활성화 (현재 미등록).
- 액션 버전은 최신 메이저 유지 (checkout v7, setup-python v7 — 2026-12-12 기준).
  버전 업 후에는 `sync_only=true` 디스패치로 검증하고 나서 cron에 맡긴다.
- 수동 검증: `gh workflow run trends-fallback.yml -f sync_only=true` (수집 없이 빌드·검증만),
  강제 수집: `-f force=true`.

## 웹=앱 동일 세팅 규칙 (2026-12-12 사용자 지시)

- 웹(GitHub Pages)과 미니앱 1·2번방은 항상 동일하게 세팅한다. 콘텐츠·기능·표시(시세 게이지 포함)가 한쪽에만 있는 상태 금지.
- 허용 차이: 테마(1번방 화이트/2번방 다크), 2번방 필터 3개, 고유 title. 그 외 차이는 결함으로 본다.
- 강제: `tools/validate.py` P1 패리티 검사(탭·섹션·게이지 수·카드 수 동일)가 푸시/CI에서 차단한다.
- 동적 렌더(web.js)는 정적 카드와 같은 데이터(feed.json render.gauge 등)를 써야 한다. 문장 파싱에만 의존해 표시가 빠지는 경로 금지.

## 8. 폴링·백업 선계산 규격 (2026-12-24)

새 폴링·백업·스냅샷을 켜기 전에 비용을 먼저 계산해 기록한다. 실측 없이
"가벼울 것"으로 켜지 않는다 (카톡 상태 스냅샷 2분 간격이 하루 약 344MB를
먹은 사례).

- 선계산 항목: 1회 payload 크기(인코딩 후 실전송량) × 주기 × 가동 시간 =
  일/월 총량. 무료 한도(Render 월 5GB 등) 대비 비율을 함께 적는다.
- 신호 우선: 대량 목록 폴링 금지. 작은 신호(변경 여부·해시·카운트)를 먼저
  보고, 변경이 있을 때만 본문을 받는다 (증분 수신·해시 감시).
- 변경 없을 때 전송 0: 내용이 같으면 업로드·커밋하지 않는다.
- 간격은 복구 허용 손실로 정한다: 스냅샷 간격 = 장애 시 잃어도 되는
  최대 시간. 원본이 다른 곳(폰·아카이브)에 있으면 간격을 길게 잡는다.
- 켠 뒤 실측: 24시간 뒤 실제 증가량을 선계산과 대조하고, 2배 이상
  어긋나면 간격·payload를 조정한다.

## 9. 실패 3분류 (2026-12-24)

자동화 실패는 아래 3종으로 분류해 대응을 고정한다. 분류 없는 재시도 금지.

| 분류 | 판정 | 대응 |
|---|---|---|
| 일시 실패 (네트워크·타임아웃·5xx) | 같은 입력으로 다시 하면 될 가능성 | 지수 백오프 재시도, 상한 횟수 명시. 상한 초과 시 다음 주기로 넘기고 기록 |
| 데이터 이상 (0건·급감·스키마 깨짐) | 입력이 비었거나 부분 수집 | 기존 데이터 유지(덮어쓰기 금지), 게이트 차단, 원인 기록 후 알림. 예: feed 급감 게이트, GitHub TOP5 0건 가드 |
| 권한·설정 실패 (401·403·토큰 만료) | 재시도해도 안 됨 | 즉시 중단, 우회 시도 금지, 사람 확인 요청. 429(레이트리밋)도 이 분류로 취급해 해당 제공자 호출을 멈춘다 |

- 실패 기록에는 분류·시각·입력 식별자·다음 행동을 남긴다 (status 파일 등).
- "조용히 스킵"은 일시 실패의 다음 주기 이월일 때만 허용하고, 데이터
  이상·권한 실패는 반드시 표면에 드러낸다.

## 10. 멱등성 원장 규격 (2026-12-24)

같은 작업이 두 번 돌아도 결과가 한 번 돈 것과 같아야 한다.

- 원장 키: 작업 종류 + 대상 식별자 + 입력 해시(또는 기준 시각). 실행 전에
  원장을 조회해 같은 키가 완료 상태면 스킵한다.
- 상태 전이: `pending → done/failed`만 허용. done 항목은 재실행으로
  덮지 않는다 (정정이 필요하면 새 키로 새 항목).
- 부분 완료 복구: 단계별 완료를 원장에 남겨, 중단 후 재실행 시 완료
  단계는 건너뛰고 남은 단계만 수행한다.
- 외부 발신(메시지·게시·주문)은 원장 기록을 발신보다 먼저 남기고,
  발신 성공 후 done으로 확정한다. 발신 여부 불명 시 재발신하지 않고
  사람 확인으로 넘긴다.
- 원장 보관: 작업별 hidden_files 또는 서버 상태 파일에 두고, 키·상태·
  시각만 기록한다. 비밀값·개인정보는 원장에 넣지 않는다.
