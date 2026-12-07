# 가설 사전 등록 명세서: H-006

> 작성일: 2026-12-07 (KST)  
> 정책 기준: `docs/research/oos-policy-20261205.md` v2.0

## 0. 식별자
- ID: `H-006` (`H-20261207-pitmcap-flow-lowvol-voltarget`)
- 제목: 무수정 `PIT_MCap` 상위 150 대형주 기반 외국인·기관 60일 수급 지속성(`FlowAccum60`) + 저변동성(`LowVol60`) 직접 롱 + 20거래일 공분산 변동성 타게팅(`10%`) & `130730` 동적 현금 조절 (2계층 순수 개별주)
- 등록일: 2026-12-07
- 작성자: AI Agent + Human Operator
- 상태: `closed` (Stage 1 IS 기각, `2024+` OOS 미열람)

## 1. 가설 (반증 가능)
- 한 문장: KRX 6자리 보통주 중 무수정 원주가 기반 인과적 `PIT_MCap` 상위 `150`개 대형 우량주(`ADTV20 >= 20억 원`, `0 <= debt_ratio <= 200%`, `TTM 영업이익 > 0`, `Equity > 0`, 최근 60거래일 연속 정상 거래, 공시 신선도 `<= 65`거래일) 내에서, 연 4회 정기공시 마감 직후(`04-01`, `05-16`, `08-16`, `11-16`) 60거래일 외국인·기관 합산 순매수 지속성(`FlowAccum60 = FlowIntensity60 × FlowConsistency60`)과 60거래일 저변동성(`LowVol60`)의 동일가중 Rank Z-Score 복합 알파(`AlphaScore = 0.5 * Z(FlowAccum60) + 0.5 * Z(LowVol60)`) 상위 `15`종목(`buffer_rank = 25`, 양수 매집 하드 게이트 `NetFlow60 > 0 & FlowConsistency60 >= 0.50` 충족)에 `inv_vol(60d)` 비중으로 분산 투자하되, 비분기 `20`거래일마다 일봉 OHLCV 공분산 기반 목표 변동성(`target_vol = 10%`)·시장 레짐(`1.0 / 0.5 / 0.0`)·양수 매집 브레드스(`|S|/15`)로 산출한 목표 주식 노출(`±10%p` 데드밴드)에 맞춰 보유 주식 수량을 비례 리사이징하고 비노출 잔여 현금을 `130730` 단기자금 ETF로 스윕하면, 거래비용·연도별 매도세 차감 후 60일 횡단면 Rank IC(`>= 0.02, HAC t >= 2.0`), 브레드스 일치 무작위 플라시보 우위, `102110` 대비 유의한 잔여 알파(`alpha_t >= 2.0`), `Sharpe >= 0.50`, `|MDD| <= 25.0%`, 2배 비용 스트레스 통과 및 전 구간 `DSR >= 0.95`를 달성한다.
- 예상 방향: 적격 대형 우량주 풀 60일 전방 Rank IC 양수(`mean_ic >= 0.02`, `HAC t >= 2.0`), 브레드스 일치 무작위 플라시보 5시드 중앙값 대비 높은 `Sharpe`·순수익률, `102110` 대비 양(+)의 연환산 잔여 알파(`alpha_t_stat >= 2.0`), `Sharpe >= 0.50`, `|MDD| <= 25.0%`.
- 반증 조건:
  1. Stage 1 IS(`2016-05-16 ~ 2023-12-31`, `7.63년`, `--allow-oos` 비활성) 7종 게이트 중 1건이라도 미달하면 `2024-01-01 ~ 2026-12-02` 홀드아웃을 열람하지 않고 즉시 기각(`closed`)한다.
  2. Stage 1 통과 후 동결 평가한 전 구간(`2016-05-16 ~ 2026-12-02`, `10.55년`)에서 `DSR < 0.95` 또는 블록 WFO 양수 비율 `< 5/8 (0.625)`이거나, 홀드아웃 단독 보조 평가(`2024-01-01 ~ 2026-12-02`)에서 `net_return_pct <= 0%` 또는 `Sharpe < 0.50`이면 기각(`closed`)한다.

