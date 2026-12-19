# H-023 사전 등록 명세: KOSEF 단기자금 코어 + 미국 ETF `CCI9 A2`·`CoreRegime v2`·2단 ATR 위성

- **ID**: `H-023` (`h023_krw_cash_core_us_etf_cci9_a2_single100`)
- **상태**: `closed (Stage2 형식통과 · 코어희석 착시로 배치 보류)` — Stage 1 IS PASS(2026-12-19), Stage 2 형식 PASS(2026-12-20, OOS 1회 사용 완료), 사후 정밀 리뷰·ADR-037 배치 보류(2026-12-20)
- **작성일**: 2026-12-19 (KST)
- **기반 모듈**: [h023_signals.py](../../src/research/h023_signals.py), [run_h023.py](../../scripts/run_h023.py), [run_h023_stage2.py](../../scripts/run_h023_stage2.py), [h023-step0-20261219.md](./h023-step0-20261219.md)

## 0. 식별자
- ID: `H-023` (`h023_krw_cash_core_us_etf_cci9_a2_single100`)
- 제목: KOSEF 단기자금(`130730`) 70% 코어 + 미국 초유동성 ETF 4종(`SPY`·`QQQ`·`TLT`·`GLD`) 30% `CCI9 A2` 눌림목 위성 + `CoreRegime v2(SPY)` + `single_100` · 2단 ATR
- 등록일: 2026-12-19
- 작성자: AI Agent + Human Operator
- 상태: `closed (Stage2 형식통과 · 코어희석 착시로 배치 보류)`

## 1. 가설 (반증 가능)
- 한 문장: 총자본의 70%를 KOSEF 단기자금 ETF(`130730`)에 첫 공통 IS 거래일 시가로 매수후보유하고, 30% 위성은 미국 초유동성 ETF 4종(`SPY`, `QQQ`, `TLT`, `GLD`)에서 Lambert `CCI(9)`가 `<= -100` 진입 후 `> -100`을 상향 돌파(A2)하며 `> -50` 회복·`Close > MA200`·`CoreRegimeEngine v2(SPY)` `allow_new_entry`·`ADTV20 >= 20억 원`을 충족할 때 D+1 시가 `single_100` + 2단 ATR로 관리하면, `102110` 대비 유의한 잔여 알파(`alpha_t >= 2.0`)와 Stage 1 7게이트·Stage 2 `DSR >= 0.95`를 달성한다.
- 예상 방향: 위성 신호의 단기 과매도 반등 알파(비용 전 Step0 t+20 평균 `+1.916%`)와 130730의 저변동 안정 수익이 결합되어 Sharpe 개선·MDD 억제.
- 반증 조건:
  1. Stage 1 IS(`2016-04-01 ~ 2023-12-31`) 7게이트 중 1건이라도 미달하면 `2024-01-01+` 홀드아웃을 열람하지 않고 즉시 기각(`closed`)한다.
  2. Stage 1 통과 후 동결 평가한 전 구간에서 `DSR < 0.95` 또는 Stage 2 Block WFO `< 5/8`·홀드아웃 비보조 기준 미달이면 기각(`closed`)한다.
  3. Stage 1 통과 전·후 동일 가설 사후 파라미터/유니버스/비용/기간 튜닝 금지.

## 2. 메커니즘·선행 근거
- 경제적/행동적 근거:
  - `CCI(9)` A2는 단기 투매 이후 `-100` 상향 재돌파 시점을 포착하고 `> -50` 확인·`MA200` 상방으로 추세 훼손 종목을 배제한다. 미국 초유동성 ETF 유니버스는 개별주 대비 매도세·상장폐지·유동성 리스크가 작다.
  - `CoreRegimeEngine v2(SPY)` `allow_new_entry`로 위험자산 진입을 추세·변동성 국면과 정합시키고, H-017 동결 2단 ATR 관리(`k_sl=2.00`, `k_arm=1.00`, `k_tp1=2.50`, `k_trail=2.00`, `max_hold=40`, `hard_max_hold=80`, `-5%` Kill-Switch)로 개별 포지션 손실을 제한한다.
  - 잔여 자본 70%는 KOSEF 단기자금(`130730`, IS ADTV20 중앙값 `83.9억 원`)에 상시 예치해 위성 미투입 구간의 기회비용을 줄인다.
  - FX·원천징수: 미국 ETF를 `KRW=X` **D-1** 종가로 KRW 환산하고, ex-date 분배금의 15%를 조정 OHLC 수익률에서 차감한다(H-012 동결 규약).
