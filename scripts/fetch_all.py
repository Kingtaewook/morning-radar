#!/usr/bin/env python3
"""morning-radar 수집기

매일 아침 두 가지 실제 공개 데이터를 모아 GitHub Pages 대시보드용 JSON 으로 저장한다.

  data/market.json  : 미국 3대 지수(S&P500·나스닥·다우), 코스피, 원/달러 환율,
                      38커뮤니케이션의 공모주 청약 일정 / 신규상장 일정
  data/trends.json  : GeekNews · Hacker News · Product Hunt · GitHub Trending 에서
                      인기 AI · 생산성 · 미니앱/SaaS 항목을 모아 한국어 한 줄 요약을 붙임

외부 라이브러리 없이 표준 라이브러리만 사용한다(GitHub Actions 에서 pip 설치 없이 실행).
"""

from __future__ import annotations

import html as html_mod
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data"
KST = ZoneInfo("Asia/Seoul")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

STATS = {"requests": 0, "errors": []}


# ----------------------------------------------------------------------------- 
# HTTP
# -----------------------------------------------------------------------------
def http_get(url: str, timeout: int = 25, retries: int = 2, headers: dict | None = None) -> bytes:
    """GET 요청. 실패하면 짧게 대기하며 재시도한다."""
    last_err: Exception | None = None
    merged = {"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8"}
    if headers:
        merged.update(headers)
    for attempt in range(retries + 1):
        try:
            STATS["requests"] += 1
            req = urllib.request.Request(url, headers=merged)
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return res.read()
        except Exception as exc:  # noqa: BLE001 - 어떤 실패든 다음 출처로 넘어간다
            last_err = exc
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"GET 실패 {url}: {last_err}")


