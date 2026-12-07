# 가설 사전 등록 명세서: H-009

> 작성일: 2026-12-07 (KST)  
> 정책 기준: `docs/research/oos-policy-20261205.md` v2.0

## 0. 식별자
- ID: `H-009` (`H-20261207-residual-mom-hedged`)
- 제목: `PIT_MCap Top-150` 분기 CAPM 잔차 모멘텀(`ResMom 252d, skip=21d` Top-15, `60%` 슬리브) + 레짐 조건부 `114800` 하락장 베타헤지(`102110 < 120일선`) + `130730` 현금스윕
- 등록일: 2026-12-07
- 작성자: AI Agent + Human Operator
- 상태: `closed`

## 1. 가설 (반증 가능)
- 한 문장: 무수정 `PIT_MCap Top-150` 대형 보통주 유니버스(`ADTV20 >= 20억`)에서 `102110` 일간 수익률 회귀 잔차로 시장 베타를 제거한 Blitz–Huij–Martens(2011) 잔차 모멘텀(`ResMom 252d, skip=21d`) 상위 `15`종목을 연 4회(60거래일, 순위 버퍼 `25`) 초저회전으로 `60%` 슬리브에 배분하고, 잔여 `40%`를 상승장에서는 `130730`(단기자금)에 운용하다가 `102110` 하락 추세(`종가 < 120일선`) 진입 시에만 `114800`(KODEX 인버스, 매도세 `0%`)으로 전환해 주식 매도세 없이 베타를 방어하면, 거래비용 차감 후 `102110` 대비 유의한 잔여 알파(`alpha_t_stat >= 2.0`), `|MDD| <= 20%`, 및 Stage 1 7개 게이트를 모두 통과한다.
- 예상 방향: `H-006`(`LowVol60`, `corr = -0.1323`) 및 단순 모멘텀(`RawMom_12_1`, `corr = +0.3576`)과 직교하는 순수 기업 특유 언더리액션(`ResMom`)으로 양(+)의 분기 IC를 확보하고, 상승장 `114800` 복리 손실(`H-008` 교훈)을 회피하면서 하락장 낙폭을 `20%` 이내로 통제한다.
- 반증 조건:
  1. Stage 1 IS(`2016-05-16 ~ 2023-12-31`, `n_trials: 28 -> 29`)에서 7개 게이트 중 하나라도 미달하면 `2024-01-01+` 홀드아웃을 열람하지 않고 즉시 `closed`로 기각한다.
  2. Stage 1 7개 게이트 전부 통과 시 `evaluating` 상태로 중단하고 사용자 승인 후 Stage 2 전 구간(`--allow-oos`)을 단 1회 동결 평가한다.

## 2. 메커니즘·선행 근거
- 선행 실증 교훈 (`n_trials = 28`, `H-001`~`H-008`):
  - 총수익률 모멘텀(`mom_6_1`, IC `-0.029`)은 시장 베타·사이클 오염으로 크래시를 맞았고, `H-007`의 `13612W`는 최근 1개월(21일) 편중으로 단기 평균회귀 whipsaw를 겪었다.
  - `H-008`은 상시 `114800` 인버스 헤지가 강세장(`102110 +75.39%`)에서 일간 복리 손실과 헤지 비용을 유발함을 실증했다.
- `H-009`의 독립적 구조 설계:
  1. **시장 베타 제거 + 1개월 스킵 (`ResMom 252d, skip=21d`)**: 최근 252거래일 CAPM 회귀 잔차 중 최근 21거래일을 제외한 `231`일 잔차의 정보비율(`sum(eps) / (sqrt(N) * std(eps))`)로 종목을 정렬해 시장 베타와 단기 역추세를 동시 제거한다.
  2. **초저회전 분기 주식 슬리브 (`60`거래일, `buffer_rank = 25`, `60%` 비중)**: KRX 주식 매도세(`0.20~0.30%`)를 억제하기 위해 분기 1회만 교체하고, `40%` 현금 버퍼(`130730`)를 상시 확보한다.
  3. **레짐 조건부 `114800` 하락장 베타헤지 (`102110 < SMA_120`)**: 하락 국면에서만 `40%` `130730` 버퍼를 매도세 `0%`인 `114800`으로 전환해 주식 강제 청산(매도세) 없이 포트폴리오 베타를 즉각 방어한다.

