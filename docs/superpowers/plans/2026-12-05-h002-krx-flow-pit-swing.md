# H-002 KRX Flow + DART PIT Concentrated Swing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build Step 0 survival-bias-free PIT flow backfill (`scripts/backfill_pit_flow.py`) and the IS-guarded H-002 single-hypothesis validation pipeline (`src/research/h002_validation.py`, `scripts/run_h002.py`) reusing `run_hybrid_backtest` with `130730` cash sweep, positive-confirmation DART PIT filtering, `× 1_000_000` KIS KRW normalization, and rank-shuffled placebo baseline.

**Architecture:** Extend `investor_flow.py`, `alpha_candidates.py`, `factor_library.py`, and `hybrid_portfolio.py` with minimal, backwards-compatible primitives rather than writing a new backtest engine (`HybridBacktestConfig(satellite_max_weight=1.0, core_config=HybridCoreConfig(max_satellite_weight=1.0, risk_etfs=("130730",), safe_haven_etfs=("130730",)))` natively sweeps `BEARISH` and unfilled equity slots to tax-exempt `130730`). Add `scripts/backfill_pit_flow.py` to fill interval-merged missing KIS flow spans for PIT top-100 common stocks (including delisted tickers, verified available via KIS `FHPTJ04160001`), then evaluate the frozen H-002 config in `src/research/h002_validation.py` + `scripts/run_h002.py` with hard `OOS_CUTOFF` and `>= 98.0%` coverage stop guards.

**Tech Stack:** Python 3.13+, pandas 3.x (`.venv\Scripts\python.exe` mandatory for `data/shared_cache/*.pkl`), numpy, httpx, pytest, ruff (line-length 100), mypy (`strict = true`).

**Spec:** [docs/research/h002-krx-flow-pit-prereg-20261205.md](../../research/h002-krx-flow-pit-prereg-20261205.md) (governed by [docs/research/oos-policy-20261205.md](../../research/oos-policy-20261205.md) v2.0)

## Global Constraints

- `.venv\Scripts\python.exe` MUST be used for all pandas pickle reads and pytest/ruff/mypy checks (`data/shared_cache/*.pkl` written with pandas 3.x).
- `from __future__ import annotations`, full strict mypy annotations, ruff line-length `100`, `structlog` / `logging` only (never `print()`).
- All source code comments and docstrings MUST be written in Korean (`P0-7`; file paths, APIs, identifiers remain English).
- `ExecutorMode.PAPER_ONLY` fixed in all outputs, gates, and ledger records; S-003 (`trading_engine/`) and `AGENT_GUIDELINES.md` 8 `DO NOT TOUCH` files remain 0-line diff.
- Secrets (`KIS_APP_KEY`, `KIS_APP_SECRET`, etc.) read only from env vars and NEVER printed or logged (`P0-A`).
- `OOS_CUTOFF = date(2024, 1, 1)`: any `--end >= 2024-01-01` without `--allow-oos` MUST raise `SystemExit` before backtest or ledger write.
- Frozen H-002 spec parameters MUST NOT be tuned post-hoc: `capital=50_000_000`, `universe_top_n=100`, `min_adtv20=10_000_000_000.0`, `pit_require_known=True`, `pit_max_debt_ratio=200.0`, `flow_window=20`, `require_positive_net_flow=True`, `top_k=5`, `buffer_rank=12`, `rebalance_days=20`, `weight_scheme="equal"`, `idle_sweep_etf="130730"`, `no_trade_band=0.05`, `regime_etf="102110"`, `limit_up_mode="open"`, `min_flow_coverage=0.98`.
- `n_trials` budget: Step 0 backfill and unit tests NEVER touch `docs/research/experiment_ledger.jsonl`; IS official run appends exactly `+1` row; Stage 2 full-window run (only if Stage 1 PASS) appends `+1` row.

## Review Focus

- **Multi-span flow cache merging & strict `<= end` causality:** Overlapping `{code}_*.pkl` files in `--flow-cache` MUST merge cleanly (`keep="last"`, sorted index) and strictly exclude rows `> end` so IS evaluation never leaks `2024+` flow rows. *(Pinned in Task 1.)*
- **DART PIT positive confirmation vs missing/non-finite/negative fields:** With `require_known=True`, stocks missing any filing `<= asof`, with `operating_income <= 0`/`None`, or with `debt_ratio < 0`/`NaN`/`> 200.0` MUST be excluded, while default `require_known=False` preserves backwards compatibility. *(Pinned in Task 1.)*
- **20-day negative-flow sign-flip pathology & KRW unit scale:** Stocks with `<= 0` 20-day cumulative net flow (including 20 consecutive outflow days where `sum * 0.0 == 0.0`) or `< 20` valid flow bars (`min_periods=20`) MUST be masked to `NaN`, KIS million-KRW values MUST scale by `1_000_000.0` before dividing by `ADTV20`, and mutating `D+1` bars MUST leave day `D` scores bitwise identical. *(Pinned in Task 1.)*
- **2x stock sell tax stress vs tax-exempt `130730` sweep:** `HybridBacktestConfig(sell_tax_multiplier=2.0)` MUST apply `2.0 × get_sell_tax_rate(year, is_etf=False)` to equity sells while keeping `130730` ETF sell tax at `0.0`, and default `sell_tax_multiplier=1.0` MUST keep all existing `H-001` tests passing. *(Pinned in Task 2.)*
- **Coverage stop-rule & OOS guard before ledger mutation:** When `--end >= 2024-01-01` without `--allow-oos`, OR when daily average flow coverage across PIT top-100 common stocks is `< 0.98`, `scripts/run_h002.py` MUST raise `SystemExit` BEFORE computing strategy returns or appending to `experiment_ledger.jsonl`. *(Pinned in Task 5.)*

---

### Task 1: Causal Flow Slice Loader, Positive-Confirmation PIT Filter & H-002 Flow Persistence Panel

**Files:**
- Modify: `src/collector/investor_flow.py:51-64`
- Modify: `src/rule_engine/alpha_candidates.py:133-167`
- Modify: `src/rule_engine/factor_library.py:185-215`
- Create: `tests/test_h002_primitives.py`

**Interfaces:**
- Consumes: `PitFundamentalRecord`, `load_or_flow_cache`, `_flow_net_series`, `_assemble`
- Produces:
  - `load_flow_cache_slice(ticker: str, start: date, end: date, *, cache_dir: str) -> pd.DataFrame | None` in `src.collector.investor_flow`
  - `filter_pit_fundamentals(codes: Sequence[str], records: Sequence[PitFundamentalRecord], asof: date, *, max_debt_ratio: float = 300.0, require_known: bool = False) -> set[str]` in `src.rule_engine.alpha_candidates`
  - `panel_h002_flow_persistence(prices: Mapping[str, pd.DataFrame], days: Sequence[date], flows: Mapping[str, pd.DataFrame], *, window: int = 20, min_adtv_krw: float = 10_000_000_000.0, flow_unit_scale: float = 1_000_000.0, require_positive_sum: bool = True) -> pd.DataFrame` in `src.rule_engine.factor_library`

