# 가설 사전 등록 명세서: H-004

> 작성일: 2026-12-06 (KST)  
> 정책 기준: `docs/research/oos-policy-20261205.md` v2.0

## 0. 식별자
- ID: `H-004` (`H-20261206-dart-pead-flow-filter`)
- 제목: DART 분기 영업이익 서프라이즈 드리프트(PEAD) + PIT 자본총계 상위 200 유니버스 + 외국인·기관 투매(`Q1`) 배제 필터 (연 4회 공시 시즌 리밸런싱)
- 등록일: 2026-12-06
- 작성자: AI Agent + Human Operator
- 상태: `closed` (Stage 1 IS 탈락 · `2024+` 홀드아웃 미열람 종결)

## 1. 가설 (반증 가능)
- 한 문장: KRX 6자리 보통주 중 DART PIT 기준 자본총계(`equity`) 상위 200종목(`ADTV20 >= 20억 원`, `0 <= debt_ratio <= 250%`, 당분기 단독 영업이익 `> 0`, 최근 65거래일 이내 공시) 내에서, 법정 정기공시 마감 직후 연 4회(`04-01`, `05-16`, `08-16`, `11-16` 직후 첫 영업일) 최근 20거래일 외국인·기관 합산 순매수 강도 하위 20%(`Q1`) 투매 종목을 배제한 뒤 자본총계 대비 분기 단독 영업이익 전년동기 개선폭(`SUE_OP = (OI_q - OI_{q-4}) / Equity_q > 0`) 상위 15종목에 동일비중 초저회전 투자하고 약세장(`BEARISH`) 및 미충족 슬롯 자금을 `130730` 단기자금 ETF로 스윕하면, 거래비용·매도세 차감 후 무작위 랭킹 플라시보 및 시장 벤치마크(`102110`) 대비 유의한 잔여 알파(`alpha_t_stat >= 2.0`)와 다중검정 보정 성과(`DSR >= 0.95`)를 달성한다.
- 예상 방향: 연 4회 리밸런싱 시점 60거래일 전방 횡단면 Rank IC 양수(`mean_ic >= 0.02`, `HAC t >= 2.0`), 무작위 랭킹 플라시보 대비 높은 Sharpe·순수익률, `102110` 대비 양(+)의 연환산 잔여 알파(`alpha_t_stat >= 2.0`), `|MDD| <= 25.0%`.
- 반증 조건:
  1. Stage 1 IS(`2016-05-16 ~ 2023-12-31`, `7.63년`) 게이트 중 1건이라도 미달하면 `2024-01-01 ~ 2026-12-02` 홀드아웃을 열람하지 않고 즉시 기각(`closed`)한다.
  2. Stage 1 통과 후 동결 평가한 전 구간(`2016-05-16 ~ 2026-12-02`, `10.55년`)에서 `DSR < 0.95` 또는 블록 WFO 양수 비율 `< 5/8 (0.625)`이거나, 홀드아웃 단독 보조 평가(`2024-01-01 ~ 2026-12-02`)에서 `net_return_pct <= 0%` 또는 `Sharpe < 0.50`이면 기각(`closed`)한다.

## 2. 메커니즘·선행 근거
- 경제적/행동적 근거:
  - KRX 시장의 애널리스트 커버리지 편중과 개인 비중 과다로 인해 분기 실적 서프라이즈(`SUE_OP`)가 공시 당일에 즉시 가격에 반영되지 않고 이후 약 60거래일에 걸쳐 기관 리밸런싱과 함께 지연 드리프트(PEAD)를 형성한다.
  - `H-002` 사후 분석에서 확인된 외국인·기관 수급의 하방 예측력(`H20 Rank IC = +0.1409`, `60d IC = +0.1791`, 하위 분위 `Q1 = -2.577%/20d`)을 롱 집중 스코어가 아닌 **공시 직후 "뉴스에 팔아라(Sell the News)" 설거지·투매(`Q1`) 종목 차단 필터**로 전환한다.
  - `ADTV20` 상위 풀 대신 `DART PIT 자본총계(equity) 상위 200`을 기초 유니버스로 사용하여 단기 테마주 역선택을 원천 차단하고, 연 4회 공시 마감 직후 초저회전 + `top_k = 15` 분산 + `buffer_rank = 25`로 KRX 현물 매도세·슬리피지와 개별주 꼬리 위험을 동시에 억제한다.
