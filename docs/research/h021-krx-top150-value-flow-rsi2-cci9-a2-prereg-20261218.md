# H-021 사전 등록 명세: KRX `PIT_MCap Top-150` 가치·수급배제·RSI2 ratio + `CCI(9)` A2 + `CoreRegime v2` + `single_100` · 2단 ATR

- **가설 ID**: `H-021` (`h021_krx_top150_value_flow_rsi2_cci9_a2_single100`)
- **작성일**: 2026-12-18 (KST)
- **상태**: `Stage 2 FAIL · closed` (2026-12-20, OOS `2024-01-01 ~ 2026-12-02` 1회 사용 완료)
- **기반 모듈**: [h017_core.py](../../src/research/h017_core.py), [core_regime.py](../../src/regime/core_regime.py), [h021_signals.py](../../src/research/h021_signals.py)

---

## 0. 식별자
- ID: `H-021` (`h021_krx_top150_value_flow_rsi2_cci9_a2_single100`)
- 제목: KRX PIT 시총 상위 150 가치·수급과열 배제·RSI2 ratio 알파 + CCI9 A2 눌림목 반등 + CoreRegime v2 + single_100 · 2단 ATR
- 등록일: 2026-12-18
- 작성자: AI Agent + Human Operator
- 상태: `registered` (IS 1-Run 평가 전)

## 1. 가설 (반증 가능)
- 한 문장: PIT 시가총액 상위 150 적격 대형주 중 `B/P` 상위 40%, 20일 외국인+기관 수급비율 상위 20% 배제, 2일 `RSI2 ratio`(2일 평균 상승폭/하락폭 비율) `>= 0.50` (RSI2 >= 33.33), `MA20` 상승·`Close > MA60`을 충족한 종목에서 Lambert `CCI(9)`가 `<= -100` 진입 후 `> -100`을 상향 돌파(A2)하고 `> -50`까지 회복할 때, `CoreRegime v2` `allow_new_entry` 및 `max_gross_exposure >= 0.60` 구간에서 D+1 시가 `single_100` 진입 + 2단 ATR 관리로 거래비용 차감 후 `102110` 대비 유의한 잔여 알파(`alpha_t >= 2.0`)와 `Sharpe >= 0.50`·`|MDD| <= 20%`를 달성한다.
- 예상 방향: IS Stage 1 7게이트 전건 통과, 20일 추세 스프레드 양수, `cost_2x > 0`, 지터 4종 양수, 플라시보 5시드 상회, 잔여 알파 `alpha_t >= 2.0`, Block WFO `>= 0.50`.
- 반증 조건:
  1. Stage 1 IS(`2016-04-01 ~ 2023-12-31`) 게이트 중 1건이라도 미달하면 `2024-01-01+` 홀드아웃을 열람하지 않고 즉시 기각(`closed`)한다.
  2. Stage 1 통과 후 동결 평가한 전 구간에서 `DSR < 0.95` 또는 Stage 2 Block WFO `< 5/8`이면 기각(`closed`)한다.
  3. Stage 1 통과 전·후 동일 가설 사후 파라미터 튜닝 금지.

## 2. 메커니즘·선행 근거
- 경제적/행동적 근거:
  - **가치(B/P) + 과매도 반등 타이밍**: PIT 장부가/시가총액 상위 종목은 분기 기준 저평가 프리미엄이 존재하나(0-trial 분기 스냅샷 Rank IC `+0.0834`, `t=2.47`), 단순 보유는 가치함정·진입 타이밍 리스크가 크다. `CCI(9)` A2(과매도 `<= -100` 이후 `> -100` 재돌파, `> -50` 확인)는 가치 종목의 단기 투매 종료 시점을 포착한다.
  - **수급 과열 역선택 회피**: 20일 외국인+기관 순매수 비율 상위 구간은 0-trial에서 전방 20일 Rank IC `-0.024 (t=-3.68)`로 과열 역선택이 확인됐다. 상위 20% 배제로 군집 청산 위험을 줄인다.
  - **단기 추세 전환·추세 지속**: `RSI2 ratio = avg_gain2 / avg_loss2 >= 0.50`(RSI2 >= 33.33)은 CCI A2 반등 시점에 2일 모멘텀이 아직 급락 추세에 머물지 않고 전환했음을 확인하며, `MA20` 상승·`Close > MA60`은 약세 종목의 반등 함정(dead-cat bounce)을 제거한다.
  - **시장 레짐·ATR 리스크 관리**: `CoreRegime v2`(102110, 1+2축) `allow_new_entry` 및 `max_gross_exposure >= 0.60`에서만 진입하고, `single_100` 일괄 진입 + 2단 ATR 손절/부분익절/트레일링으로 개별 변동성·꼬리위험을 통제한다.