- [ ] **Step 1: Write the failing tests in `tests/test_h002_primitives.py`**

```python
from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.collector.investor_flow import PitFundamentalRecord, load_flow_cache_slice
from src.rule_engine.alpha_candidates import filter_pit_fundamentals
from src.rule_engine.factor_library import panel_h002_flow_persistence


def _make_price_df(dates: pd.DatetimeIndex, *, close: float = 50_000.0, volume: float = 300_000.0) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": volume,
        },
        index=dates,
    )


def _make_flow_df(dates: pd.DatetimeIndex, net_sums: list[float]) -> pd.DataFrame:
    half = [v / 2.0 for v in net_sums]
    return pd.DataFrame(
        {"foreign_net": half, "inst_net": half, "net_sum": net_sums},
        index=dates,
    )


def test_load_flow_cache_slice_merges_overlapping_spans_and_enforces_causal_end(tmp_path: Path) -> None:
    d1 = pd.bdate_range("2020-01-02", periods=5)
    d2 = pd.bdate_range("2020-01-06", periods=6)
    f1 = _make_flow_df(d1, [1.0, 2.0, 3.0, 4.0, 5.0])
    f2 = _make_flow_df(d2, [30.0, 40.0, 50.0, 60.0, 70.0, 80.0])
    f1.to_pickle(tmp_path / "005930_20200102_20200108.pkl")
    f2.to_pickle(tmp_path / "005930_20200106_20200113.pkl")

    sliced = load_flow_cache_slice("005930", date(2020, 1, 2), date(2020, 1, 9), cache_dir=str(tmp_path))
    assert sliced is not None
    assert sliced.index.max().date() <= date(2020, 1, 9)
    assert sliced.loc[pd.Timestamp("2020-01-06"), "net_sum"] == pytest.approx(30.0)
    assert pd.Timestamp("2020-01-13") not in sliced.index
    assert load_flow_cache_slice("000660", date(2020, 1, 2), date(2020, 1, 9), cache_dir=str(tmp_path)) is None


def test_filter_pit_fundamentals_require_known_rejects_missing_loss_and_high_debt() -> None:
    records = [
        PitFundamentalRecord("005930", date(2020, 3, 30), 1_000.0, 50.0),
        PitFundamentalRecord("000660", date(2020, 3, 30), 500.0, 200.1),
        PitFundamentalRecord("035420", date(2020, 3, 30), 0.0, 40.0),
        PitFundamentalRecord("051910", date(2020, 3, 30), 500.0, float("nan")),
        PitFundamentalRecord("005380", date(2020, 3, 30), 500.0, -5.0),
    ]
    codes = ["005930", "000660", "035420", "051910", "005380", "999990"]
    assert filter_pit_fundamentals(codes, records, date(2020, 4, 1), max_debt_ratio=200.0, require_known=False) == {"005930", "999990"}
    assert filter_pit_fundamentals(codes, records, date(2020, 4, 1), max_debt_ratio=200.0, require_known=True) == {"005930"}
    assert filter_pit_fundamentals(["005930"], records, date(2020, 3, 29), max_debt_ratio=200.0, require_known=True) == set()


def test_panel_h002_flow_persistence_scales_million_krw_masks_non_positive_and_is_causal() -> None:
    idx = pd.bdate_range("2020-01-02", periods=30)
    day = idx[-2].date()
    prices = {
        "POS20": _make_price_df(idx, close=50_000.0, volume=300_000.0),  # ADTV20 = 15B >= 10B
        "NEG20": _make_price_df(idx, close=50_000.0, volume=300_000.0),
        "LOWLQ": _make_price_df(idx, close=10_000.0, volume=100_000.0),  # ADTV20 = 1B < 10B
        "SHORT": _make_price_df(idx, close=50_000.0, volume=300_000.0),
    }
    pos_vals = [15.0 if i < 15 else -5.0 for i in range(30)]  # 20일 누적 양수 + 비율 0.50 (백만 원 단위)
    neg_vals = [-10.0] * 30  # 전일 순매도 → 반드시 NaN (부호 반전 방지)
    flows = {
        "POS20": _make_flow_df(idx, pos_vals),
        "NEG20": _make_flow_df(idx, neg_vals),
        "LOWLQ": _make_flow_df(idx, [100.0] * 30),
        "SHORT": _make_flow_df(idx[-10:], [100.0] * 10),  # 20일 미만
    }

    panel = panel_h002_flow_persistence(prices, [day], flows)
    ts = pd.Timestamp(day)
    win = flows["POS20"]["net_sum"].loc[:ts].tail(20)
    expected = (float(win.sum()) * 1_000_000.0 / 15_000_000_000.0) * (float((win > 0).sum()) / 20.0)
    assert panel.loc[ts, "POS20"] == pytest.approx(expected)
    assert pd.isna(panel.loc[ts, "NEG20"])
    assert pd.isna(panel.loc[ts, "LOWLQ"])
    assert pd.isna(panel.loc[ts, "SHORT"])

    mutated_prices = {k: v.copy() for k, v in prices.items()}
    mutated_flows = {k: v.copy() for k, v in flows.items()}
    mutated_prices["POS20"].iloc[-1, mutated_prices["POS20"].columns.get_loc("close")] = 999_999.0
    mutated_flows["POS20"].iloc[-1, mutated_flows["POS20"].columns.get_loc("net_sum")] = -999_999.0
    panel_after = panel_h002_flow_persistence(mutated_prices, [day], mutated_flows)
    pd.testing.assert_frame_equal(panel, panel_after)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_h002_primitives.py -v --no-cov`
Expected: FAIL with `ImportError: cannot import name 'load_flow_cache_slice'`

