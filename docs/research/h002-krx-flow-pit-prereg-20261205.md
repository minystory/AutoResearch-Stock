# 가설 사전 등록 명세서: H-002

> 작성일: 2026-12-05 (KST)
> 정책 기준: `docs/research/oos-policy-20261205.md` v2.0

## 0. 식별자
- ID: `H-002` (`H-20261205-krx-flow-pit-swing`)
- 제목: KRX 외국인·기관 수급 지속성 + DART PIT 재무 건전성 결합 5종목 집중 스윙 (단기자금 ETF 스윕 방어)
- 등록일: 2026-12-05
- 작성자: AI Agent + Human Operator
- 상태: `closed` (Stage 1 IS 탈락 — 2024+ 홀드아웃 미열람)

## 1. 가설 (반증 가능)
- 한 문장: 한국 유동성 상위 보통주 중 DART PIT 공시상 영업흑자·건전 부채비율이 확인된 기업군 내에서, 최근 20거래일 외국인·기관 합산 순매수 강도와 일별 순매수 지속성이 높은 상위 5종목에 월간 리밸런싱으로 집중 투자하고 시장 약세장(`BEARISH`) 및 미충족 슬롯 자금을 단기자금 ETF(`130730`)에 스윕하면, 거래비용 차감 후 무작위 종목 선택 및 시장 지수(`102110`) 대비 유의한 잔여 알파(`alpha_t_stat >= 2.0`, `DSR >= 0.95`)를 창출한다.
- 예상 방향: 양(+)의 20거래일 횡단면 Rank IC, 무작위 랭킹 플라시보 대비 높은 Sharpe·순수익률, 시장 베타 제거 후 양(+)의 연환산 잔여 알파(`alpha_t_stat >= 2.0`).
- 반증 조건:
  1. Stage 1 IS(`2016-04-01 ~ 2023-12-31`)에서 게이트 조건 중 하나라도 미달하면 `2024-01-01 ~ 2026-12-02` 홀드아웃을 열람하지 않고 즉시 기각한다.
  2. Stage 1 통과 후 동결 평가한 전 구간(`2016-04-01 ~ 2026-12-02`)에서 `DSR < 0.95` 또는 `블록 WFO 양수 비율 < 5/8`이거나, 홀드아웃 단독 구간(`2024-01-01 ~ 2026-12-02`)에서 `net_return_pct <= 0%` 또는 `Sharpe < 0.50`이면 기각한다.

## 2. 메커니즘·선행 근거
- 경제적/행동적 근거: 대형·중대형 유동성 주식에서 외국인·기관의 20거래일 누적 순매수(거래대금 대비 비중 × 순매수일 빈도)는 정보 우위·분할 집행 투자자의 중기 수급 축적(institutional accumulation)에 따른 가격 드리프트를 포착한다. 여기에 DART 공시 접수일(`available_date`) 기준 영업흑자 및 부채비율 상한 게이트를 적용해 적자·부실주의 단기 숏커버 착시를 차단한다.
- 선행 연구·관찰: 기존 `H-001`과 `Strategy Discovery v2`에서 단기 역추세(`short_reversion`, `rev_20`)는 KRX 매도세·슬리피지에 잠식되었고, `low_vol_60` 10종목 소액 위성(`satellite_max_weight = 0.30`)은 고가주 슬롯 탈락(`348`건)과 플라시보 미달을 겪었다. 반면 수집 완료된 KIS 외국인·기관 수급과 DART PIT 결합 신호는 단독 전략으로 아직 평가되지 않았다.
- 이 가설이 기존 `H-001`과 다른 점:
  1. 미사용 모달리티(KIS 외국인·기관 수급 + DART PIT 긍정 확인 필터)를 정면 결합한다.
  2. `top_k = 5` 집중 배분(`slot ≈ 1,000만 원` @ 자본 5,000만 원)으로 고가 우량주 `price_exceeds_slot_skips` 병목을 해소한다.
  3. 합성 가중치 파라미터를 `0개`로 제한한다(재무·양수 수급은 하드 적격 필터로만 사용하고, 순위 산정은 단일 수급 지속성 수식으로 고정).
  4. 약세장(`BEARISH`) 대피 자금 및 적격 종목 부족 슬롯 유휴 현금을 `0%` 방치가 아니라 `130730`(KOSEF 단기자금 ETF, 매도세 면제)에 스윕하여 실전 계좌 운용과 일치시키고 6개월 약세장 방어 구간의 `Sharpe = 0.0` 판정 왜곡을 제거한다.
  5. 플라시보를 `entry_prob = 0.5` 포화 방식 대신 **동일 리밸런싱·`top_k`·`buffer_rank`·레짐·`130730` 스윕 조건에서 스코어만 난수로 치환한 무작위 랭킹 플라시보(고정 시드 `7, 17, 29, 43, 59`)** 로 공정 비교한다.