- 선행 연구·관찰:
  - `H-001`은 Stage 1 통과 및 전 구간 `DSR = 0.9418`까지 도달했으나 `0.95` 기준에 미달해 `closed`되었다.
  - `H-002`는 수급 예측력(`H20 IC = +0.1409`)과 플라시보 우위를 확인했으나 `ADTV20` 거래대금 상위 100 풀의 역선택(`All = -0.609%/20d`)과 월간 `top_k = 5` 고회전 비용으로 Stage 1에서 기각(`closed`)됐다.
  - `H-003`은 Stage 1 7종 게이트 중 6종을 통과했으나 무레버리지 `target_vol = 8%` 제약 하에 연간 수익률(`CAGR +3.56%`)이 억제되어 `102110` 대비 잔여 알파 유의성(`alpha_t_stat = 1.61 < 2.0`) 문턱에서 기각(`closed`)됐다.
- 이 가설이 기존 가설(`H-001 ~ H-003`)과 다른 점:
  1. **PIT 자본총계 상위 200 기초 유니버스**: 거래대금 급증(`ADTV20`) 랭킹이 아니라 `2015~2022` 누적 고유 `275`종목 수준의 초안정 `DART PIT equity` 상위 200을 기초 풀로 삼고, `ADTV20 >= 20억 원`은 최소 유동성 하한으로만 사용한다.
  2. **단일 펀더멘털 분기 실적 서프라이즈 (`SUE_OP`)**: 수급·기술지표 가중치 파라미터가 `0개`인 단일 회계 서프라이즈 지표 `(OI_q - OI_{q-4}) / Equity_q`로 순위를 산정한다.
  3. **수급의 역할 전환(롱 스코어 → `Q1` 투매 배제 확인 필터)**: 외국인·기관 수급을 상위 집중 선택이 아니라 하위 `20%`(`Q1`) 설거지·정보악재 종목 배제 게이트로만 사용한다.
  4. **공시 시즌 고정 연 4회 리밸런싱 + 15종목 분산**: `rebalance_days = 20` 월간 회전 대신 자본시장법 정기공시 마감 직후(`04-01`, `05-16`, `08-16`, `11-16`) 연 4회 리밸런싱과 `top_k = 15`, `buffer_rank = 25`를 고정 적용한다.

## 3. 데이터·유니버스
- 가격 원천:
  - Stage 1 IS 주식: `data/shared_cache/krx_stocks_v3` (`2,966`개 보통주, 상장폐지 포함, `<= 2023-12-28`)
  - Stage 2 전 구간 주식: `data/shared_cache/krx_stocks_oos` (`3,453`개 종목, `data/exports/ohlcv_stocks_oos_manifest.json`)
  - 레짐 벤치마크(`102110`) 및 현금 스윕(`130730`): `data/shared_cache/krx_etf` (IS) / `data/shared_cache/krx_etf_oos` (전 구간, `data/exports/ohlcv_etf_oos_manifest.json`)