- [ ] **Step 3: Implement primitives in `investor_flow.py`, `alpha_candidates.py`, and `factor_library.py`**
  - In `src/collector/investor_flow.py`: add `load_flow_cache_slice(ticker: str, start: date, end: date, *, cache_dir: str) -> pd.DataFrame | None`.
    - Search `Path(cache_dir)` sorted `f"{ticker}_*.pkl"` files (and fallback `f"{ticker}.pkl"`), read non-empty DataFrames, normalize `DatetimeIndex` to tz-naive midnight (`tz_convert("Asia/Seoul").tz_localize(None)` if tz-aware), concatenate, sort index (`mergesort`), deduplicate `keep="last"`, slice `start <= index.date <= end` (actually `pd.Timestamp(start) <= idx <= pd.Timestamp(end)`), and return `None` if no files or empty after slicing. Keep `load_or_flow_cache` untouched.
  - In `src/rule_engine/alpha_candidates.py`: add `require_known: bool = False` keyword parameter to `filter_pit_fundamentals(...) -> set[str]`.
    - When `known is None`: skip if `require_known` else keep.
    - When `require_known` is `True`: also require `known.operating_income is not None` and `known.debt_ratio is not None` (in addition to `operating_income > 0` and `0.0 <= debt_ratio <= max_debt_ratio` with `math.isfinite`).
  - In `src/rule_engine/factor_library.py`: add `panel_h002_flow_persistence(...) -> pd.DataFrame` reusing `_flow_net_series` and rolling `ADTV20` / clean-bar eligibility checks:
    - Require `min_periods=window` for `rolling_sum` and `positive_ratio`; scale `rolling_sum * flow_unit_scale`.
    - Align strictly onto `df.index` without forward-filling missing flow dates (`reindex(df.index)` or `reindex(net.index)` anchored cleanly on trading bars so causal `D+1` mutations never affect `D`), mask `rolling_sum <= 0.0` to `NaN` when `require_positive_sum=True`, and enforce `adtv20 >= min_adtv_krw` + clean 20-bar non-halted mask (`open > 0`, `close > 0`).
  - Write Korean docstrings and comments (`P0-7`).

- [ ] **Step 4: Run tests, lint, and type checks**

Run:
```powershell
.venv\Scripts\python.exe -m pytest tests/test_h002_primitives.py tests/test_investor_flow_and_pit.py tests/test_factor_library.py -v --no-cov
.venv\Scripts\python.exe -m ruff check src/collector/investor_flow.py src/rule_engine/alpha_candidates.py src/rule_engine/factor_library.py tests/test_h002_primitives.py
.venv\Scripts\python.exe -m mypy src/collector/investor_flow.py src/rule_engine/alpha_candidates.py src/rule_engine/factor_library.py --ignore-missing-imports
```
Expected: PASS (all tests green, ruff 0 errors, mypy 0 errors)

- [ ] **Step 5: Commit**

```bash
git add src/collector/investor_flow.py src/rule_engine/alpha_candidates.py src/rule_engine/factor_library.py tests/test_h002_primitives.py
git commit -m "feat(research): add causal flow slice loader, positive PIT gate, and H-002 flow panel"
```

---

### Task 2: Backwards-Compatible `sell_tax_multiplier` & `130730` Cash-Sweep Verification in `hybrid_portfolio.py`

**Files:**
- Modify: `src/backtest/hybrid_portfolio.py:36-70,219-263,509-555,604-644,727-738`
- Modify: `tests/test_hybrid_portfolio.py`

**Interfaces:**
- Consumes: `get_sell_tax_rate` (`src.backtest.kr_guard`), `HybridCoreConfig` (`src.portfolio.hybrid_core`)
- Produces: `HybridBacktestConfig.sell_tax_multiplier: float = 1.0` (finite `>= 0.0`) threaded to `_sell_cost_model` and `_execute_sell`.

- [ ] **Step 1: Write the failing tests at the end of `tests/test_hybrid_portfolio.py`**

```python
def test_hybrid_sell_tax_multiplier_doubles_stock_tax_only_and_keeps_etf_zero() -> None:
    """sell_tax_multiplier=2.0은 주식 매도세만 2배로 적용하고 ETF 매도세는 0%로 유지해야 한다."""
    start = "2015-03-02"
    etf_prices, idx = _make_uptrend_etfs(_WARMUP_DAYS + 25, start=start, base=10_000.0, step_noise=0.0)
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]
    stock_prices = {"STK01": _make_ohlcv(np.full(len(idx), 50_000.0), start=start)}
    universe = {d: ["STK01"] for d in days}
    panel = pd.DataFrame({"STK01": np.full(len(bt_idx), 1.0)}, index=bt_idx)
    panel.loc[bt_idx[20], "STK01"] = float("nan")  # 21일차 시가에 주식 전량 매도

    core_cfg = HybridCoreConfig(max_satellite_weight=1.0, risk_etfs=("130730",), safe_haven_etfs=("130730",))
    base_cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=20,
        satellite_max_weight=1.0,
        satellite_top_k=1,
        satellite_buffer_rank=1,
        satellite_weight_scheme="equal",
        core_config=core_cfg,
    )
    tax2x_cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=20,
        satellite_max_weight=1.0,
        satellite_top_k=1,
        satellite_buffer_rank=1,
        satellite_weight_scheme="equal",
        sell_tax_multiplier=2.0,
        core_config=core_cfg,
    )
    out_1x = run_hybrid_backtest(etf_prices, stock_prices, universe, panel, days, config=base_cfg, mode="hybrid")
    out_2x = run_hybrid_backtest(etf_prices, stock_prices, universe, panel, days, config=tax2x_cfg, mode="hybrid")
    sells_1x = [t for t in out_1x.trades if t.code == "STK01"]
    sells_2x = [t for t in out_2x.trades if t.code == "STK01"]
    assert len(sells_1x) == 1 and len(sells_2x) == 1
    assert sells_2x[0].exit_price < sells_1x[0].exit_price
    etf_sells_2x = [t for t in out_2x.trades if t.code == "130730"]
    assert all(t.exit_price == CostModel(tax_rate_sell=0.0).sell_cost(10_000) for t in etf_sells_2x)


def test_hybrid_full_equity_slot_sweeps_unfilled_and_bearish_cash_to_130730() -> None:
    """satellite_max_weight=1.0·top_k=5일 때 적격 3종목이면 잔여 40%를 130730에, BEARISH면 100% 130730에 스윕해야 한다."""
    total_bars = _WARMUP_DAYS + 45
    start = "2015-03-02"
    etf_prices, idx = _make_uptrend_etfs(total_bars, start=start, base=10_000.0, step_noise=0.0)
    bt_idx = idx[_WARMUP_DAYS:]
    days = [ts.date() for ts in bt_idx]
    stock_prices = {f"STK0{i}": _make_ohlcv(np.full(total_bars, 20_000.0), start=start) for i in range(1, 6)}
    universe = {d: list(stock_prices) for d in days}
    panel = pd.DataFrame(
        {
            "STK01": np.full(len(bt_idx), 3.0),
            "STK02": np.full(len(bt_idx), 2.0),
            "STK03": np.full(len(bt_idx), 1.0),
            "STK04": np.full(len(bt_idx), float("nan")),
            "STK05": np.full(len(bt_idx), float("nan")),
        },
        index=bt_idx,
    )
    regime_exposure = {d: (0.0 if pos >= 20 else 1.0) for pos, d in enumerate(days)}
    cfg = HybridBacktestConfig(
        capital=50_000_000,
        rebalance_days=20,
        no_trade_band=0.05,
        satellite_max_weight=1.0,
        satellite_top_k=5,
        satellite_buffer_rank=12,
        satellite_weight_scheme="equal",
        core_config=HybridCoreConfig(max_satellite_weight=1.0, risk_etfs=("130730",), safe_haven_etfs=("130730",)),
    )
    out = run_hybrid_backtest(
        etf_prices, stock_prices, universe, panel, days, config=cfg, regime_exposure=regime_exposure, mode="hybrid"
    )
    assert out.diagnostics["price_exceeds_slot_skips"] == 0
    assert any(t.code == "STK01" for t in out.trades)
    assert any(t.code == "130730" for t in out.trades)
    # 21일차(BEARISH 직후) 이후 전량 주식을 청산하고 130730을 90% 이상 보유한 채 종료
    assert out.invested[-1] > 45_000_000.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_hybrid_portfolio.py -k "sell_tax_multiplier or sweeps_unfilled" -v --no-cov`
