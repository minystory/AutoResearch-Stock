# Hybrid Strategy Process v3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Hybrid Strategy Process v3 measurement harness and unified capital-pool portfolio engine combining a 5-asset-class KRX ETF core (trend defense + safe-haven sweep) with a multimodal equity satellite (`--capital 50,000,000`, `2016~2023` IS/block-WFO).

**Architecture:** Extract ETF-separated KRX stock and 10-year core ETF caches from `OHLCV_DB` (zero direct KRX/pykrx scraping), compute core inverse-volatility and trend-defended weights (`069500`, `143850`, `152380`, `132030` -> `130730`/`138230`), execute core + satellite inside a single KRW cash pool with `D+1` open fills, `±5%p` no-trade bands, and asset-specific sell taxes (`0%` ETF vs yearly equity tax), and evaluate `Static Core` vs `Defended Core` vs `Hybrid Unified` through 2-stage DSR/block-WFO gates with hard OOS isolation.

**Tech Stack:** Python 3.13+, pandas, numpy, psycopg (for DB export CLI), pytest, ruff (line-length 100), mypy.

**Spec:** [docs/superpowers/specs/2026-11-30-hybrid-strategy-v3-design.md](../specs/2026-11-30-hybrid-strategy-v3-design.md)

## Global Constraints

- Python 3.11+ type annotations required (`from __future__ import annotations`), line length `100`.
- All source code comments and docstrings MUST be written in Korean (P0-7; identifiers/paths/APIs remain English).
- `ExecutorMode.PAPER_ONLY` fixed in all outputs and gates; never activate live ordering.
- S-003 frozen: `trading_engine/` 0-line diff; `AGENT_GUIDELINES.md` `DO NOT TOUCH` 8 files untouched.
- OOS isolation: `OOS_CUTOFF = date(2024, 1, 1)`. Any `--end >= 2024-01-01` without `--allow-oos` MUST raise `SystemExit`.
- Zero direct `pykrx`/KRX MDC scraping; primary data source is `OHLCV_DB` (with optional Naver supplement) and runtime env vars (`DART_API_KEY`, `KIS_*`) must never be printed or logged.
- Post-hoc parameter tuning forbidden; pre-registered core basket and constants must match the spec verbatim.

## Review Focus

- **Safe-haven liquidation vs `±5%p` no-trade band:** When the equity satellite generates a valid `BUY` and available cash is short, safe-haven ETFs (`130730`, `138230`) MUST be sold at `D+1` open even if their weight deviation is inside `±5%p`, while trend-intact risk-on core ETFs are NOT forced-sold. (Pinned in Task 4.)
- **Halted or delisted stock on exit/rebalance day:** If a held stock has `close <= 0` or a missing bar on exit/rebalance day, NAV MUST hold at its last valid close and liquidate on the first resumed bar (or final valid bar close for delisted stocks), never vanishing to `-100%` or raising `KeyError`. (Pinned in Task 4.)
- **Integer-share truncation on small `--capital` (`10_000_000`):** When `floor(target_krw / open_price) == 0`, the engine MUST increment `diagnostics["price_exceeds_slot_skips"]`, leave cash unspent/swept cleanly, and emit zero `0`-qty `TradeRecord`s. (Pinned in Task 4.)
- **Strict `<= D` signal vs `D+1` open fill causality:** 60d inverse-vol weights, `120d`/`200d` trend filters, and PIT dollar-volume universe ranking MUST ignore `D+1` bars completely so mutating future bars leaves `D` targets identical. (Pinned in Tasks 2 & 3.)
- **ETF brand prefix exclusion vs normal stock names & missing DART/KIS keys:** `is_krx_etf_name` MUST match ETF brand prefixes cleanly (excluding `KODEX 200`, keeping normal stocks containing substrings like `솔루션`), and missing `DART_API_KEY`/`KIS_*` caches MUST record conditional factors as `skipped_no_data` (`not_tested`) without aborting Core/OHLCV evaluation. (Pinned in Tasks 2 & 6.)

