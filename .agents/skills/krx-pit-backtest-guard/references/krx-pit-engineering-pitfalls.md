# KRX PIT & Backtest Engineering Pitfalls

Concrete failure modes previously encountered or guarded against in AutoResearchStock, with exact source-code anchors.

## 1. Pandas 3.x Pickle Compatibility

- **Symptom**: `NotImplementedError` or `AttributeError` when calling `pd.read_pickle("data/shared_cache/...")` from global Python (pandas 2.3.x).
- **Fix**: Always invoke `.venv\Scripts\python.exe` (pandas 3.x). Never re-save shared cache pickles with global Python.
- **Timestamp Alignment**: Always pass loaded DataFrames through `normalize_datetime_frame_index` (`src/collector/investor_flow.py`) so `DatetimeIndex` is tz-naive midnight and sorted ascending before `loc[index <= pd.Timestamp(end)]`.

## 2. Split-Adjusted Price x PIT Shares = Phantom MCap

- **Bug**: Multiplying DART PIT issued share count (`istc_totqy` as of filing date `D`) by split-adjusted historical close (`adjusted_close(D)`) divides market cap by the future split factor (e.g., Samsung Electronics 50:1 split in 2018 shrinks 2016–2017 MCap by 50x, ejecting mega-caps from Top-150).
- **Rule**: `PIT_MCap(D) = unadjusted_raw_close(D) * dart_pit_common_shares(rcept_dt <= D)`.
- **Reference**: `src/collector/dart_qmj_pit.py` (`compute_pit_mcap_universe`, `load_share_count_records`).

## 3. DART Share-Count Double Counting (`_is_common_stock_se`)

- **Bug**: DART `stockTotqySttus` returns multiple rows per filing (`보통주`, `우선주`, `합계`, `비고`). Summing all rows or picking the first row inflates share counts or captures preferred stock.
- **Rule**: Filter strictly with `_is_common_stock_se` (`src/collector/dart_qmj_pit.py`) to isolate common shares (`보통주`).
- **Filing Timestamp (`rcept_dt`)**: Never key financial data by fiscal period end (`bsns_year` / `reprt_code` quarter end). Always use `rcept_dt` (actual DART public acceptance date) with `rcept_dt <= D` and freshness check (`DEFAULT_FRESHNESS_TRADING_DAYS = 65` trading days).

## 4. Limit-Up Lookahead (`is_open_limit_up` vs `is_limit_up`)

- **Bug**: Using `is_limit_up(row_d1, close_d)` checks `row_d1["close"] / close_d - 1 >= 0.299`, which uses `D+1` **close** to decide whether a `D+1` **open** buy order fills — classic intraday lookahead.
- **Rule**: Use `is_open_limit_up(row_d1, close_d)` (`src/backtest/kr_guard.py`) on `D+1` open execution paths (`limit_up_mode = "open"`).
- **Halted / Missing Bars**: If `open <= 0`, `close <= 0`, or NaN on `D+1`, skip execution cleanly (increment `skipped_halted` diagnostic) and mark-to-market using `last_valid_close` without fabricating fills.

## 5. `130730` Cash Sweep & `no_trade_band` Liquidation Trap

- **Cash Sweep Parity**: Defensive/vol-targeted strategies park `1.0 - sum(risk_weights)` in `130730` (KOSEF Short-Term Money Market ETF). Leaving defensive allocation in 0% uninvested cash understates defensive Sharpe by ~2–3%/yr during 2022–2024 high-rate regimes.
- **ETF Sell Tax**: Always pass `tax_rate_sell=0.0` (or `get_sell_tax_rate(year, is_etf=True)`) for ETF sleeves; never apply stock `SELL_TAX_BY_YEAR` (`0.15%–0.30%`) to ETFs.
- **No-Trade Band Full-Exit Bypass**: When `no_trade_band = 0.08` and a position's `target_w` drops from `0.06` to `0.0` (trend turned negative), naive `abs(target_w - current_w) < band` would **fail to liquidate** the losing asset. Always bypass `no_trade_band` when `target_w == 0.0` (and when entering from `current_w == 0.0` if required by spec).

## 6. OOS Leakage & Multi-Trial Contamination

- **Fail-Closed Cutoff**: Hard-code `OOS_CUTOFF = date(2024, 1, 1)` in every validation CLI (`scripts/run_h00*.py`). If `end >= OOS_CUTOFF and not args.allow_oos`, immediately `raise SystemExit(...)` before reading any OOS pickle directory.
- **Warmup Integrity Check**: Before running a backtest, validate that every required ticker has at least `max(lookbacks) + 1` finite positive warmup bars `<= start` and zero missing/non-positive bars inside `[start, end]` (`validate_etf_integrity` in `scripts/run_h003.py`).
- **Ledger Isolation in Tests**: Unit and integration tests must ALWAYS pass a `tmp_path` ledger path. Never allow `pytest` to append synthetic runs to `docs/research/experiment_ledger.jsonl`, because every row permanently inflates global `n_trials` and raises the `DSR >= 0.95` hurdle for all future research.