- 재무/수급 원천 및 필수 선행 보충 (Step 0, 백테스트·수익률 조회 0건):
  - 보유 자산: PostgreSQL `dart` 스키마 내 연간 `11011` (`dart.filing`/`dart.pit_metric` `24,293`건, `2,768`종목, `equity` 99.6%·`operating_income` 99.9% 완비) 및 정기공시 Census `dart.filing_event` (`11011`/`11012`/`11013`/`11014`, `2006~2026`, 분기 정정률 `6.7~8.2%`), KIS 수급 캐시 `data/flow_cache_oos` (`1,637`종목, PIT 자본총계 상위 200 누적 `275`종목 중 `198`종목 = `72.0%` 기확보).
  - **Step 0-A (OpenDART 분기 재무 PIT 보충)**: OpenDART `fnlttMultiAcnt.json` (1회 최대 100개사 일괄 조회, 일일 쿼터 `18,000`회)을 사용해 PIT 자본총계 상위 200 누적 유니버스(`2015~2023` IS `275`개사; Stage 2 통과 시 `2024~2026` 별도 확장)의 `11013`(1Q)·`11012`(H1)·`11014`(3Q)·`11011`(FY) 영업이익·자본총계·부채총계를 수집하고, `rcept_no` 기반 접수일(`available_date = rcept_dt`, 후행 정정 유출 원천 차단) 및 `CFS` 우선/`OFS` 폴백 규칙으로 `data/exports/dart_pit_quarterly_h004_is.json` 및 SHA-256 매니페스트를 생성한다(예상 호출 수 약 `110~180`회).
  - **Step 0-B (KIS 외국인·기관 수급 보충)**: PIT 자본총계 상위 200 누적 `275`개사 중 캐시 누락 `77`개사에 대해 `KisCallGate` 준수 하에 IS 구간(`2016-01-01 ~ 2023-12-31`) 외국인·기관 순매수 수급(`FHPTJ04160001`, 백만 원 단위 → `× 1,000,000.0` 원화 환산)을 보충하고 `data/exports/flow_cache_h004_is_manifest.json` SHA-256을 고정한다.
- 유니버스 정의(사전 고정, 기준일 `D`, 룩어헤드 0):
  1. KRX 6자리 보통주 (`len(code) == 6 and code.isdigit() and code.endswith("0")`, ETF·우선주·영숫자 특수종목 제외).
  2. PIT 자본총계 상위 `200`종목 (`available_date <= D` 최신 유효 DART 공시상 `equity > 0` 기준 상위 200개).
  3. 유동성 하한: 기준일 `D` 이하 최근 20거래일 연속 정상 거래(`open > 0`, `close > 0`) 및 `ADTV20 >= 2,000,000,000 KRW (20억 원)`.
  4. 재무 건전성·흑자·공시 신선도: `0.0 <= debt_ratio <= 250.0`, 최신 정기공시 접수일이 기준일 `D` 기준 최근 `65`거래일 이내, 당분기 단독 영업이익 `OI_q > 0`, 전년동기 동일 분기 `OI_{q-4}` 존재, `OI_q > OI_{q-4}` (`SUE_OP > 0`).
  5. 외국인·기관 투매(`Q1`) 배제 확인 필터: 위 1~4를 통과한 후보군 내에서 최근 20거래일 외국인·기관 합산 순매수 강도 `FlowIntensity20(i, D) = sum_{t=D-19..D}(NetFlowKRW_{i,t}) / ADTV20(i, D)`가 하위 `20%` 분위수(`Q20`) 이하인 종목을 제외(`FlowIntensity20(i, D) > Q20`).
- 제외 규칙(상장폐지·거래정지·ETF 등):
  - 최근 20거래일 내 거래정지(`open <= 0` 또는 `close <= 0`) 또는 결측 봉이 있는 종목.
  - 우선주(종목코드 끝자리 `!= "0"`), 영숫자 특수종목, `ETF_CONTAMINATION_BLOCKLIST`(`069500`, `143850`, `152380`, `132030`, `130730`, `138230`, `102110`) 및 KRX ETF 브랜드명 종목.
  - 동일 `fs_div` 기준 정합한 직전 3분기 누적(`Q3_thstrm_add_amount`, `Q3_frmtrm_add_amount`) 미확보로 4분기 단독 영업이익 산출이 불가능한 종목(연결/별도 또는 누적/단독 기간 혼용 금지).

