# Strategy Discovery Process v2 — 설계

- 작성일: 2026-11-29
- 상태: 구현 완료, IS 기준선 1회 실행 대상
- 범위: `src/backtest/kr_guard.py`, `src/research/factor_ic.py`,
  `src/backtest/cross_sectional.py`, `src/research/edge_stress.py`,
  `src/rule_engine/factor_library.py`, `src/research/validation_v2.py`,
  `src/collector/dart_pit.py`, `src/collector/kis_flow.py`,
  `scripts/run_strategy_discovery_v2.py`
- 불변 조건: `ExecutorMode.PAPER_ONLY`, S-003 동결(0줄 diff), OOS(2024-01-01~)
  미평가, 사후 파라미터 튜닝 금지

---

## 1. v1 탐색 실패의 6가지 근본 원인

1. **3년 표본의 t≥2.0 검정력 함정**
   2021~2023년(약 730거래일)만으로는 연율 알파 t-통계량 2.0을 안정적으로
   넘기 어렵다. v1은 이 낮은 검정력에서 `risk_adj_momentum`의 잔여 알파
   t=0.75를 탈락시켰지만, 동시에 진짜 엣지도 검출하지 못할 수 있는
   구조였다. v2는 표본 길이에 따라 요구 t를 1.0/2.0으로 분리하고
   `short_sample_power_warning`을 명시한다.

2. **KR 비용 바닥 vs 단기 회전**
   한국 시장의 왕복 비용(수수료+거래세+슬리피지)은 대략 0.5% 수준이다.
   3~5일 보유 전략은 일평균 0.1~0.2%의 엣지가 없으면 비용에 잠식된다.
   v1 `short_reversion`은 순수익 -56.88%, 샤프 -1.81로 비용 바닥을
   넘지 못했다. v2는 20거래일 리밸런스·턴오버 버퍼·비용 2배 게이트를
   기본으로 둔다.

3. **pykrx/OHLCV 단일 모달리티**
   v1 후보는 가격·거래량과 KRX 수급(수집 불가)에만 의존했다. KRX MDC
   장애 시 수급 후보가 전부 `NOT_TESTED`로 사라졌다. v2는 DART PIT
   재무와 KIS 수급을 pykrx 비의존 수집기로 분리해 모달리티를 넓힌다.

4. **IC·플라시보·상한가 판정 버그**
   - v1 Fast-Fail은 절댓값 IC를 사용해 사전 등록 방향(`expected_sign`)을
     무시했다.
   - 겹치는 미래 수익률(H=5/10/20)의 자기상관을 보정하지 않아 t-통계량이
     과대추정됐다.
   - 플라시보는 단일 포지션 기준선이라 top_k 분산 전략과 회전율이
     불일치했다.
   - 상한가 차단이 D+1 종가로 판정되어 시가 체결 경로에 룩어헤드가 있었다.
   v2는 `expected_sign` 기반 HAC t, `max_positions=top_k` 플라시보,
   `is_open_limit_up` 시가 판정으로 교정한다.

5. **3개 후보의 좁은 가설 공간**
   v1은 `short_reversion`, `risk_adj_momentum`, `flow_drift` 3개만
   사전 등록했다. v2는 5개 OHLCV 단일 팩터 + 3개 사전 등록 합성 +
   조건부 수급/PIT 팩터로 가설 공간을 넓히되, 전부 실행 전에 고정한다.

6. **이중 게이트·DSR 부재·OOS 오염**
   v1은 IC/스트레스 이중 게이트만 있고 다중 검정 보정(DSR)과 블록 WFO가
   없었다. 또한 2024~2026 구간이 이미 관측되어 OOS로 재사용할 수 없다.
   v2는 Stage 1(측정) / Stage 2(승격) 게이트, DSR, 비중첩 블록 WFO,
   실험 원장을 도입하고 OOS를 `2024-01-01`에서 하드 차단한다.

---

## 2. v2 3계층 아키텍처

### Layer 1 — 멀티모달 수집·사전 등록 팩터

- **수집기**
  - `src/collector/dart_pit.py`: OpenDART `CORPCODE.xml`·재무제표 행 파싱,
    실제 접수일(`rcept_dt`)을 `available_date`로 사용.
  - `src/collector/kis_flow.py`: KIS 외국인·기관 순매수 대금 정규화,
    기존 `investor_flow` pkl 캐시 규약 재사용.
  - OHLCV: 기존 `data/shared_cache/kospi_ohlcv` pkl.
