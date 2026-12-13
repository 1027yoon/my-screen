# 코스피 시가총액 상위 200 · 내 조건 검색

정적 화면입니다. `index.html`이 미리 계산해 둔 데이터 파일을 읽어서 보여 주므로, 배포한 곳에서 Python이 돌지 않아도 열립니다.

## 화면에 쓰는 파일
- `index.html` — 화면
- `screen-data.js` — 조건 검색 결과 (`build.py`가 만듦)
- `backtest-data.js`, `data/bt/*.json` — 5년 성적표와 종목 차트 데이터 (`backtest.py`가 만듦)
- `walkforward-data.js` — 앞 4년, 뒤 1년 시험 결과 (`walkforward.py`가 만듦)
- `vendor/lightweight-charts.standalone.production.js` — TradingView Lightweight Charts 5.4.0 (Apache-2.0, `vendor/lightweight-charts.LICENSE`)

## 데이터 새로 만들기 (내 컴퓨터에서)
```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python build.py
.venv\Scripts\python fetch_history.py
.venv\Scripts\python backtest.py
.venv\Scripts\python walkforward.py
```
그다음 바뀐 `*-data.js`와 `data/bt/`를 commit·push하면 배포된 화면도 바뀝니다.

## 출처
- 주가·상장회사 목록: FinanceDataReader
- RS 점수: 달리나음 RS (https://dalinaum.github.io/rs/) 에 공개된 코스피 점수
- 이 화면은 투자 권유가 아닙니다. 백테스트는 지금 시총 상위 200종목만으로 해서 그사이 사라진 종목이 빠져 있습니다.