- 선행 연구·관찰(0-trial 예비, 공식 판정 아님):
  - 본 위성 단독 4-ETF CCI9 A2 + MA200 + `single_100`(w=0.34)는 IS에서 Sharpe `0.81`·거래 `58`건 수준으로 DSR 허들에 못 미쳤으나, `130730` 70% 코어와 합산한 0-trial 예비 스크리닝에서 Sharpe `1.79`, MDD `-1.73%`, `DSR(n=44) 0.996`, Block WFO `12/14`를 관찰했다(공식 수치는 prereg 후 1회 실행에서만 확정).
  - `volume_ratio_20 >= 1.0`을 위성에 강제한 0-trial 비교는 거래 수·위성 수익을 악화시켜(H-021류 포함) H-023 리서치 가설에서는 제외했다. `trading_engine`의 `volume_ratio_20 >= 1.0` 조건은 별도 구현으로 유지한다.
- 기존 가설과의 차별점:
  - `H-001`·`H-003`·`H-007`·`H-010`(KRX 매크로 ETF TSMOM/카나리아/ERC/현금 스윕)과 달리 **미국 단일국 초유동성 ETF의 일간 CCI9 A2 눌림목**이 신호이고, 코어는 정적 `130730` 매수후보유다.
  - `H-012`(미국 ETF 월간 듀얼모멘텀)와 신호·주기·청산이 다르다(월간 모멘텀 vs 일간 CCI9 A2 + 2단 ATR).
  - `H-021`(KRX PIT Top-150 B/P·수급·RSI2)과 `H-022`(KRX 3-ETF MA120)와 자산·데이터·신호·유니버스가 모두 다르다.
  - OOS 데이터(`krx_us_h012_oos`, `krx_etf_oos`)가 이미 존재해 H-021처럼 OOS 데이터 결손으로 Stage 2가 막힐 가능성이 낮다(현재 미열람).

## 3. 데이터·유니버스
- 가격 원천(IS 봉인):
  - `data/shared_cache/krx_us_h012/{SPY,QQQ,TLT,GLD}.pkl` (2016-01-04 ~ 2023-12-29; `open/high/low/close/adj/volume/div`)
  - `data/exports/krw_fx_h023_is.pkl` (원천 `krx_us_h012/KRW_FX.pkl`에서 `<= 2023-12-31`만 기계적으로 봉인; 2016-01-01 ~ 2023-12-29)
  - `data/shared_cache/krx_etf/130730.pkl` (KOSEF 단기자금; 2015-03-02 ~ 2023-12-28)
  - 벤치 `data/shared_cache/krx_etf/102110.pkl` (TIGER 200; 2015-03-02 ~ 2023-12-28)
- 수급/재무 원천: 미사용.
- 유니버스 정의(사전 고정):
  - 코어: `130730` 1종.
  - 위성: `SPY`, `QQQ`, `TLT`, `GLD` 4종. `KRW=X`로 KRW 환산한 조정 OHLCV 사용.
  - 공통 거래일: 102110 거래일과 위성 4종 거래일의 교집합 중 `2016-01-01 ~ 2023-12-31`; 실제 IS Stage 1 평가는 `2016-04-01 ~ 2023-12-31`(로드된 공통 1,903일, IS 유효 1,846일).
- 제외 규칙:
  - 로더는 `IS_END(2023-12-31)` 초과 행이 하나라도 있으면 `SystemExit`로 fail-closed 중단(조용한 절단 금지).
  - 거래불가 바(`open<=0`·비유한 OHLC·`volume<=0`) 제외.