## 3. 데이터·유니버스
- 가격 원천:
  - Stage 1 IS 주식: `data/shared_cache/krx_stocks_v3`
  - Stage 2 전 구간 주식: `data/shared_cache/krx_stocks_oos` (`data/exports/ohlcv_stocks_oos_manifest.json`)
  - 레짐 지수 및 단기자금 스윕 ETF: `data/shared_cache/krx_etf` (IS) / `data/shared_cache/krx_etf_oos` (전 구간, `data/exports/ohlcv_etf_oos_manifest.json`) 내 `102110.pkl` (TIGER 200), `130730.pkl` (KOSEF 단기자금)
- 수급/재무 원천:
  - DART PIT 재무 (IS 공식): `data/exports/dart_pit_20261203.json` (`16,035` 레코드, `2,525` 종목, SHA-256 `fb7da811a981cd0f3f9dd3d75ce065e916041e3049b504bd50e45fca0ff3abd6`)
  - DART PIT 재무 (Stage 2 전 구간 공식): `data/exports/dart_pit_oos_20261202.json` (`23,606` 레코드, `2,768` 종목, SHA-256 `052674f60cc72e185e1575a41df2496ee9c16f0cf77d8f4d44bb566858b6f738`)
  - DART as-filed 보조 대조 자산(원장 미산입 무결성 확인용): `data/exports/dart_pit_asfiled_20261203.json` (`16,692` 레코드, `2,529` 종목, SHA-256 `02ec3aed1245e0dfe92bea9cde4523a997385eff5f7aecb36224d34db1c336c7`)
  - KIS 수급 캐시: `data/flow_cache_oos` (KIS `FHPTJ04160001`, `frgn_ntby_tr_pbmn` + `orgn_ntby_tr_pbmn`, 백만 원 단위 → `× 1,000,000.0` 원화 환산)
  - **필수 선행 보충 (Step 0)**: 기존 500종목 수급 캐시는 `2026-12-02` 기준 `ADTV20` 상위로 추출되어 미래 유동성 생존편향이 존재한다. 백테스트 실행 전에 `2016-04-01 ~ 2026-12-02` 일자별 인과적 PIT 유동성 상위 `100` 보통주에 1회 이상 편입된 전 종목 중 캐시 누락 종목을 KIS API(`KisCallGate` 준수)로 전수 보충한다.
  - 수급 로더 규칙: `{code}_*.pkl` 포괄 캐시를 적재하되 평가 시점 `D` 이하(`df.loc[:D]`)만 인과적으로 절단하여 사용한다.
- 유니버스 정의(사전 고정):
  1. 기준일 `D` 이하 최근 20거래일 연속 정상 거래(`open > 0`, `close > 0`) 및 `ADTV20 >= 10,000,000,000 KRW (100억 원)`을 충족하는 거래대금 상위 `100종목`을 일자별 기초 유니버스로 구성한다.
  2. **DART PIT 긍정 확인 필터**: `available_date <= D`인 최신 공시가 반드시 존재(`known is not None`)하고 `operating_income > 0` AND `0.0 <= debt_ratio <= 200.0`을 동시에 충족해야 한다.
  3. **양수 수급 필터**: 최근 20거래일(`min_periods=20`) 누적 외국인·기관 순매수 원화 대금 `sum_{t=D-19..D} NetFlowKRW_{i,t} > 0`인 종목만 매수·보유 적격으로 인정한다.