- **팩터 라이브러리** (`src/rule_engine/factor_library.py`)
  - 모든 패널은 D일까지의 봉만 사용(룩어헤드 0).
  - ADTV20 ≥ 50억 원, 최근 20봉 `open > 0` 유동성·거래정지 마스크.
  - `cross_sectional_zscore`, `build_composite_panel`로 합성.
- **IC 하네스** (`src/research/factor_ic.py`)
  - Newey-West(Bartlett) HAC t-통계량, `max_lag = horizon - 1`.
  - 5분위 단조성(Spearman), 사전 등록 `expected_sign` Fast-Fail.

### Layer 2 — 포트폴리오 정합 스트레스

- `src/backtest/cross_sectional.py`
  - `limit_up_mode="open"`: D+1 시가 상한가 차단(룩어헤드 제거).
  - `regime_exposure`: BEARISH 0.0, 그 외 1.0 일별 노출 상한.
  - `weight_scheme="inv_vol"`: 신호일까지 20일 변동성 역수 가중.
  - `diagnostics`: 가격>슬롯, 상한가, 거래정지, 리밸런스 횟수.
- `src/research/edge_stress.py`
  - `run_placebo_baseline(max_positions=top_k, capital=...)`:
    전략과 동일한 동시 보유 슬롯·자본으로 무작위 기준선 생성.
  - 비용 2배, top_k 지터, 시장 베타 제거 잔여 알파.

### Layer 3 — 2단계 승격 게이트·DSR·원장

- `src/research/validation_v2.py`
  - `deflated_sharpe_ratio`: Bailey & López de Prado(2014), 다중 검정 보정.
  - `evaluate_block_wfo`: 126일 블록 + 5일 purge, 비중첩 Sharpe/MDD.
  - Stage 1: IC, 플라시보, 비용 2배, 지터, Sharpe≥0.5, |MDD|≤25%,
    WFO 양수 비율≥0.5, 표본 길이별 잔여 알파.
  - Stage 2: Stage 1 + DSR≥0.95 + WFO 양수 비율≥5/8 + 장기 이력/신선한
    홀드아웃. 어떤 경우에도 `ExecutorMode.PAPER_ONLY`.
  - 실험 원장: JSONL, `config_fingerprint`, `n_trials` 기록.
- `scripts/run_strategy_discovery_v2.py`
  - OOS 하드 차단, IS 1회 실행, Markdown/JSON 보고서, 원장 append.

---

## 3. 사전 등록 가설 카탈로그

### 3.1 OHLCV 단일 팩터 (전부 `expected_sign=1`, `rebalance_days=20`)

| 이름 | 정의 | 가설 |
|---|---|---|
| `mom_6_1` | `close[-22] / close[-127] - 1` | 6개월 추세 지속성 |
| `low_vol_60` | `-std(60일 수익률) x sqrt(252)` | 저변동성 프리미엄 |
| `rev_20` | `-(close[-1]/close[-21] - 1)` | 단기 과매도 반전 |
| `dist_52w_high` | `close / max(high, min(보유봉,252))` | 52주 고점 근접도 |
| `idio_vol_60` | `-std(r_i - beta x r_m, 60일)` | 시장 베타 제거 잔차 저변동성 |

### 3.2 사전 등록 합성 팩터 (동일가중, `min_factors=2`)

| 이름 | 구성 |
|---|---|
| `comp_defensive_mom` | `low_vol_60` 1/3 + `mom_6_1` 1/3 + `dist_52w_high` 1/3 |
| `comp_lowvol_rev` | `low_vol_60` 1/2 + `rev_20` 1/2 |
| `comp_quality_defensive` | `low_vol_60` 1/3 + `idio_vol_60` 1/3 + `mom_6_1` 1/3 |

### 3.3 조건부 팩터

| 이름 | 조건 | 정의 |
|---|---|---|
| `flow_persistence_20` | 수급 캐시 존재 | `sum(net_sum)/ADTV20 x 양수일 비율` |
| `pit_quality` | DART PIT 파일 존재 | 최신 공시 영업이익·부채비율 품질 점수 |

> 위 목록은 실행 전에 고정한다. 결과를 본 뒤 이름·가중치·창 길이를
> 바꾸는 것은 금지한다. 변경이 필요하면 새 사전 등록 버전으로 기록한다.