- 유동성·참여율 하한(`H-011+` 필수):
  - 위성 `ADTV20[D] >= 2,000,000,000 KRW` (IS 실측 SPY/QQQ/TLT/GLD 모두 충족, 신호 0건 탈락 없음).
  - `PARTICIPATION_CAP = 0.005`(주문일 `t-1` ADTV20의 `0.5%` 상한), H-017 체결 엔진이 적용.
  - 코어 `130730` IS ADTV20 중앙값 `83.9억 원`으로 하한 통과. ETF 매도세 `0.0%`.
- 거래시간·바 구성 변경 대응: IS 구간은 미국 정규장 일봉 `adj`/`div` 원천 기준이며, Stage 2에서도 동일 정의·manifest 해시를 사용한다. IS 기간 중 별도 세션 구조 변경은 확인되지 않았다.

## 4. 피처·규칙 (동결)
- 지표(모두 `D` 종가 이하만 사용, 룩어헤드 0):
  - `CCI9[D]` = Lambert CCI(9), `MD==0` 구간 `NaN`.
  - `MA200[D] = mean(close[D-199..D])`.
  - `ATR14[D]` = TR의 14일 단순이동평균.
  - `ADTV20[D] = mean(close·volume[D-19..D])` (KRW).
  - `CoreRegimeEngine v2` (`evaluate_series`, 기본 1+2축): SPY 원시 OHLCV(USD)로 산출한 `allow_new_entry`·state. `regime_on[D]`는 `allow_new_entry == True`.
  - `net_adj` = `adj` 총수익률에서 ex-date 분배금 `15% × div/prev_close` 차감; OHLC에 동일 scale 적용 후 `KRW=X` D-1 종가로 환산.
- 진입 조건(전부 충족, `D` 종가 판정 → `D+1` 시가 체결):
  1. `CCI9[D-1] <= -100` AND `CCI9[D] > -100` (A2 상향 재돌파) AND `CCI9[D] > -50` (확인).
  2. `Close[D] > MA200[D]`.
  3. `CoreRegimeEngine v2(SPY)` `allow_new_entry == True`.
  4. `ADTV20[D] >= 2,000,000,000 KRW`, `tradable == True`, `ATR14[D] > 0`.
  5. 위성 미보유 또는 재진입 락아웃 해제 상태(H-017 엔진 규칙).
- 포지션·자본 배분:
  - 총자본 `50,000,000원`: 코어 `35,000,000원`(70%) + 위성 `15,000,000원`(30%), 초기 배분 후 슬리브 간 리밸런싱 없음.
  - 코어: 첫 공통 IS 거래일(`2016-04-01`) 시가에 `130730` 정수 수량 매수, 잔여현금 유지, 만기까지 매도 없음.
  - 위성: `single_100` 1회 100% 진입, `w_max=0.34`(최대 3동시 보유), `S_min=1,000,000원`, `entry_mode="single_100"`, 분할매수 없음.
- 청산(위성, H-017 2단 ATR 동결):
  - `tail_cap_pct=0.10`, `k_sl=2.00`, `k_arm=1.00`, `k_tp1=2.50`, `k_trail=2.00`, `max_hold=40`, `hard_max_hold=80`, `market_crash_pct=0.05`, `stop_lockout_bars`, `profit_lockout_bars` H-017 기본값.
- 거래량 확인: `volume_ratio_20 >= 1.0`은 0-trial에서 위성 성과를 악화시켜 **H-023 리서치 규칙에서는 제외**한다(거래소 유동성은 ADTV20 하한·참여율로 통제).
- 비용 가정(동결):
  - 위성 미국 ETF: 편도 수수료 `0.01%` + 편도 FX `0.10%` = `H017Cost.commission 0.11%`, 편도 슬리피지 `0.02%`, ETF 매도세 `0.0%`; 왕복 약 `0.26%`. `div` 원천징수 `15%`는 조정 가격에 반영.
  - 코어 `130730`: 편도 수수료 `0.01%`, 편도 슬리피지 `0.02%`, 매도세 `0.0%`(초기 매수 1회만).
  - `cost_2x`: 위·코어의 commission·slippage·sell_tax 전건 2배. `sell_tax`는 0.