- 제외 규칙(상장폐지·거래정지·ETF 등):
  - KRX 6자리 숫자 보통주(`len(code) == 6 and code.isdigit() and code.endswith("0")`)만 허용하고 `ETF_CONTAMINATION_BLOCKLIST`(`069500`, `143850`, `152380`, `132030`, `130730`, `138230`, `102110`), KRX ETF 브랜드명 종목, 우선주(끝자리 `!= "0"`), 영숫자 특수종목을 원천 제외한다.
  - 최근 20거래일 내 거래정지(`open <= 0` 또는 `close <= 0`) 또는 결측 봉이 있는 종목은 리밸런싱 후보에서 제외한다.

## 4. 피처·규칙 (동결)
- 피처 정의:
  - `NetFlowKRW_{i,t} = (foreign_net_{i,t} + inst_net_{i,t}) * 1_000_000.0`
  - `FlowIntensity20(i, D) = sum_{t=D-19..D}(NetFlowKRW_{i,t}) / ADTV20(i, D)`
  - `FlowConsistency20(i, D) = count_{t=D-19..D}(NetFlowKRW_{i,t} > 0) / 20.0`
  - `Score(i, D) = FlowIntensity20(i, D) * FlowConsistency20(i, D)` (가중치 파라미터 없는 단일 스코어)
- 진입/청산 규칙:
  - `D`일 종가 기준으로 레짐·적격 유니버스·`Score(i, D)` 순위를 계산하고 `D+1`일 시가에 체결한다.
  - 기존 보유 종목이 §3 적격 조건을 모두 유지하고 당일 적격 내 순위 `<= buffer_rank (12)`이면 보유를 유지하며, 미달 시 `D+1`일 시가에 전량 매도한다.
  - 시장 레짐 방어: `TIGER 200 (102110)` `RegimeStateMachine(ma_window=200, buffer=0.02, confirm=2, min_stay=5)` 기준 `phase == RegimePhase.BEARISH`이면 주식 목표 노출을 `0.0`으로 설정해 `D+1`일 시가에 보유 주식을 전량 청산하고 신규 진입을 차단한다.
  - 단기자금 ETF 스윕(`130730`): 약세장(`BEARISH`) 또는 적격 종목 수 `m < 5`개로 인해 남는 비주식 목표 비중 `1.0 - 0.20 * m`(무매매 밴드 `no_trade_band = 0.05` 적용)을 `130730` 시가로 매수·매도 스윕한다. 주식 신규 매수 필요 시 `130730` 초과분을 `D+1`일 시가에 먼저 매도해 현금을 확보한다.
  - 체결 가드: `limit_up_mode = "open"` (`D+1`일 시가 상한가 종목 매수 스킵 후 차순위 적격 종목 승계), 거래정지(`open <= 0`) 종목은 거래 재개 시점까지 매도를 이연한다.
- 리밸런싱 주기: `rebalance_days = 20` (20거래일 간격)
- 포지션 크기:
  - 초기 자본 `50,000,000 KRW`, 목표 보유 종목 수 `top_k = 5`, 종목당 동일 목표 비중 `0.20` (`weight_scheme = "equal"`, 슬롯당 약 `1,000만 원`)
- 비용 가정:
  - 주식: 연도별 KRX 매도세율표(`get_sell_tax_rate(year, is_etf=False)`), 수수료 `0.00015` (`0.015%/side`), 슬리피지 `0.002` (`0.20%/side`)
  - 단기자금 ETF(`130730`): 매도세 면제(`is_etf=True`, `0.0`), 수수료 `0.00015`, 슬리피지 `0.002` (보수적 동일 슬리피지 적용; 2배 비용 스트레스 시 수수료·슬리피지·주식 매도세 각 `2.0x`)