Expected: FAIL with `TypeError: HybridBacktestConfig.__init__() got an unexpected keyword argument 'sell_tax_multiplier'`

- [ ] **Step 3: Implement `sell_tax_multiplier` in `src/backtest/hybrid_portfolio.py`**
  - Add `sell_tax_multiplier: float = 1.0` to `HybridBacktestConfig` and validate `math.isfinite(self.sell_tax_multiplier) and self.sell_tax_multiplier >= 0.0` in `__post_init__`.
  - Update `_sell_cost_model(base: CostModel, sell_day: date, *, is_etf: bool, sell_tax_multiplier: float = 1.0) -> CostModel` to compute `tax_rate = get_sell_tax_rate(sell_day.year, is_etf=is_etf) * sell_tax_multiplier`.
  - Thread `sell_tax_multiplier` into `_execute_sell(..., sell_tax_multiplier: float = 1.0)` and pass `ctx.cfg.sell_tax_multiplier` from `_execute_pending_sells`, `_sweep_safe_havens_for_cash` (including `sell_price` preview on line 621), and `_liquidate_remaining_positions`.

- [ ] **Step 4: Run tests, lint, and type checks**

Run:
```powershell
.venv\Scripts\python.exe -m pytest tests/test_hybrid_portfolio.py tests/test_hybrid_core.py -v --no-cov
.venv\Scripts\python.exe -m ruff check src/backtest/hybrid_portfolio.py tests/test_hybrid_portfolio.py
.venv\Scripts\python.exe -m mypy src/backtest/hybrid_portfolio.py --ignore-missing-imports
```
Expected: PASS (all tests green, ruff 0 errors, mypy 0 errors)

- [ ] **Step 5: Commit**

```bash
git add src/backtest/hybrid_portfolio.py tests/test_hybrid_portfolio.py
git commit -m "feat(backtest): support sell_tax_multiplier for 2x stock tax stress with 130730 exemption"
```

---

### Task 3: Step 0 — PIT Top-100 Common-Stock Flow Inventory & Interval-Merged Backfill CLI (`scripts/backfill_pit_flow.py`)

**Files:**
- Create: `scripts/backfill_pit_flow.py`
- Create: `tests/test_backfill_pit_flow.py`

**Interfaces:**
- Consumes: `build_liquidity_pit_universe` (`src.collector.pit_universe_db`), `load_pit_records` (`scripts.run_edge_discovery`), `filter_pit_fundamentals` (`src.rule_engine.alpha_candidates`), `load_flow_cache_slice`, `_cache_path` (`src.collector.investor_flow`), `normalize_kis_investor_rows` (`src.collector.kis_flow`), `KisCallGate`, `KisBlockedError`, `KisDailyCapError` (`src.collector.kis_gate`), `CORE_RISK_ETFS`, `SAFE_HAVEN_ETFS`, `REGIME_ETF` (`src.portfolio.hybrid_core`).
- Produces:
  - `is_krx_common_stock_code(code: str) -> bool`
  - `merge_date_spans(days: Sequence[date], *, warmup_days: int = 45, max_gap_days: int = 60) -> list[tuple[date, date]]`
  - `FlowBackfillPlan` frozen dataclass (`unique_pit_codes`, `missing_codes`, `delisted_missing_codes`, `estimated_calls`, `avg_daily_coverage`, `min_daily_coverage`, `missing_spans`)
  - `plan_missing_flow_spans(...) -> FlowBackfillPlan`
  - `backfill_missing_spans(...) -> dict[str, object]`
  - `write_flow_manifest(cache_dir: Path, out_path: Path) -> str`
  - `main(argv: Sequence[str] | None = None) -> None`

- [ ] **Step 1: Write the failing tests in `tests/test_backfill_pit_flow.py`**

