"""내 조건으로 지난 5년 동안 샀다면? — Backtesting.py 백테스트.

사는 규칙 (그날 종가까지 알 수 있는 정보만 사용, 다음 거래일 시가에 매수)
  ① 종가가 최근 1년(365일, 그날 포함) 장중 최고가의 90% 이상
  ② 종가 > 최근 20거래일 종가 평균
  ③ 그날의 RS 점수 >= 80
파는 규칙
  산 값보다 +24% → 익절, -8% → 손절(산 다음 날부터 장중에 걸림). 기간 제한 없음(HOLD=None). 시험 마지막 날까지 들고 있으면 그날 종가로 정산
비용: 사고팔 때마다 0.25%

RS 점수: 그날까지의 종가로 2×(3개월 수익) + 6개월 + 9개월 + 12개월 수익 점수를 만들고,
그날 1년 이상 이력이 있는 코스피 종목 전체 안에서 백분위로 1~99점을 매긴다.

실행: .venv\\Scripts\\python backtest.py   (fetch_history.py 로 과거 주가를 먼저 받아 둘 것)
"""
import json
import warnings
from datetime import date, datetime

import numpy as np
import pandas as pd
from backtesting import Backtest, Strategy

from build import DATA, PRICES, ROOT, load_listing

warnings.filterwarnings("ignore")

START = pd.Timestamp("2021-12-13")   # 5년 시험 시작 (2026-12-11 기준 5년 전 첫 거래일)
END = pd.Timestamp("2026-12-11")
COST = 0.0025
TP, SL, HOLD = 0.24, 0.08, None   # HOLD에 숫자를 넣으면 그 거래일째 시가에 매도
OUT = DATA / "bt"


def load_all():
    listing, _ = load_listing()
    px = {}
    for code in listing["Code"]:
        f = PRICES / f"{code}.csv"
        if f.exists():
            p = pd.read_csv(f, parse_dates=["Date"], index_col="Date")
            p = p[(p.index <= END) & (p["Close"] > 0)]
            # 매매정지일은 FDR에 시가·고가·저가가 0으로 들어 있음 → 거래가 없었던 날이므로 뺀다
            p = p[(p[["Open", "High", "Low"]] > 0).all(axis=1)]
            if len(p):
                px[code] = p
    return listing, px


def rs_scores(px):
    """날짜 × 종목 RS 점수(1~99). 각 날짜는 그날까지의 종가만 씀."""
    raw = {}
    for code, p in px.items():
        c = p["Close"]
        s = 2 * c / c.shift(63) + c / c.shift(126) + c / c.shift(189) + c / c.shift(252)
        raw[code] = s
    wide = pd.DataFrame(raw)
    pct = wide.rank(axis=1, pct=True)          # 그날 점수가 있는 종목끼리만 순위
    return (pct * 98 + 1).round()


def signals(p, rs, hi=0.10, sma_n=20, rs_min=80):
    """hi: 52주 최고가에서 허용하는 거리, sma_n: 평균 낼 거래일 수, rs_min: RS 최소 점수."""
    c = p["Close"]
    high52 = p["High"].rolling("365D").max()
    sma = c.rolling(sma_n).mean()
    ok_hist = p.index >= (p.index[0] + pd.Timedelta(days=365))   # 1년치 이력이 쌓인 뒤부터만
    sig = pd.DataFrame({
        "c1": c >= (1 - hi) * high52,
        "c2": c > sma,
        "c3": rs.reindex(p.index) >= rs_min,
    })
    sig["all"] = sig.all(axis=1) & ok_hist
    return sig


class MyRule(Strategy):
    def init(self):
        pass

    def next(self):
        i = len(self.data) - 1
        for t in self.trades:
            if t.sl is None:                         # 체결가를 안 다음 날부터 손절·익절 걸기
                t.sl = t.entry_price * (1 - SL)
                t.tp = t.entry_price * (1 + TP)
            if HOLD and i - t.entry_bar >= HOLD - 1:  # HOLD 거래일째 시가에 매도
                t.close()
        if not self.position and not self.orders and self.data.Signal[-1]:
            self.buy()


