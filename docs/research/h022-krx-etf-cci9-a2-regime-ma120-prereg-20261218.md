# H-022 사전 등록 명세: KRX 3-ETF CCI9 A2 + CoreRegime v2 + MA120 + single_100 · 2단 ATR

- **ID**: `H-022` (`h022_krx_etf_cci9_a2_regime_ma120_single100`)
- **상태**: `registered` (Stage 1 IS 1-Run 대기, OOS `2024+` 미열람)
- **작성일**: 2026-12-18
- **기반**: [h017_core.py](../../src/research/h017_core.py), [core_regime.py](../../src/regime/core_regime.py), [h022_signals.py](../../src/research/h022_signals.py)

## 1. 가설 (반증 가능)
- 한 문장: 유동성 하한 `ADTV20 >= 20억 원`을 충족하는 KRX ETF 3종(`069500`, `229200`, `130730`)에서 Lambert `CCI(9)`가 `<= -100` 진입 후 `> -100`을 상향 돌파(A2)하고 `> -53`까지 확인되며, `CoreRegimeEngine v2`(102110, 1+2축) `allow_new_entry == True` 및 `Close > MA120` 구간이면 D+1 시가 `single_100` + 2단 ATR(H-017 동결)로 관리해 ETF 비용·매도세 구조에서 `102110` 대비 잔여 알파 `alpha_t >= 2.0`, `Sharpe >= 0.50`, `|MDD| <= 20%`를 달성한다.
- 반증 조건: Stage 1 7게이트 중 1건 미달 시 2024+ OOS 열람 없이 `closed`; Stage 1 통과 후 전 구간 `DSR < 0.95` 또는 Stage 2 WFO `<5/8` 시 `closed`.

## 2. 메커니즘·선행 근거
- CCI(9) A2 단기 과매도 종료 반등에 **강한 반등 확인(`> -53`)** + **장기 추세(`Close > MA120`)** + **레짐(`CoreRegime v2 allow_new_entry`)**를 결합해 추세장 눌림목만 취한다.
- 0-trial IS 스크리닝에서 3-ETF + MA120 + `CCI>-53`이 `Net +42.45%`, `SR 1.09`, `MDD -7.05%`, `33거래`, `alpha_t 2.27`을 기록(0 trial). `143850/152380/132030/138230`은 `ADTV20` 중앙값 `<20억`으로 H-011+ 유동성 하한 미달 제외.
- 기존 H-011(RSI2), H-015(ZLR), H-017(Donchian)과 진입 메커니즘·검증 규칙이 다르다.

## 3. 데이터·유니버스
- 가격: `krx_etf/069500.pkl`, `krx_etf_stage0/229200.pkl`, `krx_etf/130730.pkl`, 벤치 `krx_etf/102110.pkl` (IS `<=2023-12-28` fail-closed).
- 유니버스: `069500`, `229200`, `130730`; 일별 `ADTV20 >= 2,000,000,000 KRW`, `participation_cap = 0.005`.
- 제외: `143850/152380/132030/138230`(유동성 하한 미달); ETF 매도세 `0.0%`.

## 4. 피처·규칙 (동결)
- `CCI9`: Lambert CCI(9), `MD==0 -> NaN`; `MA120 = close.rolling(120).mean()`; `ATR14`, `ADTV20`.
- 진입: `CCI9[D-1] <= -100` AND `CCI9[D] > -100` AND `CCI9[D] > -53` AND `Close[D] > MA120[D]` AND `CoreRegime v2 allow_new_entry == True` AND `ADTV20[D] >= 20억`.
- 진입 방식: `single_100` 1회 100%, `w_max = 0.50`(최대 2슬롯), 초기 자본 `50,000,000원`.
- 청산: `H-017` 2단 ATR 동결 — `tail_cap=10%`, `k_sl=2.00`, `k_arm=1.00`, `k_tp1=2.50`, `k_trail=2.00`, `max_hold=40`, `hard_max_hold=80`, `-5%` Kill-Switch.
- 비용: `commission=0.00015`, `slippage=0.002`, ETF 매도세 `0.0`; `cost_2x`는 수수료·슬리피지 2배(매도세 0 유지).

## 5. 검증 구간
- Stage 1 IS: `2016-04-01 ~ 2023-12-31` (`--allow-oos` 비활성, OOS sealed).
- Stage 2 (Stage1 통과 시 사람 승인 후 1회): 전 구간 `2016-04-01 ~ 2026-12-02`, 홀드아웃 `2024-01-01 ~ 2026-12-02`.
- 결과 열람 후 동일 가설 사후 튜닝 금지: **예**

## 6. 성공·실패 기준
- G0 4종 True; G1 20일 추세 스프레드 >0; G2 `Sharpe >=0.50` & `|MDD| <=20%` & `Trades>=30`; G3 `cost_2x >0`; G4 지터 4종(`k_sl=2.5`, `k_tp1=2.0`, `k_trail=2.5`, `k_arm=1.5`) 전건 양수; G5 raw Sharpe > 플라시보 5시드 최대; G6 `alpha_annualized>0` & `alpha_t>=2.0`; G7 Block WFO `>=0.50`.
- Stage 2: Stage1 전건 + `DSR >= 0.95`(`n_trials` 누적) + WFO `>=5/8` + `not_tested==[]` + 홀드아웃 `net>0%` & `Sharpe>=0.50`.

## 7. 다중검정·trial 계획
- 예상 trial: Stage 1 1회 (`n_trials 42 → 43`), 통과 시 Stage 2 1회 (`44`).
- ledger: 러너가 `experiment_ledger.jsonl`에 정확히 1행 append; 중간 peek 금지.

## 8. 중단 규칙
- OOS 탐지·G0 실패 시 즉시 중단; Stage 1 실패 시 `closed` 및 OOS 미열람.

## 9. 코드·설정 fingerprint
- config hash: `scripts/run_h022.py` `config_fingerprint`; git commit은 Stage 1 리포트 `git_commit`.
- 데이터 manifest: ETF 캐시(IS sealed) 사용, 러너가 SHA-256 기록.

## 10. 결과
- 실행일: 2026-12-18 (IS 1-Run, OOS 미열람)
- 결과: **Stage 1 FAIL (`6/7` PASS, `G0 4/4`)** — `Net +42.45%`, `CAGR +4.68%`, `Sharpe 1.09 (raw 1.0876)`, `MDD -7.05%`, `33거래`, 승률 `51.5%`, `PF 2.95`, 비용 `4,475,597원`, 평균보유 `37.3일`; G1 `+1.4731% (n=45)`, G2 PASS, G3 `cost_2x +30.50% / SR 0.82`, G4 지터 `[26.98, 38.24, 42.16, 40.21]`, G5 플라시보 최대 raw `0.3119 < 1.0876`, G6 `alpha_ann +4.06% / alpha_t 2.2724`, **G7 Block WFO `6/14 (0.4286) < 0.50` FAIL**. `DSR(43) = 0.7859`, `n_trials = 43`.
- 판정: **Stage 1 FAIL → `closed`** (`failures=["block_wfo<0.5"]`), OOS 미열람.
- 후속 조치: `h022-is-20261218.{md,json}` 기록, `experiment_ledger.jsonl` 43행 append, `hypothesis-registry.md` 갱신.
