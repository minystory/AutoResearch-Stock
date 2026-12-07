# 가설 사전 등록 명세서: H-005

> 작성일: 2026-12-06 (KST)  
> 정책 기준: `docs/research/oos-policy-20261205.md` v2.0

## 0. 식별자
- ID: `H-005` (`H-20261206-pitmcap-qmj-negflow`)
- 제목: PIT 시가총액 상위 150 대형주 기반 퀄리티(QMJ) 복합 팩터 + 60거래일 외국인·기관 투매(`Q1`) 네거티브 스크리닝 (연 4회 공시 시즌 리밸런싱)
- 등록일: 2026-12-06
- 작성자: AI Agent + Human Operator
- 상태: `closed` (Stage 1 IS 기각, `2024+` OOS 미열람)

## 1. 가설 (반증 가능)
- 한 문장: KRX 6자리 보통주 중 무수정 원주가 기반 인과적 PIT 시가총액 상위 `150`개 대형 우량주(`ADTV20 >= 20억 원`, `0 <= debt_ratio <= 250%`, `TTM 영업이익 > 0`, 최근 60거래일 연속 정상 거래, 공시 신선도 `<= 65`거래일) 내에서, 법정 정기공시 마감 직후 연 4회(`04-01`, `05-16`, `08-16`, `11-16` 직후 첫 영업일) 최근 60거래일 외국인·기관 합산 순매수 강도(`FlowIntensity60`) 하위 `25%`(`Q1`) 투매 종목을 배제한 뒤 QMJ(수익성·안전성·수익성 개선) 복합 Z-Score 상위 `25`종목(`buffer_rank = 40`)에 60일 역변동성(`inv_vol`) 비중으로 분산 투자하고 약세장(`BEARISH`) 및 미충족 슬롯 자금을 `130730` 단기자금 ETF로 스윕하면, 거래비용·매도세 차감 후 무작위 랭킹 플라시보 및 시장 벤치마크(`102110`) 대비 유의한 잔여 알파(`alpha_t_stat >= 2.0`), 낮아진 낙폭(`|MDD| <= 25.0%`), 그리고 다중검정 보정 성과(`DSR >= 0.95`)를 달성한다.
- 예상 방향: 연 4회 리밸런싱 시점 60거래일 전방 횡단면 Rank IC 양수(`mean_ic >= 0.02`, `HAC t >= 2.0`), 무작위 랭킹 플라시보 대비 높은 `Sharpe`·순수익률, `102110` 대비 양(+)의 연환산 잔여 알파(`alpha_t_stat >= 2.0`), `Sharpe >= 0.50`, `|MDD| <= 25.0%`.
- 반증 조건:
  1. Stage 1 IS(`2016-05-16 ~ 2023-12-31`, `7.63년`) 게이트 중 1건이라도 미달하면 `2024-01-01 ~ 2026-12-02` 홀드아웃을 열람하지 않고 즉시 기각(`closed`)한다.
  2. Stage 1 통과 후 동결 평가한 전 구간(`2016-05-16 ~ 2026-12-02`, `10.55년`)에서 `DSR < 0.95` 또는 블록 WFO 양수 비율 `< 5/8 (0.625)`이거나, 홀드아웃 단독 보조 평가(`2024-01-01 ~ 2026-12-02`)에서 `net_return_pct <= 0%` 또는 `Sharpe < 0.50`이면 기각(`closed`)한다.