## 4. 피처·규칙 (동결)
- 피처 정의 (기준일 `D` 이하 공시·수급·주가만 사용, 룩어헤드 0):
  - 분기 단독 영업이익 산출 (`CFS` 우선/`OFS` 폴백, 전년동기 비교 시 동일 `fs_div` 일치 필수):
    - `11013` (1Q): `thstrm_amount` vs `frmtrm_amount`
    - `11012` (2Q): 3개월 단독 `thstrm_amount` vs `frmtrm_amount` (부재 시 `thstrm_add_amount - Q1_thstrm_amount` vs 전년동기)
    - `11014` (3Q): 3개월 단독 `thstrm_amount` vs `frmtrm_amount` (부재 시 `thstrm_add_amount - H1_thstrm_add_amount` vs 전년동기)
    - `11011` (4Q): `FY_thstrm_amount - Q3_thstrm_add_amount` vs `FY_frmtrm_amount - Q3_frmtrm_add_amount` (정합한 Q3 누적 부재 시 제외)
  - 단일 펀더멘털 서프라이즈 스코어 (`SUE_OP`, 가중치 파라미터 `0개`):
    $$SUE\_OP_i(D) = \frac{OI_{i,q} - OI_{i,q-4}}{Equity_{i,q}} > 0$$
  - 외국인·기관 순매수 강도 (배제 필터 전용):
    $$FlowIntensity20(i, D) = \frac{\sum_{t=D-19}^{D} (foreign\_net_{i,t} + inst\_net_{i,t}) \times 1{,}000{,}000.0}{ADTV20(i, D)}$$
- 진입/청산·레짐·스윕 규칙:
  - 기존 보유 종목이 §3 적격 조건을 모두 유지하고 당일 적격 후보군 내 `SUE_OP` 순위 `<= buffer_rank (25)`이면 보유를 유지하며, 미달 시 `D+1`일 시가에 전량 매도한다.
  - 빈 슬롯은 신규 `SUE_OP` 상위 종목으로 `top_k = 15`까지 충원한다(`limit_up_mode = "open"`: `D+1`일 시가 상한가 종목 매수 스킵 후 차순위 적격 종목 승계, 거래정지 시 매도 이연).
  - 시장 레짐 방어: 리밸런싱 기준일 `D` 기준 `102110` `RegimeStateMachine(ma_window=200, buffer=0.02, confirm=2, min_stay=5)` 판정이 `RegimePhase.BEARISH`이면 주식 목표 노출을 `0.0`으로 설정해 `D+1`일 시가에 전량 청산하고 `130730`에 `100%` 대피한다.
  - 단기자금 ETF 스윕(`130730`): 약세장(`BEARISH`) 또는 적격 종목 수 `m < 15`로 남는 비주식 목표 비중 `1.0 - m / 15` (`no_trade_band = 0.05` 적용)를 `130730`에 스윕하며, 주식 신규 매수 필요 시 `130730` 초과분을 `D+1`일 시가에 우선 매도해 현금을 확보한다.
- 리밸런싱 주기: 자본시장법 정기공시 마감 직후 연 4회 고정 — 매년 `04-01`, `05-16`, `08-16`, `11-16` 당일 또는 직후 첫 영업일 종가(`D`) 기준 산출 → `D+1`일 시가 체결.
- 포지션 크기:
  - 초기 자본 `50,000,000 KRW`, 목표 보유 종목 수 `top_k = 15`, 종목당 동일비중 `1/15 ≈ 6.67%` (슬롯당 약 `333만 원`, 무레버리지).
- 비용 가정:
  - 주식: 연도별 KRX 매도세율표(`get_sell_tax_rate(year, is_etf=False)`), 수수료 `0.00015`/side (`0.015%`), 슬리피지 `0.002`/side (`0.20%`).
  - 단기자금 ETF(`130730`): 매도세 면제(`is_etf=True`, `0.0`), 수수료 `0.00015`/side, 슬리피지 `0.002`/side.
  - 2배 비용 스트레스(`cost_2x`): 수수료·슬리피지·주식 매도세 각 `2.0x` (`130730` 매도세 `0.0` 유지).