- 선행 연구·관찰:
  - 0-trial Event Study에서 A2 단독 원시 초과수익은 열위였으나, 가치·수급배제·RSI2 ratio·추세·레짐 필터 결합 후 `bp60+calm+w34`가 IS `Net +168.14%`, `CAGR +13.59%`, `Sharpe 1.13`, `MDD -11.93%`, `alpha_t 2.77`, `cost_2x +135.79%`, 지터 4종 `+137.44~+176.52%`, 플라시보 최대 raw Sharpe `0.145`를 기록했다.
  - *(정정 기록)* 0-trial 초기 스크립트에서 `rs` 변수가 RSI 계산 중 덮어씌워져 `RS60`으로 오기된 부분을 공식 구현 전 감사에서 발견·수정했다. 정정 후 `RS60 >= 0.50`은 `Net +66.01% / SR 0.55`, `RSI2 ratio >= 0.50`은 `Net +188.99% / SR 1.11`(calm 포함 `+168.14% / SR 1.13`)로 확인되어 **RSI2 ratio를 동결 규칙으로 채택**하고 RS60은 제외한다.
  - `H-019`(CCI9+Flow5 양의 수급, `single_100`, 4슬롯)는 `4/7` PASS에 그쳤고, 본 가설은 양의 수급 추종이 아닌 **수급 과열 배제 + PIT 가치·RSI2 ratio**의 독립 알파 결합이다.
- 이 가설이 기존 H-001~H-020과 다른 점:
  1. 최초로 **DART PIT B/P 가치 팩터**를 진입 유니버스 필터로 사용한다.
  2. 최초로 **20일 수급 상위 20% 배제(과열 회피)** 규칙을 사용한다(기존 H-019/020은 양의 수급 선택).
  3. 최초로 **`CoreRegime v2` 노출 하한(`>= 0.60`) + RSI2 ratio + CCI A2 강반등 확인(`> -50`)**을 결합한다.

## 3. 데이터·유니버스
- 가격 원천: `data/shared_cache/krx_stocks_v3` (IS `<= 2023-12-28`), 벤치 `data/shared_cache/krx_etf/102110.pkl`.
- 수급/재무 원천: KIS 수급 `data/flow_cache_oos` (`net_sum`, 백만 원 → ×1,000,000), DART PIT `data/exports/dart_pit_qmj_h005_is.json`, PIT 시총/원주가 `data/exports/pit_mcap_h005_is.json`.
- 유니버스 정의(사전 고정, 기준일 `D`):
  1. PIT 시총 스냅샷(분기 공시 마감 기준 `2016-05-16 ~ 2023-11-16`, 총 31회)에서 `PIT_MCap Top-150` (`compute_pit_mcap_universe`, `valid_codes=stock_frames`).
  2. 스냅샷 기준일 `D` 이하 최근 20영업일 `ADTV20 >= 20억 원`, 최신 DART PIT 공시 `available_date <= D` 및 경과 `<= 150일`, `equity > 0`, `assets > 0`, TTM 영업이익 산출 유효.
  3. 공통주(`is_krx_common_stock_code`), 상장폐지·거래정지·ETF 제외.
- 유동성·참여율 하한: `ADTV20 >= 2,000,000,000 KRW`, `participation_cap = 0.005`.
- 거래시간·바 구성 변경 대응: IS 구간은 거래소 세션 구조 변경 이전 일봉 캐시이며, `open/high/low/close/volume` 일봉 확정치만 사용한다.

