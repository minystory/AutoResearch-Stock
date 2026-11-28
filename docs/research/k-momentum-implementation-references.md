# K-Momentum Multi-Strategy 구현 레퍼런스 조사 보고서

> 목적: `국제-주식투자-대회-우승-전략-분석-및-한국-주식시장-적용-방안.md`의 K-Momentum 4종(Growth Breakout / VCP Breakout / AVWAP Pullback / Volume Momentum) + 백테스트/포트폴리오를 실제 코드로 구현할 때 쓸 내부 스킬 + 외부 1차 소스 정리.
> 조사 기준: 내부는 skill 도구 실체 로드, 외부는 공식 문서·GitHub README·공식 API 문서만 인용. 모든 주장에 출처 URL 부여.
> 작성일: 2026-11-11 / 작업 디렉토리: `D:\Agent Project\MyPC`

---

## 1. 요약

- **데이터 스택 결론**: 일봉 OHLCV 1차 소스는 **pykrx(스크래핑, KRX/Naver 원천) + FinanceDataReader(멀티소스 크롤러, KRX/NAVER/Yahoo 선택) + KRX OPEN API(공식, 인증키 필요)** 3층 구조. 생존편향 대응(상장폐지 종목)은 FinanceDataReader의 `KRX-DELISTING` + KRX 공식 종목기본정보가 담당하고, pykrx 단독은 현재 상장 종목 기준 조회라 한계가 명확함.
- **펀더멘털 스택 결론**: DART Open API(공식, `crtfc_key`+`corp_code`+`bsns_year`+`reprt_code`+`fs_div`)를 **OpenDartReader**(`finstate`, 종목코드→고유번호 자동변환, DataFrame 반환)로 감싸는 것이 구현 최단경로. 제안서의 "재무 데이터는 발표 시점 기준으로만 사용(미래정보 누출 방지)" 원칙과 직결.
- **백테스트 결론**: 일봉 + Walk-Forward + 생존편향 대응 조건에서는 **vectorbt(벡터화, `Portfolio.from_signals`, `stats()`에 Sharpe/Sortino/Profit Factor 내장) 1순위, backtrader(이벤트드리븐, `PandasData`+`setcommission`, cheat-on-open으로 다음날 시가 체결 모델링) 2순위**. zipline-reloaded는 이벤트드리븐 원형이나 신규 프로젝트는 유지보수 모드(ML4T Backtest 이관 권장)라 비추천. freqtrade는 크립토 전제·WFO 미내장(외부 스크립트 필요)이라 한국 일봉 주식용으로는 부적합.
- **지표 결론**: EMA/ATR/RSI/BBANDS는 **pandas-ta-classic**(네이티브 224 지표, `df.ta.*`, TA-Lib 선택 가속)으로 통일. AVWAP는 라이브러리 내장 함수가 아니라 **누적식 직접 구현**(`cumsum(TypicalPrice×Volume)/cumsum(Volume)`, 앵커 리셋)이 정석이며 StockCharts 계산식과 동일. VCP는 수치 정의(수축폭 절반 규칙, 2~4회, 최종 <10%, VDU, 피벗 돌파+거래량 조건)가 ChartMill/TrendSpider/LuxAlgo에 일치하게 문서화되어 있어 직접 구현 가능. 거래량 급증 필터는 RVOL(당일/20일평균 ≥1.5~2.0)가 sepa 스킬·ChartMill 양쪽 기준과 일치.
- **리스크 결론**: ATR 포지션사이징 공식 `Shares = (Equity×Risk%) / (ATR×Multiplier)`는 TradeZero/forTraders/Charles Schwab 3처에서 동일. 성과지표는 **quantstats**(`qs.stats.sharpe/sortino/max_drawdown/profit_factor`, `qs.reports.html`)로 통일하되, quantstats의 win rate·profit factor가 **기간 기반**이라는 점(README 명시)을 인지하고 트레이드 기반 지표는 vectorbt/backtrader에서 별도 산출.
- **한국 제약 결론**: 가격제한폭 **±30%**(2015-06-15 확대), VI는 동적(단일호가 ±2~3% KOSPI200 / ±4~6% 기타, 연속매매 기준)+정적 2종, 거래비용은 **2026년 기준 매도 시 코스피·코스닥 모두 0.20%**(코스피: 거래세 0.05%+농특세 0.15%, 코스닥 0.20%) + 증권사 수수료 + 호가단위 슬리피지. 백테스트 가정은 **다음날 시가 체결 + 상한가 매수체결 불가 + VI 2분 정지**를 명시적으로 모델링해야 함.

---

## 2. 내부 스킬 매트릭스 (전략별 매핑)

10개 스킬 실체를 skill 도구로 로드하여 확인. 아래 표의 기능·입출력은 각 스킬 본문 그대로 요약.

### 2.1 스킬별 실체 요약

