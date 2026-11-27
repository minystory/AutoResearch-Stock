# 엣지 전략 발굴(Rank IC · 단기 평균회귀 · 수급/단면 팩터) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** OHLCV 단일 패턴의 엣지 한계를 극복하기 위해 Rank IC Fast-Fail 하네스, 비상관 알파 후보 3종(단기 평균회귀·위험조정 단면 모멘텀·KRX 수급/DART PIT 필터), 그리고 4중 엣지 스트레스 게이트(플라시보·비용 2배·지터·잔여 알파)를 구축하고 IS 구간 탐색 리포트를 산출한다.

**Architecture:** 기존 `run_backtest`, `kr_guard`, `attribution.py`, `technical.py`를 재사용하되, (1) `factor_ic.py`에서 D+1 시가 기준 미래 수익률로 신호 예측력을 먼저 거르고, (2) `alpha_candidates.py`·`cross_sectional.py`·`investor_flow.py`로 신규 후보군을 구현하며, (3) `edge_stress.py`와 `scripts/run_edge_discovery.py`가 IS 전용 탐색 및 4중 스트레스 게이트 판정을 일괄 수행한다.

**Tech Stack:** Python 3.13+ (`.venv\Scripts\python.exe`), pandas, numpy, scipy/rank(또는 pandas `rank().corr()`), pykrx, pytest, ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-11-27-edge-discovery-ic-strategy-design.md`

## Global Constraints

- `from __future__ import annotations` 필수. `type: ignore`, `as any`, 빈 `except` 금지 (P0-1, P0-2).
- S-003(`trading_engine/scripts/paper_trade.py`, `position_tracker.py`) 임계값·고정 10주는 0줄 변경(FROZEN).
- AVWAP Pullback은 `ADR-033` 보류 상태 유지(신규 후보·게이트에 재활성화 금지).
- 코드 주석·docstring은 한국어(P0-7), 식별자는 영문 유지.
- 심볼/함수 수정 전 `gitnexus_impact` 실행(P0-8), 커밋 전 `gitnexus_detect_changes()` 확인.
- 신규 외부 의존성 추가 금지(표준 라이브러리 + 기존 pandas/numpy/pykrx만 사용; Spearman Rank IC는 pandas `Series.rank()` + Pearson 상관으로 구현).
- 모든 탐색·임계치 검증은 IS(`2021-01-01~2023-12-31`) 구간에서만 실행하며, `run_edge_discovery.py`는 `--allow-oos` 명시 플래그 없이는 `2024-01-01` 이후 데이터를 거부한다.
- `.env` 값, 인증키, 계좌번호를 코드·로그·문서에 노출하지 않는다(P0-3, P0-A).
- 테스트 실행: `.venv\Scripts\python.exe -m pytest <path> -q --no-cov -p no:cacheprovider -o addopts=""`

## Review Focus

- 미래 수익률 계산 시 D일 종가 스코어가 D일 종가→D+1 시가 수익률을 포함해 룩어헤드가 발생하는가 → `D+1` 시가 진입·`D+1+H` 종가 청산만 허용하고, `D+1` 상한가/0원 시가는 `NaN` 제외를 기대한다. Task 1 `test_forward_returns_start_at_next_open_and_skip_halted_or_limit_up`로 고정.
- 횡단면 표본이 너무 작거나 스코어가 전부 동일(상수)일 때 `NaN`이나 경고가 전파되는가 → `min_cross_section` 미달 및 표준편차 0 일자는 스킵되기를 기대한다. Task 1 `test_rank_ic_handles_constant_and_small_cross_section_gracefully`로 고정.
- `short_reversion`이 거래정지(0원봉) 또는 `RSI(2)` 평탄 구간에서 잘못 진입하거나 영구 보유되는가 → 5일 타임스톱·`MA5` 회복 청산·`-5%` 손절로 정상 종료되기를 기대한다. Task 2 `test_short_reversion_exits_on_ma5_recovery_and_5d_time_stop`로 고정.
- 단면 모멘텀 리밸런싱에서 턴오버 버퍼로 유지된 종목에 불필요한 매매 비용이 차감되거나 보유 상한(`top_k`)이 깨지는가 → 유지 종목 비용 0, 교체분만 연도별 매도세·수수료·슬리피지 반영 및 `<= top_k` 유지를 기대한다. Task 3 `test_rebalance_buffer_preserves_top_m_without_extra_fees`로 고정.
- 수급·DART PIT 필터에서 공시일(`available_date`) 이전 미래 데이터가 참조되는가 → `available_date > decision_date` 레코드는 완전히 배제되기를 기대한다. Task 4 `test_pit_fundamental_and_flow_filter_blocks_future_disclosure`로 고정.

---

### Task 1: Layer 1 — Rank IC & 5분위 스프레드 Fast-Fail 하네스

**Files:**
- Create: `src/research/factor_ic.py`
- Create: `tests/test_factor_ic.py`

**Interfaces:**
- Consumes: `src.backtest.kr_guard.is_limit_up`
- Produces:
  - `@dataclass(frozen=True, slots=True) class HorizonIcMetrics`: `horizon`, `days_evaluated`, `mean_ic`, `ic_std`, `ic_ir`, `ic_t_stat`, `q5_minus_q1_bps`
  - `@dataclass(frozen=True, slots=True) class FactorIcReport`: `factor_name`, `horizons: tuple[HorizonIcMetrics, ...]`, `passed_fast_fail: bool`
  - `compute_forward_returns(prices: dict[str, pd.DataFrame], horizon: int) -> pd.DataFrame` (index=date, columns=codes)
  - `evaluate_factor_ic(factor_name: str, factor_panel: pd.DataFrame, prices: dict[str, pd.DataFrame], *, horizons: tuple[int, ...] = (1, 5, 10, 20), min_cross_section: int = 10) -> FactorIcReport`

- [ ] **Step 1: 실패 테스트 작성 (`tests/test_factor_ic.py`)**

```python
def test_forward_returns_start_at_next_open_and_skip_halted_or_limit_up() -> None:
    # Day 0 스코어 기준 → Day 1 시가(open) 대비 Day 2 종가(close) 수익률(horizon=1) 검증
    # Day 1 시가가 0(정지봉)이거나 Day 1이 상한가(+30%)이면 NaN 반환 검증
    ...