```python
from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from scripts.backfill_pit_flow import (
    backfill_missing_spans,
    is_krx_common_stock_code,
    merge_date_spans,
    plan_missing_flow_spans,
    write_flow_manifest,
)
from src.collector.investor_flow import PitFundamentalRecord
from src.collector.kis_gate import KisDailyCapError


def test_is_krx_common_stock_code_rejects_preferred_etf_and_alnum() -> None:
    assert is_krx_common_stock_code("005930") is True
    assert is_krx_common_stock_code("005935") is False
    assert is_krx_common_stock_code("0001A0") is False
    assert is_krx_common_stock_code("130730") is False


def test_merge_date_spans_splits_large_gaps_and_pads_warmup() -> None:
    spans = merge_date_spans(
        [date(2020, 3, 2), date(2020, 3, 10), date(2021, 5, 3)],
        warmup_days=45,
        max_gap_days=60,
    )
    assert spans == [
        (date(2020, 1, 17), date(2020, 3, 10)),
        (date(2021, 3, 19), date(2021, 5, 3)),
    ]


def test_plan_missing_flow_spans_detects_gaps_and_partial_cache_coverage(tmp_path: Path) -> None:
    idx = pd.bdate_range("2020-01-02", periods=30)
    prices = {
        "005930": pd.DataFrame(
            {"open": 50_000.0, "high": 50_500.0, "low": 49_500.0, "close": 50_000.0, "volume": 400_000.0},
            index=idx,
        ),
        "000660": pd.DataFrame(
            {"open": 80_000.0, "high": 80_500.0, "low": 79_500.0, "close": 80_000.0, "volume": 300_000.0},
            index=idx,
        ),
    }
    pit_records = [
        PitFundamentalRecord("005930", date(2020, 1, 1), 100.0, 50.0),
        PitFundamentalRecord("000660", date(2020, 1, 1), 100.0, 80.0),
    ]
    pd.DataFrame({"foreign_net": 1.0, "inst_net": 1.0, "net_sum": 2.0}, index=idx).to_pickle(
        tmp_path / "005930_20200102_20200212.pkl"
    )
    days = [ts.date() for ts in idx[20:]]
    plan = plan_missing_flow_spans(
        prices,
        pit_records,
        days,
        flow_cache_dir=tmp_path,
        top_n=100,
        min_adtv20=10_000_000_000.0,
        max_debt_ratio=200.0,
    )
    assert plan.unique_pit_codes == 2
    assert plan.missing_codes == 1
    assert "000660" in plan.missing_spans
    assert plan.avg_daily_coverage == pytest.approx(0.5)


def test_backfill_missing_spans_resumes_cleanly_on_daily_cap_and_writes_manifest(tmp_path: Path) -> None:
    idx = pd.bdate_range("2020-01-02", periods=30)
    prices = {
        "000660": pd.DataFrame({"open": 80_000.0, "high": 80_500.0, "low": 79_500.0, "close": 80_000.0, "volume": 300_000.0}, index=idx),
        "035420": pd.DataFrame({"open": 90_000.0, "high": 90_500.0, "low": 89_500.0, "close": 90_000.0, "volume": 300_000.0}, index=idx),
    }
    pit = [
        PitFundamentalRecord("000660", date(2020, 1, 1), 100.0, 50.0),
        PitFundamentalRecord("035420", date(2020, 1, 1), 100.0, 50.0),
    ]
    plan = plan_missing_flow_spans(prices, pit, [ts.date() for ts in idx[20:]], flow_cache_dir=tmp_path)
    calls = {"n": 0}

    async def fake_fetch(code: str, span_start: date, span_end: date) -> list[dict[str, str]]:
        calls["n"] += 1
        if calls["n"] == 2:
            raise KisDailyCapError("daily cap")
        return [{"stck_bsop_date": "20200130", "frgn_ntby_tr_pbmn": "10", "orgn_ntby_tr_pbmn": "5"}]

    res = asyncio.run(backfill_missing_spans(plan, out_dir=tmp_path, fetch_span=fake_fetch))
    assert res["stopped_reason"] == "daily_cap"
    assert res["saved_files"] == 1
    manifest_path = tmp_path / "manifest.json"
    sha = write_flow_manifest(tmp_path, manifest_path)
    assert len(sha) == 64
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["sha256"] == sha
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_backfill_pit_flow.py -v --no-cov`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.backfill_pit_flow'`

- [ ] **Step 3: Implement `scripts/backfill_pit_flow.py`**
  - Implement `is_krx_common_stock_code(code)` (`len == 6 and code.isdigit() and code.endswith("0") and code not in ETF_CONTAMINATION_BLOCKLIST`).
  - Implement `merge_date_spans`: sort unique PIT membership dates, pad `start - timedelta(days=warmup_days)` (clamped if needed), and merge intervals when `next_day - current_end <= timedelta(days=max_gap_days)`.
  - Implement `plan_missing_flow_spans`: build `build_liquidity_pit_universe(..., top_n=100, min_adtv20=10e9)`, intersect with `filter_pit_fundamentals(..., max_debt_ratio=200.0, require_known=True)`, measure existing `load_flow_cache_slice` coverage (noting a ticker counts as covered on day `d` when its merged flow slice covers `[d - 27 calendar days .. d]` with `>= 20` flow rows; compute missing date spans from uncovered PIT membership days), count delisted missing tickers (`last_bar < end - timedelta(days=30)`), and estimate 30-day KIS API call count.
  - Implement async `backfill_missing_spans` using `KisCallGate`, saving `{code}_{start_tag}_{end_tag}.pkl` via `normalize_kis_investor_rows` and catching `KisDailyCapError` / `KisBlockedError` cleanly without failing or losing completed files. Add async `httpx.AsyncClient` KIS fetcher (`FHPTJ04160001`, reusing `_token()` from `scripts.validate_kis_flow` without printing secrets).
  - Implement `write_flow_manifest(cache_dir, out_path)` writing sorted `{name, bytes, file_sha256}` entries plus overall deterministic `sha256`.

- [ ] **Step 4: Run tests, lint, and type checks**

Run:
```powershell
.venv\Scripts\python.exe -m pytest tests/test_backfill_pit_flow.py -v --no-cov
.venv\Scripts\python.exe -m ruff check scripts/backfill_pit_flow.py tests/test_backfill_pit_flow.py
.venv\Scripts\python.exe -m mypy scripts/backfill_pit_flow.py --ignore-missing-imports
```
Expected: PASS (all tests green, ruff 0 errors, mypy 0 errors)

- [ ] **Step 5: Commit**

```bash
git add scripts/backfill_pit_flow.py tests/test_backfill_pit_flow.py
git commit -m "feat(collector): add PIT common-stock flow inventory and interval-merged KIS backfill CLI"
```

---

### Task 4: H-002 Single-Arm Validator with Rank-Shuffled Placebo & 2-Stage Gate (`src/research/h002_validation.py`)

**Files:**
- Create: `src/research/h002_validation.py`
- Create: `tests/test_h002_validation.py`

**Interfaces:**
- Consumes: `HybridBacktestConfig`, `run_hybrid_backtest` (`src.backtest.hybrid_portfolio`), `HybridCoreConfig` (`src.portfolio.hybrid_core`), `CostModel` (`src.backtest.engine`), `evaluate_factor_ic`, `FactorIcReport` (`src.research.factor_ic`), `evaluate_block_wfo`, `deflated_sharpe_ratio`, `append_experiment_ledger`, `count_ledger_trials`, `BlockWfoSummary` (`src.research.validation_v2`), `ExecutorMode`, `compute_residual_attribution`, `config_fingerprint` (`src.research.allocator_validation`).
- Produces:
  - `H002Config` frozen dataclass matching spec §9 JSON verbatim (`capital=50_000_000`, `universe_top_n=100`, `min_adtv20=10_000_000_000.0`, `pit_require_known=True`, `pit_max_debt_ratio=200.0`, `flow_window=20`, `require_positive_net_flow=True`, `top_k=5`, `buffer_rank=12`, `rebalance_days=20`, `weight_scheme="equal"`, `idle_sweep_etf="130730"`, `no_trade_band=0.05`, `regime_etf="102110"`, `regime_ma_window=200`, `regime_buffer=0.02`, `regime_confirm=2`, `regime_min_stay=5`, `limit_up_mode="open"`)
  - `H002Report` frozen dataclass
  - `build_h002_backtest_config(cfg: H002Config, *, top_k: int | None = None, buffer_rank: int | None = None, cost_multiplier: float = 1.0) -> HybridBacktestConfig`
  - `run_rank_shuffled_placebo(...) -> dict[str, float]`
  - `evaluate_h002(...) -> H002Report`