def get_text(url: str, **kw) -> str:
    raw = http_get(url, **kw)
    for enc in ("utf-8", "euc-kr", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def get_json(url: str, **kw):
    return json.loads(get_text(url, **kw))


# -----------------------------------------------------------------------------
# 텍스트 유틸
# -----------------------------------------------------------------------------
def clean(fragment: str) -> str:
    """HTML 조각을 평문 한 줄로 정리."""
    if not fragment:
        return ""
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", fragment)
    text = re.sub(r"(?i)<br\s*/?>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html_mod.unescape(text)
    text = text.replace("\xa0", " ").replace("…", " ")
    text = re.sub(r"https?://\S+", " ", text)  # 본문에 박힌 원문 링크는 요약에서 제외
    text = re.sub(r"\s+", " ", text).strip()
    # <strong> 등 인라인 태그가 만든 한국어 조사 앞 공백 정리 ("구현 을" → "구현을")
    text = re.sub(r"\s+([을를은는의에와과로])", r"\1", text)
    return text


def cdata(fragment: str) -> str:
    if not fragment:
        return ""
    m = re.search(r"(?s)<!\[CDATA\[(.*?)\]\]>", fragment)
    return clean(m.group(1) if m else fragment)


def num(value) -> float | None:
    """'1,356.50' → 1356.5, '-', '' → None"""
    if value is None:
        return None
    s = str(value).replace(",", "").replace("%", "").replace("&nbsp;", "").strip()
    s = s.replace("\xa0", "")
    if not s or s in {"-", "--", "N/A"}:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def direction(change: float | None) -> str:
    if change is None:
        return "flat"
    if change > 0:
        return "up"
    if change < 0:
        return "down"
    return "flat"


def has_hangul(text: str) -> bool:
    return bool(re.search(r"[가-힣]", text or ""))


def shorten(text: str, limit: int = 140) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


# -----------------------------------------------------------------------------
# 1) 시황 — 미국 3대 지수 · 코스피 · 원/달러
# -----------------------------------------------------------------------------
US_INDICES = [
    ("^GSPC", ".INX", "S&P 500", "S&P500"),
    ("^IXIC", ".IXIC", "나스닥", "NASDAQ"),
    ("^DJI", ".DJI", "다우", "DOW"),
]


def naver_world_index(code: str) -> dict:
    data = get_json(f"https://polling.finance.naver.com/api/realtime/worldstock/index/{code}")
    row = data["datas"][0]
    change = num(row.get("compareToPreviousClosePrice"))
    if change is not None and row.get("compareToPreviousPrice", {}).get("name") == "FALLING":
        change = -abs(change)
    pct = num(row.get("fluctuationsRatio"))
    if pct is not None and change is not None and change < 0:
        pct = -abs(pct)
    return {
        "value": num(row.get("closePrice")),
        "change": change,
        "change_pct": pct,
        "as_of": row.get("localTradedAt") or row.get("tradedAt"),
        "market_status": row.get("marketStatus"),
    }


def yahoo_quote(symbol: str) -> dict:
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + urllib.parse.quote(symbol)
        + "?range=5d&interval=1d"
    )
    meta = get_json(url)["chart"]["result"][0]["meta"]
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    change = None
    pct = None
    if price is not None and prev:
        change = round(price - prev, 2)
        pct = round(change / prev * 100, 2)
    as_of = None
    if meta.get("regularMarketTime"):
        as_of = datetime.fromtimestamp(meta["regularMarketTime"], tz=ZoneInfo("UTC")).isoformat()
    return {
        "value": price,
        "change": change,
        "change_pct": pct,
        "as_of": as_of,
        "market_status": meta.get("marketState"),
    }


def build_us_indices() -> tuple[list[dict], list[dict]]:
    items: list[dict] = []
    sources: list[dict] = []
    naver_ok = 0
    for yahoo_sym, naver_code, label, short in US_INDICES:
        row = None
        src = None
        try:
            row = naver_world_index(naver_code)
            src = "네이버 금융 (미국지수)"
            naver_ok += 1
        except Exception as exc:  # noqa: BLE001
            STATS["errors"].append(f"naver index {naver_code}: {exc}")
            try:
                row = yahoo_quote(yahoo_sym)
                src = "Yahoo Finance"
            except Exception as exc2:  # noqa: BLE001
                STATS["errors"].append(f"yahoo index {yahoo_sym}: {exc2}")
        if not row or row.get("value") is None:
            continue
        items.append(
            {
                "name": label,
                "short": short,
                "symbol": yahoo_sym,
                "value": row["value"],
                "change": row["change"],
                "change_pct": row["change_pct"],
                "direction": direction(row["change"]),
                "as_of": row["as_of"],
                "market_status": row["market_status"],
                "source": src,
            }
        )
    if naver_ok:
        sources.append(
            {
                "name": "네이버 금융 미국지수",
                "url": "https://m.stock.naver.com/worldstock/index/.INX",
                "status": "ok",
                "detail": f"{naver_ok}개 지수 수집",
            }
        )
    return items, sources


def build_kospi() -> tuple[dict | None, list[dict]]:
    sources: list[dict] = []
    try:
        data = get_json("https://polling.finance.naver.com/api/realtime/domestic/index/KOSPI")
        row = data["datas"][0]
        change = num(row.get("compareToPreviousClosePrice"))
        if change is not None and row.get("compareToPreviousPrice", {}).get("name") == "FALLING":
            change = -abs(change)
        pct = num(row.get("fluctuationsRatio"))
        if pct is not None and change is not None and change < 0:
            pct = -abs(pct)
        item = {
            "name": "코스피",
            "short": "KOSPI",
            "symbol": "^KS11",
            "value": num(row.get("closePrice")),
            "change": change,
            "change_pct": pct,
            "direction": direction(change),
            "as_of": row.get("localTradedAt") or row.get("tradedAt"),
            "market_status": row.get("marketStatus"),
            "source": "네이버 금융 (국내지수)",
        }
        sources.append(
            {
                "name": "네이버 금융 국내지수",
                "url": "https://m.stock.naver.com/domestic/index/KOSPI",
                "status": "ok",
                "detail": "코스피",
            }
        )
        return item, sources
    except Exception as exc:  # noqa: BLE001
        STATS["errors"].append(f"kospi naver: {exc}")
    try:
        row = yahoo_quote("^KS11")
        sources.append(
            {"name": "Yahoo Finance", "url": "https://finance.yahoo.com/quote/%5EKS11", "status": "ok", "detail": "코스피 대체"}
        )
        return (
            {
                "name": "코스피",
                "short": "KOSPI",
                "symbol": "^KS11",
                "value": row["value"],
                "change": row["change"],
                "change_pct": row["change_pct"],
                "direction": direction(row["change"]),
                "as_of": row["as_of"],
                "market_status": row["market_status"],
                "source": "Yahoo Finance",
            },
            sources,
        )
    except Exception as exc:  # noqa: BLE001
        STATS["errors"].append(f"kospi yahoo: {exc}")
        return None, sources


def build_fx() -> tuple[dict | None, list[dict]]:
    sources: list[dict] = []
    try:
        data = get_json("https://api.stock.naver.com/marketindex/exchange/FX_USDKRW")
        info = data["exchangeInfo"]
        change = num(info.get("fluctuations"))
        if change is not None and info.get("fluctuationsType", {}).get("name") == "FALLING":
            change = -abs(change)
        pct = num(info.get("fluctuationsRatio"))
        if pct is not None and change is not None and change < 0:
            pct = -abs(pct)
        sources.append(
            {
                "name": "네이버 금융 환율(하나은행 고시)",
                "url": "https://m.stock.naver.com/marketindex/exchange/FX_USDKRW",
                "status": "ok" if info.get("closePrice") else "empty",
                "detail": "원/달러",
            }
        )
        return (
            {
                "name": "원/달러",
                "short": "USD/KRW",
                "symbol": "USDKRW",
                "value": num(info.get("closePrice")),
                "change": change,
                "change_pct": pct,
                "direction": direction(change),
                "as_of": info.get("localTradedAt"),
                "market_status": info.get("marketStatus"),
                "source": "네이버 금융 (하나은행 고시)",
            },
            sources,
        )
    except Exception as exc:  # noqa: BLE001
        STATS["errors"].append(f"fx naver: {exc}")
    try:
        row = yahoo_quote("KRW=X")
        sources.append(
            {"name": "Yahoo Finance", "url": "https://finance.yahoo.com/quote/KRW=X", "status": "ok", "detail": "원/달러 대체"}
        )
        return (
            {
                "name": "원/달러",
                "short": "USD/KRW",
                "symbol": "USDKRW",
                "value": row["value"],
                "change": row["change"],
                "change_pct": row["change_pct"],
                "direction": direction(row["change"]),
                "as_of": row["as_of"],
                "market_status": row["market_status"],
                "source": "Yahoo Finance",
            },
            sources,
        )
    except Exception as exc:  # noqa: BLE001
        STATS["errors"].append(f"fx yahoo: {exc}")
        return None, sources


# -----------------------------------------------------------------------------
# 2) 공모주 — 38커뮤니케이션 (청약 일정 / 신규상장 일정)
# -----------------------------------------------------------------------------
BASE_38 = "http://www.38.co.kr/html/fund/index.htm"


def fetch_38(query: str) -> str:
    return get_text(f"{BASE_38}?{query}")


def table_containing(page: str, *needles: str) -> str | None:
    for table in re.findall(r"(?is)<table[^>]*>.*?</table>", page):
        plain = clean(table)
        if all(n in plain for n in needles):
            return table
    return None


def parse_range(text: str) -> tuple[date | None, date | None]:
    """'2027.01.26~01.27' · '2026/12/24' · '2026.12.14~12.15' → (시작, 종료)"""
    s = clean(text)
    m = re.search(
        r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})\s*(?:[~∼-]\s*(?:(\d{4})[.\-/])?(\d{1,2})[.\-/](\d{1,2}))?",
        s,
    )
    if not m:
        return None, None
    y, mo, d, y2, mo2, d2 = m.groups()
    try:
        start = date(int(y), int(mo), int(d))
    except ValueError:
        return None, None
    if mo2 and d2:
        end = date(int(y2 or y), int(mo2), int(d2))
    else:
        end = start
    if end < start:
        end = start
    return start, end