def test_rank_ic_handles_constant_and_small_cross_section_gracefully() -> None:
    # 유효 종목 < min_cross_section 이거나 모든 스코어가 1.0으로 동일한 날은
    # NaN 전파 없이 건너뛰고 정상 집계 검증
    ...


def test_evaluate_factor_ic_passes_predictive_signal_and_fails_noise() -> None:
    # 15종목 × 80거래일 합성 패널에서 미래수익률과 양의 상관 스코어는 passed_fast_fail=True,
    # 역상관·무작위 0 스코어는 passed_fast_fail=False 검증
    ...
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_factor_ic.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`ModuleNotFoundError: No module named 'src.research.factor_ic'`).

- [ ] **Step 3: `src/research/factor_ic.py` 구현**

- `compute_forward_returns`: 각 종목 `df`에서 `next_open = df["open"].shift(-1)`, `exit_close = df["close"].shift(-(1 + horizon))`를 계산하고, `D+1`이 `open <= 0` 또는 `is_limit_up(next_bar, prev_close)`이면 `NaN` 처리.
- `evaluate_factor_ic`: 각 일자 횡단면에서 `factor_panel`과 `excess_ret`(당일 횡단면 평균 차감) 교집합을 구해 `min_cross_section` 이상이고 `score.std() > 0` 및 `ret.std() > 0`인 날만 `score.rank().corr(ret.rank())`로 Spearman IC 계산, 5분위(`pd.qcut` 또는 순위 백분위) 상하위 스프레드(bps) 산출.
- Fast-Fail 기준: `any(abs(m.mean_ic) >= 0.02 and abs(m.ic_t_stat) >= 2.0 for m in horizons)`.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_factor_ic.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/research/factor_ic.py tests/test_factor_ic.py
git commit -m "feat(research): add no-lookahead Rank IC and quintile fast-fail harness"
```

---

### Task 2: Layer 2-A — 일반화 단기 평균회귀(`short_reversion`) 및 엔진 연결

**Files:**
- Create: `src/rule_engine/alpha_candidates.py`
- Modify: `src/backtest/engine.py` (`strategy="short_reversion"` 진입/청산 경로 추가)
- Create: `tests/test_alpha_short_reversion.py`

**Interfaces:**
- Consumes: `src.indicators.technical.ma`, `src.indicators.technical.rsi`, `src.backtest.engine.run_backtest`
- Produces:
  - `score_short_reversion(df: pd.DataFrame, *, min_adtv_krw: float = 5_000_000_000.0) -> float | None`
  - `signal_short_reversion(df: pd.DataFrame, *, rsi2_max: float = 15.0, r5_max: float = -5.0) -> str` (`"BUY"` | `"HOLD"`)
  - `exit_short_reversion(entry_price: float, df: pd.DataFrame, bars_held: int, *, stop_loss_pct: float = 0.05, max_hold_bars: int = 5) -> str` (`"EXIT"` | `"HOLD"`)

- [ ] **Step 1: 실패 테스트 작성 (`tests/test_alpha_short_reversion.py`)**

```python
def test_short_reversion_requires_uptrend_liquidity_and_oversold_dip() -> None:
    # close > MA120 AND ADTV20 >= 50억 AND RSI(2) < 15 AND r5 <= -5% → "BUY"
    # close < MA120 또는 ADTV20 미달 시 → "HOLD"
    ...