## 2. 메커니즘·선행 근거
- 경제적/행동적 근거:
  - **가격·회계 팩터 실패 vs 수급·저변동 알파 집중**: 선행 25회 실험에서 KRX 개별주의 가격 모멘텀(`mom_6_1` IC `-0.029`), 실적 서프라이즈(`H-004` H60 IC `-0.0211`), 회계 QMJ(`H-005` H60 IC `-0.0114`)는 양(+)의 예측력을 보이지 못했으나, **외국인·기관 중기 순매수 지속성(`H-002`: `20d IC = +0.1409, t = 7.93` / `60d IC = +0.1791, t = 7.33`)**과 **저변동성(`LowVol60`, `IC = +0.049, t = 6.77`)**만은 일관된 양(+)의 예측력을 입증했다.
  - **`ADTV20` 테마주 함정 → `PIT_MCap Top-150` + 재무 안전망 교정**: `H-002`가 수급 IC를 확인하고도 탈락한 주원인은 `ADTV20 Top-100` 개인 테마주 편입과 5종목 집중·20일 잦은 종목 교체(`-24.96%` 2배 비용)였다. 기수집 완료된 무수정 원주가 `PIT_MCap Top-150`(`98.42%`)과 `DART PIT` 재무 건전성(`Equity > 0`, `debt_ratio <= 200%`, `TTM OI > 0`)을 결합해 기관성 대형 우량주로 모수를 교정한다.
  - **2계층(Two-Speed) 분리로 세금 억제 + 낙폭(`MDD`) 동시 제어**: 기존 `hybrid_portfolio.py`는 유지 종목(`kept`)의 비중 축소를 수행하지 못해 `MDD -43% ~ -52%`를 기록했다. 이를 해결하기 위해 종목 교체(세금 발생원)는 수급·공시가 99.46% 완비된 연 4회(`04-01`, `05-16`, `08-16`, `11-16`)로 동결하고, 보유 바스켓 60일 공분산 변동성 타게팅(`target_vol = 10%`) 및 레짐(`1.0 / 0.5 / 0.0`) 기반 비례 리사이징(`±10%p` 노출 데드밴드)과 `130730` 스윕은 20거래일 주기 일봉 OHLCV만으로 집행한다.
  - **양수 매집 브레드스 자연 감속**: 적격 대형주 중 실제 순매수(`NetFlow60 > 0 & Consistency >= 0.50`) 종목 수 `m < 15`일 때 비매집 종목으로 억지 채움을 금지하고 `m / 15`만 주식에 배분한다.
- 선행 연구·관찰:
  - `H-001` (`DSR 0.9418` 탈락), `H-002` (수급 IC `+0.1791` 검증·5종목/ADTV20/비용 탈락), `H-003` (ETF Vol-Target `MDD -8.10%` 방어·무레버리지 `alpha_t = 1.61` 탈락), `H-004` (`SUE_OP` 역IC `-0.0211`), `H-005` (`QMJ` H60 IC `-0.0114`, Step 0 `96.13% / 98.42% / 99.46%` 데이터 완비).
- 이 가설이 기존 가설(`H-001 ~ H-005`)과 다른 점:
  1. `H-005`가 네거티브 필터로만 쓰고 폐기한 60일 외국인·기관 수급을 `LowVol60`과 50:50 직접 랭킹 주 알파로 전면 배치한다.
  2. `H-002`의 `ADTV20 Top-100` 대신 `PIT_MCap Top-150` + TTM 흑자·저부채 안전망 + 연 4회(`top_k=15`, `buffer=25`) 저회전 구조를 채택한다.
  3. 비분기 20일 공분산 변동성 타게팅(`target_vol = 10%`)과 보유 주식 비례 리사이징을 통해 `hybrid_portfolio.py`의 미감속 구조를 구조적으로 교정한다.
  4. 외부 API 추가 수집 `0`건으로 기수집 Step 0 자산을 100% 재활용한다.

## 3. 데이터·유니버스
- 가격 원천:
  - Stage 1 IS 주식(체결·수익률·공분산): `data/shared_cache/krx_stocks_v3` (`<= 2023-12-28`, 수정주가, 상장폐지 포함)
  - Stage 2 전 구간 주식(Stage 1 통과 후 승인 시): `data/shared_cache/krx_stocks_oos` (`data/exports/ohlcv_stocks_oos_manifest.json`)
  - 레짐 벤치마크(`102110`) 및 현금 스윕(`130730`): `data/shared_cache/krx_etf` (IS) / `data/shared_cache/krx_etf_oos` (전 구간)
