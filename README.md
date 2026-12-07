# quiz-hotdeal-feed

토스·캐시워크 퀴즈 정답과 쿠팡 핫딜을 담은 **공개 읽기 전용 JSON 피드**입니다.
누구나 읽을 수 있고, 쓰기는 운영자만 합니다.

- **피드 파일**: [`feed.json`](feed.json)
- **원본(raw) 주소**: <https://raw.githubusercontent.com/gokuroku720818/quiz-hotdeal-feed/main/feed.json>
- **보기 전용 미니앱**: <https://pickle.com/m/_G-Pumc3VAo73l52GLpLgQ>

## 형식

```json
{
  "version": 1,
  "updated_at": "2026-12-07 21:13 KST",
  "data_updated_at": "2026-12-07 20:56 KST",
  "mini_app_url": "https://pickle.com/m/_G-Pumc3VAo73l52GLpLgQ",
  "quizzes": [],
  "hotdeals": []
}
```

| 필드 | 설명 |
| --- | --- |
| `updated_at` | 피드가 갱신된 시각 (KST) |
| `data_updated_at` | 퀴즈·핫딜 원본 데이터 기준 시각 (KST) |
| `quizzes[]` | `id`, `app`, `kind`(toss/cash), `hot`, `time`, `title`, `hint`, `answer`, `prizePool`, `pathGuide` |
| `hotdeals[]` | `id`, `tag`, `title`, `discount`, `price`, `originPrice`, `note`, `url` |

`updated_at`이 바뀌었을 때만 새 소식이 있다고 보고 확인하면 됩니다.
정답·가격은 각 앱/판매처 사정에 따라 조기 마감되거나 바뀔 수 있습니다.

이 저장소는 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다.