---

### Task 1: Extend `kr_guard.py` Yearly Sell Tax Table (`2016~2020`) & ETF Exemption

**Files:**
- Modify: `src/backtest/kr_guard.py:18-27,69-72`
- Test: `tests/test_kr_guard.py`

**Interfaces:**
- Consumes: existing `SELL_TAX_BY_YEAR` and `get_sell_tax_rate` in `src/backtest/kr_guard.py`
- Produces: `get_sell_tax_rate(year: int, *, is_etf: bool = False) -> float` and `SELL_TAX_BY_YEAR` covering `2016..2026`

- [ ] **Step 1: Write the failing tests in `tests/test_kr_guard.py`**

```python
def test_sell_tax_table_covers_2016_to_2026() -> None:
    for yr in (2016, 2017, 2018, 2019):
        assert get_sell_tax_rate(yr) == pytest.approx(0.0030)
    assert get_sell_tax_rate(2020) == pytest.approx(0.0025)
    assert get_sell_tax_rate(2021) == pytest.approx(0.0023)
    assert get_sell_tax_rate(2026) == pytest.approx(0.0020)


def test_sell_tax_rate_is_zero_for_etf() -> None:
    assert get_sell_tax_rate(2016, is_etf=True) == 0.0
    assert get_sell_tax_rate(2026, is_etf=True) == 0.0


def test_sell_tax_rate_rejects_unknown_year() -> None:
    with pytest.raises(KeyError):
        get_sell_tax_rate(2014)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_kr_guard.py -v`
Expected: FAIL with `KeyError: 2016` and `TypeError: get_sell_tax_rate() got an unexpected keyword argument 'is_etf'`

- [ ] **Step 3: Extend `SELL_TAX_BY_YEAR` and update `get_sell_tax_rate` in `src/backtest/kr_guard.py`**

Add `2016: 0.0030`, `2017: 0.0030`, `2018: 0.0030`, `2019: 0.0030`, `2020: 0.0025` to `SELL_TAX_BY_YEAR`. Update `get_sell_tax_rate(year: int, *, is_etf: bool = False) -> float` to return `0.0` when `is_etf` is `True` (validating nothing extra or looking up `SELL_TAX_BY_YEAR[year]` when `False`) with Korean docstring.

- [ ] **Step 4: Run tests and lint/type checks**

Run: `.venv\Scripts\python.exe -m pytest tests/test_kr_guard.py -v && .venv\Scripts\python.exe -m ruff check src/backtest/kr_guard.py tests/test_kr_guard.py && .venv\Scripts\python.exe -m mypy src/backtest/kr_guard.py --ignore-missing-imports`
Expected: PASS (all checks passed, 0 mypy errors)

- [ ] **Step 5: Commit**

```bash
git add src/backtest/kr_guard.py tests/test_kr_guard.py
git commit -m "feat(backtest): extend KR sell tax table to 2016-2026 with ETF exemption"
```

---

### Task 2: `OHLCV_DB` ETF/Stock Separation & Liquidity PIT Universe Builder

**Files:**
- Modify: `scripts/export_shared_cache.py:28-154`
- Create: `src/collector/pit_universe_db.py`
- Test: `tests/test_export_shared_cache.py`, `tests/test_pit_universe_db.py`

**Interfaces:**
- Consumes: `strip_symbol`, `normalize_frame`, `fetch_symbol` in `scripts/export_shared_cache.py`
- Produces:
  - `KRX_ETF_BRAND_PREFIXES: tuple[str, ...]` and `is_krx_etf_name(name: str | None) -> bool` in `scripts/export_shared_cache.py`
  - `fetch_krx_stock_symbols(conn: Any, *, include_delisted: bool = True) -> list[str]` in `scripts/export_shared_cache.py`
  - `export_etf_cache(conn: Any, out_dir: str, codes: Sequence[str], start: str, end: str) -> dict[str, object]` in `scripts/export_shared_cache.py`
  - `build_liquidity_pit_universe(prices: Mapping[str, pd.DataFrame], days: Sequence[date], *, top_n: int = 200, min_adtv20: float = 5_000_000_000.0, warmup_days: int = 20) -> dict[date, list[str]]` in `src/collector/pit_universe_db.py`