## 5. 검증 구간 (3단계 프로토콜)
- 데이터셋: KRX 보통주 + `102110`/`130730` ETF + DART 분기·연간 PIT + KIS 외국인·기관 수급
- Stage 1 IS 스크리닝 구간: `2016-05-16 ~ 2023-12-31` (`7.63년`, OpenDART 재무 API 시작 연도 2015년 특성상 `2016 1Q`가 `2015 1Q`와 100% 정합한 최초 전년동기 단독 분기 비교 시점)
- Stage 2 전 구간 / 홀드아웃 구간 (Stage 1 통과 시 1회): 전 구간 `2016-05-16 ~ 2026-12-02` (`10.55년`), 홀드아웃 단독 보조 평가 `2024-01-01 ~ 2026-12-02`
- Stage 1 통과 전 홀드아웃 봉인 방법: CLI `--allow-oos` 비활성 및 라이브러리 `allow_oos=False` 시 `end >= 2024-01-01` 실행을 즉시 `SystemExit`/`ValueError`로 차단하고, 가격·수급·DART 로더 모두 `<= end` 엄격 인과 절단을 강제한다.
- 결과 열람 후 동일 가설 사후 튜닝 금지 동의: **예**

## 6. 성공·실패 기준
- Stage 1 (IS `2016-05-16 ~ 2023-12-31`):
  1. 횡단면 Rank IC Fast-Fail 통과: 연 4회 리밸런싱 시점 적격 유니버스 내 `SUE_OP`와 60거래일 전방 수익률(`D+1` 시가 → `D+61` 종가, `limit_up_mode="open"`) 간 스피어만 Rank IC `mean_ic >= 0.02` 및 Newey-West HAC `t_stat >= 2.0`
  2. `Sharpe >= 0.50` 및 `|MDD| <= 25.0%`
  3. 2배 비용 스트레스(`cost_2x`) `net_return_pct > 0.0%`
  4. 파라미터 지터 4종(`top_k in {12, 18}` × `buffer_rank = 25`, `top_k = 15` × `buffer_rank in {20, 30}`) 전건 `net_return_pct > 0.0%` 및 `total_trades > 0`
  5. 무작위 랭킹 플라시보(동일 적격 유니버스·연 4회 일정·`top_k = 15`·`buffer_rank = 25`·레짐·`130730` 스윕 조건에서 `SUE_OP` 순위만 고정 시드 `7, 17, 29, 43, 59`로 순열 치환한 중앙값) 대비 `Sharpe` 및 `net_return_pct` 동시 우위
  6. 시장 지수(`102110`) 대비 잔여 알파 `alpha_annualized > 0.0` 및 Newey-West HAC `alpha_t_stat >= 2.0`
  7. 비중첩 블록 WFO(`block_days = 126`, `purge_days = 5`) 양수 블록 비율 `>= 0.50`
  - 보조 참고 리포트(게이트 미포함, 투명성 공개): 수급 `Q1` 필터 미적용(순수 PEAD) 비교 및 `102110` Buy&Hold 성과 병기
- Stage 2 (전 구간 `2016-05-16 ~ 2026-12-02`):
  1. Stage 1 조건 전건 충족
  2. 전역 원장 누적 `n_trials` 기준 `DSR >= 0.95`
  3. 블록 WFO(`126d + 5d`) 평가 블록 수 `>= 8` 및 양수 블록 비율 `>= 5/8 (0.625)`
  4. `not_tested == []`
  5. `2024-01-01 ~ 2026-12-02` 홀드아웃 단독 보조 평가 `net_return_pct > 0.0%` 및 `Sharpe >= 0.50`