## 4. 피처·규칙 (동결)
- 피처 정의 (기준일 `D` 이하 확정 데이터만 사용, 룩어헤드 0):
  - `B/P[D] = equity / PIT_MCap` (스냅샷 값; 최신 스냅샷 `<= D`), 유니버스 내 일별 횡단면 `rank(pct=True)` 값 `bp_pct`.
  - `flow20[D] = sum_20d(net_sum) × 1,000,000 / sum_20d(Close × Volume)`; 유니버스 내 `flow20_pct` (1=고수급).
  - `rsi2_ratio[D] = mean_2d(max(ΔClose,0)) / mean_2d(max(-ΔClose,0))` (0 나눗셈 → `NaN`); 2일 RSI(2)의 gain/loss 비율.
  - `CCI9[D]` = Lambert CCI(9), `MD==0` 구간 `NaN`.
  - `MA20[D]`, `MA60[D]`, `ATR14[D]` (TR의 14일 단순평균), `ADTV20[D]`.
- 진입 조건(전부 충족, D 종가 판정 → D+1 시가):
  1. `CCI9[D-1] <= -100` AND `CCI9[D] > -100` (A2 상향 재돌파) AND `CCI9[D] > -50` (강반등 확인).
  2. `MA20[D] > MA20[D-5]` AND `Close[D] > MA60[D]`.
  3. `bp_pct[D] >= 0.60` AND `flow20_pct[D] <= 0.80` AND `rsi2_ratio[D] >= 0.50`.
  4. `CoreRegimeEngine v2` (102110, 1+2축, `breadth_60=None`): `allow_new_entry == True` AND `max_gross_exposure >= 0.60`.
  5. `ATR14[D] > 0`, `tradable`, `ADTV20[D] >= 20억`.
- 청산 규칙(2단 ATR, `H-017` 동결):
  - `tail_cap = 10%`, `k_sl = 2.00`, `k_arm = 1.00`, `k_tp1 = 2.50`, `k_trail = 2.00`, `max_hold = 40`, `hard_max_hold = 80`, `-5%` Kill-Switch.
  - `single_100` 일괄 진입, `stop_lockout_bars`, `profit_lockout_bars` H-017 동결.
- 리밸런싱 주기: 신호 발생 시 비중첩 이벤트 진입(최대 슬롯 `w_max=0.34`, `S_min=1,000,000원`, 초기 자본 `50,000,000원`), 보유 중 신규 진입 없음.
- 비용 가정: `commission=0.00015`, `slippage=0.002`, `sell_tax=0.0025` (고정, 왕복 0.68%); `cost_2x`는 수수료·슬리피지·매도세 전건 2배(1.36%).
- 동결 파라미터: `w_max=0.34`, `entry_mode="single_100"`, 위 임계값 전부 고정(튜닝 0개).

## 5. 검증 구간 (3단계 프로토콜)
- 데이터셋: KRX 보통주 `krx_stocks_v3`, `102110` ETF, DART PIT QMJ, PIT_MCap, KIS 수급.
- Stage 1 IS 스크리닝 구간: `2016-04-01 ~ 2023-12-31` (`--allow-oos` 비활성, OOS `2024+` 미열람).
- Stage 2 전 구간 / 홀드아웃 구간 (Stage 1 통과 시 1회, 사람 승인 후): 전 구간 `2016-04-01 ~ 2026-12-02`, 홀드아웃 `2024-01-01 ~ 2026-12-02`.
- Stage 1 통과 전 홀드아웃 봉인 방법: 러너 `--allow-oos` 즉시 `SystemExit`, 모든 로더 `<= 2023-12-31` fail-closed.
- 결과 열람 후 동일 가설 사후 튜닝 금지 동의: **예**

## 6. 성공·실패 기준
- Stage 1:
  1. G0: `prefix_invariance_ok`, `state_integrity_ok`, `cost_double_count_ok`, `reentry_gap_ok` 전건 `True`.
  2. G1: 20일 추세 스프레드 `> 0`.
  3. G2: `Sharpe >= 0.50` AND `|MDD| <= 20.0%` AND `Trades >= 30`.
  4. G3: `cost_2x net_return_pct > 0`.
  5. G4: ATR 지터 4종(`k_sl=2.50`, `k_tp1=2.00`, `k_trail=2.50`, `k_arm=1.50`) 전건 `net_return_pct > 0` & `sharpe > 0`.
  6. G5: `raw_sharpe > max(placebo 5 seeds raw_sharpe)` (`seeds=(7,17,29,43,59)`).
  7. G6: `102110` 대비 `alpha_annualized > 0` & `alpha_t_stat >= 2.0`.
  8. G7: Block WFO (`126d + 5d purge`) `positive_ratio >= 0.50`.