## 3. 데이터·유니버스 (Step 0 검증 완료, 추가 외부 API 0건)
- 원천 (IS `<= 2023-12-31` 엄격 인과 절단):
  - 보통주 일봉: `data/shared_cache/krx_stocks_v3/`
  - 무수정 PIT 시가총액: `data/exports/pit_mcap_h005_is.json` (`98.42%` 커버리지)
  - 인버스 ETF (`114800`): `data/shared_cache/krx_etf_h008/114800.pkl` (`SHA-256: 8fe6e3bd9e73b18296cd84f687f419d2a5a87ac9a8f5c58b0e619b2955bfdbd8`)
  - 단기자금 (`130730`) 및 벤치마크 (`102110`): `data/shared_cache/krx_etf/`
- 유니버스 필터: 평가일 $D$ 기준 `PIT_MCap Top-150`, `ADTV20 >= 20억 원`, 최근 `252`일 내 `102110` 공통 유효 수익률 `>= 200`일.

## 3-1. 평가 전 보완 (Stage 1 실행 이전, 결과 미열람 상태에서 기록)
- `pro` 최종 리뷰의 실데이터 점검에서 `pit_mcap_h005_is.json`의 `unadjusted_closes`가 DART 공시 기준 `31`개 분기 날짜에만 존재함이 확인되었다(`day_idx % 60` 리밸런싱일과 정합 불가). 동결 파라미터(`stock_rebalance_days = 60` 등)는 변경하지 않고 아래 두 규칙만 명시한다.
  1. **인과적 PIT 유니버스 이월**: 임의 평가일 $D$의 `PIT_MCap Top-150`은 `pit_mcap_h005_is.json`에 존재하는 PIT 시점 중 $D$ 이하(`<= D`)의 가장 최근 시점 유니버스를 사용한다(미래 시점 사용 금지). `<= D`인 PIT 시점이 없으면 해당일 유니버스는 공집합이다.
  2. **활성 바 요건**: 종목은 기준일 $D$에 유효한 양(+)의 종가·시가 바가 존재해야 스코어링 대상이 된다(상장폐지·합병·거래정지 종목 배제).
- 추가 중단 규칙: PIT 스냅샷 `coverage < 80%` 또는 평가 구간 내 유니버스가 공집합인 리밸런싱일이 존재하면 백테스트 및 원장 기록 전 즉시 중단한다.

## 4. 피처·규칙 (동결)
1. **CAPM 잔차 모멘텀 (`reg_lookback = 252`, `skip_days = 21`, `min_reg_days = 200`)**:
   - $r_{i,t} = \hat{\alpha}_i + \hat{\beta}_i r_{102110,t} + \hat{\varepsilon}_{i,t}$ (기준일 $D$ 종가 이하 엄격 인과)
   - $\text{ResMom}_i(D) = \frac{\sum \hat{\varepsilon}_{i,[:-21]}}{\sqrt{N} \cdot \text{std}(\hat{\varepsilon}_{i,[:-21]})}$ (`ddof=1`, `std > 1e-8`)
2. **분기 주식 선정 및 역변동성 가중 (`stock_rebalance_days = 60`, `top_k = 15`, `buffer_rank = 25`, `equity_budget = 0.60`, `max_stock_weight = 0.08`)**:
   - `ResMom_i(D) > 0.0`인 종목 중 기존 보유주는 순위 `<= 25`이면 유지, 잔여 슬롯을 상위 순위 순으로 최대 `15`종목 채운다.
   - 선정 종목에 60일 역변동성(`vol_floor = 0.05`) 정규화 + 단일 종목 상한 `max_stock_weight = 0.08` 워터필링 적용 후 총합을 `equity_budget = 0.60`으로 스케일링한다(양수 종목 0개 시 주식 `0%`).
