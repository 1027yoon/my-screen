"""코스피 시가총액 상위 200 종목 조건 검색 — 데이터 수집과 계산.

실행:  .venv\\Scripts\\python build.py            (저장된 파일이 있으면 그것부터 사용)
       .venv\\Scripts\\python build.py --refresh  (모든 데이터를 새로 받음)

결과: data/ 폴더에 원본 파일, screen-data.js 에 화면용 결과.
"""
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests
from bs4 import BeautifulSoup
import FinanceDataReader as fdr

ROOT = Path(__file__).parent
DATA = ROOT / "data"
PRICES = DATA / "prices"
RS_BASE = "https://dalinaum.github.io"
RS_INDEX = RS_BASE + "/rs/"
TOP_N = 200
REFRESH = "--refresh" in sys.argv

SRC_FDR_LIST = "FinanceDataReader StockListing('KOSPI')"
SRC_FDR_PRICE = "FinanceDataReader DataReader"
SRC_RS = "달리나음 RS (dalinaum.github.io/rs)"


def last_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def num(s: str) -> float:
    return float(re.sub(r"[^0-9.\-]", "", s))


# ---------- 1. RS 점수 (공개된 표만 읽음) ----------
def load_rs(expected: date):
    cached = sorted(DATA.glob("rs_kospi_*.csv"))
    exp_file = DATA / f"rs_kospi_{expected.isoformat()}.csv"
    if exp_file.exists() and not REFRESH:
        meta = json.loads((DATA / "rs_meta.json").read_text(encoding="utf-8"))
        return pd.read_csv(exp_file, dtype={"Code": str}), meta

    html = requests.get(RS_INDEX, timeout=30).text
    links = re.findall(r'href="(/rs/rs/(\d{4})/(\d{2})/(\d{2})/kospi-rs\.html)"', html)
    if not links:
        if cached:  # 사이트를 못 읽으면 저장된 가장 최근 파일 사용
            meta = json.loads((DATA / "rs_meta.json").read_text(encoding="utf-8"))
            return pd.read_csv(cached[-1], dtype={"Code": str}), meta
        raise RuntimeError("RS 사이트에서 코스피 상대강도 글을 찾지 못했습니다.")
    path, y, m, d = max(links, key=lambda x: x[1:])
    rs_date = date(int(y), int(m), int(d))
    url = RS_BASE + path
    soup = BeautifulSoup(requests.get(url, timeout=60).text, "html.parser")
    table = soup.find("table")
    heads = [th.get_text(strip=True) for th in table.find_all("th")]
    assert heads[:6] == ["종목코드", "이름", "1년 전", "종가", "1년 수익률", "상대강도"], heads
    rows = []
    for tr in table.find("tbody").find_all("tr"):
        c = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        rows.append({"Code": c[0], "Name": c[1], "RSClose": num(c[3]),
                     "Return1Y": c[4], "RS": int(num(c[5].split()[0]))})
    df = pd.DataFrame(rows)
    out = DATA / f"rs_kospi_{rs_date.isoformat()}.csv"
    df.to_csv(out, index=False, encoding="utf-8-sig")
    meta = {"date": rs_date.isoformat(), "url": url, "fetched": datetime.now().isoformat(timespec="seconds")}
    (DATA / "rs_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return df, meta


# ---------- 2. 상장회사 목록 (주식 수) ----------
def load_listing():
    f = DATA / "listing_kospi.csv"
    mf = DATA / "listing_meta.json"
    if f.exists() and not REFRESH:
        return pd.read_csv(f, dtype={"Code": str}), json.loads(mf.read_text(encoding="utf-8"))
    df = fdr.StockListing("KOSPI")
    df.to_csv(f, index=False, encoding="utf-8-sig")
    meta = {"fetched": datetime.now().isoformat(timespec="seconds")}
    mf.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return df, meta


# ---------- 3. 일별 주가 (파일 우선, 모자라면 이어 받기) ----------
def load_prices(code: str, start: date, end: date) -> pd.DataFrame:
    f = PRICES / f"{code}.csv"
    old = None
    if f.exists() and not REFRESH:
        old = pd.read_csv(f, parse_dates=["Date"], index_col="Date")
        if len(old) and old.index.min().date() <= start + timedelta(days=7) and old.index.max().date() >= end:
            return old
    fetch_from = start if old is None or not len(old) or old.index.min().date() > start + timedelta(days=7) \
        else old.index.max().date() - timedelta(days=5)
    new = fdr.DataReader(code, fetch_from.isoformat(), end.isoformat())
    new.index.name = "Date"
    df = new if old is None or fetch_from == start else pd.concat([old[old.index < new.index.min()], new])
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df.to_csv(f, encoding="utf-8-sig")
    return df


def main():
    DATA.mkdir(exist_ok=True)
    PRICES.mkdir(exist_ok=True)
    expected = last_weekday(date.today())

    rs, rs_meta = load_rs(expected)
    base = date.fromisoformat(rs_meta["date"])  # 기준일 = RS 표의 날짜(마지막 거래일)
    listing, list_meta = load_listing()

    # 시가총액 = 주식 수(StockListing.Stocks) × RS 표 종가
    m = listing[["Code", "Name", "Stocks"]].merge(rs[["Code", "RSClose", "RS", "Return1Y"]], on="Code", how="left")
    m["CapSource"] = "RS"
    missing = m[m["RSClose"].isna()]
    # RS 표에 없는 종목(상장 1년 미만 등)은 FDR 종가로 대신 계산해 순위에 넣음
    fill = {}
    for _, r in missing.iterrows():
        try:
            p = load_prices(r.Code, base - timedelta(days=400), base)
        except Exception as e:  # 받을 수 없는 종목은 순위에서 빠짐
            print("가격을 받지 못함:", r.Code, r.Name, e)
            continue
        p = p[p.index.date <= base]
        if len(p) and p.index[-1].date() == base:
            fill[r.Code] = float(p["Close"].iloc[-1])
    for code, c in fill.items():
        m.loc[m.Code == code, ["RSClose", "CapSource"]] = [c, "FDR"]
    m["Marcap"] = m["Stocks"] * m["RSClose"]
    top = m.dropna(subset=["Marcap"]).nlargest(TOP_N, "Marcap").reset_index(drop=True)
    top["Rank"] = top.index + 1

    start = base - timedelta(days=400)
    with ThreadPoolExecutor(8) as ex:
        prices = dict(zip(top.Code, ex.map(lambda c: load_prices(c, start, base), top.Code)))

    one_year_ago = base - timedelta(days=365)
    stocks = []
    for _, r in top.iterrows():
        p = prices[r.Code]
        p = p[p.index.date <= base]
        last_day = p.index[-1].date()
        close = float(p["Close"].iloc[-1])
        win = p[p.index.date > one_year_ago]
        hi_idx = win["High"].idxmax()
        high52 = float(win["High"].max())
        sma20 = float(p["Close"].iloc[-20:].mean()) if len(p) >= 20 else None
        rs_score = None if pd.isna(r.RS) else int(r.RS)
        from_high = (close / high52 - 1) * 100
        vs_sma = (close / sma20 - 1) * 100 if sma20 else None
        c1 = from_high >= -10
        c2 = vs_sma is not None and vs_sma > 0
        c3 = rs_score is not None and rs_score >= 80
        short = [max(0.0, -10 - from_high),
                 max(0.0, -vs_sma) if vs_sma is not None else 100.0,
                 max(0, 80 - rs_score) if rs_score is not None else 100.0]
        stocks.append({
            "code": r.Code, "name": r.Name, "rank": int(r.Rank),
            "marcap": float(r.Marcap), "stocks": int(r.Stocks), "capClose": float(r.RSClose),
            "capSource": r.CapSource,
            "close": close, "closeDate": last_day.isoformat(),
            "high52": high52, "high52Date": hi_idx.date().isoformat(),
            "high52From": win.index[0].date().isoformat(),
            "fromHigh": round(from_high, 2),
            "sma20": round(sma20, 1) if sma20 else None,
            "sma20From": p.index[-20].date().isoformat() if len(p) >= 20 else None,
            "vsSma": round(vs_sma, 2) if vs_sma is not None else None,
            "rs": rs_score, "return1y": None if pd.isna(r.Return1Y) else r.Return1Y,
            "checks": {"high": bool(c1), "sma": bool(c2), "rs": bool(c3)},
            "failed": int(3 - c1 - c2 - c3),
            "shortfall": round(sum(short), 2),
            "stale": last_day != base,
        })

    out = {
        "baseDate": base.isoformat(),
        "built": datetime.now().isoformat(timespec="seconds"),
        "sources": {
            "rs": {"name": SRC_RS, "url": rs_meta["url"], "date": rs_meta["date"]},
            "listing": {"name": SRC_FDR_LIST, "fetched": list_meta["fetched"]},
            "price": {"name": SRC_FDR_PRICE},
        },
        "universe": len(stocks),
        "stocks": stocks,
    }
    (ROOT / "screen-data.js").write_text(
        "window.SCREEN = " + json.dumps(out, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")
    hits = [s for s in stocks if s["failed"] == 0]
    print(f"기준일 {base}, 대상 {len(stocks)}종목, 조건 충족 {len(hits)}종목, RS 대신 FDR 종가 {len(fill)}종목")
    stale = [s["name"] for s in stocks if s["stale"]]
    if stale:
        print("기준일 종가가 없는 종목:", stale)


if __name__ == "__main__":
    main()