## 2. 메커니즘·선행 근거
- 경제적/행동적 근거:
  - **대형 우량주 베이스라인 + 지뢰주 회피**: `ADTV20` 거래대금 상위 풀과 달리 PIT 시가총액 상위 `150` 대형주 유니버스는 장기 양(+)의 기대수익이 검증된 기관 코어 시장(`102110`)을 추종하면서도, 재무적 저품질(적자·고레버리지·고변동 정크)과 외국인·기관의 60거래일 구조적 이탈(`Q1` 투매) 종목을 걸러내어 하방 꼬리위험을 구조적으로 축소한다.
  - **단일 실적 모멘텀(`SUE_OP`) 한계 극복 → QMJ 다면 퀄리티 전환**: 수익성(`ROE`, `ROA_OP`)·안전성(`저부채`, `저주가변동성`, `저이익변동성`)·이익추세(`ΔROA_OP`)를 균등 결합해 시클리컬 고점 추격 역모멘텀을 방지한다.
  - **60거래일 수급의 검증된 하방 예측력 활용**: `H-002` 진단에서 20일(`+0.1409`)보다 강력하게 나타난 `60일` 외국인·기관 수급의 예측력(`60d IC = +0.1791`, `t = 7.33`)을 분기 보유 주기(60거래일)와 일치시켜 네거티브 필터(`Q1` 하위 `25%` 배제)로만 사용한다.
  - **25종목 분산 + `inv_vol` + 연 4회 초저회전**: 15종목 이하 집중 시 발생하는 개별주 고유 변동성과 `102110` 대비 추적오차를 `top_k = 25`, `buffer_rank = 40`, `inv_vol(60d)` 비중 및 연 4회 리밸런싱으로 억제한다.
- 선행 연구·관찰:
  - `H-001`은 Stage 1 통과 및 전 구간 `DSR = 0.9418`까지 도달했으나 `0.95` 문턱에 미달해 `closed`됐다.
  - `H-002`는 수급 예측력(`H20 IC = +0.1409`, `60d IC = +0.1791`)을 입증했으나 `ADTV20` 상위 100 테마주 역선택과 고회전 비용으로 Stage 1 탈락(`n_trials = 22`, `closed`).
  - `H-003`은 5대 매크로 ETF 추세로 Stage 1 6/7 게이트를 통과했으나 무레버리지 `target_vol = 8%` 제약 하에 `alpha_t_stat = 1.61 < 2.0`으로 탈락(`n_trials = 23`, `closed`).
  - `H-004`는 `DART PIT equity Top-200`에서도 단일 YoY 영업이익 서프라이즈 `SUE_OP` 자체의 60일 IC가 음수(`-0.0211`, `t = -2.26`)이고 `15`종목 집중 동일비중이 `MDD -52.33%`를 맞아 Stage 1 탈락(`n_trials = 24`, `closed`).
- 이 가설이 기존 가설(`H-001 ~ H-004`)과 다른 점:
  1. **무수정 원주가 기반 인과적 PIT 시가총액 상위 150 유니버스**: `krx_stocks_v3` 수정주가에 원공시 주식수를 그대로 곱할 때 발생하는 액면분할(예: 50:1) 왜곡을 제거하기 위해 KIS 무수정 원주가(`FHKST03010100`, `FID_ORG_ADJ_PRC="1"`) × OpenDART 보통주 발행주식총수(`stockTotqySttus.json` `istc_totqy`)로 진정한 시점 시가총액(`PIT_MCap`)을 산출해 대형주 풀을 복원한다.
  2. **단일 YoY 서프라이즈(`SUE_OP`) 폐기 → QMJ 3대 기둥 동일가중 Z-Score 도입**: 피크아웃 단기 영업이익 증가율 대신 **Profitability(ROE·ROA_OP) + Safety(저부채·저변동·이익안정성) + Growth(TTM ROA 개선)**의 다면 퀄리티 복합 지표를 사용한다.
  3. **20일 → 60일 수급(`FlowIntensity60`) `Q1` 네거티브 스크리닝**: 보유 기간(분기 60거래일) 및 `H-002` 최고 성과 호라이즌(`60d IC = +0.1791`)에 정합한 60일 수급 하위 `25%`를 차단한다.
  4. **`top_k = 25` · `buffer_rank = 40` · `inv_vol(60d)` 분산 방어 구조**: 집중 동일비중 대신 `25`종목 역변동성 분산으로 `MDD`와 추적오차를 제어한다.