## 5. 검증 구간 (3단계 프로토콜)
- 데이터셋: 미국 ETF 4종 + `KRW=X` + `130730` + `102110` 벤치.
- Stage 1 IS 스크리닝 구간: `2016-04-01 ~ 2023-12-31` (`--allow-oos` 비활성, OOS `2024+` 미열람).
- Stage 2 전 구간 / 홀드아웃 (Stage 1 통과 및 사람 승인 후 1회): 전 구간 `2016-04-01 ~ 2026-12-02`, 홀드아웃 `2024-01-01 ~ 2026-12-02`.
- Stage 1 통과 전 홀드아웃 봉인 방법: 러너 `--allow-oos` 즉시 `SystemExit`, 모든 로더 `> 2023-12-31` 행 탐지 시 `SystemExit`, OOS 캐시는 Stage 1 실행 시 적재하지 않음.
- 결과 열람 후 동일 가설 사후 튜닝 금지 동의: **예**

## 6. 성공·실패 기준
- G0 Pre-Flight(실패 시 원장 미기록 중단):
  1. `prefix_invariance_ok`: 위성 4종 신호 함수의 다중 절단점 prefix 일치.
  2. `state_integrity_ok`: 위성 `cash >= 0`, `invested <= equity` + 코어 수량·평가액 불변식.
  3. `cost_double_count_ok`: 위성 모든 왕복 비용 2회(FIFO lot `entry_cost_n=1, exit_cost_n=1`) 및 코어 초기 비용 비음수.
  4. `reentry_gap_ok`: 손절 후 `stop_lockout_bars`, 전체 청산 후 `profit_lockout_bars` 재진입 금지.
- Stage 1(7게이트 전부 통과 필요):
  1. `G1`: 위성 20일 추세 스프레드(`g1_trend_spread`, D+1 시가→D+21 종가) > 0.
  2. `G2`: 합산 전략 `Sharpe >= 0.50` AND `|MDD| <= 20.0%` AND `total_trades >= 30`.
  3. `G3`: `cost_2x` 합산 순수익 `> 0.0%`.
  4. `G4`: 이웃 4종 지터(`k_sl=2.50`, `k_tp1=2.00`, `k_trail=2.50`, `k_arm=1.50`) 합산 전건 `net_return_pct > 0` & `Sharpe > 0`.
  5. `G5`: 5-시드(`7,17,29,43,59`) 플라시보(동일 코어 포함 합산) `raw_sharpe` > `max(placebo 5 seeds raw_sharpe)`.
  6. `G6`: `102110` 대비 `alpha_annualized > 0` & `alpha_t_stat >= 2.0` (HAC).
  7. `G7`: Block WFO(`126d + 5d purge`) 양수 비율 `>= 0.50`.
- Stage 2: Stage1 전건 + `DSR >= 0.95`(전역 ledger `n_trials` 누적) + Full WFO `>= 5/8` & `blocks >= 8` + `not_tested == []` + 홀드아웃 `net_return_pct > 0` & `Sharpe >= 0.50` + `ExecutorMode.PAPER_ONLY`.
- 최소 표본/기간: Stage 1 `>= 5.0년`(IS 7.71년), Stage 2 `>= 10.0년`; 위성 `Trades >= 30`.
- 생존 편향·비용 2배 스트레스: ETF 4종·130730 전 기간 상장 지속(상장폐지 없음), `cost_2x` 순수익 `> 0`.

## 7. 다중검정·trial 계획
- 예상 trial 수: Stage 1 IS 1회 (`n_trials 43 → 44`), Stage 1 통과 시 Stage 2 1회 (`45`, 별도 승인).
- DSR 허들: 작성 시점 `n_trials=44` 기준(가우시안) IS 최소 연환산 Sharpe `1.4097` / Full `1.1949`; 실제 DSR은 합산 일간 수익률·실측 `n_trials`로 계산.
- ledger 기록 방법: `scripts/run_h023.py`가 공식 Stage 1에서 `docs/research/experiment_ledger.jsonl`에 정확히 1행 append (`is_only`, `paper_only`, config fingerprint, failures 포함).
- 중간 peek 금지: 공식 Stage 1 전 실제 IS 합산 성과를 확정 열람하지 않는다. 0-trial 예비는 별도로 기록.
- Step0 진입식 전수 점검(완료): 전체 결합 신호 `raw=102` (`SPY 40`·`QQQ 34`·`TLT 11`·`GLD 17`), 고유 신호일 `85`, FLAT 가정 `effective gap20=39`·`gap40=27`, 0거래 연도 `[]`, 고정호라이즌 평균 `t+1 +0.0827%`, `t+3 +0.3312%`, `t+5 +0.6654%`, `t+10 +1.1436%`, `t+20 +1.9161%` (n=101, 비용 미반영), `prefix_invariance=True`, MA200 워밍업 `True`.