3. **레짐 조건부 `114800` 헤지 및 `130730` 스윕 (`hedge_rebalance_days = 20`, `regime_ma_days = 120`, `beta_lookback = 60`, `beta_clip = (0.3, 1.8)`, `etf_no_trade_band = 0.05`)**:
   - `is_bear(D) = close_102110(D) < mean(close_102110[D-119:D])`
   - 상승장(`not is_bear`): `w_114800 = 0.0`, `w_130730 = 1.0 - sum(w_eq)`
   - 하락장(`is_bear`): 보유 주식의 60일 롤링 베타 합 $B_{\text{eq}}(D) = \sum w_j \beta_j(D)$를 계산해 `w_114800 = min(B_eq(D), max(0.0, 1.0 - sum(w_eq)))`, `w_130730 = max(0.0, 1.0 - sum(w_eq) - w_114800)` (무레버리지, 주식 강제 청산 없음).
4. **체결·비용 모델**:
   - `capital = 50_000_000`, 수수료 `0.00015`/side, 슬리피지 `0.002`/side
   - 개별주 법정 매도세(`get_sell_tax_rate(year, is_etf=False)`), ETF(`114800`/`130730`) 매도세 `0.0%` (`is_etf=True`)
   - `D`일 종가 신호 → `D+1`일 시가 체결 (`is_open_limit_up` 매수 스킵, 거래정지 매수 스킵·매도 이연)

## 5. Stage 1 IS 검증 게이트 (7개)
- 평가 구간: `2016-05-16 ~ 2023-12-31` (`--allow-oos` 금지, 원장 `n_trials: 28 -> 29`)
1. `G1` (`stage1:ic`): 분기 리밸런싱일 `ResMom` vs 선행 60거래일 수익률 횡단면 Spearman Rank IC 평균 `> 0.0` AND `t >= 1.5`
2. `G2` (`stage1:risk_adjusted`): `Sharpe >= 0.50` AND `|MDD| <= 20.0%`
3. `G3` (`stage1:cost_2x`): `cost_2x_net_return_pct > 0.0` (수수료·슬리피지 2배 + 개별주 법정 매도세)
4. `G4` (`stage1:param_jitters`): 4종 지터 `(top_k, regime_ma_days) in {(10, 120), (20, 120), (15, 90), (15, 180)}` 전부 `net_return_pct > 0` AND `Sharpe > 0`
5. `G5` (`stage1:placebo`): `Sharpe > max(placebo_5_seeds)` (`seeds = (7, 17, 29, 43, 59)`, 분기 리밸런싱일별 `PIT_MCap Top-150` `ResMom` 횡단면 치환)
6. `G6` (`stage1:residual_alpha`): `102110` 대비 `alpha_annualized > 0` AND `alpha_t_stat >= 2.0`
7. `G7` (`stage1:block_wfo`): `block_wfo.positive_ratio >= 0.50` (`block_days = 126`, `purge_days = 5`)
- 보조 진단(비게이트): `unhedged_resmom`(`enable_bear_hedge=False`), `102110` Buy & Hold 비교.

## 6. Stage 2 전 구간·홀드아웃 합격 기준 (Stage 1 7/7 통과 및 사용자 승인 후에만 실행)
- 전 구간(`2016-05-16 ~ 2026-12-02`) 동결 평가 (`--allow-oos`, 코드·설정 `0줄` 수정):
  1. `stage2:stage1_passed`: Stage 1 7개 게이트 전부 통과
  2. `stage2:dsr`: `DSR >= 0.95`
  3. `stage2:block_wfo`: `block_wfo.positive_ratio >= 0.625` AND `blocks_evaluated >= 8`
  4. `stage2:not_tested`: `not_tested == []`
  5. `stage2:holdout_net`: 홀드아웃 단독(`2024-01-01+`) `net_return_pct > 0.0`
  6. `stage2:holdout_sharpe`: 홀드아웃 단독(`2024-01-01+`) `Sharpe >= 0.50`
- **결과 열람 후 동일 가설 사후 튜닝 금지 동의: 예**

