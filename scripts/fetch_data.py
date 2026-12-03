#!/usr/bin/env python3
"""아침 브리핑 데이터 수집기.

API 키 없이 다음 소스를 쓴다.
  - Yahoo Finance chart API (지수 종가/등락률)
  - Google News RSS (한국어 헤드라인)
  - YouTube 채널 RSS (최신 영상)

결과는 저장소 루트의 data.json 으로 쓴다. 일부 소스가 실패하면
기존 data.json 의 해당 구역을 그대로 살려 둔다.
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data.json")

INDEXES = [
    ("^GSPC", "S&P 500", "S&P500"),
    ("^IXIC", "나스닥", "나스닥"),
    ("^DJI", "다우존스", "다우"),
]

# 한국어 채널을 먼저, 그다음 미국 채널.
CHANNELS = [
    ("UChlv4GSd7OQl3js-jkLOnFA", "삼프로TV", 2),
    ("UCsJ6RuBiTVWRX156FVbeaGg", "슈카월드", 2),
    ("UCIALMKvObZNtJ6AmdCLP7Lg", "Bloomberg Television", 0),
    ("UCEAZeUIeJs0IjQiqTCdVSIg", "Yahoo Finance", 0),
]

GOOD_SOURCES = ("연합뉴스", "연합인포맥스", "뉴스1", "한국경제", "매일경제", "서울경제",
                "머니투데이", "이데일리", "헤럴드경제", "아시아경제", "파이낸셜뉴스",
                "조선비즈", "SBS", "KBS", "MBC", "YTN", "CNBC", "Reuters", "Bloomberg")

NEWS_KEYWORDS = ("미국", "뉴욕", "나스닥", "S&P", "다우", "월가", "연준", "금리", "FOMC",
                 "인플레", "고용", "실적", "반도체", "엔비디아", "테슬라", "애플",
                 "마이크론", "AI", "관세", "환율", "국채")

VIDEO_KEYWORDS = ("미국", "나스닥", "뉴욕", "마감", "시황", "증시", "S&P", "다우",
                  "연준", "금리", "반도체", "엔비디아", "테슬라", "월가", "FOMC",
                  "stock", "market", "fed", "nasdaq", "wall street", "close")


def http_get(url, timeout=25):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def load_previous():
    try:
        with open(OUT, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


# ---------------------------------------------------------------- 지수
def fetch_indexes():
    out = []
    meta_date = None
    for symbol, name, short in INDEXES:
        q = urllib.parse.quote(symbol, safe="")
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{q}"
               "?range=1mo&interval=1d")
        data = json.loads(http_get(url).decode("utf-8"))
        res = data["chart"]["result"][0]
        ts = res["timestamp"]
        closes = res["indicators"]["quote"][0]["close"]
        pairs = [(t, c) for t, c in zip(ts, closes) if c is not None]
        if len(pairs) < 2:
            raise ValueError(f"{symbol}: 거래일 데이터 부족")
        (t_last, c_last), (_, c_prev) = pairs[-1], pairs[-2]
        meta = res["meta"]
        offset = meta.get("gmtoffset", -5 * 3600)
        tz = timezone(timedelta(seconds=offset))
        d_bar = datetime.fromtimestamp(t_last, tz)

        # 일봉이 아직 안 들어왔으면(장 직후) meta의 장마감 값으로 보정한다.
        mkt_time = meta.get("regularMarketTime")
        d_meta = datetime.fromtimestamp(mkt_time, tz) if mkt_time else None
        if (d_meta and d_meta.date() > d_bar.date()
                and d_meta.weekday() < 5 and d_meta.hour >= 16
                and meta.get("regularMarketPrice")):
            c_last = meta["regularMarketPrice"]
            c_prev = c_last - (meta.get("fulldayChange")
                               if meta.get("fulldayChange") is not None
                               else meta.get("regularMarketChange", 0.0))
            d_bar = d_meta
        change = c_last - c_prev
        pct = change / c_prev * 100 if c_prev else 0.0
        meta_date = d_bar
        out.append({
            "symbol": symbol,
            "name": name,
            "short": short,
            "close": round(c_last, 2),
            "prev": round(c_prev, 2),
            "change": round(change, 2),
            "pct": round(pct, 2),
            "date": d_bar.strftime("%Y-%m-%d"),
        })
    label = ""
    if meta_date:
        weekday = "월화수목금토일"[meta_date.weekday()]
        label = f"{meta_date.month}월 {meta_date.day}일({weekday}) 뉴욕장 마감"
    ups = sum(1 for i in out if i["pct"] > 0)
    downs = sum(1 for i in out if i["pct"] < 0)
    if ups == 3:
        summary = "세 지수 모두 올랐습니다"
    elif downs == 3:
        summary = "세 지수 모두 내렸습니다"
    elif ups and downs:
        summary = "지수별로 엇갈렸습니다"
    else:
        summary = "큰 변동 없이 마감했습니다"
    return {"market_date": meta_date.strftime("%Y-%m-%d") if meta_date else "",
            "market_label": label,
            "indexes": out,
            "summary": summary}


# ---------------------------------------------------------------- 뉴스
def fetch_news():
    queries = ["미국 증시 마감", "뉴욕증시"]
    items = {}
    for q in queries:
        url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(q) +
               "&hl=ko&gl=KR&ceid=KR:ko")
        raw = http_get(url)
        root = ET.fromstring(raw)
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            src_el = item.find("source")
            source = (src_el.text or "").strip() if src_el is not None else ""
            if not title or not link:
                continue
            # "제목 - 출처" 꼬리 제거
            if source and title.endswith(" - " + source):
                title = title[: -(len(source) + 3)].strip()
            else:
                title = re.sub(r"\s+-\s+[^-]{2,20}$", "", title).strip()
            try:
                dt = datetime.strptime(pub, "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=timezone.utc)
            except Exception:
                dt = datetime.now(timezone.utc)
            key = re.sub(r"[\s\W]+", "", title)[:40]
            score = 0
            if source in GOOD_SOURCES or any(g in source for g in GOOD_SOURCES):
                score += 3
            score += sum(1 for k in NEWS_KEYWORDS if k.lower() in title.lower())
            prev = items.get(key)
            if prev is None or score > prev["score"]:
                items[key] = {"title": title, "source": source, "url": link,
                              "published": dt.isoformat(), "score": score,
                              "_dt": dt}
    now = datetime.now(timezone.utc)
    fresh = [v for v in items.values() if (now - v["_dt"]) < timedelta(hours=36)]
    if len(fresh) < 3:
        fresh = list(items.values())
    fresh.sort(key=lambda v: (-v["score"], -v["_dt"].timestamp()))
    picked = fresh[:4]
    # 너무 비슷한 제목은 걸러 낸다
    result = []
    for p in picked:
        if any(p["title"][:12] == r["title"][:12] for r in result):
            continue
        result.append({k: p[k] for k in ("title", "source", "url", "published")})
        if len(result) == 3:
            break
    return result


# ---------------------------------------------------------------- 영상
def fetch_videos():
    now = datetime.now(timezone.utc)
    cands = []
    for cid, cname, korean in CHANNELS:
        try:
            raw = http_get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}")
        except Exception as e:
            print(f"  ! youtube {cname}: {e}", file=sys.stderr)
            continue
        root = ET.fromstring(raw)
        ns = {"a": "http://www.w3.org/2005/Atom",
              "yt": "http://www.youtube.com/xml/schemas/2015",
              "media": "http://search.yahoo.com/mrss/"}
        for entry in root.findall("a:entry", ns):
            vid = entry.findtext("yt:videoId", namespaces=ns)
            title = (entry.findtext("a:title", namespaces=ns) or "").strip()
            pub = entry.findtext("a:published", namespaces=ns) or ""
            try:
                dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
            except Exception:
                continue
            if now - dt > timedelta(hours=30) or dt > now + timedelta(hours=2):
                continue
            hits = sum(1 for k in VIDEO_KEYWORDS if k.lower() in title.lower())
            score = korean * 3 + hits
            age_h = (now - dt).total_seconds() / 3600
            score -= min(age_h / 12, 1.5)
            # 생방송·라이브는 아침 브리핑용으로 덜 적합하다
            if re.search(r"live|생방송|🔴|라이브", title, re.I):
                score -= 2.5
            cands.append({"id": vid, "title": title, "channel": cname,
                          "url": f"https://www.youtube.com/watch?v={vid}",
                          "thumb": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
                          "published": dt.isoformat(), "score": score, "hits": hits})
    # 시장과 무관한 영상(키워드 0개)은 뺀다.
    relevant = [c for c in cands if c["hits"] > 0]
    cands = relevant if len(relevant) >= 2 else cands
    cands.sort(key=lambda v: -v["score"])
    out = []
    for c in cands:
        if any(c["channel"] == o["channel"] for o in out):
            continue
        out.append({k: c[k] for k in ("id", "title", "channel", "url", "thumb", "published")})
        if len(out) == 2:
            break
    if len(out) < 2:  # 채널 중복 제한을 풀고 채운다
        for c in cands:
            if c["id"] in [o["id"] for o in out]:
                continue
            out.append({k: c[k] for k in ("id", "title", "channel", "url", "thumb", "published")})
            if len(out) == 2:
                break
    return out


def main():
    prev = load_previous()
    data = {
        "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
        "market_date": prev.get("market_date", ""),
        "market_label": prev.get("market_label", ""),
        "summary": prev.get("summary", ""),
        "indexes": prev.get("indexes", []),
        "news": prev.get("news", []),
        "videos": prev.get("videos", []),
        "sources": {},
    }
    try:
        data.update(fetch_indexes())
        data["sources"]["indexes"] = "ok: Yahoo Finance chart API"
    except Exception as e:
        print(f"지수 수집 실패: {e}", file=sys.stderr)
        data["sources"]["indexes"] = f"failed: {e}"
    try:
        news = fetch_news()
        if news:
            data["news"] = news
            data["sources"]["news"] = "ok: Google News RSS"
        else:
            data["sources"]["news"] = "empty: Google News RSS"
    except Exception as e:
        print(f"뉴스 수집 실패: {e}", file=sys.stderr)
        data["sources"]["news"] = f"failed: {e}"
    try:
        vids = fetch_videos()
        if vids:
            data["videos"] = vids
            data["sources"]["videos"] = "ok: YouTube channel RSS"
        else:
            data["sources"]["videos"] = "empty: YouTube channel RSS"
    except Exception as e:
        print(f"영상 수집 실패: {e}", file=sys.stderr)
        data["sources"]["videos"] = f"failed: {e}"

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(json.dumps({"generated_at": data["generated_at"],
                      "market_label": data["market_label"],
                      "indexes": len(data["indexes"]),
                      "news": len(data["news"]),
                      "videos": len(data["videos"]),
                      "sources": data["sources"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