| # | 스킬 | 실제 기능 | 입력 | 출력 | 4개 전략 중 매핑 | 한계 |
|---|---|---|---|---|---|---|
| 1 | sepa-strategy | Minervini SEPA 9단계 분석 파이프라인 (Stage 판정 → 8조건 Trend Template → 펀더멘털 등급 → VCP/컵/플래그 패턴식별 → 피벗 진입 → 시장환경 → 포지션사이징/손절3단계). 참조파일 7종(`stage-analysis`, `trend-template`, `fundamentals`, `patterns`, `entry-rules`, `position-sizing`, `market-environment`) | 일봉 시세, 50/150/200MA, 52주 고저, 200MA 기울기, 20일평균거래량+당일거래량, 분기/연간 EPS·매출·마진, 기관보유, RS | Strong Buy/Watch/Pass verdict + 피벗가·매수존(+5%)·손절(-7~8%)·목표가·R/R≥2 리포트 | **Growth Breakout(주 매핑: Stage2+8조건+EPS≥20%+가속)**, **VCP Breakout(부 매핑: VCP 7규칙+돌파량≥1.5x+손절 진화)** | 미국 yfinance 전제, 한국 주도주 업종순환·DART 재무·상한가/VI 미대응. RS>70 산출식 미내장(별도 구현 필요). 펀더멘털이 XBRL 발표시점 기준이 아니라 백테스트용 point-in-time 처리가 없음 |
| 2 | stock-correlation | yfinance 기반 4서브스킬: A 동행발굴(스크리너 동적 유니버스) B 수익률상관(상관+베타+R²+롤링60d+스프레드Z) C 섹터클러스터링(상관행렬+계층군집) D 실현상관(롤링20/60/120+국면별) | 티커 1~N, 기간(기본1y), 일봉 | 상관계수표, 베타, 롤링상관, 스프레드Z, 클러스터 | **포트폴리오(전략간/종목간 상관, 5년 검증 후 배분)/Growth Breakout 업종 상대강도 보조** | yfinance KRX 커버리지 불안정(`.KS` 심볼, 조정가 이슈). 한국은 KRX 업종분류+pykrx 지수구성(`get_index_portfolio_deposit_file`)이 더 정확. 인과 아님, 위기시 상관→1 수렴 경고 자체 명시 |
| 3 | stock-liquidity | 6서브스킬: A 대시보드(스프레드+ADTV+회전율+Amihud+제곱근충격) B 스프레드 C 거래량(RVOL·추세·요일) D 호가깊이(top-of-book 한계명시) E 시장충격(제곱근모형 임팩트곡선) F 회전율 | 티커, 기간(기본3mo), 주문규모 | 유동성등급(VeryHigh~VeryLow), RVOL, impact bps 곡선, 회전율·연율화 | **Volume Momentum(거래대금 필터·슬리피지 상한)/전 전략 공통 유니버스 필터(ADTV·회전율 하한)** | Yahoo 15분 지연, Level2 없음, 한국 호가단위·VI·상한가 미반영. 등급 임계값이 미국 기준이라 한국형 재보정 필요 |
| 4 | tradingview-mcp | `tradingview` MCP 37툴: 스냅샷·TA리 readout(`coin_analysis`, `multi_timeframe_analysis`)·스캔(`bollinger_scan`, `volume_breakout_scanner`, `top_gainers/losers`)·선물·옵션(그릭스 없음)·백테스트 9전략+WFO(`backtest_strategy`, `walk_forward_backtest_strategy`) | 심볼+exchange(미국주식은 NASDAQ/NYSE 명시, 기본 KUCOIN 주의), timeframe | RSI/MACD/BB 등급, MTF 정합, 스캔표, 백테스트 Sharpe/MDD/승률 | **전 전략 스크리닝 보조(볼린저스퀴즈=VCP후보, 볼륨브레이크아웃=Volume Momentum후보)/TA 교차검증** | 한국거래소 스캔 미지원(미국·BIST/HKEX/SSE 일부만). 백테스트가 미국 Yahoo 일봉+단순비용 가정이라 한국 비용/VI/상한가 미반영. 그릭스·워치리스트는 tradingview-reader 필요 |
| 5 | systematic-debugging | 4페이즈 강제(근원인→패턴→가설→구현). 룰: 수정 전 재현·최근변경·다층 로깅, 3회 실패 시 아키텍처 재검토 | 버그 현상, 에러로그, 재현절차 | 근원인+최소수정+실패테스트 | **백테스트 전체(룩어헤드·생존편향·off-by-one·비용누락 디버깅 프로토콜)** | 전략 로직 자체는 안 줌. 룩어헤드 함정에 특화된 체크리스트는 없어서 별도 가드 필요 |
| 6 | tdd | 레드→그린 루프 규범: seam 사전합의, 수직슬라이스, tautology/구현결합 금지, 리팩터 분리 | seam 목록, 테스트명+assert | seam당 테스트+최소구현 | **지표모듈(AVWAP/VCP/RVOL) 단위테스트 seam 정의** | Python 백테스트 예시 없음. seam 합의 절차가 필수라 작은 지표에도 오버헤드 |
| 7 | test-driven-development | Iron Law(NO PROD WITHOUT FAILING TEST) + Red→Verify→Green→Verify→Refactor + 스위트 전체 실행 의무 | 실패테스트, `pytest` 전체출력 | 통과 테스트+무결 스위트 | **전략 시그널→백테스트 파이프라인 전 구간 TDD 강제** | "전체 스위트 실행"이 일봉 전종목 백테스트에서는 느림. 샘플유니버스+캐시 전략 병행 필요 |
| 8 | writing-plans | 구현계획서 포맷: 헤더(Goal/Architecture/Spec)+Global Constraints+Review Focus+Task(Files/Interfaces/Step: 실패테스트→실패확인→최소구현→통과→커밋) | 스펙, 파일경로, 함수시그니처 | `docs/superpowers/plans/YYYY-MM-DD-*.md` | **4전략+백테스트+포트폴리오를 Task 단위로 분할하는 계획서 작성** | 계획 길이가 코드보다 길어지면 안 된다는 자기검토 있음. 한국 제약(비용/VI)을 Global Constraints에 명시해야 실효 |
| 9 | verification-before-completion | 완료주장 금지 게이트: 주장→명령식별→전체실행→출력판독→증거후주장. "should/probably" 금지 | 검증 명령, 전체출력 | 증거付き 상태보고 | **백테스트 결과·지표 수치 주장 전 fresh-run 의무화** | 실행 자체는 안 해줌. 일봉+전종목은 명령이 무거우니 timerange 샘플+전체 2단 검증 권장 |
| 10 | dispatching-parallel-agents | 독립 도메인당 1에이전트 병렬 디스패치 패턴(범위·목표·제약·산출물 명시) | 실패파일군, 도메인 분할 | 도메인별 근원인+수정 요약 | **4전략을 독립 Task로 병렬 구현(AVWAP/VCP/Growth/Volume) + 통합 리뷰** | 공유상태(데이터캐시·공통지표모듈) 있으면 순차로 전환. 인터페이스 선합의(Inputs/Outputs) 없으면 충돌 |