## 8. 중단 규칙
- 데이터 결함 시: OOS 행 탐지·결측·FX/코어 결측·예열 실패 시 `SystemExit`, 원장 미기록.
- 차단/쿼터 실패 시: 로컬 캐시만 사용(외부 API 호출 0건).
- 가설 기각 시: Stage 1 1건이라도 미달 시 `closed` 기록, OOS 미열람, 동일 메커니즘 사후 튜닝 금지.

## 9. 코드·설정 fingerprint
- git commit: 구현 커밋에서 러너가 기록(공식 Stage 1 실행 전 §9 동결).
- config_fingerprint: `e82d62b62c7e0c6b621c0efd4f1daecd45f59e2aa64789121a646bd38b923f85`
- strategy_fingerprint: `80d711bcdb8bc791df50ad66f3746bcc8cfe353acdd2dcb47d5ab9a4575b96ab`
- 데이터 manifest SHA-256:
  - `SPY`: `c006f0c9a4c25f925b27ff08f5f1d054afc0c20dd2875483c7466f2c77838391`
  - `QQQ`: `8fcb879cadc9fafdaa2ae7be7e0270340cc6c342994002277e0f3f44317dde20`
  - `TLT`: `73dbb9dd63cd6b4332a3978033938dcb7e5089115114de76721c014826dd8fad`
  - `GLD`: `fa27772e42316507f96502db05d15c0f0da34c134d4e83733d44221c238d3a4a`
  - `KRW_FX` sealed IS: `b385ea466f182319441fc1ca379a7b1b635446526ef0a23e256f855a48b28b82`
  - `130730`: `ec4999c97ccba5cf36102562e3c172e62584d5822da1de2d4e80f7c0eb6c675b`
  - `102110`: `1a3252fee2e98d851660b2b09b5d83194862dffa9a9d287ce034c9f83d94dcbc`

## 10. 결과 (평가 후 append)
- 실행일: 2026-12-19 (IS 1-Run, OOS 미열람)
- 결과: **Stage 1 PASS (`7/7` 게이트, G0 4/4)** — 합산 `Net +15.86%`, `CAGR +1.92%`, `Sharpe 1.39 (raw 1.3948)`, `MDD -3.83%`, `71거래`, 승률 `57.7%`, `PF 1.68`, 평균보유 `28.3일`, 총비용 `1,058,344원`; 위성 단독 `Net +21.40%`, `Sharpe 0.62`, `MDD -11.89%`, `71거래`, 비용 `1,047,919원`; 코어 `130730` 수량 `417`, 잔여현금 `50,396원`, 매수비용 `10,425원`, 평가액 `34,989,575 → 39,718,355원`.
- 게이트: G1 20일 추세 스프레드 `+1.0707% (n=101, inactive=4599)`; G2 PASS; G3 `cost_2x +12.49% / Sharpe 1.21`; G4 지터 `[17.39, 15.28, 17.20, 15.09]` / Sharpe `[1.43, 1.40, 1.44, 1.31]`; G5 플라시보 `strat raw 1.3948 > max 1.1319`; G6 `102110` 대비 `alpha_ann +2.043% / alpha_t 3.8107 / beta -0.0021`; G7 Block WFO `12/14 (0.8571)`.
- 레짐 분해(위성 거래): `NORMAL_TREND 3거래(승률 100.0%, 평균 +2.42%, SR 4.08)`, `NORMAL_RANGE 68거래(승률 55.9%, 평균 +0.78%, SR 1.46)`; 종료 사유 `trend_exhaust 32 / stop_loss 21 / take_profit 16 / time_stop 1 / early_fail 1`.
- DSR: `DSR(44) = 0.9314 < 0.95` (IS 기준; Stage 1 게이트 아님, Stage 2 심판 조건). `n_trials=44` (원장 43→44행, 1행 append), git commit `26c103b`, config fingerprint `e82d62b62c7e0c6b621c0efd4f1daecd45f59e2aa64789121a646bd38b923f85`.
- 판정: **Stage 1 PASS**, Stage 2 미실행 (`not_tested=["oos_not_evaluated"]`) — OOS `2024+` 미열람. Stage 2는 사람의 별도 승인 후 동결 코드(`0줄 수정`)로 1회 평가.
- 후속 조치: [h023-is-20261219.md](./h023-is-20261219.md), [h023-is-20261219.json](./h023-is-20261219.json) 기록; `experiment_ledger.jsonl` 44행; `hypothesis-registry.md` `Stage1 PASS` 갱신; `DEVLOG.md` 기록.