def detail_url_38(row_html: str) -> str | None:
    m = re.search(r"no=(\d+)", row_html)
    if not m:
        return None
    return f"{BASE_38}?o=v&no={m.group(1)}&l="


def parse_subs(page: str) -> list[dict]:
    table = table_containing(page, "공모주일정", "확정공모가", "주간사")
    if not table:
        raise RuntimeError("38커뮤니케이션 청약일정 표를 찾지 못함")
    items: list[dict] = []
    for tr in re.findall(r"(?is)<tr[^>]*>.*?</tr>", table):
        cells = [clean(c) for c in re.findall(r"(?is)<td[^>]*>(.*?)</td>", tr)]
        if len(cells) < 6:
            continue
        name = cells[0]
        if not name or name in {"종목명"}:
            continue
        start, end = parse_range(cells[1])
        if not start:
            continue
        items.append(
            {
                "name": name,
                "range_text": cells[1],
                "start": start.isoformat(),
                "end": end.isoformat(),
                "price_fixed": cells[2] if cells[2] not in {"", "-"} else None,
                "price_hope": cells[3] if cells[3] not in {"", "-"} else None,
                "competition": cells[4] if cells[4] else None,
                "broker": cells[5] if cells[5] else None,
                "url": detail_url_38(tr),
            }
        )
    return items


def parse_listings(page: str) -> list[dict]:
    table = table_containing(page, "신규상장일", "공모가")
    if not table:
        raise RuntimeError("38커뮤니케이션 신규상장 표를 찾지 못함")
    items: list[dict] = []
    for tr in re.findall(r"(?is)<tr[^>]*>.*?</tr>", table):
        cells = [clean(c) for c in re.findall(r"(?is)<td[^>]*>(.*?)</td>", tr)]
        if len(cells) < 5:
            continue
        name = cells[0]
        if not name or name == "기업명":
            continue
        listed, _ = parse_range(cells[1])
        if not listed:
            continue
        planned = any("예정" in c for c in cells)
        items.append(
            {
                "name": name,
                "listing_date": listed.isoformat(),
                "listing_text": cells[1],
                "price": cells[2] if cells[2] not in {"", "-"} else None,
                "change_pct": cells[3] if cells[3] not in {"", "%"} else None,
                "ipo_price": cells[4] if cells[4] not in {"", "-"} else None,
                "vs_ipo": cells[5] if len(cells) > 5 and cells[5] not in {"", "-%"} else None,
                "status": "상장 예정" if planned else "상장",
                "url": detail_url_38(tr),
            }
        )
    return items