def run_one(code, p, sig, start=START, end=END):
    d = p.loc[(p.index >= start) & (p.index <= end), ["Open", "High", "Low", "Close", "Volume"]].copy()
    if len(d) < 30:
        return None, None
    d["Signal"] = sig["all"].reindex(d.index).fillna(False).astype(int)
    bt = Backtest(d, MyRule, cash=1e13, commission=COST, finalize_trades=True)
    st = bt.run()
    tr = st["_trades"]
    eq = st["_equity_curve"]["Equity"] / 1e13
    trades = []
    last = len(d) - 1
    for _, t in tr.iterrows():
        net = (t.ExitPrice * (1 - COST)) / (t.EntryPrice * (1 + COST)) - 1
        if t.ExitBar == last and t.ExitPrice < t.EntryPrice * (1 + TP) and t.ExitPrice > t.EntryPrice * (1 - SL):
            why = "시험 끝"
        elif t.ExitPrice >= t.EntryPrice * (1 + TP) - 1e-9:
            why = "익절"
        elif t.ExitPrice <= t.EntryPrice * (1 - SL) + 1e-9:
            why = "손절"
        else:
            why = f"{HOLD}일"
        trades.append({
            "in": t.EntryTime.date().isoformat(), "inPx": round(float(t.EntryPrice), 2),
            "out": t.ExitTime.date().isoformat(), "outPx": round(float(t.ExitPrice), 2),
            "days": int(t.ExitBar - t.EntryBar), "ret": round(net * 100, 2), "why": why,
        })
    return trades, eq


def max_dd(s):
    return float((s / s.cummax() - 1).min() * 100)


