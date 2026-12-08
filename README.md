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