def status_of(start: date, end: date, today: date) -> str:
    if today < start:
        return "청약 예정"
    if start <= today <= end:
        return "청약 진행중"
    return "청약 마감"


def build_ipo() -> tuple[dict, list[dict]]:
    today = datetime.now(KST).date()
    week_start = today - timedelta(days=today.weekday())
    week_end = week_start + timedelta(days=6)

    sources: list[dict] = []
    subs: list[dict] = []
    listings: list[dict] = []

    try:
        page = fetch_38("o=k")
        subs = parse_subs(page)
        sources.append(
            {
                "name": "38커뮤니케이션 공모주 청약일정",
                "url": BASE_38 + "?o=k",
                "status": "ok",
                "detail": f"{len(subs)}건 파싱",
            }
        )
    except Exception as exc:  # noqa: BLE001
        STATS["errors"].append(f"38 subs: {exc}")
        sources.append(
            {"name": "38커뮤니케이션 공모주 청약일정", "url": BASE_38 + "?o=k", "status": "fail", "detail": str(exc)[:200]}
        )

    try:
        page = fetch_38("o=nw")
        listings = parse_listings(page)
        sources.append(
            {
                "name": "38커뮤니케이션 신규상장",
                "url": "http://www.38.co.kr/html/fund/index.htm?o=nw",
                "status": "ok",
                "detail": f"{len(listings)}건 파싱",
            }
        )
    except Exception as exc:  # noqa: BLE001
        STATS["errors"].append(f"38 listings: {exc}")
        sources.append(
            {
                "name": "38커뮤니케이션 신규상장",
                "url": "http://www.38.co.kr/html/fund/index.htm?o=nw",
                "status": "fail",
                "detail": str(exc)[:200],
            }
        )

    for item in subs:
        s, e = date.fromisoformat(item["start"]), date.fromisoformat(item["end"])
        item["status"] = status_of(s, e, today)
        item["d_day"] = (s - today).days
        item["progress_day"] = (today - s).days + 1 if s <= today <= e else None

    subs_sorted = sorted(subs, key=lambda x: (x["start"], x["name"]))
    listings_sorted = sorted(listings, key=lambda x: (x["listing_date"], x["name"]))

    week_subs = [x for x in subs_sorted if date.fromisoformat(x["start"]) <= week_end and date.fromisoformat(x["end"]) >= week_start]
    today_subs = [x for x in subs_sorted if x["status"] == "청약 진행중"]
    upcoming_subs = [x for x in subs_sorted if date.fromisoformat(x["start"]) > today][:10]

    week_listings = [
        x for x in listings_sorted if week_start <= date.fromisoformat(x["listing_date"]) <= week_end
    ]
    upcoming_listings = [
        x for x in listings_sorted if date.fromisoformat(x["listing_date"]) >= today
    ][:10]

    ipo = {
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "today_subs": today_subs,
        "week_subs": week_subs,
        "upcoming_subs": upcoming_subs,
        "week_listings": week_listings,
        "upcoming_listings": upcoming_listings,
        "counts": {
            "subs_parsed": len(subs),
            "listings_parsed": len(listings),
            "today_subs": len(today_subs),
            "week_subs": len(week_subs),
            "week_listings": len(week_listings),
        },
    }
    return ipo, sources


def market_headline(us: list[dict], fx: dict | None, kospi: dict | None) -> list[str]:
    lines: list[str] = []
    if us:
        ups = [i["name"] for i in us if i["direction"] == "up"]
        downs = [i["name"] for i in us if i["direction"] == "down"]
        if len(ups) == len(us):
            lines.append("뉴욕 3대 지수 모두 상승 마감")
        elif len(downs) == len(us):
            lines.append("뉴욕 3대 지수 모두 하락 마감")
        elif ups or downs:
            lines.append("뉴욕증시 혼조 마감")
        else:
            lines.append("뉴욕증시 보합 마감")
        for i in us:
            pct = i.get("change_pct")
            if pct is not None:
                lines.append(f"{i['name']} {i['value']:,.2f} ({pct:+.2f}%)")
    if fx and fx.get("value") is not None:
        pct = fx.get("change_pct")
        lines.append(
            f"원/달러 {fx['value']:,.2f}원" + (f" ({pct:+.2f}%)" if pct is not None else "")
        )
    if kospi and kospi.get("value") is not None:
        pct = kospi.get("change_pct")
        lines.append(f"코스피 {kospi['value']:,.2f}" + (f" ({pct:+.2f}%)" if pct is not None else ""))
    return lines


def build_market() -> dict:
    now = datetime.now(KST)
    us, us_sources = build_us_indices()
    kospi, kospi_sources = build_kospi()
    fx, fx_sources = build_fx()
    ipo, ipo_sources = build_ipo()

    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "date_kst": now.date().isoformat(),
        "indices_us": us,
        "kospi": kospi,
        "fx": fx,
        "headline": market_headline(us, fx, kospi),
        "ipo": ipo,
        "sources": us_sources + kospi_sources + fx_sources + ipo_sources,
    }