- 최소 표본/기간: Stage 1 `>= 5.0년` (`7.63년`), Stage 2 `>= 10.0년` (`10.55년`, WFO 블록 `>= 8`)
- DSR·WFO 기준: `DSR >= 0.95`, `WFO 양수 비율 >= 0.50` (Stage 1) / `>= 0.625` (Stage 2)
- 생존 편향·비용 2배 스트레스: 상장폐지 포함 PIT 자본총계 상위 200 전수 분기 DART·KIS 수급 보충 + 왕복 비용(주식 매도세 포함) `2.0x` 순수익 `> 0.0%`

## 7. 다중검정·trial 계획
- 예상 trial 수: Stage 1 IS 평가 `+1` (현재 원장 `23` → `24`), Stage 1 통과 시 Stage 2 전 구간 평가 `+1` (`25`; 홀드아웃 단독 보조 평가 및 순수 PEAD 참고 비교는 원장 별도 행 미산입). Stage 1 탈락 시 총 `+1`회(`24`)로 종료한다.
- ledger 기록 방법: `docs/research/experiment_ledger.jsonl`에 `ExecutorMode.PAPER_ONLY`, 동결 설정, `config_fingerprint`, Stage 1/2 판정, `not_tested`/`measured_failures` 분리 기록을 1행 append한다.
- 중간 peek 금지: Step 0 분기 DART/수급 보충 및 단위 테스트 단계에서는 실제 주가 수익률·IC·자산곡선을 일체 계산하지 않는다.

## 8. 중단 규칙
- 데이터 결함 시:
  1. Step 0-A 완료 후 PIT 자본총계 상위 200 누적 유니버스의 IS(`2015~2023`) 분기·연간 DART 커버리지가 `95.0%` 미만이면 백테스트를 실행하지 않고 중단·보고한다.
  2. Step 0-B 완료 후 IS 연 4회 리밸런싱 시점 PIT 자본총계 상위 200 보통주의 최근 20거래일 수급 보유율이 `98.0%` 미만이면 백테스트를 실행하지 않고 중단·보고한다.
- 차단/쿼터 실패 시: OpenDART 일일 쿼터(`18,000`회) 및 `KisCallGate`(일 `20,000`회 상한·쿨다운)를 준수하며 중단 지점부터 재개를 완료한 뒤 진행한다.
- 가설 기각 시: 임계값·피처·기간 사후 수정 없이 `docs/research/hypothesis-registry.md`에서 `closed` 상태로 전환하고 차기 백로그(`CAND-BUYBACK-INSIDER`, `CAND-PITMCAP-QMJ-NEGFLOW`) 검토로 이동한다.

