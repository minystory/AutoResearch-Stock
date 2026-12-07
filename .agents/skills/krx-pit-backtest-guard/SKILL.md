---
name: krx-pit-backtest-guard
description: Audit, implement, and verify Point-in-Time (PIT) integrity, causal backtest execution, KRX microstructure guards, and OOS/ledger governance in AutoResearchStock. Use when writing or reviewing backtest engines, signal panels, DART PIT collectors, validation harnesses, CLI runners (run_h00*.py), or debugging pandas 3.x pickle/lookahead/OOS issues.
---

# KRX PIT & Backtest Integrity Guard

Enforce zero-lookahead causality, KRX microstructure fidelity, PIT financial/equity correctness, and OOS/ledger governance on every backtest, panel builder, or validation script in AutoResearchStock.

## 1. Runtime Environment Gate (Pandas 3.x Pickles)

- **ALWAYS execute Python, pytest, ruff, and mypy via `.venv\Scripts\python.exe`.**
- Price and flow caches under `data/shared_cache/` (`*.pkl`) are serialized with **pandas 3.x**. System/global Python (pandas 2.3.x) fails with `NotImplementedError` on `pd.read_pickle`.
- Normalize every loaded frame index with `normalize_datetime_frame_index` (`src/collector/investor_flow.py`) to tz-naive midnight `DatetimeIndex` before slicing or joining.

## 2. Causal Integrity Checklist (Zero Lookahead)

Verify all four invariants in code and synthetic unit tests before running on real data:

1. **Strict `<= end` Loading**: Slice every pickle/CSV frame at load time (`norm.loc[norm.index <= pd.Timestamp(end)]` — see `_load_causal_pickle_frame` in `scripts/run_h003.py`). Future bars beyond `end` must never enter memory.
2. **`D` Close Signal -> `D+1` Open Execution**: Compute signals, rankings, volatilities, and target weights using data `<= D` (close of signal day `D`). Execute buys/sells at `D+1` **open** (never `D` close, never `D+1` close).
3. **Zero Future Forward-Fill / Zero Backward-Fill**: Never call `.bfill()` or `.fillna(method="bfill")`. If aligning calendars with `.ffill()`, apply strictly **after** `<= D` causal truncation and never forward-fill across future dates or stale halted bars.
4. **Causal Risk & Cross-Sectional Estimators**:
   - Volatility (`std`, `ddof=1`), covariance (`cov`), momentum lookbacks, winsorization (`0.01–0.99`), and z-scoring must use strictly `<= D` history.
   - Unit-test causality explicitly: perturb prices on `D+1..D+N` (e.g., `10x` shock) and assert weights/signals on day `D` are **bit-for-bit identical**.

## 3. PIT Equity, DART & KRX Microstructure Pitfalls

See [references/krx-pit-engineering-pitfalls.md](references/krx-pit-engineering-pitfalls.md) for concrete failure modes and code anchors. Check every item that applies:

- **Split-Safe Unadjusted PIT MCap**: Compute `PIT_MCap = unadjusted_raw_close * dart_pit_common_shares`. **NEVER** multiply PIT share counts by split-adjusted close prices (causes massive phantom MCap distortion pre-split).
- **DART `_is_common_stock_se` & `rcept_dt` Gating**: Filter DART share rows with `_is_common_stock_se` (`src/collector/dart_qmj_pit.py`) so preferred shares or "합계" rows do not double-count common stock. Gate all financial statements by filing acceptance date `rcept_dt <= D` and enforce filing freshness (`<= 65` trading days).
- **Halt & Limit-Up Handling (`src/backtest/kr_guard.py`)**:
  - For `D+1` open execution, check `is_open_limit_up(row_d1, close_d)` (NEVER `is_limit_up`, which reads `D+1` close and leaks intraday future info).
  - Skip halted/zero-volume/missing-open bars cleanly; carry `last_valid_close` for mark-to-market only, never execute at NaN or `<= 0`.
- **`130730` Cash Sweep & ETF Tax Parity**:
  - Sweep idle/defensive cash into `130730` (KOSEF Short-Term Money Market ETF) so defensive regimes are not penalized by 0% uninvested cash drag.
  - Apply `get_sell_tax_rate(year, is_etf=True) == 0.0` for all KRX ETFs (`069500`, `143850`, `152380`, `132030`, `138230`, `130730`, `102110`, `114800`) and yearly `SELL_TAX_BY_YEAR[year]` (`0.15%–0.30%`) for individual equities.
  - Preserve `target_w == 0.0` full-liquidation bypass on `no_trade_band` so exited positions are not stranded below the band.

## 4. OOS Seal, Ledger Governance & Code Quality Gates

1. **`--allow-oos` Fail-Closed Guard**: Any runner accepting `--end >= 2024-01-01` (`OOS_CUTOFF = date(2024, 1, 1)`) without `--allow-oos` MUST raise `SystemExit` before loading OOS caches or running backtests.
2. **Exact 1-Row Ledger Append**: Append to `docs/research/experiment_ledger.jsonl` ONLY during official Stage 1/2 evaluations (using `append_experiment_ledger`). All unit/integration tests MUST pass `tmp_path / "ledger.jsonl"` and NEVER touch the real ledger.
3. **Protected-File Diff == 0**: Never modify `src/main.py`, `src/core/settings.py`, `docker-compose.yml`, `Dockerfile`, `.env.example`, `pyproject.toml`, `.opencode/opencode.json`, or `.github/workflows/ci.yml` (verify with `git status --short` / `git diff --name-only`).
4. **P0 Code Quality & `P0-6` Baseline Disclosure**:
   - `from __future__ import annotations`, line length `<= 100`, Korean docstrings/comments (`P0-7`), zero `# type: ignore` (`P0-1`), zero `print()` (`structlog` only), zero bare `except:` (`P0-2`), zero `.env`/secret access (`P0-A`).
   - **`P0-6` Mandatory Disclosure**: Run `pytest`, `ruff check`, and `mypy` via `.venv\Scripts\python.exe`. Report **all** discovered errors — including any pre-existing mypy/ruff baseline issues outside your changed files — transparently in your final report without hiding or suppressing them.

## References

- [references/krx-pit-engineering-pitfalls.md](references/krx-pit-engineering-pitfalls.md) — Detailed PIT MCap, DART `_is_common_stock_se`, `is_open_limit_up`, and `130730` cash-sweep engineering rules.
- [references/backtest-audit-commands.md](references/backtest-audit-commands.md) — Copy-paste `.venv\Scripts\python.exe` commands for pytest, ruff, mypy, protected-file diff, and synthetic causal-leakage audits.