def test_short_reversion_exits_on_ma5_recovery_and_5d_time_stop() -> None:
    # 1) -5% 이하 손절 → "EXIT"
    # 2) close > MA(5) 회복 → "EXIT"
    # 3) bars_held >= 5 → "EXIT"
    # 4) run_backtest(..., strategy="short_reversion", use_kmomentum=True) 정상 완주 및 D5 내 청산
    ...
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_alpha_short_reversion.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`ModuleNotFoundError: No module named 'src.rule_engine.alpha_candidates'`).

- [ ] **Step 3: 영향도 분석 후 `alpha_candidates.py` 및 `engine.py` 연결 구현**

1. `gitnexus_impact`로 `run_backtest` 내 `use_kmomentum` 분기 확인.
2. `src/rule_engine/alpha_candidates.py`에 `score_short_reversion`, `signal_short_reversion`, `exit_short_reversion` 구현 (0원봉 포함 최근 20봉 차단, `ADTV20 = (close * volume).tail(20).mean()`).
3. `src/backtest/engine.py`에 `"short_reversion"` 허용 및 진입(`signal_short_reversion(prev_df)`)·청산(`exit_short_reversion(pos.entry_price, df, bars_held)`) 연결. 기존 `kmomentum`, `s003`, `ensemble`, `allocator` 동작은 0줄 영향.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_alpha_short_reversion.py tests/test_backtest_engine.py tests/test_kmomentum_backtest.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/rule_engine/alpha_candidates.py src/backtest/engine.py tests/test_alpha_short_reversion.py
git commit -m "feat(rule_engine): add generalized short-term mean reversion candidate"
```

---

### Task 3: Layer 2-B — 위험조정 단면 모멘텀 + 턴오버 버퍼 백테스트 러너

**Files:**
- Modify: `src/rule_engine/alpha_candidates.py` (`score_risk_adj_momentum`)
- Create: `src/backtest/cross_sectional.py`
- Create: `tests/test_cross_sectional_backtest.py`

**Interfaces:**
- Consumes: `CostModel`, `get_sell_tax_rate`, `is_limit_up`, `BacktestOutput`, `compute_summary`, `build_equity_curve`
- Produces:
  - `score_risk_adj_momentum(df: pd.DataFrame, *, ret_lookback: int = 60, vol_lookback: int = 20) -> float | None`
  - `run_cross_sectional_backtest(prices: dict[str, pd.DataFrame], universe: dict[date, list[str]], score_panel: pd.DataFrame, *, top_k: int = 10, buffer_rank: int = 25, rebalance_days: int = 10, capital: int = 10_000_000, cost: CostModel | None = None, year_tax_table: bool = True) -> BacktestOutput`

- [ ] **Step 1: 실패 테스트 작성 (`tests/test_cross_sectional_backtest.py`)**

```python
def test_risk_adj_momentum_penalizes_high_volatility_stock() -> None:
    # 동일 60일 수익률(+20%)이지만 최근 20일 변동성이 2배 큰 종목의 스코어가 더 낮음을 검증
    ...


def test_rebalance_buffer_preserves_top_m_without_extra_fees() -> None:
    # top_k=2, buffer_rank=3: 기존 보유 종목이 3위로 밀려도 매도·재매수 없이 유지되어
    # total_trades 증가 및 불필요 수수료(total_fees_krw)가 발생하지 않음을 검증
    ...