- [ ] **Step 1: Write the failing tests in `tests/test_export_shared_cache.py` and `tests/test_pit_universe_db.py`**

In `tests/test_export_shared_cache.py`:
```python
from scripts.export_shared_cache import is_krx_etf_name, fetch_krx_stock_symbols


def test_is_krx_etf_name_separates_etf_from_stocks() -> None:
    assert is_krx_etf_name("KODEX 200") is True
    assert is_krx_etf_name("TIGER 미국S&P500선물(H)") is True
    assert is_krx_etf_name("KIWOOM 단기자금") is True
    assert is_krx_etf_name("솔루션홀딩스") is False
    assert is_krx_etf_name("삼성전자") is False
    assert is_krx_etf_name(None) is False
```

Plus `test_fetch_krx_stock_symbols_excludes_etf_keeps_delisted` using a fake DB cursor returning `[("stock:krx:005930@Asia/Seoul", "삼성전자", {}), ("stock:krx:069500@Asia/Seoul", "KODEX 200", {}), ("stock:krx:000010@Asia/Seoul", None, {"delisted": True})]` asserting `["005930", "000010"]`.

In `tests/test_pit_universe_db.py`:
- `test_pit_universe_ranks_by_prior_adtv20_without_lookahead`: builds synthetic `prices` (`A`, `B`, `C`) where `C` spikes only on `D+1`; verifies `D` universe picks top `N` strictly from `<= D` bars, enforces `min_adtv20` and `open > 0` across last 20 bars, and ignores `D+1` mutation.
- `test_pit_universe_excludes_halted_or_short_history`: verifies symbols with `< warmup_days` bars or `open <= 0` in the trailing 20 bars are excluded.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest tests/test_export_shared_cache.py tests/test_pit_universe_db.py -v`
Expected: FAIL with `ImportError` / `ModuleNotFoundError`

- [ ] **Step 3: Implement ETF brand filter & stock/ETF DB exporters in `scripts/export_shared_cache.py` and PIT universe builder in `src/collector/pit_universe_db.py`**

- In `scripts/export_shared_cache.py`:
  - Define `KRX_ETF_BRAND_PREFIXES = ("KODEX", "TIGER", "ACE", "RISE", "KIWOOM", "KBSTAR", "ARIRANG", "HANARO", "SOL", "PLUS", "KOSEF", "TREX", "TIMEFOLIO", "1Q", "WON", "BGF", "HK", "FOCUS", "SMART", "KTOP")` and match `name.strip()` starting with `<BRAND> ` (brand + space) via `is_krx_etf_name`.
  - Add `fetch_krx_stock_symbols(conn, *, include_delisted=True)` querying `SELECT symbol, name, config FROM symbols WHERE market='stock' AND exchange='krx'`; keep rows where `not is_krx_etf_name(name)` and (`include_delisted` or not `bool((config or {}).get("delisted"))`), extracting 6-digit codes via `strip_symbol`.
  - Add `--exclude-etf` and `--etf-tickers` CLI modes while keeping existing `--tickers` behavior backward compatible.
- In `src/collector/pit_universe_db.py`:
  - Implement `build_liquidity_pit_universe`: for each `day` in `sorted(days)`, slice each symbol's DataFrame `.loc[:pd.Timestamp(day)]`, require `len(window) >= warmup_days`, all trailing `warmup_days` `open > 0` and `close > 0`, compute `adtv20 = float((window["close"] * window["volume"]).tail(warmup_days).mean())`, filter `adtv20 >= min_adtv20`, sort descending by `(adtv20, code)` and keep top `top_n` codes (sorted deterministically).

- [ ] **Step 4: Run tests and lint/type checks**

Run: `.venv\Scripts\python.exe -m pytest tests/test_export_shared_cache.py tests/test_pit_universe_db.py -v && .venv\Scripts\python.exe -m ruff check scripts/export_shared_cache.py src/collector/pit_universe_db.py tests/test_export_shared_cache.py tests/test_pit_universe_db.py && .venv\Scripts\python.exe -m mypy src/collector/pit_universe_db.py --ignore-missing-imports`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add scripts/export_shared_cache.py src/collector/pit_universe_db.py tests/test_export_shared_cache.py tests/test_pit_universe_db.py
git commit -m "feat(collector): separate KRX ETF and stock exports and add DB ADTV PIT universe builder"
```