### 2.2 전략×스킬 적용표 (구현 시 바로 쓰는 매핑)

| 전략 모듈 | 주 스킬 (로직 원천) | 보조 스킬 (검증·품질) | 스킬에서 가져올 구체 값 | 스킬에 없는 것 (외부에서 보충) |
|---|---|---|---|---|
| Growth Breakout | sepa-strategy Steps 2~4 (Stage2, 8조건, EPS≥20%·가속·매출≥15~20%·마진, A/B/C/D) | stock-correlation B/C (업종 동행·RS 대체), verification (재무 point-in-time 검증) | MA staircase, 52주고저 위치(저점+30%/고점-25%), 기관수급 | DART XBRL 시점처리, KRX 업종 RS, 상한가로 인한 돌파지연 |
| VCP Breakout | sepa-strategy Step 5~6 (수축폭 감소수열, VDU, higher lows, 피벗, 돌파량≥1.5x, 매수존+5%, 손절-7~8%, R/R≥2) | systematic-debugging (피벗 off-by-one), tdd (수축 탐지 seam 테스트) | T1→T2→T3 절반규칙, 최소 3수축, VDU=수주 최저거래량 | ChartMill 수치 정량화(§3.3), VI 발동 중 돌파 판정 보류 |
| AVWAP Pullback | sepa Step 8 (포지션공식·손절3단계·피라미딩) + tradingview-mcp (MTF 정합 확인) | dispatching-parallel-agents (AVWAP를 첫 독립 Task로) | 진입=AVWAP 지지반등, 손절=AVWAP 이탈, 1/2차 목표 | AVWAP 앵커 정의·계산식은 StockCharts+직접구현(§3.3) |
| Volume Momentum | stock-liquidity A/C/E (ADTV·RVOL·impact bps 곡선·회전율) + tradingview-mcp 스캐너 | test-driven-development (급증 임계 Red→Green) | RVOL≥1.5~2.0, 거래대금 하한, impact>25bps 제외 | 한국 호가단위 슬리피지·상한가 체결불가(§3.5) |
| 백테스트/포트폴리오 | writing-plans (Task 분할) + verification (fresh-run) + systematic-debugging (룩어헤드) | dispatching-parallel-agents (전략별 병렬→통합) | Walk-Forward IS/OOS, 비용·다음날시가 가정 문서화 | vectorbt/backtrader/quantstats 실구현(§3.2·3.4) |

---

## 3. 외부 스택 추천 (전략모듈별 / 데이터 / 백테스트 / 지표 / 리스크)

> 원칙: 아래는 모두 공식 문서·README·공식 API 페이지에서 직접 확인한 1차 소스만 인용. 블로그·2차 해설은 근거에서 제외(배경 이해용으로만 사용하고 표에 안 넣음).

### 3.1 데이터: 한국 일봉 OHLCV