- [ ] **Step 1: Write the failing tests in `tests/test_h002_validation.py`**

```python
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.research.allocator_validation import ExecutorMode
from src.research.h002_validation import (
    H002Config,
    build_h002_backtest_config,
    evaluate_h002,
    run_rank_shuffled_placebo,
)
from src.research.validation_v2 import append_experiment_ledger, count_ledger_trials


def _make_ohlcv(closes: np.ndarray, idx: pd.DatetimeIndex, volume: float = 1_000_000.0) -> pd.DataFrame:
    return pd.DataFrame(
        {"open": closes, "high": closes * 1.005, "low": closes * 0.995, "close": closes, "volume": np.full(len(closes), volume)},
        index=idx,
    )


def _build_h002_synthetic(bt_bars: int = 2000) -> tuple[
    dict[str, pd.DataFrame], dict[str, pd.DataFrame], dict[date, list[str]], pd.DataFrame, pd.DataFrame, list[date], dict[date, float]
]:
    warmup = 220
    total = warmup + bt_bars
    idx = pd.bdate_range("2015-06-01", periods=total)
    bt_idx = idx[warmup:]
    days = [ts.date() for ts in bt_idx]
    rng = np.random.default_rng(123)
    t = np.arange(total, dtype=float)

    etf_prices = {"130730": _make_ohlcv(np.round(10_000.0 * np.exp(0.0001 * t)), idx, 2_000_000.0)}
    stock_codes = [f"0000{i}0" for i in range(1, 9)]
    stock_prices: dict[str, pd.DataFrame] = {}
    panel_cols: dict[str, np.ndarray] = {}
    for rank, code in enumerate(stock_codes):
        drift = 0.0014 - 0.00025 * rank
        closes = np.round(20_000.0 * np.exp(drift * t + np.cumsum(rng.normal(0.0, 0.003, total))))
        stock_prices[code] = _make_ohlcv(np.maximum(closes, 100.0), idx, 1_000_000.0)
        panel_cols[code] = np.full(len(bt_idx), float(len(stock_codes) - rank))

    score_panel = pd.DataFrame(panel_cols, index=bt_idx)
    universe = {d: list(stock_codes) for d in days}
    mkt_closes = 30_000.0 * np.exp(0.0002 * t + np.cumsum(rng.normal(0.0, 0.006, total)))
    market = pd.DataFrame({"close": mkt_closes}, index=idx)
    return etf_prices, stock_prices, universe, score_panel, market, days, dict.fromkeys(days, 1.0)


def test_rank_shuffled_placebo_is_deterministic_and_preserves_mask() -> None:
    etf_prices, stock_prices, universe, score_panel, _mkt, days, regime = _build_h002_synthetic(400)
    score_panel.iloc[5, 0] = float("nan")
    bt_cfg = build_h002_backtest_config(H002Config())
    p1 = run_rank_shuffled_placebo(etf_prices, stock_prices, universe, score_panel, days, backtest_cfg=bt_cfg, regime_exposure=regime)
    p2 = run_rank_shuffled_placebo(etf_prices, stock_prices, universe, score_panel, days, backtest_cfg=bt_cfg, regime_exposure=regime)
    assert p1 == p2
    assert set(p1) == {"median_sharpe", "median_net_return_pct"}


def test_evaluate_h002_enforces_stage1_stage2_gates_and_appends_single_ledger_row(tmp_path: Path) -> None:
    etf_prices, stock_prices, universe, score_panel, market, days, regime = _build_h002_synthetic(2200)
    ledger = tmp_path / "ledger.jsonl"
    append_experiment_ledger(ledger, {"seed": 1})
    report = evaluate_h002(
        etf_prices,
        stock_prices,
        universe,
        score_panel,
        market,
        days,
        cfg=H002Config(),
        regime_exposure=regime,
        ledger_path=ledger,
        years_covered=len(days) / 252.0,
        allow_oos=False,
    )
    assert report.executor_mode is ExecutorMode.PAPER_ONLY
    assert report.n_trials == 2
    assert count_ledger_trials(ledger) == 2
    assert len(report.jitter_outputs) == 4
    assert "oos_not_evaluated" in report.not_tested
    assert report.stage2_passed is False
    rec = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
    assert len(rec["config_fingerprint"]) == 64


def test_evaluate_h002_fails_stage2_when_holdout_negative_or_dsr_below_095(tmp_path: Path) -> None:
    etf_prices, stock_prices, universe, score_panel, market, days, regime = _build_h002_synthetic(2600)
    ledger = tmp_path / "ledger.jsonl"
    # 50개의 사전 시도를 채워 DSR < 0.95를 유도하고, 홀드아웃 시작일을 구간 끝 직전으로 설정
    for i in range(50):
        append_experiment_ledger(ledger, {"prior": i})
    holdout_start = days[-100]
    report = evaluate_h002(
        etf_prices,
        stock_prices,
        universe,
        score_panel,
        market,
        days,
        cfg=H002Config(),
        regime_exposure=regime,
        ledger_path=ledger,
        years_covered=len(days) / 252.0,
        allow_oos=True,
        holdout_start=holdout_start,
    )
    assert report.dsr < 0.95
    assert report.stage2_passed is False
    assert report.holdout_summary is not None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_h002_validation.py -v --no-cov`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.research.h002_validation'`