---

### Task 3: Hybrid Core Target Weights & Trend Defense (`src/portfolio/hybrid_core.py`)

**Files:**
- Create: `src/portfolio/hybrid_core.py`
- Test: `tests/test_hybrid_core.py`

**Interfaces:**
- Consumes: `prices: Mapping[str, pd.DataFrame]`, `signal_day: date`
- Produces:
  - `CORE_RISK_ETFS: tuple[str, ...] = ("069500", "143850", "152380", "132030")`
  - `SAFE_HAVEN_ETFS: tuple[str, ...] = ("130730", "138230")`
  - `REGIME_ETF: str = "102110"`
  - `HybridCoreConfig` dataclass (`vol_lookback=60`, `trend_mom_days=120`, `trend_ma_days=200`, `max_satellite_weight=0.30`, `risk_etfs=CORE_RISK_ETFS`, `safe_haven_etfs=SAFE_HAVEN_ETFS`)
  - `compute_core_target_weights(prices: Mapping[str, pd.DataFrame], signal_day: date, *, config: HybridCoreConfig, satellite_target_weight: float = 0.0, mode: Literal["static", "defended", "hybrid"] = "hybrid") -> dict[str, float]`

- [ ] **Step 1: Write the failing tests in `tests/test_hybrid_core.py`**

Tests to include:
- `test_static_core_assigns_equal_five_asset_weights`: 4 risk ETFs at `0.20` each (`0.80` total) and 2 safe-haven ETFs at `0.10` each (`0.20` total), summing to `1.0`.
- `test_defended_core_shifts_downtrend_etfs_to_safe_haven`: when 2 risk ETFs fail `120d return <= 0` or `close < ma200`, their inverse-vol weights move 50/50 into `130730` and `138230`, while `sum(weights.values()) == pytest.approx(1.0)`.
- `test_hybrid_sweeps_unused_satellite_budget_to_safe_haven`: with `max_satellite_weight=0.30` and `satellite_target_weight=0.10`, core weights sum to `0.90` where the extra `0.20` unused satellite budget goes directly into `130730`/`138230` (50/50) rather than scaling up risk ETFs above their `0.70` base cap.
- `test_core_weights_strictly_no_lookahead`: mutating bars after `signal_day` produces byte-identical weight dicts.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_hybrid_core.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.portfolio.hybrid_core'`

- [ ] **Step 3: Implement `HybridCoreConfig` and `compute_core_target_weights` in `src/portfolio/hybrid_core.py`**

- Slice each ETF frame strictly with `.loc[:pd.Timestamp(signal_day)]`.
- In `"static"` mode, ignore `satellite_target_weight` and return equal 5-bucket weights (`0.20` per risk ETF, `0.20 / len(safe_haven_etfs)` per safe-haven ETF).
- In `"defended"` / `"hybrid"` modes:
  - Core base risk budget = `1.0 - config.max_satellite_weight` when `mode == "hybrid"` else `1.0`.
  - Compute `60d` return std (`vol_lookback`) per risk ETF on `<= signal_day` closes; fallback to equal weights among risk ETFs if any lack sufficient history or have non-positive std.
  - Check trend condition per risk ETF (`120d` cumulative return `<= 0.0` or `close < ma200`, or insufficient history for `trend_ma_days` -> fail-safe to safe-haven).
  - Active (trend-intact) risk ETFs keep their `base_weight`; failed/inactive risk ETF weights + `max(0.0, (1.0 - core_base_budget) - clamped_satellite_weight)` sweep budget split equally across `SAFE_HAVEN_ETFS`.