- 수급·재무·시가총액 원천 (기수집 Step 0 완료본 재사용, 추가 API 호출 0건):
  - OpenDART QMJ 확장 재무 PIT: `data/exports/dart_pit_qmj_h005_is.json` (`56,602`건 / `2,533`종목, 커버리지 `0.961332`, `available_date <= 2023-12-31`)
  - PIT 시가총액 원천(`stockTotqySttus` + KIS 무수정 원주가): `data/exports/pit_mcap_h005_is.json` (`871`종목 / `31`분기일, 커버리지 `0.984182`, `delisted_fallback_codes = 0`)
  - KIS 60일 외국인·기관 수급 캐시: `data/flow_cache_oos` + `data/exports/flow_cache_h005_is_manifest.json` (`5,586` `.pkl`, 분기 기준일 60일 수급 커버리지 `99.46%`)
- 유니버스 정의(사전 고정, 기준일 `D`, 룩어헤드 0):
  1. KRX 6자리 보통주 (`len(code) == 6 and code.isdigit() and code.endswith("0")`).
  2. `PIT_MCap(i, D)` 상위 `150`종목 (`available_date <= D` 최신 `common_shares > 0` × `D`일 무수정 원주가 `> 0`).
  3. 연속 거래·유동성: 기준일 `D` 이하 최근 `60`거래일 시장 달력 내 결측 봉 없는 연속 정상 거래(`open > 0`, `close > 0`, `volume >= 0`), `ADTV20(i, D) >= 2,000,000,000 KRW (20억 원)`, `ADTV60 > 0`, `vol60 > 0`.
  4. 재무 건전성·신선도(`available_date <= D`): 최신 정기공시 신선도 `<= 65`거래일, `Equity > 0`, `0.0 <= debt_ratio <= 200.0%`, 동일 `fs_div` 기준 12개월 `OperatingIncome_TTM > 0`.
  5. **투자 적격 풀(`investable_universe`)**: 1~4 + 60거래일 수급 완비 종목 전체 (`ic_score_panel` 및 G1 IC/플라시보 모수 풀).
  6. **실제 롱 적격 풀(`long_eligible_universe`)**: 투자 적격 풀 중 `NetFlow60(i, D) > 0` 및 `FlowConsistency60(i, D) >= 0.50` 충족 종목(`long_score_panel`).
- 제외 규칙:
  - 최근 60거래일 시장 달력 내 거래정지·결측 봉 종목, 수급 1일 이상 결측 종목, 우선주·ETF 오염 종목, TTM 영업손실/불능 종목.

## 4. 피처·규칙 (동결)
- **수급 매집 지속성 (`FlowAccum60`)**:
  - `NetFlowKRW_{i,t} = (foreign_net_{i,t} + inst_net_{i,t}) × 1,000,000.0`
  - `FlowIntensity60_i(D) = sum(NetFlowKRW_{i, D-59..D}) / ADTV60_i(D)`
  - `FlowConsistency60_i(D) = count(NetFlowKRW_{i,t} > 0) / 60`
  - `FlowAccum60_i(D) = FlowIntensity60_i(D) × FlowConsistency60_i(D)`
- **저변동성 (`LowVol60`) 및 표준정규 Rank Z-Score 결합 (`AlphaScore`)**:
  - `LowVol60_i(D) = -std(r_{i, D-59..D}, ddof=1)` (`59`개 일간 수익률).
  - 투자 적격 풀(`investable_universe[D]`) 내 각 지표를 `(0.01, 0.99)` 윈저화 후 평균 순위 `r`에 대해 `NormalDist().inv_cdf(float(r) / (n + 1.0))` 산출(기존 `dart_qmj_pit._rank_z_score`와 동일 수식) 및 평균 `0`·표준편차 `1`(`ddof=0`) 표준화 (`n < 2` 또는 `std <= 0` 시 `0.0`).
  - `AlphaScore_i(D) = 0.5 * Z(FlowAccum60_i(D)) + 0.5 * Z(LowVol60_i(D))`.
- **계층 1 — 연 4회 분기 알파 종목 선정 (`04-01`, `05-16`, `08-16`, `11-16`)**:
  - `long_eligible_universe[D]` 종목을 `AlphaScore` 내림차순(동점 시 종목코드 오름차순) 정렬, 기존 보유 종목 중 순위 `<= buffer_rank (25)` 유지, 신규 편입 포함 최대 `top_k = 15`종목 선정 (`D+1` 시가 상한가 시 차순위 `long_eligible` 승계).
  - 슬리브 내 상대 비중 `rel_weights`는 `60`일 역변동성(`inv_vol(60d)`) 정규화(결측 시 동일비중).
  - 유지 종목도 목표 금액 편차 `>= quarterly_trim_band (0.02)` NAV 시 부분 매도/추매.