## 9. 코드·설정 fingerprint
- git commit: `d7677c3` (사전 등록 기준 커밋)
- config hash: `599eb2e0471bd81a3bbd7660ac6a631eac12ee5eb6af2cad45a59a0d31a3eb44` (`H004Config` JSON 기반 SHA-256)
```json
{
  "hypothesis_id": "H-004",
  "capital": 50000000,
  "pit_equity_top_n": 200,
  "min_adtv20": 2000000000,
  "pit_max_debt_ratio": 250.0,
  "filing_freshness_trading_days": 65,
  "require_positive_quarter_oi": true,
  "require_positive_sue_op": true,
  "flow_window": 20,
  "flow_exclude_bottom_quantile": 0.20,
  "rebalance_month_days": ["04-01", "05-16", "08-16", "11-16"],
  "top_k": 15,
  "buffer_rank": 25,
  "weight_scheme": "equal",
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
  - 주식 OOS OHLCV manifest (`data/exports/ohlcv_stocks_oos_manifest.json`): `8485d2d683184859f1b474f78e100a677bc0a8481c4e6d4eddc66833b31c18e8`
  - ETF OOS OHLCV manifest (`data/exports/ohlcv_etf_oos_manifest.json`): `aeab02fe1cbe26590dfa93372f8b212421f38ad2dab9a5bd7aa5dbf3503338d7`
  - 기존 수급 보충 manifest (`data/exports/flow_cache_h002_is_manifest.json`): `0ebbb331b867f352b6b22fd99f3d763a198afafaf57b7f5bf953b3de3062ee65`
  - H-004 Step 0-A 분기 DART PIT (`data/exports/dart_pit_quarterly_h004_is.json`, `38,328`건/`2,525`종목, `coverage = 0.973811`, `data/exports/dart_pit_quarterly_h004_is.manifest.json`): `2495cda14a615787a58434ea799eeb396796d956171198f502c0f6c825ec700b`
  - H-004 Step 0-B KIS 수급 백필 (`data/exports/flow_cache_h004_is_manifest.json`, `4,942`파일, `post_avg_coverage = 0.9877`, 보충 `2,016`파일/`79,379`행): `0b1c78e26b3245a5f0bb0ef4ca0c832cf23616fa54d1a728f27551290cadfb95`

## 10. 결과 (평가 후 append)
- 실행일: 2026-12-06 (`2016-05-16 ~ 2023-12-31` IS 전용 1회 평가, `--allow-oos` 비활성, `ExecutorMode.PAPER_ONLY`)
- 리포트: `docs/research/h004-is-20261206.md` / `docs/research/h004-is-20261206.json` (`experiment_ledger.jsonl` Line `24`, `n_trials = 24`)
- Step 0 데이터 검증:
  - DART 분기 PIT 커버리지 `0.973811 (>= 0.95)`, KIS 수급 평균 커버리지 `0.987742 (>= 0.98)`
- 실측 결과 (`H-004` vs 보조 비교):
  - **H-004 (`Q1` 배제)**: 순수익률 `-16.53%`, CAGR `-2.34%`, `Sharpe = -0.05`, `MDD = -52.33%`, 거래 `205`회 (`total_fees = 4,825,765 KRW`)
  - **보조 비교**: `pure_pead`(`Q1` 미배제) `-4.60%` (`Sharpe 0.05`, `MDD -50.63%`, `192`회) / `102110 Buy&Hold` `+76.39%`
  - **Stage 1 게이트 (1/7 통과, 6종 탈락 + `oos_blocked`)**:
    1. `H60 Rank IC`: `-0.0211` (`HAC t = -2.26`, `passed=False`) — `stage1:h60_rank_ic` **FAIL**
    2. `Sharpe / MDD`: `-0.05 / -52.33%` — `stage1:sharpe_below_min`, `stage1:mdd_exceeds_limit` **FAIL**
    3. `cost_2x`: `-24.83%` — `stage1:cost_2x_non_positive` **FAIL**
    4. 파라미터 지터 4종: `k12_b25=-11.77%`, `k15_b20=-4.10%`, `k15_b30=-10.90%`, `k18_b25=-16.41%` — `stage1:jitter_failed` **FAIL**
    5. 플라시보 5종 중앙값: `Sharpe = -0.04 / Net = -11.49%` (미달) — `stage1:placebo_not_beaten` **FAIL**
    6. `102110` 대비 잔여 알파: `alpha_ann = -5.95%`, `alpha_t_stat = -1.16` — `stage1:residual_alpha` **FAIL**
    7. 블록 WFO (`126d + 5d`): `7/14 = 0.5000 >= 0.50` (`mean_block_sharpe = 0.3994`, `worst_block_mdd = -35.32%`) — **PASS**
  - `DSR (n_trials=24) = 0.0169`, `not_tested = ["oos_not_evaluated"]`, `holdout_summary = null`
- 판정: **Stage 1 FAIL → 즉시 기각 (`closed`, `2024-01-01 ~ 2026-12-02` 홀드아웃 미열람)**
- 후속 조치: 임계값·피처 사후 수정 없이 `H-004` 종료 (`closed`). 잔여 백로그 후보(`CAND-BUYBACK-INSIDER`, `CAND-PITMCAP-QMJ-NEGFLOW`) 검토 여부는 사용자 확인 후 결정.