## 3. 데이터·유니버스
- 가격 원천:
  - Stage 1 IS 주식(백테스트 체결/수익률): `data/shared_cache/krx_stocks_v3` (`<= 2023-12-28`, 수정주가, 상장폐지 포함)
  - Stage 2 전 구간 주식(통과 시): `data/shared_cache/krx_stocks_oos` (`data/exports/ohlcv_stocks_oos_manifest.json`)
  - 레짐 벤치마크(`102110`) 및 현금 스윕(`130730`): `data/shared_cache/krx_etf` (IS) / `data/shared_cache/krx_etf_oos` (전 구간)
- 수급·재무·시가총액 원천 및 필수 선행 보충 (Step 0, 백테스트·수익률 조회 0건):
  - **Step 0-A1 (OpenDART QMJ 확장 재무 PIT 보충)**: OpenDART `fnlttMultiAcnt.json`(100개사 배치, `11013`·`11012`·`11014`·`11011`) 및 누락 단건 보충(`fnlttSinglAcntAll.json`)을 사용해 시드 유니버스(`2015~2023` KRX 보통주 중 `dart` PIT `equity` 상위 `400`종목 ∪ `ADTV20 >= 30억` 이력 보유 종목 합집합)의 `자산총계(assets)`, `부채총계(liabilities)`, `자본총계(equity)`, `매출액(revenue)`, `영업이익(operating_income)`, `당기순이익(net_income)`을 `rcept_no` 접수일(`available_date <= 2023-12-31`) 인과 절단 및 `CFS` 우선/`OFS` 폴백으로 `data/exports/dart_pit_qmj_h005_is.json`에 저장한다.
  - **Step 0-A2 (PIT 시가총액 파이프라인: OpenDART 보통주 총수 + KIS 무수정 원주가)**:
    - OpenDART `stockTotqySttus.json`(`2015~2023` `11011`/`11012`/`11013`/`11014`, `se == "보통주"` 필터, `rcept_no` 기반 `available_date <= 2023-12-31`)으로 시드 종목의 PIT 보통주 발행주식총수(`istc_totqy`)를 수집한다.
    - KIS 국내주식 기간별 시세 `FHKST03010100`(`FID_ORG_ADJ_PRC="1"`, 무수정 원주가 `stck_clpr`, `2015-01-01 ~ 2023-12-31`, `KisCallGate` 준수)을 수집해 일별 무수정 종가 캐시(`data/raw_price_cache_h005_is`) 및 `PIT_MCap(i, D) = UnadjustedClose(i, D) × PIT_istc_totqy(i, D)` 정합성 검증 리포트를 생성한다.
    - 상장폐지 등으로 KIS API 원주가가 반환되지 않는 종목 중 액면분할이 없는 구간은 `krx_stocks_v3` 종가 × `istc_totqy` 보완 여부를 Step 0-A2 감사에서 검증한다(단, 리밸런싱 기준일 31일 평균 `PIT_MCap` 유효 커버리지 `< 95.0%` 시 백테스트 실행 전 즉시 중단).
  - **Step 0-B (KIS 60거래일 외국인·기관 수급 보충)**: 확정된 `PIT_MCap` 상위 `150`종목 누적 유니버스를 대상으로 IS 연 4회 리밸런싱 기준일 직전 `60`거래일 수급(`data/flow_cache_oos`, `FHPTJ04160001`, 백만 원 → `× 1,000,000.0`) 누락분을 `KisCallGate` 하에 보충하고 `data/exports/flow_cache_h005_is_manifest.json` SHA-256을 고정한다.