| 후보 | 1차 소스 근거 | 핵심 API/기능 | 생존편향·조정가 대응 | 제약/리스크 | 추천 용도 |
|---|---|---|---|---|---|
| **pykrx** (1순위 원천 중 하나) | GitHub README: "한국 증권시장(KRX, Naver)에서 주식·채권 데이터를 스크래핑", `pip install pykrx`, `from pykrx import stock` [출처](https://github.com/sharebook-kr/pykrx) | `stock.get_market_ohlcv(시작일, 종료일, 티커[, "m"/"y"])`, `get_market_ticker_list(날짜, market=KOSPI/KOSDAQ/KONEX/ALL)`, `get_market_cap`, `get_market_fundamental(BPS/PER/PBR/EPS/DIV/DPS)`, `get_index_ohlcv`, 투자자별 거래대금/량, 공매도 | `get_market_ohlcv`는 "요청한 마지막 일 기준 수정주가 반영", `adjusted=False`로 미반영 조회 가능. 단, 조회 시점의 상장종목 기준이라 **상장폐지 종목은 별도 처리 필요**(이슈 `상장폐지된 종목의 수정 주가` 존재) | KRX/Naver **스크래핑**이라 "무분별한 API 호출 자제", "공식 데이터와 차이 가능" 명시. `KRX_ID/KRX_PW` 필요 API 존재. 과다요청 시 차단 → `time.sleep` 분산 필수 | 일봉 OHLCV+시총+펀더멘털(PER/PBR)+수급의 주 수집기. 전종목 루프 수집 시 날짜·시장 분할+슬립 |
| **FinanceDataReader** (멀티소스, 생존편향 보완) | GitHub README: `pip install finance-datareader`, `fdr.DataReader('005930')`, `fdr.DataReader('KRX:000100')`, `StockListing('KRX'/'KOSPI'/'KOSDAQ'/'KRX-DELISTING'/'KRX-ADMIN'/'KRX-MARCAP')`, `SnapDataReader('NAVER/FINSTATE...')` [출처](https://github.com/FinanceData/FinanceDataReader) | `DataReader(티커, start, end)` + 소스 접두사 `KRX:`/`NAVER:`/`YAHOO:` — `KRX:`는 "1995-05-02~현재, 2년 단위 병합", `KRX-DELISTING:`으로 **상장폐지 종목 가격** 조회. `StockListing('KRX-DELISTING')` 상장폐지 목록 | 상장폐지 종목 가격+목록을 **공식 지원**하는 유일한 무료 경로. 기본(NAVER)은 2000년 이후·수정주가 | KRX 인증 정책 변경 시 `StockListing('KRX')` 장애 이력(이슈 #217, #268: KRX 로그인 필요 정책 변경 → 캐시 우회 대응). KRX 소스는 2년 단위 병합이라 장기 수집 시 느림 | 생존편향 대응(상장폐지 포함 유니버스) + 장기(1999~/1995~) 백필. pykrx와 교차검증용 2nd 소스 |
| **KRX 정보데이터시스템 + OPEN API** (공식 1차) | KRX 보도자료: 시장정보포털 `data.krx.co.kr` 일원화(통계·공매도·투자지표 통합, 모바일 대응) / OPEN API 서비스 목록: 유가증권/코스닥/코넥스 **일별매매정보**, 종목기본정보, ETF/ETN/ELW, 지수 시세 — "2010년 이후 데이터" [출처](https://openapi.krx.co.kr/contents/OPP/INFO/service/OPPINFO004.cmd) | 일자 입력 → 당일 전종목 매매정보(신규상장·상폐 신경 쓸 필요 없는 일자 기준 조회). 종목기본정보로 ISIN·시장구분 확보 | 공식 원천이라 생존편향 논쟁에서 ground truth. 공공데이터포털 `금융위원회_KRX상장종목정보`(일 1회 갱신, 비영리·재배포 제한) 병행 가능 | **인증키 신청 필요**, 서비스별 BO_ID 지정, "은근히 불친실"하다는 실무 지적(파라미터 문서 부족). 상업 이용 시 유료(Data Marketplace) | 생존편향 free 유니버스 확정 + pykrx/FDR 교차검증. 제안서 "5년 일봉"의 기준 데이터로 권장 |
| **DART 재무제표 API + OpenDartReader** (펀더멘털) | Open DART 소개: 공시원문 XML + 주요공시/재무정보 + 대용량 재무정보(상장법인 분기별)를 오픈API로 제공, "누구든지 이용 가능" [출처](https://opendart.fss.or.kr/intro/main.do). 개발가이드: 단일회사 전체재무제표 요청인자 `crtfc_key, corp_code(8자리), bsns_year(2015~), reprt_code(11013/11012/11014/11011), fs_div(OFS/CFS)` | OpenDartReader: `dart = OpenDartReader(api_key)`, `dart.finstate('005930', 2021, reprt_code='11013')`, `dart.find_corp_code('005930')`, `dart.list`, `dart.company`, `dart.finstate_all`, XBRL 다운로드 [출처](https://github.com/FinanceData/OpenDartReader) | **발표시점 기준 사용 필수**: `reprt_code`별 분기 구분 + 공시일(`dart.list`) 조인으로 point-in-time 테이블 구축 → 제안서 "미래정보 누출 금지" 구현 | API키 발급(개인 즉시·기업 1~2일). `corp_code` 변환 필요(래퍼가 자동화). 재무계정 파싱은 XBRL 택소노미 확인 | Growth Breakout의 EPS/매출/마진 팩터 + VCP의 기관수급 보조. 분기 재무는 무조건 공시일 조인 후 사용 |

### 3.2 백테스트 프레임워크 비교 (일봉 + Walk-Forward + 생존편향 기준)

| 후보 | 1차 소스 근거 | 일봉 적합성 | Walk-Forward | 생존편향 대응 | 비용/체결 모델 | 판정 |
|---|---|---|---|---|---|---|
| **vectorbt** ✅ 1순위 | 공식 Usage: `vbt.Portfolio.from_signals(price, entries, exits, fees, freq="1D")`, `pf.stats()`에 Total Return/MDD/Trades/Win Rate/**Profit Factor/Sharpe/Calmar/Omega/Sortino** 내장. 10,000 dual-SMA 파라미터 그리드를 벡터화로 일괄 검증하는 예제 공식 제공 [출처](https://vectorbt.dev/getting-started/usage) | 일봉 네이티브(`freq="1D"`). pandas DataFrame 멀티심볼 브로드캐스팅 → 4전략×전종목 그리드서치에 최적 | PRO 크로스밸리데이션 튜토리얼 존재(학습/평가 분리). 무료판은 `sklearn TimeSeriesSplit`식 IS/OOS 직접 구현 권장 | 유니버스를 외부(pykrx/FDR/KRX)에서 **상장폐지 포함**으로 주입하면 해결. 번들 의존 없음이 장점 | `fees`+`slippage` 파라미터 내장. 단, 상한가·VI 같은 한국 규칙은 **진입신호 후처리 마스크**로 직접 구현 필요 | **4전략 신호→수익 벡터백테스트+파라미터 스위프의 주 엔진**. Walk-Forward는 직접 래퍼 작성 |
| **backtrader** ✅ 2순위(정밀 검증용) | 공식 Quickstart: `cerebro = bt.Cerebro()`, `adddata(PandasData)`, `broker.setcash/setcommission(commission=0.001)`, `notify_order/notify_trade`로 체결·수수료·실현손익 검증 [출처](https://www.backtrader.com/docu/quickstart/quickstart/) + Analyzers: `SharpeRatio, DrawDown, TradeAnalyzer, TimeReturn, SQN, Returns` [출처](https://backtrader.readthedocs.io/en/latest/api/analyzers/backtrader.analyzers.html) | 일봉 CSV/Pandas 피드 네이티브. `cheat-on-open`으로 **다음날 시가 체결** 모델링 가능 | 내장 WFO 없음 → timerange 분할+`optstrategy` 조합의 외부 오케스트레이션 | 데이터피드를 외부에서 주입하므로 상장폐지 포함 가능. `PandasData`로 pykrx DataFrame 직접 연결 | `setcommission`+슬리피지(`slippage`) 모듈 공식 지원. 상한가/VI는 브로커 확장 또는 `next()` 진입 가드로 구현 | **한국 체결규칙(다음날 시가·상한가·VI)을 가장 정밀하게 모델링**할 수 있어 vectorbt 결과의 2차 검증용 |
| **zipline-reloaded** ❌ 비추천 | README: "Pythonic event-driven backtester", `pip install zipline-reloaded`, `data.history(asset,'price',bar_count,frequency="1d")`, `order_target`, `zipline run --start --end` [출처](https://github.com/stefan-jansen/zipline-reloaded). 단, **"신규 기능은 ML4T Backtest에 집중, 신규 프로젝트는 Backtest+마이그레이션 가이드 평가 권장"** 명시 | 일봉 가능하나 번들(Quandl WIKIP→NASDAQ Data Link 키 필요) 구조가 한국 데이터와 궁합 나쁨 | Pipeline 기반 팩터 스크리닝은 강점이나 WFO 내장 없음 | `ingest` 번들 직접 작성해야 생존편향 free — 공수가 가장 큼 | 슬리피지·커미션 모델 있음. 한국 규칙은 커스텀 execution 작성 필요 | 유지보수 모드 선언 + 한국 데이터 번들 자작 부담 → **신규 구현에서 제외** |
| **freqtrade** ❌ 부적합 | 공식 Backtesting: `freqtrade backtesting --strategy X --timeframe 5m/1d --timerange --fee(양방향 이중적용) --max-open-trades --starting-balance`, 결과에 Sharpe/Sortino/Calmar/SQN/Profit Factor/Expectancy/Drawdown 내장 [출처](https://www.freqtrade.io/en/stable/backtesting/) | `--timeframe 1d` 지원하나 **거래소 ccxt OHLCV 전제(크립토)**. 한국 주식 피드 어댑터 없음 | 내장 WFO 없음 — 이슈 #11737에서 "외부 스크립트로 hyperopt+backtesting 반복"이 현 상태로 확인됨 | 크립토 페어 전제라 상장폐지 개념이 주식과 다름 | `--fee` 이중적용, `--timeframe-detail` 정밀화 지원. 한국 세금(매도片道)/VI/상한가 개념 없음 | 크립토 봇 특화. **한국 일봉 주식에는 어댑터 비용 > 효익** |
| **pandas 직접 구현** △ 조건부 | — (1차 소스 해당 없음. vectorbt·backtrader 하위호환용으로만 고려) | 완전 제어 가능 | 직접 구현 시 가장 투명 | 직접 구현 시 가장 투명 | 직접 구현 시 가장 투명 | 신호 4종이 확정되기 전에는 **vectorbt로 먼저 검증**하고, 한국 규칙 후처리 마스크로 커버. 직접 엔진은 최후 수단 |

**Walk-Forward 권장 설계** (vectorbt 기준, freqtrade 이슈 #11737의 "IS 최적→OOS 검증 반복" 패턴을 주식용으로 이식):
`TimeSeriesSplit(n_splits=5)` → 각 fold에서 IS 파라미터 선택(예: VCP 수축임계·RVOL 배수) → OOS에서 고정 파라미터 평가 → OOS Sharpe 중앙값·MDD 최댓값으로 채택. 제안서 "5년 일봉"이면 3년 IS + 1년 OOS 롤링이 무난.

### 3.3 지표 구현 레퍼런스

| 지표 | 1차 소스 공식 정의 | 구현 스펙 (코드 바로 연결) | 전략 매핑 |
|---|---|---|---|
| **AVWAP** | StockCharts: "AVWAP = 동일 VWAP 공식, **첫 바만 chartist가 지정**. 전통 VWAP는 당일 첫 바~마지막 바, AVWAP는 **앵커 바~최신 바**. 앵커=심리 전환점(신고저·어닝·갭·뉴스). 복수 AVWAP 수렴=강한 지지저항" [출처](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/anchored-vwap) | pandas 직접 구현이 정석 (pandas-ta-classic은 전통 VWAP만 내장, AVWAP 앵커 내장 없음): `TypicalPrice=(H+L+C)/3`, `CumPV=cumsum(TP×V)`, `CumV=cumsum(V)`, `AVWAP=CumPV/CumV`를 **앵커일(신고점·갭·어닝·20일 신고가 등 이벤트)마다 리셋**. 이벤트 앵커 후보는 제안서 "상승 시작점" + sepa 피벗일 | AVWAP Pullback 진입(주가>AVWAP 지지반등)·손절(AVWAP 이탈) |
| **EMA/ATR/RSI/BB** | pandas-ta-classic README: "224 지표+62 CDL=284 unique, TA-Lib 불필요", `df.ta.sma/rsi/macd/bbands`, TA-Lib는 `talib=True` 선택가속, backtesting.py·backtrader·vectorbt 연동 예제 내장 [출처](https://github.com/xgboosted/pandas-ta-classic) | `df.ta.ema(length=20/50/150/200)`, `df.ta.rsi(length=14)`, `df.ta.atr(length=14)`, `df.ta.bbands(length=20)` → sepa 8조건·손절 distancia 계산에 그대로 사용. `talib=True`는 검증용 오라클로만 | 전 전략 공통 (Growth 8조건, 손절 ATR 배수, RSI 과열 제외) |
| **VCP/변동성수축 정량화** | ChartMill: "전형 2~4회 수축, **각 수축 ≈ 이전의 절반**(22%→11%→5.5%), 첫 수축 10~35%·**최종 <10%**, 거래량 전 구간 감소·최종수축 최저, 돌파량 **50일평균 +40~50%↑**, 피벗=최종수축 고점" [출처](https://www.chartmill.com/documentation/technical-analysis/chart-patterns/531-Volatility-Contraction-Pattern-VCP-How-to-Spot-and-Trade-It). TrendSpider: 동일 T-count·고점돌파+대량 정의. LuxAlgo: ATR 축소·BBW 압축·Donchian폭 축소로 수치화 | 탐지 알고리즘: ① Stage2 필터(sepa 8조건) ② 스윙고저 추출 후 하락폭 수열 `[d1>d2>d3]`·비율 `d_{i+1}/d_i ≤ 0.65` ③ 수축횟수 2~4(6+ 제외) ④ 최종수축 <10% ⑤ 수축구간 거래량 단조감소+VDU(20일 최저) ⑥ 피벗=최종수축 고점, 돌파 조건 `Close>Pivot×1.0 and Vol≥1.5×Vol20` ⑦ R/R≥2 검증 | VCP Breakout 전부. Growth Breakout의 베이스 판정에도 재사용 |
| **거래량 급증 필터** | sepa 진입규칙: "돌파량 **20일평균 ≥1.5x**(2.0x 강확인), VDU 선행" (skill 본문 §Entry). ChartMill: "돌파일 50일평균 +40~50%" | `RVOL20 = Vol / SMA(Vol,20)`, `RVOL50 = Vol / SMA(Vol,50)`. 진입 `RVOL20≥1.5`(강: ≥2.0). 유니버스 필터 `ADTV(20) ≥ 10억원`(stock-liquidity 등급 로직을 한국 원화·KRX 호가단위로 재보정) | Volume Momentum 진입 핵심 + VCP/Growth 돌파 확인 |

### 3.4 포트폴리오 / 리스크

| 항목 | 1차 소스 공식 정의 | 구현 스펙 |
|---|---|---|
| **ATR 포지션사이징** | "Position Size = **Max Dollar Risk ÷ Risk Per Share**, 1 ATR 스탑이면 **Max Dollar Risk ÷ ATR**" (TradeZero) [출처](https://tradezero.com/en-us/blog/the-atr-position-sizing-formula-how-to-size-every-trade-around-volatility). 동일 공식 forTraders: `(Equity×Risk%) / (ATR×Multiplier)`, 리스크 0.5~2% [출처](https://fortraders.com/blog/volatility-based-position-sizing-explained). Schwab: 1~2× ATR 스탑 여유, 장기물은 주봉 ATR [출처](https://www.schwab.com/learn/story/average-true-range-indicator-and-volatility) | `shares = (equity × risk_pct) / (ATR14 × mult)`, 기본 `risk_pct=1%(완만장 0.5%, 강세장 2% — sepa 시장환경표 연동)`, `mult=1.5~2.0`. 제안서 배분(Growth30/VCP25/AVWAP30/Volume15) 위에 종목당 리스크 캡 |
| **MDD/Sharpe/Sortino/Profit Factor** | quantstats README: `qs.stats.sharpe/sortino/max_drawdown/profit_factor/...`, `qs.reports.html(stock, "SPY")`, `qs.extend_pandas()` [출처](https://github.com/ranaroussi/quantstats). **주의**: "QuantStats는 return series 기반. Win Rate=양봉기간 비율, Profit Factor=양수수익합/음수수익합 — 트레이드 기반과 다를 수 있음" (README Important 명시) | 리포트층은 quantstats로 통일(`sharpe, sortino, calmar, max_drawdown, profit_factor, expectancy, SQN` — freqtrade summary와 동일 세트). **트레이드 기반 승률·손익비는 vectorbt `pf.trades` / backtrader `TradeAnalyzer`에서 별도 산출**하고 양쪽을 병기 |
| **시장환경→리스크 게이트** | sepa Step 7: Bull(지수>200MA)=리스크1~2%·최대6~8종목, Choppy=0.5~1%·2~3종목, Bear(지수<200MA)=신규진입 0·현금 (skill 본문) | KOSPI 지수(KS11, FDR 또는 KRX 지수 API)로 국면 판정 → 전략별 가중치(제안서 §6: 강세장 Growth·VCP / 완만 AVWAP / 순환 AVWAP·Volume) 동적 배분 |

### 3.5 한국 시장 제약 대응표

| 제약 | 1차 소스 근거 | 백테스트/실행 반영 방법 |
|---|---|---|
| **가격제한폭 ±30%** | KRX 영문 매매안내: "Daily Price limit **±30%** of base prices" [출처](https://global.krx.co.kr/contents/GLB/01/0109/0109000000/guide_to_trading_in_the_korean_stock_market.pdf). 2015-06-15 정적VI 도입과 함께 ±15%→±30% 확대 (MDPI 논문 Fig.1 타임라인) [출처](https://www.mdpi.com/1911-8074/15/3/105) | 상한가(+30%) 당일 **매수 체결 불가**(매도호가 없음)로 모델링: 진입신호 발생일이 상한가면 익일 시가로 이연. 하한가(-30%) 보유분은 **매도 불가→MDD 과소평가 방지**를 위해 청산 지연 처리. `등락률=±29.9% 이상` 캔들은 체결 마스크 |
| **VI (동적/정적)** | KRX 안내: VI 발동 시 연속매매→**2분간 단일가매매** 전환, 주기매매 중이면 2분 연장, VI 유발호가는 잠재체결가로 미체결. 임계: KOSPI200 **연속 3%(장마감 2%)**, 기타 **연속 6%(장마감 4%)** [출처](https://global.krx.co.kr/contents/GLB/01/0109/0109000000/guide_to_trading_in_the_korean_stock_market.pdf) | 일봉 백테스트에서는 직접 관측 불가 → **보수적 근사**: 돌파일 고저폭이 크고 종가가 고가 대비 많이 밀린 날(장중 VI 의심)은 슬리피지 가산(+0.3~0.5%). 실거래 전환 시 분봉 VI 탐지 모듈 별도. VCP 돌파 판정은 VI 발동일 익일로 이연 옵션 |
| **거래비용/세금 (2026 현행)** | 삼성증권 매매제세금표: **유가증권 0.05%+농특0.15%=0.20%, 코스닥 0.20%, 코넥스 0.10%, K-OTC 0.20% — 매도 시 부과** [출처](https://www.samsungpop.com/ux/kor/customer/guide/workproductguide/tradeAnyTaxes.do). 한화투자증권 동일 표 [출처](https://www.hanwhawm.com/static/center/info/CS150_5t.htm). 나무위키 정리: 2025년 0.15%→**2026년 0.20%**(금융투자소득세 폐지 조치 연계) | 백테스트 비용식(매도 편도): `매도대금×0.20% + 매매쌍방×(증권사수수료율+유관기관 0.0036396%)`. vectorbt `fees`는 양방향 대칭이라 **매도세금은 후처리로 가산**. 제안서 평가 시 2025 이전 구간은 해당 연도 세율(2024: 0.18%, 2025: 0.15%) 적용 — 연도별 비용 테이블 필수 |
| **슬리피지/호가단위** | KRX 매매안내 호가단위표(가격대별 1원~50원 tick). 실무 정리: 호가단위가 클수록·시장가 주문일수록 슬리피지 확대 | 체결가정: **다음날 시가**(backtrader cheat-on-open / vectorbt 신호 1봉 shift). 슬리피지 `시가×0.1% + 호가단위 1tick` 가산. Volume Momentum(단기·시장가 성향)은 슬리피지 2배 시나리오 민감도 분석 필수 |
| **결제·공매도** | KRX 안내: T+2 결제. pykrx 공매도 API는 T+2 이후 데이터 | 롱온리 1단계에서는 공매도 미사용. 숏 확장 시 `get_shorting_*`는 T+2 래그 반영 |

---

## 4. 빌드 순서 (AVWAP > VCP > Growth > Volume 우선순위 연계)

제안서 §7 우선순위(AVWAP 1 → VCP 2 → Growth 3 → Volume 4)와 의존성(지표→패턴→펀더멘털→수급)을 합친 순서. 각 Task는 writing-plans 포맷(실패테스트→최소구현→검증→커밋) + verification 게이트 적용.

| 순서 | Task | 산출물 (Files/Interfaces) | 선행 의존 | 검증 기준 |
|---|---|---|---|---|
| **0** | 데이터 어댑터 + 생존편향 free 유니버스 | `data/krx_universe.py`: `get_universe(date)` = KRX 공식/ FDR `KRX-DELISTING` 포함 전종목 + pykrx OHLCV + FDR 교차검증 + 수정가/미수정가 듀얼저장 | 없음 | 상장폐지 종목(예: 표본 10개)이 유니버스에 포함되고 OHLCV 결측 패턴이 문서화됨 |
| **1** | **AVWAP 모듈** (최우선) | `indicators/avwap.py`: `anchored_vwap(df, anchor_idx)` + 앵커탐지기(스윙저점·갭·어닝·신고가 이벤트). seam: DataFrame in → Series out | Task 0 | StockCharts 정의 정합(앵커일 리셋·최신바까지 누적). 단위테스트: 합성데이터 수기계산 일치 |
| **2** | **VCP 탐지기** | `signals/vcp.py`: 수축수열·VDU·피벗·RVOL 돌파. seam: OHLCV+Volume in → (is_vcp, pivot, contractions) out | Task 0·1 | ChartMill 예시수열(22→11→5.5) 통과, 20/18/17 미수축 기각. sepa T-count 규칙 일치 |
| **3** | **Growth Breakout** (스크리너+8조건+재무) | `signals/growth.py` + `fundamentals/dart_pit.py`(공시일 조인 point-in-time) | Task 0·2 | DART 재무가 공시일 이후에만 참조됨(미래누출 테스트). 8조건 중 1개라도 Fail이면 제외 |
| **4** | **Volume Momentum** | `signals/volume_momentum.py`: RVOL·ADTV·회전율·impact 상한 | Task 0 | RVOL≥1.5 진입·impact>25bps 제외. 상한가일 체결이연 |
| **5** | 백테스트 하네스 (vectorbt 1차) | `backtest/engine_vbt.py`: 신호→`from_signals`→`stats()`→quantstats 리포트. 비용: 수수료+연도별 세율+슬리피지 후처리 | Task 1~4 | freqtrade summary 동일 세트(Sharpe/Sortino/Calmar/SQN/Profit Factor/Expectancy/Drawdown) 출력 |
| **6** | Walk-Forward + 정밀검증 (backtrader 2차) | `backtest/walk_forward.py`(IS/OOS 롤링) + `backtest/engine_bt.py`(다음날시가·상한가·VI근사) | Task 5 | OOS Sharpe 중앙값·MDD 최댓값 기준 파라미터 채택. 양 엔진 결과 괴리 설명 가능 |
| **7** | 포트폴리오·리败스크 | `portfolio/allocator.py`: 국면게이트×제안배분×ATR사이징×상관캡 | Task 6 | Bear 국면 신규진입 0. 종목당 리스크 ≤1~2%. 전략간 상관 행렬 첨부 |

병렬화: Task 1~4는 dispatching-parallel-agents로 **인터페이스 선합의 후 병렬**(`anchored_vwap(df, anchor_idx)`, `detect_vcp(df)`, `growth_screen(df, fundamentals_asof)`, `volume_filter(df)` 시그니처 고정). Task 0·5·6·7은 순차.

---

## 5. 갭 / 리스크

1. **생존편향이 최대 리스크**: pykrx 단독은 현재 상장 기준이라 과거 백테스트가 살아남은 종목으로만 계산됨. 반드시 FDR `KRX-DELISTING` + KRX 공식 종목기본정보로 유니버스 확정(Task 0). 검증: 특정 과거일 유니버스 종목 수 vs KRX 공식 상장사 수 대조.
2. **재무 point-in-time**: DART `reprt_code`+공시일 조인 없이 분기 재무를 쓰면 미래누출. `dart.list` 공시일자를 effective-date로 한 as-of 조인 테이블이 Growth Breakout의 전제조건.
3. **quantstats 기간기반 함정**: README가 명시한 대로 win rate·profit factor가 일봉 기간 기준. 전략 verdict용 트레이드 승률은 vectorbt `trades`에서 별도 산출하고, 리포트에 두 정의를 병기.
4. **VI·상한가의 일봉 불가측성**: 일봉만으로 VI 발동·상한가 체결불가를 완전 재현 불가. 보수적 마스크(§3.5)로 1차 대응하고, 실거래 전 분봉 검증 게이트를 둠.
5. **세율 연도차**: 2024(0.18%)·2025(0.15%)·2026(0.20%) 구간을 단일 세율로 처리하면 장기 CAGR 왜곡. 연도별 비용 테이블을 백테스트 하네스에 하드코딩.
6. **내부 스킬의 한국 공백**: sepa/stock-correlation/stock-liquidity/tradingview-mcp 모두 미국·yfinance 전제. 한국 적용 시 KRX 업종·DART·호가단위·VI 매핑표를 별도 문서로 유지해야 함.
7. **freqtrade/zipline 유혹 경계**: freqtrade는 WFO 미내장+크립토 전제, zipline은 유지보수 모드 — 둘 다 "익숙해서" 채택하면 안 됨. 근거는 §3.2 판정표.

---

## 6. 출처 목록 (모든 주장의 1차 소스)

### 내부 스킬 (skill 도구 로드 실체)

- sepa-strategy skill 본문 (Steps 1~9 + references 7종: stage-analysis, trend-template, fundamentals, patterns, entry-rules, position-sizing, market-environment)
- stock-correlation skill 본문 (Sub-Skill A~D: co-movement, return correlation, sector clustering, realized correlation)
- stock-liquidity skill 본문 (Sub-Skill A~F: dashboard, spread, volume, order book, market impact 제곱근모형, turnover)
- tradingview-mcp skill 본문 (37툴: coin_analysis, multi_timeframe_analysis, bollinger_scan, volume_breakout_scanner, backtest_strategy, walk_forward_backtest_strategy 등)
- systematic-debugging skill 본문 (4페이즈 + Iron Law + 3회 실패 시 아키텍처 재검토)
- tdd skill 본문 (seam 합의, 수직슬라이스, anti-patterns)
- test-driven-development skill 본문 (Iron Law + Red-Green-Refactor + 전체 스위트 실행 의무)
- writing-plans skill 본문 (Task 구조 + Review Focus + Self-Review)
- verification-before-completion skill 본문 (완료주장 게이트)
- dispatching-parallel-agents skill 본문 (독립 도메인 병렬 패턴)

### 외부 1차 소스

- pykrx GitHub README — KRX/Naver 스크래핑, `get_market_ohlcv` 수정주가·`adjusted`·frequency, 티커/시총/펀더멘털/수급 API: https://github.com/sharebook-kr/pykrx
- FinanceDataReader GitHub README — `DataReader` 소스접두사(KRX/NAVER/Yahoo), `StockListing('KRX-DELISTING')`, `SNAP` 재무제표: https://github.com/FinanceData/FinanceDataReader
- KRX OPEN API 서비스 목록 — 일별매매정보·종목기본정보, 2010년 이후: https://openapi.krx.co.kr/contents/OPP/INFO/service/OPPINFO004.cmd
- KRX 정보데이터시스템 보도자료 — `data.krx.co.kr` 통합: (KRX 보도자료 인용, vwserver.kif.re.kr 호스팅 PDF)
- Open DART 소개 — 오픈API 3종 제공(원문 XML/주요공시·재무/대용량 재무), 누구나 이용: https://opendart.fss.or.kr/intro/main.do
- OpenDartReader GitHub README — `finstate/find_corp_code/list/company`, corp_code 자동변환, DataFrame: https://github.com/FinanceData/OpenDartReader
- vectorbt 공식 Usage — `Portfolio.from_signals`, `freq="1D"`, `stats()` 지표 세트: https://vectorbt.dev/getting-started/usage
- backtrader 공식 Quickstart — Cerebro/PandasData/`setcommission`/notify: https://www.backtrader.com/docu/quickstart/quickstart/
- backtrader Analyzers 레퍼런스 — Sharpe/DrawDown/TradeAnalyzer/TimeReturn/SQN: https://backtrader.readthedocs.io/en/latest/api/analyzers/backtrader.analyzers.html
- zipline-reloaded GitHub README — 이벤트드리븐 구조 + **신규 프로젝트 ML4T Backtest 권장(유지보수 모드)**: https://github.com/stefan-jansen/zipline-reloaded
- freqtrade 공식 Backtesting — `--timeframe/--timerange/--fee/--max-open-trades`, Summary Metrics 정의: https://www.freqtrade.io/en/stable/backtesting/
- freqtrade 이슈 #11737 — WFO 미내장, 외부 스크립트 필요 현 상태: https://github.com/freqtrade/freqtrade/issues/11737
- StockCharts ChartSchool Anchored VWAP — 앵커 정의·계산식·해석: https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/anchored-vwap
- pandas-ta-classic GitHub README — 224+62 네이티브, `df.ta.*`, backtrader/vectorbt 연동 예제: https://github.com/xgboosted/pandas-ta-classic
- ChartMill VCP — 수축 절반규칙·2~4회·최종<10%·VDU·돌파량+40~50%: https://www.chartmill.com/documentation/technical-analysis/chart-patterns/531-Volatility-Contraction-Pattern-VCP-How-to-Spot-and-Trade-It
- quantstats GitHub README — `qs.stats.*` 지표 목록, `reports.html`, **기간기반 지표 주의**: https://github.com/ranaroussi/quantstats
- TradeZero ATR 포지션사이징 — `Max Dollar Risk ÷ ATR`: https://tradezero.com/en-us/blog/the-atr-position-sizing-formula-how-to-size-every-trade-around-volatility
- forTraders 변동성 포지션사이징 — `(Equity×Risk%)/(ATR×Multiplier)`: https://fortraders.com/blog/volatility-based-position-sizing-explained
- Charles Schwab ATR — 1~2× ATR 스탑, 주봉 ATR: https://www.schwab.com/learn/story/average-true-range-indicator-and-volatility
- KRX 영문 매매안내 — 가격제한폭 **±30%**, VI 2분 단일가, 호가단위: https://global.krx.co.kr/contents/GLB/01/0109/0109000000/guide_to_trading_in_the_korean_stock_market.pdf
- MDPI JRFM — ±30% 확대(2015-06-15)+동적/정적 VI 타임라인: https://www.mdpi.com/1911-8074/15/3/105
- 삼성증권 매매제세금표 — 2026 코스피 0.05%+농특 0.15%=0.20%, 코스닥 0.20%, 매도 부과: https://www.samsungpop.com/ux/kor/customer/guide/workproductguide/tradeAnyTaxes.do
- 한화투자증권 매매제세금표 — 동일 세율표 교차확인: https://www.hanwhawm.com/static/center/info/CS150_5t.htm
- 제안서 본문 — K-Momentum 4전략 정의·배분·우선순위·point-in-time 원칙: `국제-주식투자-대회-우승-전략-분석-및-한국-주식시장-적용-방안.md` (§5~§7)
