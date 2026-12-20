# H-026 사전 등록 명세: KRX 섹터 ETF 21종 CCI9 A2 breadth + 069500 MA120/ADTV20 + single_100 · 2단 ATR

- **ID**: `H-026` (`h026_krx_sector_cci9_breadth_trend_single100`)
- **상태**: `registered` (Stage 1 IS 1-Run 대기, OOS `2024+` 미열람)
- **작성일**: 2026-12-20
- **기반**: `ADR-039` (`CCI9 + 추가` 전용), `docs/research/h026-sector-cci9-breadth-step0-20261220.md`, [h026_signals.py](../../src/research/h026_signals.py), [run_h026.py](../../scripts/run_h026.py)

## 1. 가설 (반증 가능)
- `CCI9` 기반 신호(필수, `ADR-039`): KRX 섹터 ETF 21종 각각의 Lambert `CCI(9)`가 `CCI9[D-1] <= -100`에서 `CCI9[D] > -100`으로 상향 돌파(A2)하고 동시에 `CCI9[D] > -50`을 확인한 종목 수를 일별 집계한 **섹터 CCI9 A2 breadth**.
- 추가 요소(필수, `ADR-039`): 섹터 동시 발생 breadth `>= 1` + 매매 대상 `069500`의 `Close[D] > MA120[D]` + `ADTV20[D] >= 20억 원` + 거래가능(`tradable`) + 예열 `200`봉. `CoreRegime v2`는 사용하지 않는다.
- 한 문장: 유동성·매매가 불가한 21개 KRX 섹터 ETF의 CCI9 A2가 하나 이상 동시에 발생하고, 고유동성 KOSPI200 ETF `069500`이 `Close > MA120`·`ADTV20 >= 20억 원` 추세 조건을 충족할 때 D+1 시가 `single_100` + 2단 ATR(H-017 동결)로 매매하면 `102110` 대비 잔여 알파 `alpha_t >= 2.0`, `Sharpe >= 0.50`, `|MDD| <= 20%`를 달성한다.
- 예상 방향: 양(+). 섹터 내부의 동시 과매도 종료 신호가 광범위하게 발생할수록 KOSPI200의 단기 반등 지속 가능성이 높아진다.
- 반증 조건: Stage 1 7게이트 중 1건 미달 시 OOS `2024+` 열람 없이 `closed`; Stage 1 통과 후 전 구간 `DSR < 0.95` 또는 Stage 2 WFO `<5/8` 또는 홀드아웃 실패 시 `closed`.

## 2. 메커니즘·선행 근거
- 경제적/행동적 근거: 단일 섹터가 아닌 21개 섹터의 CCI9 A2가 동시에 발생하는 것은 개별 종목의 과매도 반등이 섹터 전반으로 확산되는 **내부 건강도 개선(internal breadth thrust)**을 뜻한다. 유동성이 낮은 섹터 ETF를 직접 매매하지 않고, 신호 입력으로만 사용해 유동성·괴리 리스크를 분리하고 고유동성 `069500`으로 체결한다.
- 선행 연구·관찰: `H-026` Step0(0-trial, IS 봉인)에서 `k1_trend`(21개 섹터 중 1개 이상 A2 + `069500` MA120/ADTV)는 raw `260`건, 8개 연도 전부 신호 존재(0거래 연도 없음), `gap20=53`·`gap40=32`, t+20 평균 `+1.294%`·중앙 `+1.189%`, t+40 평균 `+2.468%`·중앙 `+2.764%`를 기록했다.
- 기존 가설(`H-001`~`H-025`)과의 직교성: `H-022`는 3개 광의 ETF 자체 가격의 CCI9 A2 + `CoreRegime v2` 조합이고, `H-026`은 **21개 섹터 ETF의 CCI9 A2 동시 발생 breadth**를 신호 입력으로만 사용하며 매매 자산을 `069500` 단일 종목으로 고정한다. `H-024`(섹터 로테이션 Step0 NOGO)·`H-025`(브레드스 필터 + `102110` 가격 CCI9 Step0 NOGO)와 신호 방향·유니버스·매매 자산·레짐 필터 유무가 모두 다르다. `H-026`은 기존 가설의 파라미터 변경·유니버스 치환이 아니라 `ADR-039`에 따른 신규 ID·신규 신호다.

## 3. 데이터·유니버스
- 가격 원천:
  - 신호 입력: `data/shared_cache/krx_etf_h024_is/{code}.pkl` 21종(섹터 ETF, IS 일봉, 매매 불가·신호 전용). 코드: `091160`, `091170`, `091180`, `102960`, `102970`, `117460`, `117680`, `117700`, `140700`, `140710`, `139220`, `139230`, `139240`, `139250`, `139260`, `139270`, `139280`, `139290`, `227540`, `227550`, `227560`.
  - 매매 대상: `data/shared_cache/krx_etf_h024_is/069500.pkl` (`069500`, KODEX 200).
  - 벤치마크: `data/shared_cache/krx_etf/102110.pkl` (`102110`, TIGER 200).