- 유니버스 정의(사전 고정, 기준일 `D`, 룩어헤드 0):
  1. KRX 6자리 보통주 (`len(code) == 6 and code.isdigit() and code.endswith("0")`).
  2. `PIT_MCap(i, D)` 상위 `150`종목 (`available_date <= D` 최신 `stockTotqySttus` 보통주 `istc_totqy > 0` × `D`일 무수정 원주가 `> 0` 기준 상위 150개).
  3. 연속 거래·유동성 하한: 기준일 `D` 이하 최근 `60`거래일 시장 달력 내 결측 봉 없는 연속 정상 거래(`open > 0`, `close > 0`, `volume >= 0`) 및 `ADTV20(i, D) >= 2,000,000,000 KRW (20억 원)`.
  4. 퀄리티 기본 건전성·신선도: `Equity_q > 0`, `Assets_q > 0`, `0.0 <= debt_ratio <= 250.0`, 최신 정기공시 `available_date`가 기준일 `D` 기준 최근 `65`거래일 이내, `OperatingIncome_TTM > 0`.
  5. 외국인·기관 60일 수급 투매(`Q1`) 배제 필터: 위 1~4 통과 후보군 내에서 `FlowIntensity60(i, D)` 하위 `25%` 분위수(`Q25`) 이하 종목 및 60일 수급 결측 종목을 제외(`FlowIntensity60(i, D) > Q25`).
- 제외 규칙(상장폐지·거래정지·ETF 등):
  - 최근 60거래일 시장 달력 내 거래정지(`open <= 0` 또는 `close <= 0` 또는 `volume < 0`) 및 행 누락(결측 봉) 종목.
  - 우선주(끝자리 `!= "0"`), 영숫자 특수종목, `ETF_CONTAMINATION_BLOCKLIST` 및 KRX ETF 브랜드명 종목.
  - 동일 `fs_div` 기준 정합한 직전 누적/연간 공시 미확보로 TTM(`12개월 합산`) 산출이 불가능한 종목(연결/별도 혼용 금지).

## 4. 피처·규칙 (동결)
- 피처 정의 (기준일 `D` 이하 공시·수급·주가만 사용, 룩어헤드 0, 가중치 튜닝 파라미터 `0개`):
  - **TTM 손익 산출 규칙** (`CFS` 우선 / `OFS` 폴백, 전 항목 동일 `fs_div` 일치):
    - 연간 공시(`11011`)인 경우: 해당 `thstrm_amount`를 12개월 TTM으로 사용 (`prev`는 `frmtrm_amount` 또는 직전 연도 동일 `fs_div` 인과 본문).
    - 분기 공시(`11013` 1Q / `11012` H1 / `11014` 3Q)인 경우: 직전 회계연도 `11011`(`available_date <= D`, 동일 `fs_div`)이 존재할 때 회계 항등식 `TTM = FY_{y-1}.thstrm + YTD_{y,q}.thstrm_add - YTD_{y,q}.frmtrm_add` 로 산출 (만약 최근 4개 단독 분기 합산과 모두 가능 시 표준 `TTM` 항등식으로 통일해 2016년 5월 16일부터 전 구간 일관 유지).
  - **QMJ 3대 기둥 횡단면 Rank Z-Score (1~4 통과 후보군 내 산출, 각 지표 `winsorize(0.01, 0.99)` 후 표준정규 Rank Z-Score 변환)**:
    1. **Profitability (`P_z`)**: `ROE = NetIncome_TTM / Equity_q`, `ROA_OP = OperatingIncome_TTM / Assets_q` 의 단순 평균 (`(z(ROE) + z(ROA_OP)) / 2`).
    2. **Safety (`S_z`)**: `NEG_LEV = -(Liabilities_q / Equity_q)`, `NEG_VOL60 = -std(ret_{t-59..t})`, 그리고 4개 이상 인과 분기 단독 `ROA_OP` 확보 시 `NEG_EARN_VOL = -std(ROA_OP_{q-7..q})` 를 포함한 가용 안전성 지표의 단순 평균.
    3. **Growth (`G_z`)**: 1년 전 TTM 확보 시 `D_ROA_OP = (OI_TTM - OI_TTM_prev) / Assets_q`, 전년 TTM 미확보 초반 분기(`2016`)는 `D_OP_YOY = (OI_q - OI_{q-4}) / Assets_q` 의 Rank Z-Score.
    - **QMJ 복합 스코어**: $QMJ\_Score_i(D) = \frac{1}{3} P_z(i, D) + \frac{1}{3} S_z(i, D) + \frac{1}{3} G_z(i, D)$
  - **60거래일 외국인·기관 순매수 강도 (배제 필터 전용)**:
    $$FlowIntensity60(i, D) = \frac{\sum_{t=D-59}^{D} (foreign\_net_{i,t} + inst\_net_{i,t}) \times 1{,}000{,}000.0}{ADTV60(i, D)}$$
