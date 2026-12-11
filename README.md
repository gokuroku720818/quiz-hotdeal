# quiz-hotdeal-feed

토스·캐시워크 퀴즈와 쿠팡 핫딜을 **요약만** 담은 **공개 읽기 전용 JSON 피드**입니다.
누구나 읽을 수 있고, 쓰기는 운영자만 합니다.

- **피드 파일**: [`feed.json`](feed.json)
- **원본(raw) 주소**: <https://raw.githubusercontent.com/gokuroku720818/quiz-hotdeal/main/feed.json>
- **미니앱(정답·링크 확인)**: <https://pickle.com/m/_G-Pumc3VAo73l52GLpLgQ>

## 이 피드는 유입용 요약본입니다

공개 피드에는 **정답·힌트·앱 경로·쿠팡 링크를 넣지 않습니다.**
정답 복사와 핫딜 링크는 위 미니앱에서만 확인할 수 있습니다.
이 피드를 읽는 쪽은 `mini_app_url`로 들어와서 정답을 복사하고 핫딜 링크를 눌러야 합니다.

## 형식

```json
{
  "version": 1,
  "updated_at": "2026-12-07 21:29 KST",
  "data_updated_at": "2026-12-07 20:56 KST",
  "mini_app_url": "https://pickle.com/m/_G-Pumc3VAo73l52GLpLgQ",
  "disclosure": "쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다.",
  "quizzes": [],
  "hotdeals": [],
  "manual_deals": []
}
```

| 필드 | 설명 |
| --- | --- |
| `updated_at` | 피드가 갱신된 시각 (KST) |
| `data_updated_at` | 퀴즈·핫딜 원본 데이터 기준 시각 (KST) |
| `mini_app_url` | 정답·핫딜 링크를 확인하는 미니앱 주소 |
| `disclosure` | 쿠팡 파트너스 고지 문구 |
| `quizzes[]` | `id`, `app`, `kind`(toss/cash), `hot`, `time`, `title`, `prizePool` |
| `hotdeals[]` | `id`, `title`, `discount`, `price`, `summary` |
| `manual_deals[]` | 자동화 불가 알짜 수동 딜 요약 목록 (있을 때만 포함) |

제외 필드(공개 피드에 넣지 않음): `quizzes[].answer`, `quizzes[].hint`, `quizzes[].pathGuide`, `hotdeals[].url`

`updated_at`이 바뀌었을 때만 새 소식이 있다고 보고 확인하면 됩니다.
정답·가격은 각 앱/판매처 사정에 따라 조기 마감되거나 바뀔 수 있습니다.

이 저장소는 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다.

## 웹버전 (GitHub Pages)

미니앱과 같은 화면을 브라우저에서도 그대로 연다 — <https://gokuroku720818.github.io/quiz-hotdeal/>

- **실시간 접속자 배지** — 페이지가 익명 `sid`를 만들어 로드 때 한 번(`ev=view`), 이후 60초마다
  (`ev=beat`) Render `ai-debate-room`의 `/api/quiz-analytics/ping`을 부르고 돌아온 값으로
  상단 배지(`👀 지금 N명 보는 중 · 오늘 N명`)를 갱신한다. 집계 서버는 `active_now`(3분 창 고유 sid),
  `today_uv`·`today_pv`(KST 오늘), `total_pv`(누적)를 돌려준다. IP·UA는 저장하지 않는다.
- **자동 최신화(재배포 불필요)** — 페이지를 열면 `feed.json`(핫딜)과 `cards.json`(카드 혜택)을 직접
  받아, 화면과 다르면 다시 그린다. 핫딜 카드는 필터 칩(전체/역대급 대란/로켓배송/로켓직구/신박·인기템)과
  함께 다시 묶이고, note 문장에 금액이 있으면 시세 게이지도 되살린다. 카드 혜택은 기존 카드를
  제자리에서 갱신하고 새 카드는 뒤에 덧붙인다(검색 인덱스는 다음 빌드부터 새 카드를 포함).
  받지 못하면 파일에 내장된 HTML을 그대로 쓴다.
- **홈 화면 추가(PWA)** — `manifest.webmanifest`·`sw.js`·`icons/`. 안드로이드 크롬은 설치 팝업이
  뜨고, iOS Safari·PC 등은 단계별 안내 모달과 주소 복사 버튼이 뜬다.
- 파일: `index.html`(미니앱 HTML + 웹 전용 배너/모달), `web/web.css`, `web/web.js`, `sw.js`,
  `manifest.webmanifest`, `icons/`.

`index.html`의 내장 카드·핫딜은 미니앱 빌드 결과를 그대로 복사한 것이다. 웹 전용 배너·모달·
스크립트 태그를 다시 넣어야 할 때는 `web/web.js` 한 파일만 옮기면 되고, 미니앱 HTML이 크게
바뀌면 그 파일에서 다시 복사한 뒤 배너·모달 블록을 재삽입한다.