- [ ] **Step 4: Run tests and lint/type checks**

Run: `.venv\Scripts\python.exe -m pytest tests/test_hybrid_core.py -v && .venv\Scripts\python.exe -m ruff check src/portfolio/hybrid_core.py tests/test_hybrid_core.py && .venv\Scripts\python.exe -m mypy src/portfolio/hybrid_core.py --ignore-missing-imports`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/portfolio/hybrid_core.py tests/test_hybrid_core.py
git commit -m "feat(portfolio): add hybrid core ETF inverse-vol, trend defense, and cash-sweep allocator"
```

---

### Task 4: Unified Capital Pool Execution Engine (`src/backtest/hybrid_portfolio.py`)

**Files:**
- Create: `src/backtest/hybrid_portfolio.py`
- Test: `tests/test_hybrid_portfolio.py`

**Interfaces:**
- Consumes:
  - `CostModel` from `src.backtest.engine`
  - `get_sell_tax_rate`, `is_open_limit_up` from `src.backtest.kr_guard`
  - `BacktestOutput`, `TradeRecord`, `build_equity_curve`, `compute_summary`, `empty_output` from `src.backtest.summary`
  - `HybridCoreConfig`, `compute_core_target_weights` from `src.portfolio.hybrid_core`
- Produces:
  - `HybridBacktestConfig` dataclass (`capital=50_000_000`, `rebalance_days=20`, `no_trade_band=0.05`, `satellite_max_weight=0.30`, `satellite_top_k=10`, `satellite_buffer_rank=25`, `satellite_weight_scheme="inv_vol"`, `cost=CostModel()`, `core_config=HybridCoreConfig()`)
  - `run_hybrid_backtest(etf_prices: Mapping[str, pd.DataFrame], stock_prices: Mapping[str, pd.DataFrame], stock_universe: Mapping[date, list[str]], satellite_panel: pd.DataFrame | None, days: Sequence[date], *, config: HybridBacktestConfig | None = None, regime_exposure: Mapping[date, float] | None = None, mode: Literal["static", "defended", "hybrid"] = "hybrid") -> BacktestOutput`

- [ ] **Step 1: Write the failing tests in `tests/test_hybrid_portfolio.py`**

Tests covering all Review Focus scenarios plus core invariants:
- `test_hybrid_applies_zero_sell_tax_to_etf_and_yearly_tax_to_stocks`: compare realized fees/proceeds for an ETF sell vs a 2016 stock sell (`0%` vs `0.30%` sell tax).
- `test_safe_haven_liquidates_within_no_trade_band_to_fund_satellite_buy`: `130730`/`138230` within `±3%p` of target (inside `±5%p` band) are still sold at `D+1` open when cash is insufficient for a valid satellite `BUY`, while trend-intact `069500` inside band is NOT sold.
- `test_halted_or_delisted_stock_holds_last_close_and_exits_on_resume`: held stock with `close <= 0` / missing bar on exit day retains last valid close in NAV without crashing or zeroing out, then exits on the first valid resumed bar (or final valid bar close if never resumed).
- `test_small_capital_truncates_to_zero_and_records_skip_diagnostic`: `--capital 10_000_000` with a `5_000_000` KRW stock/ETF slot increments `diagnostics["price_exceeds_slot_skips"]`, emits zero `0`-qty `TradeRecord`s, and keeps unspent cash intact.
- `test_no_trade_band_suppresses_small_core_churn_except_zero_target`: core drift `< 5%p` skips trades when target `> 0`, but target `== 0.0` (trend failure) sells 100% immediately.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_hybrid_portfolio.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.backtest.hybrid_portfolio'`

- [ ] **Step 3: Implement `HybridBacktestConfig` and `run_hybrid_backtest` in `src/backtest/hybrid_portfolio.py`**