- **계층 2 — 20거래일 공분산 변동성 타게팅 및 레짐 스케일링 (전 거래일 일봉 OHLCV)**:
  - 바스켓 실현변동성: 최근 `60`거래일 일간 수익률 표본 공분산 행렬 `Sigma_60(D)` (공통 `>= 20`행 확보 시 `sqrt(252 * w_rel^T Sigma_60 w_rel)`; 단일 종목 또는 `< 20`행/비정상 공분산 시 결정론적 대각 분산 폴백) 기반 `sigma_basket = max(0.05, cov_vol)`, `s_vol = min(1.0, 0.10 / sigma_basket)`.
  - 레짐 스케일 `s_regime` (`102110` `RegimeStateMachine(ma_window=200, buffer=0.02, confirm=2, min_stay=5)` + `60`거래일 추세 확인):
    - `RegimePhase.BEARISH` → `0.0` (전량 청산 및 `130730` 대피)
    - `RegimePhase.TRANSITION` 또는 `RegimePhase.RANGE` 또는 `102110` 60거래일 수익률 `< 0.0` → `0.5`
    - `RegimePhase.BULLISH_STRONG` 또는 `RegimePhase.BULLISH_WEAK` 이면서 `102110` 60거래일 수익률 `>= 0.0` → `1.0`
  - 목표 총 주식 노출: `E_target(D) = min(1.0, s_vol(D) * s_regime(D) * min(1.0, |S| / 15))`.
  - **중간 20거래일 점검(비분기일)**: 종목 교체 없이 `s_regime == 0.0` 이면 전량 청산, 그 외에는 `|E_target - E_current| >= exposure_deadband (0.10)` 일 때만 보유 주식 수량을 순수 비례 리사이징(`trim_band = 0.0`)하고 잔여 `1 - E_target` 현금을 `130730`으로 스윕(`cash_sweep_band = 0.05`).
- **비용 가정**:
  - 주식: 연도별 KRX 매도세(`get_sell_tax_rate(year, is_etf=False)`), 수수료 `0.00015`/side, 슬리피지 `0.002`/side.
  - 단기자금 ETF(`130730`): 매도세 `0.0` (`is_etf=True`), 수수료 `0.00015`/side, 슬리피지 `0.002`/side.
  - 2배 비용 스트레스(`cost_2x`): 수수료·슬리피지·주식 매도세 각 `2.0x` (`130730` 매도세 `0.0` 유지).

## 5. 검증 구간 (3단계 프로토콜)
- 데이터셋: KRX 보통주 + `102110`/`130730` ETF + 기수집 DART QMJ/주식총수 PIT + KIS 원주가 + KIS 수급 캐시
- Stage 1 IS 스크리닝 구간: `2016-05-16 ~ 2023-12-31` (`7.63년`, `--allow-oos` 비활성)
- Stage 2 전 구간 / 홀드아웃 구간 (Stage 1 통과 시 사용자 승인 후 1회): 전 구간 `2016-05-16 ~ 2026-12-02` (`10.55년`), 홀드아웃 단독 보조 평가 `2024-01-01 ~ 2026-12-02`
- Stage 1 통과 전 홀드아웃 봉인 방법: `allow_oos=False` 시 `day >= 2024-01-01` 포함 즉시 `SystemExit`/`ValueError`로 차단(원장 `0`행) 및 모든 로더 `<= end` 인과 절단 강제.
- 결과 열람 후 동일 가설 사후 튜닝 금지 동의: **예**