def cagr(s):
    yrs = (s.index[-1] - s.index[0]).days / 365.25
    return float(((s.iloc[-1] / s.iloc[0]) ** (1 / yrs) - 1) * 100)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    listing, px = load_all()
    rs = rs_scores(px)

    # 검증: 마지막 날 내 RS와 달리나음 RS 비교
    site = pd.read_csv(sorted(DATA.glob("rs_kospi_*.csv"))[-1], dtype={"Code": str}).set_index("Code")["RS"]
    mine = rs.loc[END].dropna()
    common = site.index.intersection(mine.index)
    rs_check = {
        "n": int(len(common)),
        "corr": round(float(np.corrcoef(site[common], mine[common])[0, 1]), 3),
        "meanAbsDiff": round(float((site[common] - mine[common]).abs().mean()), 1),
    }

    scr = json.loads((ROOT / "screen-data.js").read_text(encoding="utf-8").split("=", 1)[1].strip().rstrip(";"))
    universe = [(s["code"], s["name"], s["rank"]) for s in scr["stocks"]]

    kospi = pd.read_csv(DATA / "kospi_index.csv", parse_dates=["Date"], index_col="Date")["Close"]
    kospi = kospi[(kospi.index >= START) & (kospi.index <= END)]
    cal = kospi.index

    per_stock, curves, all_trades, bh = [], {}, [], {}
    glitches = []
    for code, name, rank in universe:
        p = px.get(code)
        if p is None:
            continue
        jumps = p["Close"].pct_change().abs()
        bad = jumps[jumps > 0.31]
        if len(bad):
            glitches.append({"code": code, "name": name, "dates": [d.date().isoformat() for d in bad.index[:3]]})
        sig = signals(p, rs[code] if code in rs else pd.Series(dtype=float))
        trades, eq = run_one(code, p, sig)
        if trades is None:
            continue
        curves[code] = eq.reindex(cal).ffill().fillna(1.0)
        c = p["Close"].reindex(cal).ffill()
        bh[code] = (c / c.dropna().iloc[0]).fillna(1.0)
        for t in trades:
            all_trades.append({**t, "code": code, "name": name})
        n = len(trades)
        sret = float((eq.iloc[-1] - 1) * 100)
        per_stock.append({"code": code, "name": name, "rank": rank, "trades": n,
                          "wins": sum(t["ret"] > 0 for t in trades), "ret": round(sret, 2)})
        d = p.loc[(p.index >= START) & (p.index <= END)]
        (OUT / f"{code}.json").write_text(json.dumps({
            "code": code, "name": name,
            "bars": [[i.date().isoformat(), round(float(r.Open), 2), round(float(r.High), 2),
                      round(float(r.Low), 2), round(float(r.Close), 2)] for i, r in d.iterrows()],
            "trades": trades,
        }, ensure_ascii=False), encoding="utf-8")

    # 포트폴리오: 200종목에 돈을 똑같이 나눠 두고 종목마다 따로 이 규칙을 따른다고 가정
    port = pd.DataFrame(curves).mean(axis=1)
    bh_port = pd.DataFrame(bh).mean(axis=1)
    k = kospi / kospi.iloc[0]
    in_mkt = pd.DataFrame({c: s.diff().ne(0) for c, s in curves.items()})  # 대략적 보유 여부

    tr = pd.DataFrame(all_trades)
    by_year = []
    for y in range(START.year, END.year + 1):
        a = port[port.index.year == y]
        b = k[k.index.year == y]
        if len(a) < 2:
            continue
        pa = port[port.index < a.index[0]]
        pb = k[k.index < b.index[0]]
        base_a = pa.iloc[-1] if len(pa) else a.iloc[0]
        base_b = pb.iloc[-1] if len(pb) else b.iloc[0]
        by_year.append({"year": y, "mine": round(float((a.iloc[-1] / base_a - 1) * 100), 2),
                        "kospi": round(float((b.iloc[-1] / base_b - 1) * 100), 2),
                        "trades": int((pd.to_datetime(tr["in"]).dt.year == y).sum())})

    reasons = tr["why"].value_counts().to_dict()
    summary = {
        "period": [cal[0].date().isoformat(), cal[-1].date().isoformat()],
        "built": datetime.now().isoformat(timespec="seconds"),
        "stocksTested": len(curves),
        "mine": {"total": round(float((port.iloc[-1] - 1) * 100), 2), "cagr": round(cagr(port), 2),
                 "mdd": round(max_dd(port), 2)},
        "kospi": {"total": round(float((k.iloc[-1] - 1) * 100), 2), "cagr": round(cagr(k), 2),
                  "mdd": round(max_dd(k), 2)},
        "hold200": {"total": round(float((bh_port.iloc[-1] - 1) * 100), 2), "cagr": round(cagr(bh_port), 2),
                    "mdd": round(max_dd(bh_port), 2)},
        "trades": {"n": len(tr), "winRate": round(float((tr["ret"] > 0).mean() * 100), 1),
                   "avg": round(float(tr["ret"].mean()), 2), "median": round(float(tr["ret"].median()), 2),
                   "avgDays": round(float(tr["days"].mean()), 1), "reasons": reasons,
                   "best": tr.nlargest(1, "ret")[["name", "in", "ret"]].to_dict("records")[0],
                   "worst": tr.nsmallest(1, "ret")[["name", "in", "ret"]].to_dict("records")[0]},
        "exposure": round(float(in_mkt.mean().mean() * 100), 1),
        "byYear": by_year,
        "curve": [[d.date().isoformat(), round(float((port[d] - 1) * 100), 2), round(float((k[d] - 1) * 100), 2)]
                  for d in cal],
        "stocks": sorted(per_stock, key=lambda s: s["rank"]),
        "rsCheck": rs_check,
        "glitches": glitches,
        "cost": COST, "tp": TP, "sl": SL, "hold": HOLD,
    }
    (ROOT / "backtest-data.js").write_text(
        "window.BACKTEST = " + json.dumps(summary, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(json.dumps({k_: v for k_, v in summary.items() if k_ not in ("curve", "stocks")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
