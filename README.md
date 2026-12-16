# 아침 레이더 · morning-radar

매일 아침 07:40(KST)에 GitHub Actions가 실제 공개 데이터를 모아 갱신하는 대시보드입니다.
(목업·가짜 데이터 없음 — 모든 숫자와 일정은 아래 공개 출처에서 그때그때 수집합니다.)

- 대시보드: https://kingtaewook.github.io/morning-radar/
- 자동 수집: `.github/workflows/daily-morning.yml` (`cron: '40 22 * * *'` = 07:40 KST, `workflow_dispatch` 수동 실행 지원)

## 화면

| 탭 | 내용 | 파일 |
| --- | --- | --- |
| 📈 아침 시황·공모주 | 미국 3대 지수(S&P500·나스닥·다우), 코스피, 원/달러 환율, 오늘·이번 주·다음 공모주 청약/상장 일정 | `data/market.json` |
| 💡 돈 되는 앱·트렌드 | GeekNews · Hacker News · Show HN · Product Hunt · GitHub Trending 인기 항목 + 한국어 한 줄 요약 | `data/trends.json` |

## 출처

**시황**
- 네이버 금융 미국지수 API — `polling.finance.naver.com/api/realtime/worldstock/index/{.INX,.IXIC,.DJI}`
- 네이버 금융 국내지수 API — 코스피
- 네이버 금융 환율 — `api.stock.naver.com/marketindex/exchange/FX_USDKRW` (하나은행 고시)
- 대체 출처(Yahoo Finance chart API)로 자동 폴백

**공모주**
- 38커뮤니케이션 공모주 청약일정 — `http://www.38.co.kr/html/fund/index.htm?o=k`
- 38커뮤니케이션 신규상장 — `http://www.38.co.kr/html/fund/index.htm?o=nw`

**트렌드**
- GeekNews RSS — `https://news.hada.io/rss/news`
- Hacker News (Algolia API) — 최근 72시간 인기 스토리 + Show HN
- Product Hunt Atom 피드 — `https://www.producthunt.com/feed`
- GitHub Trending — `https://github.com/trending?since=daily`

한국어 요약은 원문 제목·설명을 번역 API로 옮긴 뒤 다듬은 것입니다. 판단 전 원문 링크를 확인하세요.

## 직접 실행

```bash
python3 scripts/fetch_all.py      # 표준 라이브러리만 사용, data/*.json 갱신
```

실패한 출처는 `sources[].status`와 `stats.errors`에 남고, 나머지 출처는 계속 수집합니다.