# -----------------------------------------------------------------------------
# 3) 한국어 한 줄 요약 (번역)
# -----------------------------------------------------------------------------
TRANS_STATS = {"google": 0, "mymemory": 0, "skipped_ko": 0, "failed": 0}
_TR_CACHE: dict[str, str] = {}


def _translate_google(text: str) -> str:
    url = (
        "https://clients5.google.com/translate_a/t?client=dict-chrome-ex&sl=en&tl=ko&q="
        + urllib.parse.quote(text)
    )
    data = get_json(url, timeout=15, retries=0)
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, str):
            return first
        if isinstance(first, list) and first and isinstance(first[0], str):
            return first[0]
    raise RuntimeError(f"예상 밖 응답: {str(data)[:120]}")


def _translate_mymemory(text: str) -> str:
    url = (
        "https://api.mymemory.translated.net/get?q="
        + urllib.parse.quote(text)
        + "&langpair=en%7Cko"
    )
    data = get_json(url, timeout=20, retries=0)
    out = (data.get("responseData") or {}).get("translatedText") or ""
    if not out or "QUERY LENGTH LIMIT" in out.upper():
        raise RuntimeError("MyMemory 응답 없음")
    return html_mod.unescape(out)


def translate(text: str) -> str:
    """영어 문장을 한국어로. 이미 한국어면 그대로."""
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if not text:
        return ""
    if has_hangul(text):
        TRANS_STATS["skipped_ko"] += 1
        return text
    if text in _TR_CACHE:
        return _TR_CACHE[text]
    for provider, fn, key in (
        ("google", _translate_google, "google"),
        ("mymemory", _translate_mymemory, "mymemory"),
    ):
        try:
            out = fn(text[:480])
            if out:
                TRANS_STATS[key] += 1
                _TR_CACHE[text] = out.strip()
                time.sleep(0.15)
                return _TR_CACHE[text]
        except Exception as exc:  # noqa: BLE001
            STATS["errors"].append(f"translate/{provider}: {str(exc)[:120]}")
    TRANS_STATS["failed"] += 1
    return ""


# -----------------------------------------------------------------------------
# 4) 트렌드 출처
# -----------------------------------------------------------------------------
CATEGORY_RULES: list[tuple[str, list[str]]] = [
    ("AI", [r"\bai\b", r"\bllms?\b", r"\bgpt[-\s]?\d", r"\bgpt\b", r"\bagents?\b", r"\bmodels?\b",
            r"gemini", r"claude", r"deepseek", r"openai", r"anthropic", r"neural", r"diffusion",
            r"prompts?", r"\brag\b", r"transformer", r"inference", r"embeddings?", r"copilot",
            r"machine learning", r"vibe[- ]?cod"]),
    ("수익화·SaaS", [r"\bsaas\b", r"startups?", r"revenue", r"pricing", r"monetiz", r"stripe", r"billing",
                    r"subscriptions?", r"\bindie\b", r"launch(es|ed|ing)?\b", r"business", r"\bsales\b",
                    r"\bads?\b", r"marketing", r"fundrais", r"investors?", r"cap table", r"paywall",
                    r"creators?", r"customers?", r"mrr\b", r"\barr\b"]),
    ("생산성", [r"productivity", r"\bnotes?\b", r"\btasks?\b", r"calendar", r"meetings?", r"workflows?",
               r"\bdocs\b", r"emails?", r"automat", r"planners?", r"\btodos?\b", r"focus", r"reminders?",
               r"inbox", r"templates?"]),
    ("개발도구", [r"developers?", r"\bcli\b", r"\bsdks?\b", r"compilers?", r"frameworks?", r"librar(y|ies)",
                 r"kubernetes", r"docker", r"databases?", r"\brust\b", r"\bpython\b", r"typescript",
                 r"open[- ]source", r"github", r"\bapis?\b", r"terminal", r"debug", r"coding",
                 r"programming", r"self[- ]host", r"editor"]),
    ("앱·디자인", [r"\bapps?\b", r"\bios\b", r"android", r"\bmacs?\b", r"windows", r"design", r"\bui\b",
                  r"\bux\b", r"figma", r"desktop", r"mobile", r"screenshot", r"widgets?"]),
]


def categorize(text: str) -> str:
    low = (text or "").lower()
    best, best_score = "트렌드", 0
    for name, patterns in CATEGORY_RULES:
        score = sum(len(re.findall(p, low)) for p in patterns)
        if score > best_score:
            best, best_score = name, score
    return best