- 수급/재무 원천: 없음(외부 API 추가 호출 없음, 기수집 IS 캐시만 사용).
- 유니버스 정의(사전 고정): 신호 입력 21개 섹터 ETF 고정; 매매 대상 `069500` 단일. 섹터 ETF는 유동성 하한 미달로 매매하지 않는다(`H-024` Track A Step0 NOGO 근거).
- 제외 규칙: 신호 입력 누락·OOS `2024+` 행 탐지 시 fail-closed 중단; `CoreRegime v2` 필터 없음; 정적 현금성 코어 없음(`ADR-037`).
- 유동성·참여율 하한: `ADTV20 >= 2,000,000,000 KRW`, `participation_cap = 0.005`(H-017 엔진 기본값).
- 거래시간·바 구성 변경 대응: IS 기간(`2015-01-02 ~ 2023-12-28`)은 KIS 일별 수정주가 캐시이며 거래시간·세션 변경 구간을 포함하지 않는다. OOS 편입 시 `ADR-038`과 세션 정의 재확인 후에만 사용한다.

## 4. 피처·규칙 (동결)
- 피처 정의:
  - 섹터별 `CCI9`: Lambert `CCI(9)`, `MD == 0 -> NaN`; A2 = `prev <= -100` AND `cur > -100` AND `cur > -50`.
  - `sector_a2_count[D]`: 21개 섹터 ETF의 A2 불리언 합(0~21).
  - `MA120 = 069500.close.rolling(120, min_periods=120).mean()`; `ADTV20 = rolling_mean(close * volume, 20)`; `tradable = compute_tradable(069500)`; 예열 `bar_index >= 200`.
- 진입/청산 규칙:
  - 진입: `sector_a2_count[D] >= 1` AND `069500.close[D] > MA120[D]` AND `069500.adtv20[D] >= 2,000,000,000` AND `tradable[D]` AND `bar_index >= 200`.
  - 진입 방식: `single_100` 1회, D+1 시가 체결, `w_max = 0.50`, 초기 자본 `50,000,000원`.
  - 청산: `H-017` 2단 ATR 동결 — `tail_cap=10%`, `k_sl=2.00`, `k_arm=1.00`, `k_tp1=2.50`, `k_trail=2.00`, `max_hold=40`, `hard_max_hold=80`, `-5%` Kill-Switch.
- 리밸런싱 주기: 이벤트 드리븐(신호일 D+1 진입), 동일 자산 중복 보유 없음.
- 포지션 크기: `single_100`, `w_max = 0.50`; 최대 포지션 1개.
- 비용 가정: `commission=0.00015`, `slippage=0.002`, ETF 매도세 `0.0`; `cost_2x`는 수수료·슬리피지 2배(매도세 0 유지).

## 5. 검증 구간 (3단계 프로토콜)
- 데이터셋: `H-026` IS 캐시(위 `krx_etf_h024_is` 21+1종, `krx_etf/102110.pkl`).
- Stage 1 IS 스크리닝 구간: `2016-04-01 ~ 2023-12-31` (`--allow-oos` 비활성, OOS sealed).
- Stage 2 전 구간 / 홀드아웃 구간(Stage 1 통과 시 사람 승인 후 1회): 전 구간 `2016-04-01 ~ 2026-12-02`, 홀드아웃 `2024-01-01 ~ 2026-12-02`.
- Stage 1 통과 전 홀드아웃 봉인 방법: 러너가 `IS_END` 초과 데이터·`--allow-oos`를 fail-closed로 거부하고 OOS 파일을 적재하지 않는다.
- 결과 열람 후 동일 가설 사후 튜닝 금지 동의: **예**

## 6. 성공·실패 기준
- Stage 1:
  - G0 4종 True: `prefix_invariance_ok`, `state_integrity_ok`, `cost_double_count_ok`, `reentry_gap_ok`.
  - G1 20일 추세 스프레드 > 0; G2 `Sharpe >= 0.50` & `|MDD| <= 20%` & `Trades >= 30`; G3 `cost_2x > 0`; G4 지터 4종(`k_sl=2.5`, `k_tp1=2.0`, `k_trail=2.5`, `k_arm=1.5`) 전건 net>0 & Sharpe>0; G5 raw Sharpe > 플라시보 5시드 최대; G6 `alpha_annualized > 0` & `alpha_t >= 2.0`(벤치 `102110`); G7 Block WFO `>= 0.50`.