## 6. 성공·실패 기준
- Stage 1 (IS `2016-05-16 ~ 2023-12-31`):
  1. `H60 Rank IC`: 투자 적격 풀(`ic_score_panel`) 내 `AlphaScore` vs `60`거래일 전방 수익률(`D+1` 시가 → `D+61` 종가, `limit_up_mode="open"`) `mean_ic >= 0.02` & Newey-West HAC `t_stat >= 2.0` (보조로 `long_score_panel` IC 병기)
  2. `Sharpe >= 0.50` 및 `|MDD| <= 25.0%`
  3. `cost_2x` `net_return_pct > 0.0%`
  4. 파라미터 지터 4종 전건 `net_return_pct > 0.0%` & `total_trades > 0`:
     - `k12_b25_tv10`: `(top_k=12, buffer_rank=25, target_vol=0.10)`
     - `k18_b25_tv10`: `(top_k=18, buffer_rank=25, target_vol=0.10)`
     - `k15_b25_tv08`: `(top_k=15, buffer_rank=25, target_vol=0.08)`
     - `k15_b25_tv12`: `(top_k=15, buffer_rank=25, target_vol=0.12)`
  5. **브레드스 일치 무작위 랭킹 플라시보(5시드 `7, 17, 29, 43, 59` 중앙값)** 대비 `Sharpe` 및 `net_return_pct` 동시 우위 (각 분기 기준일 `D`마다 본 전략과 정확히 동일한 활성 적격 종목 수 `m(D)`·`inv_vol`·`target_vol=0.10`·`s_regime`·`130730` 스윕 적용)
  6. `102110` 대비 잔여 알파 `alpha_annualized > 0.0` & Newey-West HAC `alpha_t_stat >= 2.0`
  7. 비중첩 블록 WFO(`126d + 5d`) 양수 비율 `>= 0.50`
  - 보조 참고 리포트(비게이트 투명성 공개): `unscaled_100pct`(`enable_vol_target=False`, 비약세 100% / 약세 0%) 및 `102110 Buy&Hold` 병기.
- Stage 2 (전 구간 `2016-05-16 ~ 2026-12-02`):
  1. Stage 1 조건 전건 충족
  2. 전역 원장 누적 `n_trials` 기준 `DSR >= 0.95`
  3. 블록 WFO(`126d + 5d`) 평가 블록 수 `>= 8` 및 양수 비율 `>= 5/8 (0.625)`
  4. `not_tested == []`
  5. `2024-01-01 ~ 2026-12-02` 홀드아웃 단독 보조 평가 `net_return_pct > 0.0%` & `Sharpe >= 0.50`

## 7. 다중검정·trial 계획
- 예상 trial 수: Stage 1 IS 평가 `+1` (현재 원장 `25` → `26`), Stage 1 통과 시 Stage 2 전 구간 평가 `+1` (`27`). Stage 1 탈락 시 총 `+1`회(`26`)로 종료.
- ledger 기록 방법: `docs/research/experiment_ledger.jsonl`에 `ExecutorMode.PAPER_ONLY`, 동결 설정, `config_fingerprint`, Stage 1/2 판정 및 보조 지표를 1행 append한다.
- 중간 peek 금지: SDD 단위 테스트 및 리뷰 완료 전 실제 수익률·IC·자산곡선 사전 조회를 금지한다.

## 8. 중단 규칙
- 데이터 결함 시: DART QMJ 매니페스트 `< 95%`, PIT MCap 매니페스트 `< 95%`, 또는 분기 60일 수급 커버리지 `< 98%` 및 SHA-256 불일치 시 백테스트 실행 전 즉시 중단한다.
- 가설 기각 시: 사후 튜닝·OOS 열람 없이 `docs/research/hypothesis-registry.md`에서 `closed` 상태로 전환한다.

## 9. 코드·설정 fingerprint
- git commit: `d7677c3` (사전 등록 기준 커밋)
- 30개 동결 전략 키 SHA-256: `4557f73b4f1b4cea6e1ce2c857568fdf3d8936760c16e9604f478d7942b1330f`
- 전체 `H006Config` 확정 지문(`config_fingerprint`): `ebff0bc10c155148e6c4bf869eda4a3017fd1d2d1c0c01a1b9b300958efa2a80`
```json
{
  "hypothesis_id": "H-006",
  "capital": 100000000,
  "pit_mcap_top_n": 150,
  "min_adtv20": 2000000000,
  "pit_max_debt_ratio": 200.0,
  "filing_freshness_trading_days": 65,
  "require_positive_ttm_oi": true,
  "alpha_weights": {"flow_accum60": 0.5, "low_vol60": 0.5},
  "winsor_limits": [0.01, 0.99],
  "flow_window": 60,
  "min_flow_consistency": 0.50,
  "rebalance_month_days": ["04-01", "05-16", "08-16", "11-16"],
  "top_k": 15,
  "buffer_rank": 25,
  "weight_scheme": "inv_vol",
  "vol_rebalance_days": 20,
  "vol_lookback": 60,
  "target_vol": 0.10,
  "vol_floor": 0.05,
  "exposure_deadband": 0.10,
  "quarterly_trim_band": 0.02,
  "cash_sweep_band": 0.05,
  "regime_benchmark_etf": "102110",
  "regime_ma_window": 200,
  "regime_buffer": 0.02,
  "regime_confirm": 2,
  "regime_min_stay": 5,
  "regime_trend_window": 60,
  "idle_sweep_etf": "130730",
  "ic_horizon_days": 60
}
```
- 데이터 manifest SHA-256 (기수집 Step 0 완료본 고정):
  - OpenDART QMJ 확장 재무 (`data/exports/dart_pit_qmj_h005_is.json`, `56,602`건 / `2,533`종목, 커버리지 `0.961332`): `fdd2a82da8ac785c33380b0b1fe226b786fa4f0cf23cae3ef1f1b78f7952ba9f`
  - PIT 시가총액 (`data/exports/pit_mcap_h005_is.json`, `871`종목 / `31`분기일, 커버리지 `0.984182`, `delisted_fallback_codes = 0`): `11a793bc9ab88c317a541921ba6ee2d2cd6500ac064a07c310f411bb1c4be2e4`
  - KIS 60일 수급 캐시 (`data/exports/flow_cache_h005_is_manifest.json`, `5,586` `.pkl`, 분기 60일 수급 `99.46%`): 내부 `a3306c535288a37247f989403dbc53760e1c84d4e4510003972f6fefeab8ff16` / 매니페스트 파일 `805fbdca9aeceb06fa0b4b73c39f9f1d5676a22046925a10544e838538c088d8`