Design the simulation loop cleanly using small helpers (single-purpose, shallow nesting):
- Pre-compute `D` signal on each rebalance date (`idx % config.rebalance_days == 0` when `idx + 1 < len(days)`), queuing orders for `D+1` open execution:
  1. **Satellite target selection** (only when `mode == "hybrid"` and `satellite_panel is not None`): check `regime_exposure.get(D, 1.0)` (if `<= 0.0`, satellite target weight = `0.0` and all held stocks queued to exit); otherwise select up to `satellite_top_k` eligible universe codes with turnover buffer `satellite_buffer_rank` and `inv_vol` / `equal` weights within `satellite_max_weight * regime_scale`.
  2. **Core target weights**: call `compute_core_target_weights(etf_prices, D, config=config.core_config, satellite_target_weight=sat_target_sum, mode=mode)`.
  3. **Execution at `D+1` open**:
     - Skip any order where `D+1` bar is missing or `open <= 0` (mark halted skips; if held stock is missing/halted on `D+1`, keep last valid close and carry exit pending until valid bar or force close at last valid bar).
     - Execute satellite sells and trend-exited (`target == 0.0`) or overweight (`|cur - target| >= no_trade_band`) core sells first (apply `get_sell_tax_rate(d_next.year, is_etf=...)` + commission + slippage).
     - If cash is short for queued satellite `BUY`s, sell `SAFE_HAVEN_ETFS` (`130730`, `138230`) proportionally regardless of `no_trade_band` to raise required KRW cash (never selling trend-intact risk ETFs).
     - Execute satellite `BUY`s (checking `is_open_limit_up` against `D` close, `floor(alloc_krw / buy_price)` integer shares; if `0`, increment `price_exceeds_slot_skips`).
     - Execute core `BUY`s for underweight (`target - cur >= no_trade_band`, or `cur == 0 and target > 0`) core ETFs using remaining available cash, clamping by available cash and recording `price_exceeds_slot_skips` if `qty == 0`.
  4. **Daily MTM**: mark all ETFs + stocks at `D+1` close (fallback to last valid close when halted), compute `invested_pct`, record `BacktestSummary`, `equity_curve`, `trades`, `invested`, and `diagnostics`.

- [ ] **Step 4: Run tests and lint/type checks**

Run: `.venv\Scripts\python.exe -m pytest tests/test_hybrid_portfolio.py -v && .venv\Scripts\python.exe -m ruff check src/backtest/hybrid_portfolio.py tests/test_hybrid_portfolio.py && .venv\Scripts\python.exe -m mypy src/backtest/hybrid_portfolio.py --ignore-missing-imports`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/backtest/hybrid_portfolio.py tests/test_hybrid_portfolio.py
git commit -m "feat(backtest): add unified capital-pool hybrid portfolio engine with safe-haven sweep"
```

---

### Task 5: 3-Way Comparison, Stress, Block WFO & 2-Stage Gate (`src/research/hybrid_validation.py`)

**Files:**
- Create: `src/research/hybrid_validation.py`
- Test: `tests/test_hybrid_validation.py`

**Interfaces:**
- Consumes:
  - `run_hybrid_backtest`, `HybridBacktestConfig` from `src.backtest.hybrid_portfolio`
  - `evaluate_block_wfo`, `deflated_sharpe_ratio`, `append_experiment_ledger`, `count_ledger_trials`, `ExecutorMode` from `src.research.validation_v2`
  - `compute_residual_attribution` from `src.research.allocator_validation`
- Produces:
  - `HybridArmReport` dataclass (`name`, `output`, `cost_2x_output`, `jitter_outputs`, `block_wfo`, `dsr`, `attribution`, `stage1_passed`, `stage2_passed`, `measured_failures`, `not_tested`, `executor_mode`)
  - `HybridSuiteReport` dataclass (`static_core`, `defended_core`, `hybrid_unified`, `defense_sharpe_delta`, `defense_mdd_delta`, `satellite_sharpe_delta`, `satellite_mdd_delta`, `n_trials`)
  - `evaluate_hybrid_suite(etf_prices, stock_prices, stock_universe, satellite_panel, market, days, *, config, regime_exposure, ledger_path: Path, years_covered: float, long_history_ok: bool, fresh_holdout_ok: bool, conditional_not_tested: Sequence[str] = ()) -> HybridSuiteReport`

- [ ] **Step 1: Write the failing tests in `tests/test_hybrid_validation.py`**

Tests to include:
- `test_evaluate_hybrid_suite_computes_three_way_deltas_and_gate`: runs synthetic 3-year/6-year series, asserts `static_core`, `defended_core`, `hybrid_unified` all exist, `defense_sharpe_delta == defended.sharpe - static.sharpe`, `satellite_sharpe_delta == hybrid.sharpe - defended.sharpe`, `executor_mode is ExecutorMode.PAPER_ONLY`.
- `test_evaluate_hybrid_suite_separates_not_tested_and_appends_ledger`: when `fresh_holdout_ok=False` and `conditional_not_tested=("flow_persistence_20:skipped_no_data",)`, verifies `stage2_passed is False`, `not_tested` records both reasons without polluting `measured_failures`, and `ledger_path` gains 3 JSONL records with 64-char `config_fingerprint`s.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_hybrid_validation.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.research.hybrid_validation'`

