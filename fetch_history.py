"""백테스트용 과거 주가 받기: 코스피 상장 전 종목 + 코스피 지수.

RS 점수를 그날그날 직접 계산하려면 순위를 매길 종목 전체(지금 코스피 상장 종목)의 과거 주가가 필요하다.
data/prices/ 에 이미 있는 파일은 다시 받지 않는다 (build.load_prices 규칙 그대로).
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import FinanceDataReader as fdr
import pandas as pd

from build import DATA, PRICES, load_listing, load_prices

START = date(2020, 6, 1)   # 5년 시험 시작(2021-12) 전에 1년 넘는 이력이 있어야 RS·52주 최고가 계산 가능
END = date(2026, 12, 11)


def main():
    PRICES.mkdir(parents=True, exist_ok=True)
    listing, _ = load_listing()
    codes = listing["Code"].tolist()
    failed = []

    def get(code):
        try:
            load_prices(code, START, END)
        except Exception as e:
            failed.append((code, str(e)[:80]))

    with ThreadPoolExecutor(8) as ex:
        list(ex.map(get, codes))

    f = DATA / "kospi_index.csv"
    if not f.exists() or pd.read_csv(f, parse_dates=["Date"])["Date"].max().date() < END:
        k = fdr.DataReader("KS11", START.isoformat(), END.isoformat())
        k.index.name = "Date"
        k.to_csv(f, encoding="utf-8-sig")
    print(f"{len(codes)}종목 중 실패 {len(failed)}", failed[:10])


if __name__ == "__main__":
    main()