- Stage 2: Stage 1 전건 + `DSR >= 0.95`(`n_trials` 누적) + Full WFO `>= 5/8` + `not_tested == []` + 홀드아웃 `net > 0%` & `Sharpe >= 0.50`.
- 현금성 코어 결합 시 추가 게이트(`H-024+` 필수): 해당 없음 — 정적 코어(`130730` 등) 결합 없음, `ADR-037` 준수.
- 최소 표본/기간: Stage 1 IS 8년, 최소 거래 수 `30`.
- DSR·WFO 기준: Stage 1 DSR는 기록·보고용이며 Stage 2 승격 기준 `>= 0.95`; WFO `block_days=126`, `purge_days=5`, Stage 1 `>= 0.50`, Stage 2 `>= 5/8`.
- 생존 편향·비용 2배 스트레스: `cost_2x`(수수료·슬리피지 2배) 통과 필수; 섹터 ETF 후보는 `2026-12-20` Step0 수집 시점 사전 목록으로 고정, 신호 입력 전용.

## 7. 다중검정·trial 계획
- 예상 trial 수: Stage 1 1회 (`n_trials 46 → 47`), 통과 시 Stage 2 1회(`48`).
- ledger 기록 방법: 러너가 `experiment_ledger.jsonl`에 정확히 1행 append; 중간 peek 금지.
- 중간 peek 금지: Stage 1 결과 확인 전 OOS `2024+` 미열람; 결과 열람 후 동일 가설 사후 튜닝 금지.
- Step0 진입식 전수 점검: `docs/research/h026-sector-cci9-breadth-step0-20261220.md` — `k1_trend` raw `260`건, 0거래 연도 없음, `effective_flat gap20=53`·`gap40=32`, t+20 평균 `+1.294%`·중앙 `+1.189%`, t+40 평균 `+2.468%`·중앙 `+2.764%`.

## 8. 중단 규칙
- 데이터 결함 시: 필수 컬럼·유효 날짜·IS 봉인 검사 실패 즉시 중단; 누락 섹터가 있으면 fail-closed.
- 차단/쿼터 실패 시: 이번 Stage 1은 로컬 캐시만 사용해 외부 호출 0건. 향후 OOS 수집 시 `docs/research/data-collection-rule-20261220.md`·`ADR-038`(KIS `KisCallGate` 일일 `20,000`회·간격·지터·쿨다운, OpenDART 일일 `18,000`회)을 준수한다.
- 가설 기각 시: Stage 1 실패 시 `closed`, OOS 미열람; Stage 2 실패 시 `closed`.

## 9. 코드·설정 fingerprint
- git commit: Stage 1 리포트 `git_commit`에 기록(실행 시 HEAD).
- config hash: Stage 1 리포트 `config_fingerprint`에 기록(`scripts/run_h026.py`).
- 데이터 manifest SHA-256: Stage 1 리포트 `data_manifest_sha256`에 23개 파일 기록(섹터 21 + `069500` + `102110`).

## 10. 결과 (평가 후 append)
- 실행일: 2026-12-20 (IS 1-Run, OOS `2024+` 미열람)
- 결과: **Stage 1 FAIL (`2/7` PASS, `G0 4/4`)** — `Net +11.57%`, `CAGR +1.42%`, `Sharpe 0.37 (raw 0.3689)`, `MDD -11.22%`, `47거래`, 승률 `51.1%`, 비용 `5,125,524원`; G1 추세 스프레드 `+1.8214% (n=253)` PASS, G2 `Sharpe 0.37 < 0.50` FAIL(거래 수·MDD는 통과), G3 `cost_2x -6.98% / SR -0.20` FAIL, G4 지터 `[10.23, 8.17, 9.76, 7.11]` PASS, G5 플라시보 `max 0.3835 > raw 0.3689` FAIL, G6 `alpha_ann +0.37% / alpha_t 0.2874` FAIL, G7 `Block WFO 6/14 (0.4286) < 0.50` FAIL. `DSR(47) = 0.1085`, `n_trials = 47`, `config_fingerprint = 3a8b19c9e015f02edd33e371f2a7e6eade08da3b494eee5ee15a864b99afda1b`.
- 판정: **Stage 1 FAIL → `closed`** (`failures=["sharpe<0.5", "cost_2x_fail", "placebo_fail", "residual_alpha_t<2.0", "block_wfo<0.5"]`), OOS 미열람.
- 후속 조치: `h026-is-20261220.{md,json}` 기록, `experiment_ledger.jsonl` 47행 append(`n_trials=47`), `hypothesis-registry.md` `closed` 갱신. 동일 가설의 파라미터 수정·재시도·OOS 열람 금지; 신규 가설은 `ADR-039`에 따라 `H-027+`로만 진행.