- [ ] **Step 3: Implement `src/research/h002_validation.py`**
  - `build_h002_backtest_config`: returns `HybridBacktestConfig(capital=cfg.capital, rebalance_days=cfg.rebalance_days, no_trade_band=cfg.no_trade_band, satellite_max_weight=1.0, satellite_top_k=top_k or cfg.top_k, satellite_buffer_rank=buffer_rank or cfg.buffer_rank, satellite_weight_scheme="equal", cost=CostModel(commission_rate=0.00015*cost_multiplier, tax_rate_sell=0.003, slippage_rate=0.002*cost_multiplier), sell_tax_multiplier=cost_multiplier, core_config=HybridCoreConfig(max_satellite_weight=1.0, risk_etfs=(cfg.idle_sweep_etf,), safe_haven_etfs=(cfg.idle_sweep_etf,)))`.
  - `run_rank_shuffled_placebo`: preserves exact non-NaN mask of `score_panel`, generates deterministic `np.random.default_rng(seed).random(mask.shape)` values only on finite positions, runs `run_hybrid_backtest` with identical `backtest_cfg` and `regime_exposure`, and returns `{"median_sharpe": ..., "median_net_return_pct": ...}`.
  - `evaluate_h002`:
    - Reads `prior_trials = count_ledger_trials(ledger_path)`, sets `n_trials = prior_trials + 1`.
    - Computes `ic_report = evaluate_factor_ic("h002_flow_persistence", score_panel, stock_prices, horizons=(20,), min_cross_section=10, expected_sign=1, use_hac=True, limit_up_mode="open")` and `h20_ic_passed = ic_report.passed_fast_fail`.
    - Runs base, `cost_2x`, 4 jitters `((4, 12), (6, 12), (5, 10), (5, 15))`, `run_rank_shuffled_placebo`, `evaluate_block_wfo(block_days=126, purge_days=5)`, `deflated_sharpe_ratio(..., n_trials=n_trials)`, `compute_residual_attribution`.
    - When `allow_oos` is `True` and `holdout_days := [d for d in days if d >= holdout_start]` is non-empty, runs a read-only `holdout_summary` over `holdout_days` (`output.summary`) without incrementing `n_trials` separately (attached to the single Stage 2 report & ledger entry).
    - Evaluates exact Stage 1 (`h20_ic_passed`, `sharpe>=0.5`, `|mdd|<=25`, `cost_2x_net>0`, all 4 jitters `net>0 and trades>0`, `beats_placebo`, `alpha>0 and alpha_t>=2.0`, `block_wfo.positive_ratio>=0.5`) and Stage 2 (`stage1_passed`, `allow_oos`, `not not_tested`, `dsr>=0.95`, `block_wfo.positive_ratio>=5/8`, `holdout_summary` `net>0 and sharpe>=0.5`) gates, appends 1 ledger record, and returns `H002Report`.

- [ ] **Step 4: Run tests, lint, and type checks**

Run:
```powershell
.venv\Scripts\python.exe -m pytest tests/test_h002_validation.py -v --no-cov
.venv\Scripts\python.exe -m ruff check src/research/h002_validation.py tests/test_h002_validation.py
.venv\Scripts\python.exe -m mypy src/research/h002_validation.py --ignore-missing-imports
```
Expected: PASS (all tests green, ruff 0 errors, mypy 0 errors)

- [ ] **Step 5: Commit**

```bash
git add src/research/h002_validation.py tests/test_h002_validation.py
git commit -m "feat(research): add H-002 single-arm validator with rank-shuffled placebo and DSR gate"
```

---

### Task 5: IS-Guarded H-002 CLI Runner (`scripts/run_h002.py`) & Full Verification

**Files:**
- Create: `scripts/run_h002.py`
- Create: `tests/test_run_h002.py`

**Interfaces:**
- Consumes: Tasks 1–4 + `is_krx_common_stock_code` (`scripts.backfill_pit_flow`), `load_pit_records` (`scripts.run_edge_discovery`), `trading_days` (`scripts.compare_kmomentum_s003`), `build_liquidity_pit_universe` (`src.collector.pit_universe_db`), `scan_regimes`, `RegimePhase` (`src.regime.state_machine`).
- Produces: `OOS_CUTOFF = date(2024, 1, 1)`, `MIN_FLOW_COVERAGE = 0.98`, `compute_flow_coverage(...) -> float`, `main(argv: Sequence[str] | None = None) -> None`.

- [ ] **Step 1: Write the failing tests in `tests/test_run_h002.py`**

```python
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.run_h002 import OOS_CUTOFF, main


def _write_synthetic_h002_env(root: Path, *, with_flow_for_all: bool = True) -> dict[str, Path]:
    warmup, bt = 220, 420
    total = warmup + bt
    idx = pd.bdate_range("2016-01-04", periods=total)
    t = np.arange(total, dtype=float)
    rng = np.random.default_rng(77)

    etf_dir = root / "etf"
    etf_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {"open": 10_000.0, "high": 10_050.0, "low": 9_950.0, "close": np.round(10_000.0 * np.exp(0.0001 * t)), "volume": 2_000_000.0},
        index=idx,
    ).to_pickle(etf_dir / "130730.pkl")

    mkt = root / "102110.pkl"
    pd.DataFrame(
        {"open": 30_000.0, "high": 30_100.0, "low": 29_900.0, "close": np.round(30_000.0 * np.exp(0.0002 * t)), "volume": 2_000_000.0},
        index=idx,
    ).to_pickle(mkt)

    stock_dir = root / "stocks"
    flow_dir = root / "flows"
    stock_dir.mkdir(parents=True, exist_ok=True)
    flow_dir.mkdir(parents=True, exist_ok=True)
    pit_rows: list[dict[str, object]] = []
    codes = [f"0000{i}0" for i in range(1, 7)]
    for rank, code in enumerate(codes):
        closes = np.round(25_000.0 * np.exp((0.0012 - 0.0002 * rank) * t + np.cumsum(rng.normal(0.0, 0.002, total))))
        pd.DataFrame(
            {"open": closes, "high": closes * 1.005, "low": closes * 0.995, "close": closes, "volume": 1_000_000.0},
            index=idx,
        ).to_pickle(stock_dir / f"{code}.pkl")
        pit_rows.append(
            {
                "code": code,
                "available_date": "2016-03-30",
                "operating_income": 1_000_000_000.0,
                "debt_ratio": 50.0,
            }
        )
        if with_flow_for_all or rank < 4:
            net = np.full(total, float(20 - 3 * rank))
            pd.DataFrame({"foreign_net": net * 0.5, "inst_net": net * 0.5, "net_sum": net}, index=idx).to_pickle(
                flow_dir / f"{code}_{idx[0].strftime('%Y%m%d')}_{idx[-1].strftime('%Y%m%d')}.pkl"
            )

    pit_path = root / "pit.json"
    pit_path.write_text(json.dumps(pit_rows), encoding="utf-8")
    return {
        "etf": etf_dir,
        "stocks": stock_dir,
        "market": mkt,
        "pit": pit_path,
        "flow": flow_dir,
        "out": root / "report.md",
        "json": root / "report.json",
        "ledger": root / "ledger.jsonl",
        "start": idx[warmup].date().isoformat(),
        "end": idx[-1].date().isoformat(),
    }


def test_run_h002_blocks_oos_range_without_allow_oos(tmp_path: Path) -> None:
    paths = _write_synthetic_h002_env(tmp_path)
    with pytest.raises(SystemExit, match="OOS"):
        main(
            [
                "--etf-data", str(paths["etf"]),
                "--stock-data", str(paths["stocks"]),
                "--market-file", str(paths["market"]),
                "--pit-file", str(paths["pit"]),
                "--flow-cache", str(paths["flow"]),
                "--start", "2020-01-02",
                "--end", OOS_CUTOFF.isoformat(),
                "--out", str(paths["out"]),
                "--json-out", str(paths["json"]),
                "--ledger", str(paths["ledger"]),
            ]
        )
    assert not paths["ledger"].exists()


def test_run_h002_aborts_before_ledger_when_flow_coverage_below_threshold(tmp_path: Path) -> None:
    paths = _write_synthetic_h002_env(tmp_path, with_flow_for_all=False)
    with pytest.raises(SystemExit, match="coverage"):
        main(
            [
                "--etf-data", str(paths["etf"]),
                "--stock-data", str(paths["stocks"]),
                "--market-file", str(paths["market"]),
                "--pit-file", str(paths["pit"]),
                "--flow-cache", str(paths["flow"]),
                "--start", str(paths["start"]),
                "--end", str(paths["end"]),
                "--out", str(paths["out"]),
                "--json-out", str(paths["json"]),
                "--ledger", str(paths["ledger"]),
            ]
        )
    assert not paths["ledger"].exists()


def test_run_h002_end_to_end_is_writes_markdown_json_and_single_ledger_row(tmp_path: Path) -> None:
    paths = _write_synthetic_h002_env(tmp_path, with_flow_for_all=True)
    main(
        [
            "--etf-data", str(paths["etf"]),
            "--stock-data", str(paths["stocks"]),
            "--market-file", str(paths["market"]),
            "--pit-file", str(paths["pit"]),
            "--flow-cache", str(paths["flow"]),
            "--start", str(paths["start"]),
            "--end", str(paths["end"]),
            "--out", str(paths["out"]),
            "--json-out", str(paths["json"]),
            "--ledger", str(paths["ledger"]),
        ]
    )
    payload = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert payload["hypothesis_id"] == "H-002"
    assert payload["executor_mode"] == "paper_only"
    assert payload["flow_coverage"] >= 0.98
    assert len(paths["ledger"].read_text(encoding="utf-8").splitlines()) == 1
    assert paths["out"].exists()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_run_h002.py -v --no-cov`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.run_h002'`