## 7. 다중검정·홀드아웃 비열람(No-Peek) 계획
- `docs/research/experiment_ledger.jsonl` 현재 누적 `n_trials = 28`; 본 가설 Stage 1 공식 실행으로 정확히 1행 추가(`n_trials = 29`).
- Stage 1 IS(`end = 2023-12-31 < 2024-01-01`) 실행 시 `--allow-oos`를 전달하지 않으며, 미달 시 `2024+` 홀드아웃을 열람하지 않고 즉시 `closed` 종결한다.

## 8. 무결성 중단 규칙 (Abort Rules)
- `pit_mcap_h005_is.json` 또는 `114800`/`130730`/`102110` 피클 누락, ETF 예열 바 `< 253`거래일 또는 평가 구간 결측·비양수 가격, `PIT_MCap Top-150` 유효 종목 커버리지 `< 80%` 발견 시 즉시 중단한다.

## 9. 동결 설정 (실행 전 기록)
```json
{
  "hypothesis_id": "H-009",
  "capital": 50000000,
  "top_n_mcap": 150,
  "min_adtv20_krw": 2000000000,
  "reg_lookback": 252,
  "skip_days": 21,
  "min_reg_days": 200,
  "top_k": 15,
  "buffer_rank": 25,
  "equity_budget": 0.60,
  "max_stock_weight": 0.08,
  "vol_lookback": 60,
  "vol_floor": 0.05,
  "stock_rebalance_days": 60,
  "hedge_rebalance_days": 20,
  "regime_ma_days": 120,
  "beta_lookback": 60,
  "beta_min": 0.30,
  "beta_max": 1.80,
  "etf_no_trade_band": 0.05,
  "commission_rate": 0.00015,
  "slippage_rate": 0.002,
  "jitters": [[10, 120], [20, 120], [15, 90], [15, 180]],
  "placebo_seeds": [7, 17, 29, 43, 59],
  "holdout_start": "2024-01-01"
}
```

## 10. 실행 결과 (사후 기록)
- **Stage 1 IS 공식 1회 평가 결과 (`2016-05-16 ~ 2023-12-31`, `allow_oos=False`, `n_trials=29`)**: **기각 (`closed`, `4/7` PASS, `2024+` OOS 미열람)**
  - 리포트: `docs/research/h009-is-20261207.md` / `docs/research/h009-is-20261207.json`
  - `config_fingerprint`: `25cb20040461a604c4455032cedf8f1e1a54895df37815d54d929083f77fbba6`
  - 성과: Net `+28.78%` (`CAGR +3.38%`), `Sharpe 0.38`, `MDD -21.96%`, `Trades 430`, `Fees 7,705,584 KRW`, `DSR 0.1548`
  - 통과(4/7): `stage1:cost_2x` (`+16.47%`), `stage1:param_jitters` (`+11.32% ~ +22.25%`, Sharpe `0.20 ~ 0.31`), `stage1:placebo` (`max Sharpe 0.11 < 0.38`, `median 0.07`), `stage1:block_wfo` (`9/14 = 0.6429`)
  - 탈락(3/7): `stage1:ic` (`mean_ic = -0.004573`, `t = -0.20`, `31` rebalances), `stage1:risk_adjusted` (`Sharpe 0.38 < 0.50`, `MDD -21.96%`), `stage1:residual_alpha` (`ann +1.16%`, `t = 0.38 < 2.0`, `beta = 0.3028`)
  - 대조군: `unhedged_resmom` (`+27.80%`, `Sharpe 0.33`, `MDD -25.75%`, `Fees 6.70M`), `102110` (`+76.39%`, `Sharpe 0.52`, `MDD -37.86%`)
  - 사후 진단(튜닝 금지): 레짐 조건부 `114800` 헤지는 `unhedged` 대비 수익률을 보존(`+28.78%` vs `+27.80%`)하면서 MDD를 `-25.75% -> -21.96%` (`3.79%p`) 개선해 상시 헤지(`H-008`)의 강세장 복리 손실 문제는 해결했으나, 기반 팩터인 KRX 대형주 `ResMom(252, skip=21)`의 분기 횡단면 Rank IC(`-0.0046, t=-0.20`)가 0 수준에 머물러 `102110` 대비 유의한 잔여 알파를 창출하지 못했다. 사후 튜닝 없이 즉시 종결한다.