- Stage 2: Stage 1 전건 + `DSR >= 0.95` (`n_trials` 전역 누적) + Block WFO `>= 5/8` & `blocks >= 8` + `not_tested == []` + 홀드아웃 `net > 0%` & `Sharpe >= 0.50`.
- 최소 표본/기간: Stage 1 `>= 5.0년` (`7.63년`), Stage 2 `>= 10.0년`.
- 생존 편향·비용 2배 스트레스: PIT 유니버스·상장폐지 포함 `krx_stocks_v3`, `cost_2x` 순수익 `> 0`.

## 7. 다중검정·trial 계획
- 예상 trial 수: Stage 1 IS 1회 (`n_trials 41 → 42`), Stage 1 통과 시 Stage 2 1회 (`43`).
- ledger 기록 방법: `scripts/run_h021.py`가 `docs/research/experiment_ledger.jsonl`에 정확히 1행 append (`is_only`, `paper_only`, config fingerprint, failures 포함).
- 중간 peek 금지: 구현·단위 테스트 완료 전 실제 IS 수익률/자산곡선 조회 금지(0-trial 스크리닝 근거는 별도 보관).
- Step0 진입식 전수 점검: 동결된 조건 전체 결합 신호 건수를 공식 러너에서 산출; 0건이면 등록 불가. 0-trial 스크리닝에서 C1 93거래·105 active 신호 확인.

## 8. 중단 규칙
- 데이터 결함 시: PIT 시총/MCap·DART·수급 커버리지 또는 G0 실패 시 즉시 중단·보고.
- 차단/쿼터 실패 시: OOS 데이터 `2024+` 접근 감지 시 fail-closed.
- 가설 기각 시: Stage 1 실패 시 `closed` 처리, OOS 미열람 유지, 원장 1행 기록 후 종료.

## 9. 코드·설정 fingerprint
- git commit: `61ff693`
- config hash: `4279c2c93fb88006ae7f8161370cf7d30d9c9bc00eaaea1349ac6972ae0d4b41`
- 데이터 manifest SHA-256:
  - `pit_mcap_h005_is.json`: `11a793bc9ab88c317a541921ba6ee2d2cd6500ac064a07c310f411bb1c4be2e4`
  - `dart_pit_qmj_h005_is.json`: `fdd2a82da8ac785c33380b0b1fe226b786fa4f0cf23cae3ef1f1b78f7952ba9f`