## 5. 검증 구간 (3단계 프로토콜)
- 데이터셋: KRX 보통주 + `102110`/`130730` ETF + DART PIT + KIS 외국인·기관 수급
- Stage 1 IS 스크리닝 구간: `2016-04-01 ~ 2023-12-31` (`7.75년`, FY2015 사업보고서 접수 완료 직후 시작)
- Stage 2 전 구간 / 홀드아웃 구간 (Stage 1 통과 시 1회): 전 구간 `2016-04-01 ~ 2026-12-02` (`10.67년`), 홀드아웃 단독 보조 리포트 `2024-01-01 ~ 2026-12-02`
- Stage 1 통과 전 홀드아웃 봉인 방법: CLI 기본 실행에서 `--allow-oos` 비활성(`end >= 2024-01-01` 시 즉시 `SystemExit`), 수급 로더 `df.loc[:end]` 절단 강제
- 결과 열람 후 동일 가설 사후 튜닝 금지 동의: **예**

## 6. 성공·실패 기준
- Stage 1 (IS `2016-04-01 ~ 2023-12-31`):
  1. 횡단면 Rank IC Fast-Fail 통과 (`H20` 평균 IC > 0 및 통계적 유의성 충족)
  2. `Sharpe >= 0.50` 및 `|MDD| <= 25.0%`
  3. 2배 비용 스트레스(`cost_2x`) `net_return_pct > 0.0%`
  4. 파라미터 지터 4종(`top_k in {4, 6}` × `buffer_rank = 12`, `top_k = 5` × `buffer_rank in {10, 15}`) 전건 `net_return_pct > 0.0%` 및 `total_trades > 0`
  5. 무작위 랭킹 플라시보(동일 유니버스·주기·`top_k`·`buffer_rank`·레짐·`130730` 스윕 조건, 시드 `7, 17, 29, 43, 59` 중앙값) 대비 `Sharpe` 및 `net_return_pct` 동시 우위
  6. 시장 지수(`102110`) 대비 잔여 알파 `alpha_annualized > 0.0` 및 Newey-West HAC `alpha_t_stat >= 2.0`
  7. 비중첩 블록 WFO(`block_days=126`, `purge_days=5`) 양수 블록 비율 `>= 0.50`
- Stage 2 (전 구간 `2016-04-01 ~ 2026-12-02`):
  1. Stage 1 조건 전건 충족
  2. 전역 원장 누적 `n_trials` 기준 `DSR >= 0.95`
  3. 블록 WFO 양수 블록 비율 `>= 5/8 (0.625)`
  4. `not_tested == []`
  5. `2024-01-01 ~ 2026-12-02` 홀드아웃 단독 보조 평가 `net_return_pct > 0.0%` 및 `Sharpe >= 0.50`
- 최소 표본/기간: Stage 1 `>= 5.0년` (`7.75년`), Stage 2 `>= 10.0년` (`10.67년`, WFO 블록 `>= 8`)
- DSR·WFO 기준: `DSR >= 0.95`, `WFO 양수 비율 >= 0.50` (Stage 1) / `>= 0.625` (Stage 2)
- 생존 편향·비용 2배 스트레스: PIT 유동성 상위 `100` 보통주 전 기간 수급 보충으로 생존편향 제거 + 왕복 비용 `2.0x` 순수익 `> 0.0%`

## 7. 다중검정·trial 계획
- 예상 trial 수: Stage 1 IS 평가 `+1` (현재 원장 `21` → `22`), Stage 1 통과 시 Stage 2 전 구간 평가 `+1` (`23`; 홀드아웃 단독 보조 리포트는 선택 근거가 아니므로 원장 별도 행 미산입). Stage 1 탈락 시 총 `+1`회로 종료한다.
- ledger 기록 방법: `docs/research/experiment_ledger.jsonl`에 실행 설정·결과·게이트 판정·`config_fingerprint`를 append한다.
- 중간 peek 금지: Step 0 수급 보충 및 단위 테스트 검증 단계에서는 전략 수익률·자산곡선 계산을 일체 실행하지 않는다.

## 8. 중단 규칙
- 데이터 결함 시: Step 0 완료 후 PIT 상위 100 보통주의 일평균 수급 데이터 보유율이 `98.0%` 미만이면 백테스트를 실행하지 않고 중단·보고한다.
- 차단/쿼터 실패 시: `KisCallGate`(일 20,000회 상한 및 쿨다운)를 준수하며 중단 지점부터 이어받기를 완료한 뒤 진행한다.
- 가설 기각 시: 임계값·피처·기간 사후 수정 없이 `docs/research/hypothesis-registry.md`에서 `closed` 상태로 전환하고 종료한다.