def test_cross_sectional_skips_limit_up_and_halted_on_rebalance() -> None:
    # 리밸런스 체결일(D+1) 상한가/0원봉은 매수 제외, len(held) <= top_k 유지 검증
    ...
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_cross_sectional_backtest.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`ModuleNotFoundError: No module named 'src.backtest.cross_sectional'`).

- [ ] **Step 3: `score_risk_adj_momentum` 및 `run_cross_sectional_backtest` 구현**

- `D`일 종가 `score_panel` 순위로 목표 바스켓 산정, `D+1` 시가 체결.
- 보유 중이며 `universe[D]` 내 순위가 `<= buffer_rank`인 종목은 우선 유지하고, 남은 슬롯(`top_k - len(kept)`)만큼 미보유 상위 종목을 등가중 노션(`equity / top_k`)으로 신규 매수.
- 연도별 매도세(`get_sell_tax_rate`), `CostModel` 매수/매도 비용, `invested_track`을 기존 `BacktestOutput` 형식으로 반환해 `capital_exposure_pct`와 `attribution.py`가 그대로 호환되게 구현.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_cross_sectional_backtest.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/rule_engine/alpha_candidates.py src/backtest/cross_sectional.py tests/test_cross_sectional_backtest.py
git commit -m "feat(backtest): add cross-sectional rebalancer with turnover buffer"
```

---

### Task 4: Layer 2-C — KRX 외국인·기관 수급 수집기 & DART PIT 부정적 필터

**Files:**
- Create: `src/collector/investor_flow.py`
- Modify: `src/rule_engine/alpha_candidates.py` (`score_flow_drift`, `filter_pit_fundamentals`)
- Create: `tests/test_investor_flow_and_pit.py`

**Interfaces:**
- Consumes: `pykrx.stock.get_market_trading_value_by_date` (지연 임포트), `Fundamental` 레코드(또는 `dict` 매핑)
- Produces:
  - `@dataclass(frozen=True, slots=True) class PitFundamentalRecord`: `code`, `available_date: date`, `operating_income: float | None`, `debt_ratio: float | None`
  - `fetch_investor_flow(ticker: str, start: str, end: str) -> pd.DataFrame` (컬럼: `foreign_net`, `inst_net`, `net_sum`)
  - `score_flow_drift(ohlcv: pd.DataFrame, flow: pd.DataFrame, *, window: int = 5) -> float | None`
  - `filter_pit_fundamentals(codes: Sequence[str], records: Sequence[PitFundamentalRecord], asof: date, *, max_debt_ratio: float = 300.0) -> set[str]` (적격 코드 집합 반환)

- [ ] **Step 1: 실패 테스트 작성 (`tests/test_investor_flow_and_pit.py`)**

```python
def test_score_flow_drift_normalizes_by_adtv20_and_requires_trend() -> None:
    # 최근 5일 외국인+기관 순매수 합 / ADTV20 계산 검증, close <= MA20 또는 RSI14 >= 70 시 0.0 또는 None
    ...


def test_pit_fundamental_and_flow_filter_blocks_future_disclosure() -> None:
    # 2023-03-30 공시(영업적자)는 asof=2023-03-29에서는 참조 불가(통과),
    # asof=2023-03-30부터는 적자 제외 규칙에 의해 차단됨을 검증
    ...
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_investor_flow_and_pit.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`ModuleNotFoundError: No module named 'src.collector.investor_flow'`).

- [ ] **Step 3: `src/collector/investor_flow.py` 및 PIT 필터 구현**