- [ ] **Step 3: Implement `scripts/run_h002.py`**
  - Enforce `OOS_CUTOFF = date(2024, 1, 1)` immediately on parsed `--start`/`--end` (`raise SystemExit("OOS evaluation blocked without --allow-oos")`).
  - Load `130730.pkl` from `--etf-data`, common stocks (`is_krx_common_stock_code`) from `--stock-data`, and `102110.pkl` via `--market-file`.
  - Filter trading days `start <= d <= end` and build `stock_universe` via `build_liquidity_pit_universe(..., top_n=100, min_adtv20=10_000_000_000.0)` intersected with `filter_pit_fundamentals(..., max_debt_ratio=200.0, require_known=True)`.
  - Load causal flow slices (`load_flow_cache_slice(code, start - timedelta(days=45), end, cache_dir=...)`) for all PIT universe members, compute `compute_flow_coverage`, and raise `SystemExit(f"flow coverage {cov:.4f} below {MIN_FLOW_COVERAGE:.2f}")` before building `score_panel` or calling `evaluate_h002`.
  - Build `score_panel = panel_h002_flow_persistence(stock_prices, days, flows, window=20, min_adtv_krw=10_000_000_000.0, flow_unit_scale=1_000_000.0, require_positive_sum=True)`, build `regime_exposure` (`0.0 if BEARISH else 1.0`), call `evaluate_h002`, and write Markdown, JSON, and 1-line stdout summary.

- [ ] **Step 4: Run targeted tests, full test suite, ruff, mypy, and protected-file checks**

Run:
```powershell
.venv\Scripts\python.exe -m pytest tests/test_h002_primitives.py tests/test_backfill_pit_flow.py tests/test_h002_validation.py tests/test_run_h002.py tests/test_hybrid_portfolio.py tests/test_investor_flow_and_pit.py tests/test_factor_library.py -v --no-cov
.venv\Scripts\python.exe -m ruff check src/collector/investor_flow.py src/rule_engine/alpha_candidates.py src/rule_engine/factor_library.py src/backtest/hybrid_portfolio.py src/research/h002_validation.py scripts/backfill_pit_flow.py scripts/run_h002.py tests/test_h002_primitives.py tests/test_backfill_pit_flow.py tests/test_h002_validation.py tests/test_run_h002.py tests/test_hybrid_portfolio.py
.venv\Scripts\python.exe -m mypy src/collector/investor_flow.py src/rule_engine/alpha_candidates.py src/rule_engine/factor_library.py src/backtest/hybrid_portfolio.py src/research/h002_validation.py --ignore-missing-imports
.venv\Scripts\python.exe -m pytest tests/ -x -q --no-cov
git diff --stat trading_engine/ src/main.py src/core/settings.py docker-compose.yml Dockerfile .env.example pyproject.toml .opencode/opencode.json .github/workflows/ci.yml
```
Expected: All targeted and root tests pass, ruff clean, mypy 0 errors, 0-line diff on `trading_engine/` and protected files.

- [ ] **Step 5: Commit**

```bash
git add scripts/run_h002.py tests/test_run_h002.py
git commit -m "feat(scripts): add IS-guarded H-002 flow+PIT validation CLI"
```

---

## Execution Sequence After Implementation Tests Pass (Research Runbook)

1. **Dry-run IS flow inventory:** `.venv\Scripts\python.exe -m scripts.backfill_pit_flow --stock-data data/shared_cache/krx_stocks_v3 --pit-file data/exports/dart_pit_20261203.json --flow-cache data/flow_cache_oos --start 2016-04-01 --end 2023-12-31 --dry-run`
2. **Execute Step 0 IS backfill (`n_trials` unchanged):** run without `--dry-run`, generating `data/exports/flow_cache_h002_is_manifest.json`, then record its SHA-256 into `docs/research/h002-krx-flow-pit-prereg-20261205.md §9` before running any backtest.
3. **Execute Stage 1 IS 1-shot evaluation (`+1 trial`, `n_trials=22`):** `.venv\Scripts\python.exe -m scripts.run_h002 --etf-data data/shared_cache/krx_etf --stock-data data/shared_cache/krx_stocks_v3 --market-file data/shared_cache/krx_etf/102110.pkl --pit-file data/exports/dart_pit_20261203.json --flow-cache data/flow_cache_oos --start 2016-04-01 --end 2023-12-31 --out docs/research/h002-is-20261205.md --json-out docs/research/h002-is-20261205.json`
4. **Gate decision:**
   - If `stage1_passed == False`: **STOP immediately** (do NOT inspect `2024~2026` holdout), update `docs/research/h002-krx-flow-pit-prereg-20261205.md §10` and `docs/research/hypothesis-registry.md` to `closed`.
   - Only if `stage1_passed == True`: complete Step 0 OOS backfill (`2016-04-01 ~ 2026-12-02`) and run frozen Stage 2 1-shot evaluation (`--allow-oos`, `+1 trial`, `n_trials=23`).