- 진입/청산·레짐·스윕 규칙:
  - 기존 보유 종목이 §3 적격 조건을 모두 유지하고 당일 적격 후보군 내 `QMJ_Score` 순위 `<= buffer_rank (40)`이면 보유를 유지하며, 미달 시 `D+1`일 시가에 전량 매도한다.
  - 빈 슬롯은 신규 `QMJ_Score` 상위 종목으로 `top_k = 25`까지 충원한다(`limit_up_mode = "open"`).
  - 시장 레짐 방어: 리밸런싱 기준일 `D` 기준 `102110` `RegimeStateMachine(ma_window=200, buffer=0.02, confirm=2, min_stay=5)` 판정이 `RegimePhase.BEARISH`이면 주식 목표 노출을 `0.0`으로 설정해 `D+1`일 시가에 전량 청산하고 `130730`에 `100%` 대피한다.
  - 단기자금 ETF 스윕(`130730`): 약세장(`BEARISH`) 또는 적격 종목 수 `m < 25`로 남는 비주식 목표 비중 `1.0 - m / 25` (`no_trade_band = 0.05` 적용)를 `130730`에 스윕한다.
- 리밸런싱 주기: 자본시장법 정기공시 마감 직후 연 4회 고정 — 매년 `04-01`, `05-16`, `08-16`, `11-16` 당일 또는 직후 첫 영업일 종가(`D`) 기준 산출 → `D+1`일 시가 체결.
- 포지션 크기:
  - 초기 자본 `100,000,000 KRW` (`top_k = 25` 기준 슬롯당 약 `400만 원` 정수주 절삭 오차 최소화, 무레버리지), `weight_scheme = "inv_vol"` (`vol_lookback = 60`).
- 비용 가정:
  - 주식: 연도별 KRX 매도세율표(`get_sell_tax_rate(year, is_etf=False)`), 수수료 `0.00015`/side (`0.015%`), 슬리피지 `0.002`/side (`0.20%`).
  - 단기자금 ETF(`130730`): 매도세 면제(`is_etf=True`, `0.0`), 수수료 `0.00015`/side, 슬리피지 `0.002`/side.
  - 2배 비용 스트레스(`cost_2x`): 수수료·슬리피지·주식 매도세 각 `2.0x` (`130730` 매도세 `0.0` 유지).

## 5. 검증 구간 (3단계 프로토콜)
- 데이터셋: KRX 보통주 + `102110`/`130730` ETF + DART 확장 QMJ/주식총수 PIT + KIS 원주가 + KIS 외국인·기관 수급
- Stage 1 IS 스크리닝 구간: `2016-05-16 ~ 2023-12-31` (`7.63년`, `--allow-oos` 비활성)
- Stage 2 전 구간 / 홀드아웃 구간 (Stage 1 통과 시 1회): 전 구간 `2016-05-16 ~ 2026-12-02` (`10.55년`), 홀드아웃 단독 보조 평가 `2024-01-01 ~ 2026-12-02`
- Stage 1 통과 전 홀드아웃 봉인 방법: CLI `--allow-oos` 비활성 및 라이브러리 `allow_oos=False` 시 `end >= 2024-01-01` 실행을 즉시 `SystemExit`/`ValueError`로 차단하고, 모든 로더에 `<= end` 엄격 인과 절단을 강제한다.
- 결과 열람 후 동일 가설 사후 튜닝 금지 동의: **예**