- `fetch_investor_flow`: `pykrx` 호출 결과를 `foreign_net`, `inst_net`, `net_sum = foreign_net + inst_net` 컬럼으로 정규화. 캐시 저장/로더(`load_or_fetch_flow_cache`) 포함.
- `filter_pit_fundamentals`: 종목별로 `available_date <= asof`인 가장 최신 공시 1건만 선택(룩어헤드 0). `operating_income <= 0` 또는 `debt_ratio > max_debt_ratio`인 종목만 제외(공시 미확보 종목은 보수적/선택적 플래그로 제어).

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_investor_flow_and_pit.py tests/test_collector_fundamental.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/collector/investor_flow.py src/rule_engine/alpha_candidates.py tests/test_investor_flow_and_pit.py
git commit -m "feat(collector): add KRX investor flow collector and DART PIT negative filter"
```

---

### Task 5: Layer 3 — 4중 엣지 스트레스 게이트 (`src/research/edge_stress.py`)

**Files:**
- Create: `src/research/edge_stress.py`
- Create: `tests/test_edge_stress.py`

**Interfaces:**
- Consumes: `CostModel`, `get_sell_tax_rate`, `src.research.attribution.decompose_returns`, `BacktestOutput`
- Produces:
  - `@dataclass(frozen=True, slots=True) class EdgeStressReport`: `strategy`, `beats_placebo: bool`, `cost_2x_positive: bool`, `jitter_stable: bool`, `residual_alpha_ok: bool`, `passed: bool`, `details: dict[str, object]`
  - `run_placebo_baseline(prices, universe, *, entry_prob: float, hold_days: int, seeds: tuple[int, ...] = (7, 17, 29, 43, 59), cost: CostModel | None = None, year_tax_table: bool = True) -> dict[str, float]`
  - `evaluate_edge_stress(strategy: str, base_output: BacktestOutput, market: pd.DataFrame, *, runner_with_cost: Callable[[CostModel], BacktestOutput], jitter_outputs: Sequence[BacktestOutput], placebo_summary: Mapping[str, float]) -> EdgeStressReport`

- [ ] **Step 1: 실패 테스트 작성 (`tests/test_edge_stress.py`)**

```python
def test_placebo_baseline_is_deterministic_and_matches_hold_window() -> None:
    # 동일 seeds 입력 시 동일 중앙값 Sharpe/순수익 반환 검증
    ...


def test_evaluate_edge_stress_requires_all_four_gates() -> None:
    # 4조건 모두 충족 시 passed=True
    # 비용 2x 순수익 음수 또는 jitter 중 1개 음수 기대값 또는 alpha_t_stat < 2.0 시 passed=False 검증
    ...
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_edge_stress.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`ModuleNotFoundError: No module named 'src.research.edge_stress'`).

- [ ] **Step 3: `src/research/edge_stress.py` 구현**

- `run_placebo_baseline`: `random.Random(seed)`로 일별 진입 판정, `D+1` 시가 매수(`kr_guard` 상한가/0원봉 차단) 후 `hold_days` 종가 청산, `CostModel` + 연도별 세율 동일 적용.
- `evaluate_edge_stress`:
  1. `beats_placebo`: `base.sharpe_ratio > placebo["median_sharpe"]` AND `base.net_return_pct > placebo["median_net_return_pct"]`
  2. `cost_2x_positive`: `2.0 * commission`, `2.0 * slippage` 실행 결과 `net_return_pct > 0`
  3. `jitter_stable`: 모든 이웃 실행 결과의 `total_profit_krw > 0` 및 `total_trades > 0`
  4. `residual_alpha_ok`: `decompose_returns` 결과 `alpha_annualized > 0` AND `(alpha_t_stat or 0.0) >= 2.0`

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_edge_stress.py tests/test_attribution.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/research/edge_stress.py tests/test_edge_stress.py
git commit -m "feat(research): add 4-gate edge stress verifier (placebo, 2x cost, jitter, alpha)"
```

---

### Task 6: 통합 탐색 CLI 파이프라인 (`scripts/run_edge_discovery.py`)

**Files:**
- Create: `scripts/run_edge_discovery.py`
- Create: `tests/test_run_edge_discovery.py`

**Interfaces:**
- Consumes: `evaluate_factor_ic`, `score_short_reversion`, `score_risk_adj_momentum`, `score_flow_drift`, `run_backtest`, `run_cross_sectional_backtest`, `evaluate_edge_stress`
- Produces: `scripts/run_edge_discovery.py --data DIR --market-file PKL --start 2021-01-01 --end 2023-12-31 --out REPORT.md --json-out RESULT.json` (기본 `--end > 2023-12-31` 차단; `--allow-oos` 명시 시에만 허용)

- [ ] **Step 1: 실패 테스트 작성 (`tests/test_run_edge_discovery.py`)**

```python
def test_discovery_runner_blocks_oos_range_by_default(tmp_path: Path) -> None:
    # --end 2024-06-30, --allow-oos 미지정 시 SystemExit 발생 검증
    ...