def looks_like_url(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if re.fullmatch(r"(https?://\S+\s*)+", t):
        return True
    if t.startswith(("http://", "https://", "www.")) and len(t.split()) <= 6:
        return True
    return False


PREFIX_RE = re.compile(r"^(Show HN|Ask HN|Tell HN|Launch HN|Show\s*HN)\s*[:\-]\s*", re.I)


def make_item(source: str, source_label: str, title: str, desc: str, url: str,
              published: str | None, metric: dict | None, rank_hint: float = 0.0,
              translate_title: bool = False, title_ko: str | None = None) -> dict:
    """한 항목을 대시보드용 dict 로 만든다. 요약은 원문 언어에 따라 번역한다."""
    title_clean = clean(title)
    desc_clean = "" if looks_like_url(desc) else clean(desc)

    if title_ko is None:
        if has_hangul(title_clean) or not translate_title:
            title_ko = title_clean
        else:
            title_ko = translate(title_clean) or title_clean

    if not desc_clean:
        summary_ko = ""
    elif has_hangul(desc_clean):
        summary_ko = desc_clean
    else:
        summary_ko = translate(desc_clean)

    return {
        "source": source,
        "source_label": source_label,
        "category": categorize(f"{title_clean} {desc_clean}"),
        "title": title_clean,
        "title_ko": title_ko,
        "summary_ko": shorten(summary_ko, 160),
        "summary_original": shorten(desc_clean, 220),
        "url": url,
        "published": published,
        "metric": metric,
        "heat": round(rank_hint, 2),
    }


def fetch_geeknews(limit: int = 8) -> list[dict]:
    xml = get_text("https://news.hada.io/rss/news")
    entries = re.findall(r"(?is)<entry>.*?</entry>", xml)
    items = []
    for entry in entries[: limit * 2]:
        title_m = re.search(r"(?s)<title>(.*?)</title>", entry)
        if not title_m:
            continue
        title = cdata(title_m.group(1))
        link_m = re.search(r"<link[^>]*href=['\"]([^'\"]+)['\"]", entry)
        link = html_mod.unescape(link_m.group(1)) if link_m else "https://news.hada.io"
        link = link.split("&utm_source=")[0]
        pub_m = re.search(r"<published>(.*?)</published>", entry)
        content_m = re.search(r"(?s)<content[^>]*>(.*?)</content>", entry)
        bullets: list[str] = []
        if content_m:
            cdata_m = re.search(r"(?s)<!\[CDATA\[(.*?)\]\]>", content_m.group(1))
            body = cdata_m.group(1) if cdata_m else content_m.group(1)
            bullets = [clean(b) for b in re.findall(r"(?is)<li>(.*?)</li>", body)]
            if not bullets:
                bullets = [clean(body)]
        summary = bullets[0] if bullets else ""
        items.append(
            make_item(
                "geeknews", "GeekNews", title, summary, link,
                pub_m.group(1) if pub_m else None,
                {"points": None, "comments": None},
                rank_hint=100 - len(items),
            )
        )
        if len(items) >= limit:
            break
    return items


def fetch_producthunt(limit: int = 8) -> list[dict]:
    xml = get_text("https://www.producthunt.com/feed")
    entries = re.findall(r"(?is)<entry>.*?</entry>", xml)
    parsed = []
    for entry in entries:
        title_m = re.search(r"(?s)<title>(.*?)</title>", entry)
        if not title_m:
            continue
        link_m = re.search(r"<link[^>]*rel=['\"]alternate['\"][^>]*href=['\"]([^'\"]+)['\"]", entry)
        pub_m = re.search(r"<published>(.*?)</published>", entry)
        upd_m = re.search(r"<updated>(.*?)</updated>", entry)
        content_m = re.search(r"(?s)<content[^>]*>(.*?)</content>", entry)
        desc = ""
        if content_m:
            raw = html_mod.unescape(content_m.group(1))
            paras = re.findall(r"(?is)<p>(.*?)</p>", raw)
            desc = clean(paras[0]) if paras else clean(raw)
            desc = re.sub(r"\s*(Discussion|Link)\s*\|.*$", "", desc).strip()
        parsed.append(
            {
                "title": clean(title_m.group(1)),
                "url": html_mod.unescape(link_m.group(1)) if link_m else "https://www.producthunt.com",
                "published": pub_m.group(1) if pub_m else None,
                "updated": upd_m.group(1) if upd_m else (pub_m.group(1) if pub_m else ""),
                "desc": desc,
            }
        )
    parsed.sort(key=lambda x: x["updated"] or "", reverse=True)
    items = []
    for row in parsed[:limit]:
        items.append(
            make_item(
                "producthunt", "Product Hunt", row["title"], row["desc"], row["url"],
                row["published"],
                {"points": None, "comments": None},
                rank_hint=90 - len(items),
            )
        )
    return items


HN_BOOST: list[tuple[str, int]] = [
    ("show hn", 90), ("launch hn", 90), ("saas", 70), ("startup", 60), ("indie", 60),
    ("side project", 70), ("productivity", 60), ("revenue", 60), ("pricing", 55), ("monetiz", 55),
    ("no-code", 50), ("automation", 45), ("launch", 45), ("open source", 35), ("open-source", 35),
    ("agent", 30), ("app", 25), ("tool", 25), ("product", 25), ("api", 20), ("ai", 20), ("llm", 20),
]
HN_DOWN: list[str] = ["zero-day", "lawsuit", "congress", "tariff", "election", "obituary",
                      "breach", "ransomware", "antitrust"]


def hn_score(title: str, points: int) -> tuple[float, int]:
    low = " " + title.lower() + " "
    boost = sum(w for word, w in HN_BOOST if word in low)
    penalty = sum(15 for word in HN_DOWN if word in low)
    engagement = min(points, 1500) / 20
    return boost + engagement - penalty, boost


def hn_title_ko(title: str) -> str:
    """'Show HN: Foo' → '[Show HN] 푸' 처럼 접두어는 남기고 본문만 번역.

    제품·모델 이름처럼 짧은 고유명사는 번역하면 뜻이 달라지므로 원문을 그대로 둔다.
    """
    m = PREFIX_RE.match(title)
    prefix = ""
    body = title
    if m:
        prefix = f"[{m.group(1)}] "
        body = title[m.end():]
    if len(body.split()) < 4 or not re.search(r"[a-z]{3,}", body.lower()):
        return prefix + body if prefix else title
    ko = translate(body)
    if not ko:
        return title
    return prefix + ko


def fetch_hackernews(limit: int = 6) -> list[dict]:
    since = int(time.time()) - 72 * 3600
    url = (
        "https://hn.algolia.com/api/v1/search?tags=story&hitsPerPage=50"
        f"&numericFilters=points%3E80,created_at_i%3E{since}"
    )
    data = get_json(url)
    rows = []
    for hit in data.get("hits", []):
        title = hit.get("title") or ""
        if not title or title.lower().startswith("show hn"):
            continue
        points = hit.get("points") or 0
        score, boost = hn_score(title, points)
        rows.append((score, boost, points, hit))
    rows.sort(key=lambda x: x[0], reverse=True)
    items = []
    for score, boost, points, hit in rows[:limit]:
        link = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
        items.append(
            make_item(
                "hackernews", "Hacker News", hit["title"],
                hit.get("story_text") or "",
                link, hit.get("created_at"),
                {"points": points, "comments": hit.get("num_comments"),
                 "discussion": f"https://news.ycombinator.com/item?id={hit.get('objectID')}"},
                rank_hint=score, title_ko=hn_title_ko(hit["title"]),
            )
        )
    return items


def fetch_showhn(limit: int = 4) -> list[dict]:
    since = int(time.time()) - 48 * 3600
    url = (
        "https://hn.algolia.com/api/v1/search?tags=show_hn&hitsPerPage=30"
        f"&numericFilters=points%3E8,created_at_i%3E{since}"
    )
    data = get_json(url)
    hits = [h for h in data.get("hits", []) if h.get("title")]
    hits.sort(key=lambda h: (h.get("points") or 0), reverse=True)
    items = []
    for hit in hits[:limit]:
        link = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
        items.append(
            make_item(
                "showhn", "Show HN", hit["title"],
                hit.get("story_text") or "",
                link, hit.get("created_at"),
                {"points": hit.get("points") or 0, "comments": hit.get("num_comments"),
                 "discussion": f"https://news.ycombinator.com/item?id={hit.get('objectID')}"},
                rank_hint=85 - len(items) * 3, title_ko=hn_title_ko(hit["title"]),
            )
        )
    return items


def fetch_github_trending(limit: int = 8) -> list[dict]:
    page = get_text(
        "https://github.com/trending?since=daily",
        headers={"Accept": "text/html,application/xhtml+xml"},
    )
    articles = re.findall(r'(?is)<article class="Box-row[^"]*">.*?</article>', page)
    items = []
    for art in articles:
        repo_m = re.search(r'<h2[^>]*>.*?href="/([^"/]+/[^"/?]+)"', art, re.S)
        if not repo_m:
            continue
        repo = html_mod.unescape(repo_m.group(1))
        desc_m = re.search(r'(?is)<p[^>]*class="[^"]*color-fg-muted[^"]*"[^>]*>(.*?)</p>', art)
        desc = clean(desc_m.group(1)) if desc_m else ""
        lang_m = re.search(r'(?is)itemprop="programmingLanguage">([^<]+)<', art)
        stars_today_m = re.search(r"([\d,]+)\s+stars?\s+today", art)
        stars_m = re.search(r'href="/[^"]+/stargazers"[^>]*>\s*(?:<[^>]+>\s*)*([\d,]+)', art)
        items.append(
            make_item(
                "github", "GitHub Trending", repo, desc, f"https://github.com/{repo}",
                datetime.now(KST).date().isoformat(),
                {
                    "points": int(num(stars_today_m.group(1)) or 0) if stars_today_m else None,
                    "stars": int(num(stars_m.group(1)) or 0) if stars_m else None,
                    "language": clean(lang_m.group(1)) if lang_m else None,
                },
                rank_hint=95 - len(items) * 3, title_ko=repo,
            )
        )
        if len(items) >= limit:
            break
    return items


def metric_label(item: dict) -> str:
    m = item.get("metric") or {}
    src = item["source"]
    if src == "github":
        parts = []
        if m.get("points"):
            parts.append(f"오늘 +{m['points']:,}★")
        if m.get("stars"):
            parts.append(f"누적 {m['stars']:,}★")
        if m.get("language"):
            parts.append(m["language"])
        return " · ".join(parts)
    if src == "hackernews":
        return f"HN {m.get('points')}점 · 댓글 {m.get('comments') or 0}"
    if src == "producthunt":
        return "Product Hunt 신규 출시"
    if src == "geeknews":
        return "GeekNews 인기글"
    if src == "showhn":
        return f"Show HN · {m.get('points') or 0}점 · 댓글 {m.get('comments') or 0}"
    return ""


def build_trends() -> dict:
    now = datetime.now(KST)
    items: list[dict] = []
    sources: list[dict] = []

    for name, label, url, fn in (
        ("geeknews", "GeekNews", "https://news.hada.io", fetch_geeknews),
        ("hackernews", "Hacker News", "https://news.ycombinator.com", fetch_hackernews),
        ("producthunt", "Product Hunt", "https://www.producthunt.com", fetch_producthunt),
        ("github", "GitHub Trending", "https://github.com/trending?since=daily", fetch_github_trending),
        ("showhn", "Show HN", "https://news.ycombinator.com/show", fetch_showhn),
    ):
        try:
            got = fn()
            for it in got:
                it["metric_label"] = metric_label(it)
            items.extend(got)
            sources.append({"name": label, "url": url, "status": "ok", "count": len(got)})
        except Exception as exc:  # noqa: BLE001
            STATS["errors"].append(f"trends {name}: {exc}")
            sources.append({"name": label, "url": url, "status": "fail", "count": 0, "detail": str(exc)[:200]})

    # 출처가 골고루 섞이도록 라운드로빈으로 정렬
    by_source: dict[str, list[dict]] = {}
    for it in items:
        by_source.setdefault(it["source"], []).append(it)
    ordered: list[dict] = []
    idx = 0
    while any(len(v) > idx for v in by_source.values()):
        for src in ("geeknews", "hackernews", "producthunt", "github", "showhn"):
            seq = by_source.get(src, [])
            if idx < len(seq):
                ordered.append(seq[idx])
        idx += 1
    for i, it in enumerate(ordered):
        it["rank"] = i + 1

    categories: dict[str, int] = {}
    for it in ordered:
        categories[it["category"]] = categories.get(it["category"], 0) + 1

    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "date_kst": now.date().isoformat(),
        "items": ordered,
        "categories": categories,
        "sources": sources,
        "translation": dict(TRANS_STATS),
    }