- [ ] **Step 3: Implement `HybridArmReport`, `HybridSuiteReport`, and `evaluate_hybrid_suite` in `src/research/hybrid_validation.py`**

- Run `static`, `defended`, and `hybrid` arms + 2x `CostModel` stress + jitter (`satellite_max_weight` ±`0.10` / `top_k` ±`2`).
- Compute `evaluate_block_wfo(..., block_days=126, purge_days=5)`, `deflated_sharpe_ratio(..., n_trials=prior_trials + 3)`, and `compute_residual_attribution`.
- Gate rules: `Stage 1` checks `cost_2x_positive`, `jitter_stable`, `sharpe >= 0.5`, `|mdd| <= 25.0`, `block_wfo.positive_ratio >= 0.5`; `Stage 2` checks `Stage 1` + `dsr >= 0.95` + `block_wfo.positive_ratio >= 5/8` + `long_history_ok` + `fresh_holdout_ok`. Always `ExecutorMode.PAPER_ONLY`.
- Append all 3 arms to `ledger_path` via `append_experiment_ledger`.

- [ ] **Step 4: Run tests and lint/type checks**

Run: `.venv\Scripts\python.exe -m pytest tests/test_hybrid_validation.py -v && .venv\Scripts\python.exe -m ruff check src/research/hybrid_validation.py tests/test_hybrid_validation.py && .venv\Scripts\python.exe -m mypy src/research/hybrid_validation.py --ignore-missing-imports`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/research/hybrid_validation.py tests/test_hybrid_validation.py
git commit -m "feat(research): add 3-way hybrid v3 comparison, block WFO, DSR gate, and ledger"
```

---

### Task 6: IS-Guarded CLI Runner (`scripts/run_hybrid_v3.py`) & End-to-End Verification

**Files:**
- Create: `scripts/run_hybrid_v3.py`
- Test: `tests/test_run_hybrid_v3.py`

**Interfaces:**
- Consumes:
  - `load_cache` from `scripts.compare_kmomentum_s003`
  - `load_pit_records` from `scripts.run_edge_discovery`
  - `build_liquidity_pit_universe` from `src.collector.pit_universe_db`
  - `panel_low_vol_60`, `panel_flow_persistence_20`, `panel_pit_quality`, `build_composite_panel` from `src.rule_engine.factor_library`
  - `scan_regimes`, `RegimePhase` from `src.regime.state_machine`
  - `evaluate_hybrid_suite` from `src.research.hybrid_validation`
- Produces:
  - `OOS_CUTOFF = date(2024, 1, 1)`
  - `main() -> None` CLI supporting `--etf-data`, `--stock-data`, `--market-file`, `--start` (`2016-01-01`), `--end` (`2023-12-31`), `--allow-oos`, `--capital` (`50_000_000`), `--satellite-max-weight` (`0.30`), `--satellite-factor` (`low_vol_60` default or composite), `--pit-file`, `--flow-cache`, `--out`, `--json-out`, `--ledger`

- [ ] **Step 1: Write the failing tests in `tests/test_run_hybrid_v3.py`**

Tests covering:
- `test_hybrid_v3_blocks_oos_range_by_default`: `--end 2024-06-30` without `--allow-oos` raises `SystemExit`.
- `test_hybrid_v3_runs_end_to_end_and_records_missing_modalities`: builds synthetic ETF + stock caches, runs `main()` without `--pit-file` or `--flow-cache` on `--capital 50000000` and `--capital 10000000`, asserts JSON payload contains `static_core`, `defended_core`, `hybrid_unified`, `deltas`, `not_tested` entries for missing `pit_quality` / `flow_persistence_20` + `fresh_holdout_missing`, `executor_mode == "paper_only"`, Markdown report exists, and ledger has 3 lines without leaking env vars.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_run_hybrid_v3.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.run_hybrid_v3'`