## 9. 코드·설정 fingerprint
- git commit: `d7677c3` (사전 등록 기준 커밋)
- config hash: 구현 단계에서 동결 설정 JSON 기반 SHA-256 자동 산출 및 원장 기록 (아래 동결 파라미터 고정)
```json
{
  "hypothesis_id": "H-002",
  "capital": 50000000,
  "universe_top_n": 100,
  "min_adtv20": 10000000000,
  "pit_require_known": true,
  "pit_min_operating_income_gt": 0.0,
  "pit_max_debt_ratio": 200.0,
  "flow_window": 20,
  "require_positive_net_flow": true,
  "top_k": 5,
  "buffer_rank": 12,
  "rebalance_days": 20,
  "weight_scheme": "equal",
  "idle_sweep_etf": "130730",
  "no_trade_band": 0.05,
  "regime_etf": "102110",
  "regime_ma_window": 200,
  "regime_buffer": 0.02,
  "regime_confirm": 2,
  "regime_min_stay": 5,
  "limit_up_mode": "open"
}
```
- 데이터 manifest SHA-256:
  - DART PIT IS (`data/exports/dart_pit_20261203.json`): `fb7da811a981cd0f3f9dd3d75ce065e916041e3049b504bd50e45fca0ff3abd6`
  - DART PIT OOS (`data/exports/dart_pit_oos_20261202.json`): `052674f60cc72e185e1575a41df2496ee9c16f0cf77d8f4d44bb566858b6f738`
  - DART as-filed 대조 (`data/exports/dart_pit_asfiled_20261203.json`): `02ec3aed1245e0dfe92bea9cde4523a997385eff5f7aecb36224d34db1c336c7`
  - PIT 수급 캐시 IS 공식 (`data/exports/flow_cache_h002_is_manifest.json`, `2,426`개 신규 캐시 파일·`179,643`행 보충 완료): `1098315a44961f476455dc52210cfb491de56015ed71bc4c6c799a0a5944bc42`

## 10. 결과 (평가 후 append)
- 실행일: 2026-12-05 (`n_trials = 22`, `executor_mode = paper_only`, `config_fingerprint = eaddfc3f64a467ad006b3d12328c32b14e8317215a4f4b7e847329403b46f051`)
- 리포트: `docs/research/h002-is-20261205.md`, `docs/research/h002-is-20261205.json`
- 결과 (`IS 2016-04-01 ~ 2023-12-31`, PIT 수급 커버리지 `99.80%`):
  - **통과 게이트**: H20 Rank IC `0.1409` (`HAC t = 7.93`), 플라시보 중앙값(`Sharpe -0.30`, `Net -54.99%`) 우위, 블록 WFO `7/14 (0.5000)`
  - **실패 게이트**: `Sharpe = 0.12 (< 0.50)`, `|MDD| = 52.15% (> 25.0%)`, `cost_2x = -24.96% (<= 0%)`, 지터 2/4 음수(`k6_b12 -2.71%`, `k5_b15 -4.75%`), 잔여 알파 `alpha_ann = -3.39% (t = -0.64)`
  - `not_tested`: `["oos_not_evaluated"]` (`2024-01-01 ~ 2026-12-02` 홀드아웃 미열람 보존)
- 판정: **기각 (`closed` — Stage 1 FAIL)**
- 후속 조치: §8 중단 규칙에 따라 사후 튜닝·OOS 조회 없이 `H-002` 종료 (`docs/research/hypothesis-registry.md` `closed` 전환). 다만 H20 횡단면 Rank IC(`0.1409, t=7.93`) 및 플라시보 대비 순수익/Sharpe 우위가 확인되었으므로, 향후 후속 가설(`H-003` 등) 수립 시 별도 사전 등록으로 집중도·회전 비용·시장 베타 노출 구조를 재설계해 검증 가능.