## 6. 성공·실패 기준
- Stage 1 (IS `2016-05-16 ~ 2023-12-31`):
  1. 횡단면 Rank IC Fast-Fail 통과: 연 4회 리밸런싱 시점 적격 유니버스 내 `QMJ_Score`와 60거래일 전방 수익률(`D+1` 시가 → `D+61` 종가, `limit_up_mode="open"`) 간 스피어만 Rank IC `mean_ic >= 0.02` 및 Newey-West HAC `t_stat >= 2.0`
  2. `Sharpe >= 0.50` 및 `|MDD| <= 25.0%`
  3. 2배 비용 스트레스(`cost_2x`) `net_return_pct > 0.0%`
  4. 파라미터 지터 4종(`top_k in {20, 30}` × `buffer_rank = 40`, `top_k = 25` × `buffer_rank in {35, 45}`) 전건 `net_return_pct > 0.0%` 및 `total_trades > 0`
  5. 무작위 랭킹 플라시보(동일 적격 유니버스·연 4회 일정·`top_k = 25`·`buffer_rank = 40`·`inv_vol`·레짐·`130730` 스윕 조건에서 `QMJ_Score` 순위만 시드 `7, 17, 29, 43, 59`로 순열 치환한 중앙값) 대비 `Sharpe` 및 `net_return_pct` 동시 우위
  6. 시장 지수(`102110`) 대비 잔여 알파 `alpha_annualized > 0.0` 및 Newey-West HAC `alpha_t_stat >= 2.0`
  7. 비중첩 블록 WFO(`block_days = 126`, `purge_days = 5`) 양수 블록 비율 `>= 0.50`
  - 보조 참고 리포트(게이트 미포함, 투명성 공개): 수급 `Q1` 필터 미적용(`pure_qmj`) 비교 및 `102110` Buy&Hold 성과 병기
- Stage 2 (전 구간 `2016-05-16 ~ 2026-12-02`):
  1. Stage 1 조건 전건 충족
  2. 전역 원장 누적 `n_trials` 기준 `DSR >= 0.95`
  3. 블록 WFO(`126d + 5d`) 평가 블록 수 `>= 8` 및 양수 블록 비율 `>= 5/8 (0.625)`
  4. `not_tested == []`
  5. `2024-01-01 ~ 2026-12-02` 홀드아웃 단독 보조 평가 `net_return_pct > 0.0%` 및 `Sharpe >= 0.50`
- 최소 표본/기간: Stage 1 `>= 5.0년` (`7.63년`), Stage 2 `>= 10.0년` (`10.55년`, WFO 블록 `>= 8`)
- DSR·WFO 기준: `DSR >= 0.95`, `WFO 양수 비율 >= 0.50` (Stage 1) / `>= 0.625` (Stage 2)
- 생존 편향·비용 2배 스트레스: 상장폐지 포함 시드 전체 PIT 재무·주식총수·원주가·수급 보충 + 왕복 비용(주식 매도세 포함) `2.0x` 순수익 `> 0.0%`

## 7. 다중검정·trial 계획
- 예상 trial 수: Stage 1 IS 평가 `+1` (현재 원장 `24` → `25`), Stage 1 통과 시 Stage 2 전 구간 평가 `+1` (`26`; 홀드아웃 단독 보조 평가 및 `pure_qmj` 참고 비교는 원장 별도 행 미산입). Stage 1 탈락 시 총 `+1`회(`25`)로 종료한다.
- ledger 기록 방법: `docs/research/experiment_ledger.jsonl`에 `ExecutorMode.PAPER_ONLY`, 동결 설정, `config_fingerprint`, Stage 1/2 판정, `not_tested`/`measured_failures` 분리 기록을 1행 append한다.
- 중간 peek 금지: Step 0 재무·주식총수·원주가·수급 수집 및 단위 테스트 단계에서는 실제 주가 수익률·IC·자산곡선을 일체 계산하지 않는다.

