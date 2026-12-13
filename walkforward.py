"""앞 4년, 뒤 1년 시험 — 조건이 지난 5년에만 우연히 맞았는지 확인.

1. 앞 4년(2021-12-13 ~ 2025-12-11)만으로 조건 숫자 조합 27개를 시험하고 가장 나은 것을 고른다.
   (고를 때 백테스트에 넘기는 봉은 2025-12-11까지뿐이라 뒤 1년 가격은 아예 보이지 않는다.)
2. 고른 조합 그대로 뒤 1년(2025-12-12 ~ 2026-12-11)을 따로 채점한다. 시작할 때 보유 종목은 없다.
파는 규칙(+24% 익절, -8% 손절), 비용 0.25%, 다음 날 시가 매수는 backtest.py 와 같다.

실행: .venv\\Scripts\\python walkforward.py
"""
import itertools
import json
import os
import warnings
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime

import pandas as pd

import backtest as B
from build import ROOT

warnings.filterwarnings("ignore")
os.environ.setdefault("TQDM_DISABLE", "1")

IS_START, IS_END = pd.Timestamp("2021-12-13"), pd.Timestamp("2025-12-11")
OOS_START, OOS_END = pd.Timestamp("2025-12-12"), pd.Timestamp("2026-12-11")

GRID = {
    "hi": [0.05, 0.10, 0.15],      # 52주 최고가에서 몇 % 안
    "sma_n": [10, 20, 50],         # 몇 거래일 평균보다 위
    "rs_min": [70, 80, 90],        # RS 몇 점 이상
}
ORIGINAL = (0.10, 20, 80)
MIN_TRADES = 20


def combos():
    return list(itertools.product(GRID["hi"], GRID["sma_n"], GRID["rs_min"]))


def work(args):
    """한 종목에 대해 여러 조합을 한 기간에서 시험."""
    code, p, rs, combo_list, start, end = args
    warnings.filterwarnings("ignore")
    out = {}
    for cb in combo_list:
        sig = B.signals(p, rs, *cb)
        trades, eq = B.run_one(code, p, sig, start, end)
        if trades is not None:
            out[cb] = (trades, eq)
    return code, out


def score(curves, trades, cal):
    port = pd.DataFrame({c: e.reindex(cal).ffill().fillna(1.0) for c, e in curves.items()}).mean(axis=1)
    r = pd.Series([t["ret"] for t in trades], dtype=float)
    wins, losses = r[r > 0], r[r <= 0]
    yrs = (cal[-1] - cal[0]).days / 365.25
    total = float((port.iloc[-1] - 1) * 100)
    return {
        "total": round(total, 2),
        "annual": round(float((port.iloc[-1] ** (1 / yrs) - 1) * 100), 2),
        "mdd": round(B.max_dd(port), 2),
        "trades": int(len(r)),
        "winRate": round(float((r > 0).mean() * 100), 1) if len(r) else None,
        "avgWin": round(float(wins.mean()), 2) if len(wins) else None,
        "avgLoss": round(float(losses.mean()), 2) if len(losses) else None,
        "payoff": round(float(wins.mean() / -losses.mean()), 2) if len(wins) and len(losses) and losses.mean() < 0 else None,
    }, port


def run_period(universe, px, rs, combo_list, start, end):
    jobs = [(c, px[c], rs[c] if c in rs else pd.Series(dtype=float), combo_list, start, end)
            for c in universe if c in px]
    res = {cb: ({}, []) for cb in combo_list}
    with ProcessPoolExecutor(max(2, (os.cpu_count() or 4) - 1)) as ex:
        for code, out in ex.map(work, jobs, chunksize=4):
            for cb, (trades, eq) in out.items():
                res[cb][0][code] = eq
                res[cb][1].extend(trades)
    return res