---

## 4. OOS 격리·거버넌스

- **하드 컷오프**: `OOS_CUTOFF = 2024-01-01`. `--end >= 2024-01-01`은
  `--allow-oos` 없이는 `SystemExit`.
- **이미 관측된 구간**: 2024-01 ~ 2026-11은 v1/v2 개발 과정에서 관측됨.
  OOS로 재사용하지 않는다.
- **신선한 홀드아웃 후보**:
  - 2026-12-01 이후 순수 홀드아웃(데이터 축적 후 1회),
  - 또는 2015~2020 장기 이력(수집 완료 후 1회).
- **원장**: 모든 후보 평가는 `docs/research/experiment_ledger.jsonl`에
  `config_fingerprint`, `n_trials`, 게이트 결과와 함께 기록한다. DSR의
  `n_trials`는 원장의 기존 유효 라인 수 + 현재 실행 패밀리 전체 시도
  수이다.
- **사후 튜닝 금지**: IS 결과를 본 뒤 임계값·top_k·가중치를 조정하지
  않는다. 조정이 필요하면 새 가설로 원장에 기록하고 OOS 자격을 다시
  심사한다.
- **실행 모드**: `ExecutorMode.PAPER_ONLY` 고정. Stage 2 통과도 실거래
  활성화가 아니라 paper 승격 자격이다.

---

## 5. v2.0.1 리뷰 반영 이력 (2026-11-29)

`pro-reviewer` 지적(H1 + M1–M6 + L1/L6/L7/L8/L9)을 TDD로 반영했다.
원본 IS 기준선(`docs/research/strategy-discovery-v2-is-20261129.md`·
`.json`, `docs/research/experiment_ledger.jsonl`)은 **수정·재실행하지
않았다**(41a6e76 대비 diff 0).

- **H1 자본잠식**: DART `equity <= 0`이면 유한한
  `CAPITAL_IMPAIRED_DEBT_RATIO=1,000,000`으로 표시한다. 음수·비유한
  부채비율은 `filter_pit_fundamentals`와 `_pit_quality_value`에서
  배제/`-1.0` 처리한다. `Infinity`/음수 부채비율이 품질 점수를
  높이는 경로를 차단했다.
- **M1 플라시보 진입률**: `free_slot_days = n_days * slots - trades * hold`
  기준으로 `entry_prob`를 계산해 0.5 상한 포화를 제거했다.
- **M2/L1 플라시보 레짐·상한가**: `run_placebo_baseline`에
  `limit_up_mode`, `regime_exposure`를 추가했다. 노출 0 이하인 날은
  신규 진입을 막고 보유분을 당일 종가에 청산한다(누락일 1.0).
- **M3 DSR 시도 수**: 후보 순서와 무관한 패밀리 단위
  `family_trials = prior + len(panels) * (2 if regime_defense else 1)`를
  모든 후보에 동일 적용한다. 전역 원장 집계는 의도적으로 보수적이다.
- **M4 HAC 시차**: H=1은 0, H>1은
  `min(n-2, max(2*(H-1), int(4*(n/100)^(2/9))))`를 사용해 겹치는
  MA(H-1) 수익률의 자기상관을 보정한다.
- **M5 후방 호환**: `evaluate_factor_ic` 기본값을
  `expected_sign=0, use_hac=False`로 되돌려 기존 iid t·절댓값 계약을
  100% 유지한다. v2 CLI만 `expected_sign=spec.expected_sign,
  use_hac=True`를 명시한다.
- **M6 DART PIT 계약**: `rcept_dt_by_code` 매핑 필수, 비어 있지 않은
  `year: str`, `reprt_code` 전달, `fs_div`(CFS/OFS) 우선 필터를 적용했다.
  정정공시는 정정 접수일을 써야 한다는 주의를 docstring에 명시했다.
- **L6**: KIS 수급 빈 결과는 pkl 캐시를 쓰지 않는다.
- **L7**: PIT 동일자 정정 레코드는 stable sort 후 마지막 레코드가
  결정적으로 선택된다.
- **L8**: 모듈 docstring의 유동성 기준을 50억 원으로 정정했다.
- **L9**: `evaluate_block_wfo`는 파라미터 재적합 없는 비중첩 블록
  안정성 검사임을 docstring에 명시했다.