## 8. 중단 규칙
- 데이터 결함 시:
  1. Step 0-A1 완료 후 시드 내 정기공시 이벤트 대비 QMJ 확장 재무(자본·자산·영업이익·순이익) 커버리지가 `95.0%` 미만이면 중단·보고한다.
  2. Step 0-A2 완료 후 IS 연 4회 리밸런싱 시점(31일) 기준 PIT 시가총액 산출 커버리지(또는 액면분할 보정 정합률)가 `95.0%` 미만이면 중단·보고한다.
  3. Step 0-B 완료 후 IS 연 4회 리밸런싱 시점 PIT 시가총액 상위 `150` 보통주의 최근 `60`거래일 수급 보유율이 `98.0%` 미만이면 백테스트를 실행하지 않고 중단·보고한다.
- 차단/쿼터 실패 시: OpenDART 일일 쿼터(`18,000`회) 및 `KisCallGate`(일 `20,000`회 상한·쿨다운)를 준수하며 중단 지점부터 재개를 완료한 뒤 진행한다.
- 가설 기각 시: 임계값·피처·기간 사후 수정 없이 `docs/research/hypothesis-registry.md`에서 `closed` 상태로 전환하고 잔여 백로그 후보(`CAND-BUYBACK-INSIDER`) 또는 신규 리서치 방향으로 전환한다.

## 9. 코드·설정 fingerprint
- git commit: `d7677c3` (사전 등록 기준 커밋)
- config hash: `d7a52896a5a4b723a0dae983d92ab374f98813ee8be6b90f1136034bc4bf0401` (아래 동결 설정 SHA-256)
```json
{
  "hypothesis_id": "H-005",
  "capital": 100000000,
  "pit_mcap_top_n": 150,
  "min_adtv20": 2000000000,
  "pit_max_debt_ratio": 250.0,
  "filing_freshness_trading_days": 65,
  "require_positive_ttm_oi": true,
  "qmj_pillars": ["profitability", "safety", "growth"],
  "qmj_winsor_limits": [0.01, 0.99],
  "flow_window": 60,
  "flow_exclude_bottom_quantile": 0.25,
  "rebalance_month_days": ["04-01", "05-16", "08-16", "11-16"],
  "top_k": 25,
  "buffer_rank": 40,
  "weight_scheme": "inv_vol",
  "vol_lookback": 60,
  "regime_benchmark_etf": "102110",
  "regime_ma_window": 200,
  "regime_buffer": 0.02,
  "regime_confirm": 2,
  "regime_min_stay": 5,
  "idle_sweep_etf": "130730",
  "no_trade_band": 0.05,
  "limit_up_mode": "open",
  "commission_rate": 0.00015,
  "slippage_rate": 0.002,
  "etf_sell_tax_rate": 0.0,
  "ic_horizon_days": 60
}
```
- 데이터 manifest SHA-256:
  - 기존 DART PIT 연간 as-filed (`data/exports/dart_pit_asfiled_20261203.json`): `02ec3aed1245e0dfe92bea9cde4523a997385eff5f7aecb36224d34db1c336c7`
  - 기존 DART PIT OOS 연간 (`data/exports/dart_pit_oos_20261202.json`): `052674f60cc72e185e1575a41df2496ee9c16f0cf77d8f4d44bb566858b6f738`
  - 기존 H-004 분기 DART PIT (`data/exports/dart_pit_quarterly_h004_is.json`): `2495cda14a615787a58434ea799eeb396796d956171198f502c0f6c825ec700b`
  - 기존 H-004 KIS 수급 백필 (`data/exports/flow_cache_h004_is_manifest.json`): `0b1c78e26b3245a5f0bb0ef4ca0c832cf23616fa54d1a728f27551290cadfb95`
  - 주식 OOS OHLCV manifest (`data/exports/ohlcv_stocks_oos_manifest.json`): `8485d2d683184859f1b474f78e100a677bc0a8481c4e6d4eddc66833b31c18e8`
  - ETF OOS OHLCV manifest (`data/exports/ohlcv_etf_oos_manifest.json`): `aeab02fe1cbe26590dfa93372f8b212421f38ad2dab9a5bd7aa5dbf3503338d7`
  - 신규 Step 0 산출물 확정 SHA-256 (Stage 1 IS 실행 전 고정):
    - OpenDART QMJ 확장 재무 (`data/exports/dart_pit_qmj_h005_is.json`, 커버리지 `96.13%` / `56,602`건): `fdd2a82da8ac785c33380b0b1fe226b786fa4f0cf23cae3ef1f1b78f7952ba9f`
    - PIT 시가총액(`stockTotqySttus` + KIS 무수정 원주가, `data/exports/pit_mcap_h005_is.json`, 커버리지 `98.42%` / `17,537`건 · `871`종목): `11a793bc9ab88c317a541921ba6ee2d2cd6500ac064a07c310f411bb1c4be2e4`
    - KIS 60일 수급 캐시 (`data/exports/flow_cache_h005_is_manifest.json`, 보충 후 커버리지 `99.46%` / `5,586`파일): 매니페스트 내 `sha256 = a3306c535288a37247f989403dbc53760e1c84d4e4510003972f6fefeab8ff16` (매니페스트 파일 `sha256 = 805fbdca9aeceb06fa0b4b73c39f9f1d5676a22046925a10544e838538c088d8`)