def main():
    listing, px = B.load_all()
    rs = B.rs_scores(px)
    scr = json.loads((ROOT / "screen-data.js").read_text(encoding="utf-8").split("=", 1)[1].strip().rstrip(";"))
    universe = [s["code"] for s in scr["stocks"]]

    kospi = pd.read_csv(B.DATA / "kospi_index.csv", parse_dates=["Date"], index_col="Date")["Close"]
    cal_is = kospi[(kospi.index >= IS_START) & (kospi.index <= IS_END)].index
    cal_oos = kospi[(kospi.index >= OOS_START) & (kospi.index <= OOS_END)].index

    def kospi_stats(cal):
        # 앞 기간 마지막 종가에서 출발 (뒤 1년은 2025-12-11 종가 대비)
        prev = kospi[kospi.index < cal[0]]
        k = kospi.loc[cal]
        base = prev.iloc[-1] if len(prev) and cal[0] == OOS_START else k.iloc[0]
        s = pd.concat([pd.Series([base]), k.reset_index(drop=True)])
        yrs = (cal[-1] - cal[0]).days / 365.25
        return {"total": round(float((k.iloc[-1] / base - 1) * 100), 2),
                "annual": round(float(((k.iloc[-1] / base) ** (1 / yrs) - 1) * 100), 2),
                "mdd": round(B.max_dd(s), 2)}

    # 1) 앞 4년: 27개 조합 시험 (뒤 1년 봉은 넘기지 않음)
    all_combos = combos()
    res_is = run_period(universe, px, rs, all_combos, IS_START, IS_END)
    table = []
    for cb in all_combos:
        st, _ = score(res_is[cb][0], res_is[cb][1], cal_is)
        table.append({"hi": cb[0], "sma": cb[1], "rs": cb[2], **st})
    eligible = [t for t in table if t["trades"] >= MIN_TRADES]
    best = max(eligible, key=lambda t: t["total"])
    chosen = (best["hi"], best["sma"], best["rs"])

    # 2) 뒤 1년: 고른 조합(과 비교용 원래 조합)을 따로 채점
    oos_combos = [chosen] + ([ORIGINAL] if ORIGINAL != chosen else [])
    res_oos = run_period(universe, px, rs, oos_combos, OOS_START, OOS_END)
    st_is, port_is = score(res_is[chosen][0], res_is[chosen][1], cal_is)
    st_oos, port_oos = score(res_oos[chosen][0], res_oos[chosen][1], cal_oos)
    orig = {"is": next(t for t in table if (t["hi"], t["sma"], t["rs"]) == ORIGINAL),
            "oos": score(res_oos[ORIGINAL][0], res_oos[ORIGINAL][1], cal_oos)[0]}

    # 판정: 뒤 1년 수익률이 앞 4년 연평균의 절반에 못 미치면(앞이 플러스일 때) 크게 나쁨
    flags = []
    if st_is["annual"] > 0 and st_oos["total"] < st_is["annual"] / 2:
        flags.append("과거에만 맞는 조건일 수 있음")
    if st_oos["trades"] < MIN_TRADES or st_is["trades"] < MIN_TRADES:
        flags.append("거래가 적어 판단 어려움")

    out = {
        "built": datetime.now().isoformat(timespec="seconds"),
        "is": {"period": [cal_is[0].date().isoformat(), cal_is[-1].date().isoformat()], **st_is,
               "kospi": kospi_stats(cal_is)},
        "oos": {"period": [cal_oos[0].date().isoformat(), cal_oos[-1].date().isoformat()], **st_oos,
                "kospi": kospi_stats(cal_oos)},
        "chosen": {"hi": chosen[0], "sma": chosen[1], "rs": chosen[2]},
        "original": orig,
        "grid": GRID, "minTrades": MIN_TRADES,
        "table": sorted(table, key=lambda t: -t["total"]),
        "flags": flags,
        "rule": "뒤 1년 수익률이 앞 4년 연평균 수익률의 절반에 못 미치면(앞 4년이 플러스일 때) '크게 나쁨', "
                f"어느 쪽이든 거래가 {MIN_TRADES}번보다 적으면 '거래가 적음'으로 판정",
        "curveIs": [[d.date().isoformat(), round(float((v - 1) * 100), 2)] for d, v in port_is.items()],
        "curveOos": [[d.date().isoformat(), round(float((v - 1) * 100), 2)] for d, v in port_oos.items()],
    }
    (ROOT / "walkforward-data.js").write_text(
        "window.WALKFORWARD = " + json.dumps(out, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k not in ("table", "curveIs", "curveOos")},
                     ensure_ascii=False, indent=1))
    print("앞 4년 상위 조합:")
    for t in out["table"][:8]:
        print(t)


if __name__ == "__main__":
    main()