## 10. 결과 (평가 후 append)
- 실행일: `2026-12-07` (Stage 1 IS 1회 공식 평가, `--allow-oos` 비활성, `ExecutorMode.PAPER_ONLY`)
- 데이터 커버리지: DART QMJ `96.13%` (`0.961332`) / PIT 시가총액 `98.42%` (`0.984182`) / KIS 60일 수급 `100.00%` (`1.0`)
- 결과 (`docs/research/h006-is-20261207.json`, `experiment_ledger.jsonl` `n_trials = 26`):
  - 전략 (`H-006` Vol-Target 10%): Net `-18.00%` (`CAGR -2.57%`), `Sharpe = -0.29`, `MDD = -29.00%`, `Total Trades = 390` (`total_fees = 9,386,754 KRW`, `avg_hold_days = 145.9`)
  - 보조 비교: `unscaled_100pct` Net `-22.07%` (`CAGR -3.22%`, `Sharpe = -0.24`, `MDD = -40.95%`, `Trades = 225`), `102110 Buy&Hold` `+76.39%`
  - Stage 1 7종 게이트 (**0/7 통과, 전건 FAIL**):
    1. `H60 Rank IC`: IC Pool `-0.0062` (`HAC t = -0.49`) < `0.02 / t >= 2.0` → **FAIL** (보조 `Long Eligible H60 IC = -0.0452, t = -3.36`)
    2. `Sharpe & |MDD|`: `-0.29 < 0.50`, `29.00% > 25.0%` → **FAIL** (`unscaled -40.95%` 대비 MDD `-11.95%p` 감축에는 성공했으나 `-25%` 문턱·양의 샤프 미달)
    3. `cost_2x`: `-25.97% <= 0.0%` → **FAIL**
    4. 파라미터 지터 4종: `k12_b25_tv10 = -13.40% (331)`, `k15_b25_tv08 = -12.08% (384)`, `k15_b25_tv12 = -20.86% (347)`, `k18_b25_tv10 = -18.06% (446)` → **FAIL**
    5. 브레드스 일치 플라시보 중앙값 우위: 전략(`-0.29 / -18.00%`) < 플라시보(`Sharpe -0.11 / -7.95%`) → **FAIL**
    6. 잔여 알파(vs `102110`): `alpha_annualized = -4.17%`, `alpha_t_stat = -1.52` → **FAIL**
    7. 블록 WFO (`126d + 5d`): `6/14 = 0.4286 < 0.50` (`mean_block_sharpe = +1.59`, `worst_block_mdd = -14.98%`) → **FAIL**
  - 다중검정 지표: `DSR = 0.0024` (`n_trials = 26`), `not_tested = ["oos_not_evaluated"]`
- 판정: **기각 (`closed`)** — 분기 60일 수급 지속성 + 저변동 조합이 `PIT_MCap Top-150` 대형주 분기 지평에서 오히려 역추세 평균회귀(`Long Eligible H60 IC = -0.0452`) 및 플라시보 하회(`-18.00% vs -7.95%`)를 보여 `2024+` 홀드아웃 미열람 상태로 즉시 종결
- 후속 조치: 사후 튜닝 금지, `docs/research/hypothesis-registry.md` `closed` 전환 및 잔여 백로그·신규 방향 검토 대기