## 10. 결과 (평가 후 append)
- 실행일: `2026-12-06` (Stage 1 IS 1회 공식 평가, `--allow-oos` 비활성, `ExecutorMode.PAPER_ONLY`)
- 데이터 커버리지: QMJ `96.13%` (`0.961332`) / PIT 시가총액 `98.42%` (`0.984182`, `delisted_fallback_codes = 0`) / KIS 60일 수급 `99.46%` (패널 시 `1.0000`)
- 결과 (`docs/research/h005-is-20261206.json`, `experiment_ledger.jsonl` `n_trials = 25`):
  - 전략 (`H-005` Q1 배제): Net `-17.37%` (`CAGR -2.47%`), `Sharpe = -0.14`, `MDD = -43.13%`, `Total Trades = 269` (`total_fees = 7,089,353 KRW`)
  - 보조 비교: `pure_qmj` Net `-14.85%` (`CAGR -2.09%`, `Sharpe = -0.12`, `MDD = -42.27%`, `Trades = 205`), `102110 Buy&Hold` `+76.39%`
  - Stage 1 7종 게이트 (`1/7` 통과, **6/7 + IC Fast-Fail FAIL**):
    1. `H60 Rank IC`: `-0.0114` (`HAC t = -0.64`) < `0.02 / t >= 2.0` → **FAIL**
    2. `Sharpe & |MDD|`: `-0.14 < 0.50`, `43.13% > 25.0%` → **FAIL**
    3. `cost_2x`: `-24.49% <= 0.0%` → **FAIL**
    4. 파라미터 지터 4종: `k20_b40 = -23.75% (214)`, `k30_b40 = -15.45% (330)`, `k25_b35 = -21.78% (274)`, `k25_b45 = -19.51% (266)` → **FAIL**
    5. 플라시보 중앙값 우위: 전략(`-0.14 / -17.37%`) < 플라시보(`Sharpe -0.07 / -12.85%`) → **FAIL**
    6. 잔여 알파(vs `102110`): `alpha_annualized = -5.94%`, `alpha_t_stat = -1.60` → **FAIL**
    7. 블록 WFO (`126d + 5d`): `7/14 = 0.5000 >= 0.50` → **PASS**
  - 다중검정 지표: `DSR = 0.0088` (`n_trials = 25`), `not_tested = ["oos_not_evaluated"]`
- 판정: **기각 (`closed`)** — Stage 1 미달로 `2024-01-01` 이후 홀드아웃 미열람·미실행 상태에서 즉시 종결
- 후속 조치: 사후 튜닝 금지, `docs/research/hypothesis-registry.md` `closed` 전환 및 잔여 백로그(`CAND-BUYBACK-INSIDER`) 검토 대기
