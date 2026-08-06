# S-003 Live Deployment Readiness Checklist

**Strategy**: S-003 Deep Pullback Recovery
**Status**: VALIDATED CANDIDATE
**Last Updated**: 2026-07-21

---

## Signal Generation

- [ ] Entry signal reproducibility verified (same data → same signal)
- [ ] Signal timestamp: Day T close → Day T+1 open execution
- [ ] No look-ahead bias in signal generation
- [ ] FeatureEngine produces identical results in live vs backtest
- [ ] Market regime (Non-Bear) correctly computed from KOSPI benchmark

## Position Sizing

- [ ] Fixed 10 shares per entry (baseline)
- [ ] Maximum concurrent positions limit (suggested: 5)
- [ ] Total capital allocation per entry (suggested: max 20% of equity)
- [ ] Multiple same-day entries: FIFO or weight-based allocation

## Multi-Symbol Execution

- [ ] Capital pool shared across all 5 symbols (single PortfolioManager)
- [ ] Cash check before each entry (InsufficientCashError handling)
- [ ] Concurrent entries: priority by signal strength or entry order
- [ ] Position tracking per symbol: entry date, entry price, hold expiry date

## Market Calendar

- [ ] KRX trading calendar for holidays/suspensions
- [ ] Skip signal generation on non-trading days
- [ ] Handle partial trading days (year-end, special sessions)
- [ ] Weekend gap handling for Monday open

## Data Quality

- [ ] OHLCV validation before signal generation (10-check validator)
- [ ] Handle missing data (NaN → skip signal)
- [ ] Handle stale data (last price age check)
- [ ] Handle price spikes/errors (circuit breaker check)

## Delisted/Inactive Symbols

- [ ] Symbol universe refresh schedule (monthly recommended)
- [ ] Detect delisted symbols → remove from universe
- [ ] Detect trading suspension → skip signals
- [ ] Handle symbol code changes (e.g., stock splits, mergers)

## Order Execution

- [ ] Market order only (baseline)
- [ ] Next-day open execution timing
- [ ] Slippage monitoring: compare expected vs actual fill
- [ ] Partial fill handling: reject or accept partial
- [ ] Duplicate order prevention by order_id

## Risk Limits (per session)

- [ ] Max daily loss limit (suggested: 3% of equity)
- [ ] Max consecutive losses (suggested: stop after 5 consecutive)
- [ ] Max single position drawdown (20d hold, no SL — monitor)
- [ ] Emergency stop: manual override capability

## Monitoring

- [ ] Real-time P&L dashboard
- [ ] Per-trade log: entry/exit prices, fees, P&L, exit reason
- [ ] Equity curve tracking
- [ ] Alert on anomalies: negative cash, excessive fees, missing data
- [ ] Daily summary: trades executed, open positions, daily P&L

## Paper Trading Phase (Recommended Before Live)

- [ ] 30-day minimum paper trading with real market data
- [ ] Compare paper signals vs backtest expectations
- [ ] Verify fee/tax/slippage match CostModel
- [ ] Document all discrepancies for review
- [ ] Paper trading P&L within ±20% of backtest projection

## Go/No-Go Criteria

- [ ] OOS 2025 validated (+4.7% net, 3/5 symbols positive)
- [ ] Paper trading 30+ days completed without errors
- [ ] All signal logic frozen (no parameter changes during paper trading)
- [ ] Risk limits configured and tested
- [ ] Manual override mechanism tested