# -----------------------------------------------------------------------------
# main
# -----------------------------------------------------------------------------
def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def main() -> int:
    started = datetime.now(KST)
    DATA.mkdir(parents=True, exist_ok=True)

    print(f"[morning-radar] 수집 시작 {started.isoformat(timespec='seconds')} (KST)")

    ok = True

    try:
        market = build_market()
        market["stats"] = {"errors": STATS["errors"][:20], "requests": STATS["requests"]}
        write_json(DATA / "market.json", market)
        print(
            "[market] 지수 "
            + ", ".join(f"{i['name']} {i['value']}" for i in market["indices_us"])
            + (f" | 코스피 {market['kospi']['value']}" if market.get("kospi") else "")
            + (f" | 원/달러 {market['fx']['value']}" if market.get("fx") else "")
        )
        print(
            "[market] 공모주 청약 파싱 "
            f"{market['ipo']['counts']['subs_parsed']}건 / 이번주 청약 {market['ipo']['counts']['week_subs']}건 "
            f"/ 이번주 상장 {market['ipo']['counts']['week_listings']}건"
        )
        if not market["indices_us"] and not market.get("fx"):
            ok = False
    except Exception as exc:  # noqa: BLE001
        ok = False
        print(f"[market] 실패: {exc}", file=sys.stderr)

    try:
        trends = build_trends()
        trends["stats"] = {"errors": STATS["errors"][:40], "requests": STATS["requests"]}
        write_json(DATA / "trends.json", trends)
        print(f"[trends] 수집 {len(trends['items'])}건 · 번역 {trends['translation']}")
        if not trends["items"]:
            ok = False
    except Exception as exc:  # noqa: BLE001
        ok = False
        print(f"[trends] 실패: {exc}", file=sys.stderr)

    elapsed = (datetime.now(KST) - started).total_seconds()
    print(f"[morning-radar] 완료 {elapsed:.1f}초 · 요청 {STATS['requests']}회 · 오류 {len(STATS['errors'])}건")
    for err in STATS["errors"][:10]:
        print(f"  - {err}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