def test_discovery_runner_executes_ic_then_stress_gate_on_synthetic_cache(tmp_path: Path) -> None:
    # 합성 12종목 + 시장 ETF pkl 생성 후 --end 2023-12-31 --min-cross-section 5 실행
    # 출력 JSON에 "ic_reports", "candidates", "stress_gates" 키가 기록됨을 검증
    ...
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_run_edge_discovery.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`scripts/run_edge_discovery.py` 미존재).

- [ ] **Step 3: `scripts/run_edge_discovery.py` 구현**

- `load_cache`는 정지봉(`open/high/low <= 0`) 제거.
- OOS 보호 가드: `not args.allow_oos and date.fromisoformat(args.end) >= date(2024, 1, 1)` → `raise SystemExit("OOS exploration blocked without --allow-oos")`.
- Layer 1 (`evaluate_factor_ic`) 실행 후 Fast-Fail 통과 후보(또는 `--run-all-candidates` 디버그 플래그)에 대해서만 Layer 2 + Layer 3 스트레스 게이트 실행 후 Markdown/JSON 저장.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_run_edge_discovery.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add scripts/run_edge_discovery.py tests/test_run_edge_discovery.py
git commit -m "feat(scripts): add IS-guarded edge discovery pipeline CLI"
```

---

### Task 7: IS 탐색 실행 · 리포트 생성 · 전체 품질 게이트 검증

**Files:**
- Out: `docs/research/edge-discovery-is-20261127.md`
- Out: `docs/research/edge-discovery-is-20261127.json`
- Modify: `DEVLOG.md`

**Interfaces:**
- Consumes: `scripts/run_edge_discovery.py`, `data/shared_cache/kospi_ohlcv`, 선택적 수급 캐시(`fetch_investor_flow`)
- Produces: IS(`2021-01-01~2023-12-31`) Rank IC 및 4중 스트레스 게이트 판정 리포트

- [ ] **Step 1: IS 구간 Rank IC + 단기 평균회귀 + 위험조정 단면 모멘텀 탐색 실행**

Run:
```powershell
$env:PYTHONPATH="."
.venv\Scripts\python.exe scripts/run_edge_discovery.py `
  --data data/shared_cache/kospi_ohlcv `
  --market-file data/shared_cache/kospi_ohlcv/102110.pkl `
  --start 2021-01-01 --end 2023-12-31 `
  --out docs/research/edge-discovery-is-20261127.md `
  --json-out docs/research/edge-discovery-is-20261127.json
```
Expected: exit 0. 각 후보별 Rank IC(`mean_ic`, `ic_t_stat`, `q5_minus_q1_bps`)와 Fast-Fail 통과 후보의 스트레스 게이트 결과 기록.

- [ ] **Step 2: (수급 데이터 수집 가능 시) KRX 외국인/기관 수급 캐시 수집 후 `flow_drift` 포함 재실행**

Run (`BypassSandbox=True` — pykrx 네트워크 필요):
```powershell
$env:PYTHONPATH="."
.venv\Scripts\python.exe scripts/run_edge_discovery.py `
  --data data/shared_cache/kospi_ohlcv `
  --market-file data/shared_cache/kospi_ohlcv/102110.pkl `
  --flow-cache data/shared_cache/investor_flow `
  --fetch-flow `
  --start 2021-01-01 --end 2023-12-31 `
  --out docs/research/edge-discovery-is-20261127.md `
  --json-out docs/research/edge-discovery-is-20261127.json
```

- [ ] **Step 3: 전체 테스트 · 린트 · 타입체크 · S-003 무변경 검증**

Run:
```powershell
.venv\Scripts\python.exe -m pytest tests/ -x -q
$env:PYTHONPATH="trading_engine/src"; .venv\Scripts\python.exe -m pytest trading_engine/tests -q --no-cov -p no:cacheprovider -o addopts=""
.venv\Scripts\python.exe -m ruff check src/ scripts/
.venv\Scripts\python.exe -m mypy src/ --ignore-missing-imports
git diff trading_engine/scripts/paper_trade.py trading_engine/scripts/position_tracker.py
```
Expected: 전 테스트 통과, `ruff` 0 errors, `mypy` 0 errors, S-003 diff 0줄.

- [ ] **Step 4: `DEVLOG.md` 기록 및 `gitnexus_detect_changes()` 후 커밋**

`DEVLOG.md` 상단에 엣지 발굴 파이프라인 구축 및 IS 탐색 결과(게이트 통과 후보 유무)를 기록하고, `gitnexus_detect_changes()` 확인 후 커밋.