- [ ] **Step 3: Implement `scripts/run_hybrid_v3.py`**

- Enforce `OOS_CUTOFF` guard immediately after parsing `--start`/`--end`.
- Load ETF cache (`CORE_RISK_ETFS + SAFE_HAVEN_ETFS`), stock cache (explicitly rejecting any ETF tickers if present), and `market` (`102110` regime series).
- Build `stock_universe` via `build_liquidity_pit_universe` on `days`, optionally apply `filter_pit_fundamentals` when `--pit-file` is provided, and assemble satellite score panel (`low_vol_60` or composite with `flow_persistence_20`/`pit_quality` when data exists; otherwise record `skipped_no_data` in `conditional_not_tested`).
- Execute `evaluate_hybrid_suite`, write Markdown & JSON summary reports, and print concise ASCII/Korean stdout summary.

- [ ] **Step 4: Run targeted tests, full test suite, ruff, mypy, and S-003/protected-file diff checks**

Run:
```powershell
.venv\Scripts\python.exe -m pytest tests/test_kr_guard.py tests/test_export_shared_cache.py tests/test_pit_universe_db.py tests/test_hybrid_core.py tests/test_hybrid_portfolio.py tests/test_hybrid_validation.py tests/test_run_hybrid_v3.py -v --no-cov
.venv\Scripts\python.exe -m ruff check src/backtest/kr_guard.py src/collector/pit_universe_db.py src/portfolio/hybrid_core.py src/backtest/hybrid_portfolio.py src/research/hybrid_validation.py scripts/export_shared_cache.py scripts/run_hybrid_v3.py tests/test_kr_guard.py tests/test_export_shared_cache.py tests/test_pit_universe_db.py tests/test_hybrid_core.py tests/test_hybrid_portfolio.py tests/test_hybrid_validation.py tests/test_run_hybrid_v3.py
.venv\Scripts\python.exe -m mypy src/backtest/kr_guard.py src/collector/pit_universe_db.py src/portfolio/hybrid_core.py src/backtest/hybrid_portfolio.py src/research/hybrid_validation.py --ignore-missing-imports
.venv\Scripts\python.exe -m pytest tests/ -q --no-cov
git diff --stat trading_engine/ src/main.py src/core/settings.py docker-compose.yml Dockerfile .env.example pyproject.toml .opencode/opencode.json .github/workflows/ci.yml
```
Expected: All targeted & root tests pass, ruff clean, mypy 0 errors on new/modified `src/` modules, 0-line diff on `trading_engine/` and protected files.

- [ ] **Step 5: Commit**

```bash
git add scripts/run_hybrid_v3.py tests/test_run_hybrid_v3.py
git commit -m "feat(scripts): add IS-guarded Hybrid Strategy v3 3-way evaluation CLI"
```