### Stage 2 OOS 평가 (2026-12-20, 동결 코드 0줄·사람 승인 후 1-Run)
- 리뷰: [h023-review-20261220.md](./h023-review-20261220.md), [ADR-036](../decisions/ADR-036.md). 동결 전략/Stage1 러너 해시 `11df21ba…`/`dde03cda…` 변경 0줄; 별도 Stage2 러너 `scripts/run_h023_stage2.py` 사용.
- 전 구간(`2016-04-01 ~ 2026-12-02`): `Net +26.75%`, `CAGR +2.25%`, `Sharpe 1.51`, `MDD -3.83%`, `109거래`(승률 `60.6%`, PF `1.70`, 비용 `1,692,331원`), `DSR(45)=0.9931 >= 0.95`, Full Block WFO `16/19 (0.8421)`, `not_tested=[]`, `102110` 대비 `alpha_ann +2.351%/t=5.0908/beta 0.0012`.
- 홀드아웃(`2024-01-01 ~ 2026-12-02`): `Net +9.76%`, `CAGR +3.25%`, `Sharpe 1.90`, `MDD -1.33%`, `38거래`(승률 `65.8%`, PF `1.86`, 비용 `533,760원`).
- G0: Full/Holdout `state_integrity_ok`·`cost_double_count_ok`·`reentry_gap_ok` 모두 `True`; `ATR14>0` 전 표본 `158/158`(위반 0).
- 데이터: 전 구간 full 원천(`krx_us_h012_full`, `krx_etf_oos`), 공통 `2,591`일/평가창 `2,534`일/홀드아웃 `688`일, 종료일 초과 FX `1`행 트림; IS 원천과 full 원천 overlap 전 컬럼 불일치 0.
- 원장: `n_trials=45` (44→45행, `mode="oos_holdout"`, `executor_mode="paper_only"`, `failures=[]`), git `2dafde0`, config fingerprint `e82d62b6…`, strategy fingerprint `80d711bc…`.
- 판정: **Stage 2 PASS** (`Stage1 전건 + DSR 0.9931 + Full WFO 16/19 + not_tested=[] + Holdout Net/Sharpe 통과 + paper_only`). OOS는 1회 사용 완료; 사후 튜닝·재분할 없음. 리포트 [h023-stage2-20261220.md](./h023-stage2-20261220.md) / [h023-stage2-20261220.json](./h023-stage2-20261220.json).

### 사후 정밀 리뷰 및 최종 판정 변경 (2026-12-20, [h023-critical-review-20261220.md](./h023-critical-review-20261220.md), [ADR-037](../decisions/ADR-037.md))
- `evaluate_cash_core_excess(comb, core100, sat, n_trials=45)` 검증 결과 `excess_raw_sharpe=0.1569`, **`excess_dsr=0.0413`**, `satellite_raw_sharpe=0.6234`, **`satellite_dsr=0.3984`**, `failures=('excess_dsr<min', 'satellite_dsr<min', 'core_dilution_detected')`로 확인됐다(`Core100%` `130730` `+23.84%` 대비 10.67년 `+2.91%p`, 연 약 `+0.23%p` 초과수익).
- 최종 판정: **`closed` (Stage 2 형식 통과 · 코어 희석 착시로 페이퍼/실전 배치 보류)** — 동결 코드·원장 불변 유지, `trading_engine/` 배치 어댑터 미개발.