## 10. 결과 (평가 후 append)
- 실행일: 2026-12-18 (IS 1-Run, OOS 미열람)
- 결과: **Stage 1 PASS (`7/7` 게이트, G0 4/4)** — `Net +168.14%`, `CAGR +13.59%`, `Sharpe 1.13 (raw 1.1301)`, `Sortino 0.92`, `PF 3.52`, `MDD -11.93%`, `93거래`, 승률 `54.8%`, 평균보유 `28.5일`, 비용 `12,626,315원`; `cost_2x +135.79% / SR 0.98`; G1 추세 스프레드 `+2.2711% (n=105)`; G4 지터 `[137.44, 167.91, 176.52, 167.14]`; G5 플라시보 최대 raw SR `0.1446` vs 전략 `1.1301`; G6 `alpha_ann +12.649% / alpha_t 2.7716 / beta 0.127`; G7 Block WFO `9/14 (0.6429)`; `DSR(42) = 0.8327`; 레짐 분해 `NORMAL_TREND 12거래 승률 66.7% 평균 +5.01% SR 3.64 / NORMAL_RANGE 81거래 승률 53.1% 평균 +3.21% SR 1.26`.
- 판정: **Stage 1 PASS** (`H-021`, `n_trials = 42`). Stage 2 보류 (`oos_not_evaluated`). Stage 2 선행 조건: 운영자 승인 + 코드/설정 동결(`0줄 수정`) 후 1회 OOS 평가. **주의**: `DSR 0.8327 < 0.95`로 Stage 2 DSR 실패 가능성 존재.
- 후속 조치: `h021-is-20261218.{md,json}` 기록, `experiment_ledger.jsonl` 42행 append, `hypothesis-registry.md` 갱신. **2026-12-18 운영자 지시로 동결(`frozen`) 후 차기 전략 가설로 이동.**
- Stage 2 승인(2026-12-18) 후 데이터 감사: OOS `2024~2026` 구간에 **DART QMJ 확장 재무(`equity/assets/net_income`)와 PIT-MCap 원주가·주식총수 캐시 부재** (`dart_pit_oos_20261202.json` 23,606건은 `operating_income/debt_ratio`만 보유, `.h005_qmj_batch_cache.json` `end_year=2023`, `pit_mcap_h005_is.json`·`raw_price_cache_h005_is`는 IS 전용) → 동결 규칙의 `B/P` 및 `PIT Top-150` 유니버스를 OOS에서 재현 불가. **Stage 2 미실행 (`not_tested=["oos_qmj_missing","oos_pit_mcap_missing"]`), OOS 수익률 미열람, `n_trials=42` 유지(추가 trial 0).**
- Stage 2 데이터 수집·사전 감사(2026-12-20, `ADR-038` 수집 규칙 준수): OOS 확장 QMJ·PIT-MCap·수급 데이터를 수집·병합하고 IS 스냅샷 31회 유니버스·시총 완전 동일(`is_snapshot_universe_equal=true`, `is_snapshot_mcap_equal=true`) 및 IS 재현성 전 지표 완전 일치(`is_exact_match=true`)를 확인했다. 상세: `h021-oos-data-audit-20261220.md` (OpenDART 원장 `13,712/18,000`, KIS `3,432/20,000`, Flow 커버리지 `0.9961`, QMJ 전체 시드 커버리지 `0.9400`은 금융업종 2023년 이전 API 공백·`2024+` 커버리지 약 `98.9%`).
- **Stage 2 공식 1-Run (2026-12-20, 동결 코드 0줄·`--allow-oos`·`n_trials=46`)**: **FAIL → `closed`** (`h021-stage2-20261220.{md,json}`).
  - 전 구간(`2016-04-01 ~ 2026-12-02`): Net `+208.60%`, CAGR `+11.14%`, Sharpe `0.98`, Sortino `0.76`, PF `2.92`, MDD `-13.36%`, `119거래`(승률 `52.1%`, 평균보유 `27.5일`, 비용 `19,133,688원`), `DSR(46)=0.8368 < 0.95`, Block WFO `12/20 (0.6000) < 5/8`, 잔여알파 `alpha_ann +10.36% / alpha_t 2.6755 / beta 0.067`; G0 Full `4/4` PASS, `not_tested=[]`, 데이터 감사 커버리지 `0.9851`·`331`후보·`43`스냅샷(IS 31/OOS 12).
  - 홀드아웃(`2024-01-01 ~ 2026-12-02`): Net `+11.29%`, CAGR `+3.74%`, Sharpe `0.41 < 0.50`, MDD `-14.24%`, `26거래`(승률 `42.3%`, PF `1.57`, 비용 `2,520,758원`), G0 Holdout PASS.
  - Stage 2 Failures: `["stage2:dsr<0.95", "stage2:block_wfo<5/8", "stage2:holdout_failed"]`. 사전 등록 §1 반증 조건 2(`DSR < 0.95` 또는 Stage 2 Block WFO `< 5/8`)에 따라 **`closed`** 종결. OOS `2024-01-01 ~ 2026-12-02` 1회 사용 완료, 사후 튜닝·재분할 금지.
  - 데이터 manifest: `pit_mcap_h021_full.json` `dbfd0e94...`, `dart_pit_qmj_h021_full.json` `b074f513...`, 벤치 `102110` `14ae5d64...`; `experiment_ledger.jsonl` 46행 append.
