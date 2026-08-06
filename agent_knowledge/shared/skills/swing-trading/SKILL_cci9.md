# Swing Trading Skill

## Skill Metadata

- Name: swing-trading
- Version: 1.0.0
- Domain: Korean Equity Swing Trading
- Strategy Type: Long-only Trend Following / Pullback / Breakout
- Primary Timeframe: Daily
- Secondary Timeframe: 4H or 1H
- Primary Indicator: CCI(9)
- Risk Model: ATR + Swing Low + Fixed Fractional Risk
- Execution Style: Rule-based Signal + ML Confirmation
- Target Market: KOSPI / KOSDAQ
- Base Currency: KRW

---

# 1. Purpose

This skill defines a systematic swing-trading strategy for Korean equities.

The strategy must:

1. Determine whether the overall market is suitable for swing trading.
2. Select relatively strong stocks.
3. Identify valid bullish trend structures.
4. Detect pullback, breakout, and breakout-retest setups.
5. Use CCI(9) primarily as an entry-timing indicator.
6. Calculate stop-loss levels based on market structure and ATR.
7. Calculate position size based on account risk.
8. Manage partial profit-taking and trailing exits.
9. Pass qualified technical setups to an ML confirmation layer.
10. Produce explainable trade signals.

The strategy must not blindly buy based on a single indicator.

---

# 2. Core Trading Philosophy

The strategy follows:

> Strong Market → Strong Stock → Valid Trend → Valid Setup → Timing Confirmation → Risk-Controlled Entry

The system must prioritize:

```text
Market Regime
    ↓
Universe Selection
    ↓
Trend Validation
    ↓
Setup Detection
    ↓
CCI(9) Timing
    ↓
ML Confirmation
    ↓
Risk Calculation
    ↓
Order Execution

The ML model must not independently generate arbitrary buy signals.

The technical strategy defines:

"Is this a valid trading setup?"

The ML model defines:

"How likely is this setup to succeed?"



# 3. System Architecture
Market Data
    ↓
Feature Engineering
    ↓
RiskAppetiteDetector
    ↓
MarketRegimeAnalyzer
    ↓
UniverseManager
    ↓
SwingTradingSkill
    │
    ├── TrendAnalyzer
    ├── RelativeStrengthAnalyzer
    ├── PullbackDetector
    ├── BreakoutDetector
    ├── RetestDetector
    ├── CCI9SignalGenerator
    ├── RiskManager
    ├── PositionSizer
    └── ExitManager
    ↓
ML Signal Filter
    ↓
Portfolio Risk Manager
    ↓
Trader / Broker Adapter



# 4. Market Regime

## 4.1 Objective

Do not apply the same strategy in every market environment.

The system must classify the market into:

BULL
NEUTRAL
BEAR


## 4.2 Market Inputs

Recommended inputs:

KOSPI index
KOSDAQ index
Market breadth
Advance / Decline ratio
20-day moving average
60-day moving average
120-day moving average
Market volatility
Market trading value
Relative strength of leading sectors
RiskAppetiteDetector score


## 4.3 Market Score

Calculate:

market_score =
    trend_score      * 0.35
  + breadth_score    * 0.20
  + momentum_score   * 0.20
  + volatility_score * 0.15
  + liquidity_score  * 0.10

All component scores must be normalized to:

0.0 ~ 1.0



## 4.4 Regime Classification
if market_score >= 0.65:
    regime = BULL

elif market_score >= 0.40:
    regime = NEUTRAL

else:
    regime = BEAR
	
	
## 4.5 Trading Policy
BULL
New entries: ALLOWED
Position size: 100% of normal risk
Setup threshold: Standard
NEUTRAL
New entries: RESTRICTED
Position size: 50% ~ 75% of normal risk
Setup threshold: Higher
BEAR
New entries: DISABLED by default
Existing positions: Manage exits only

The system may override this policy only if explicitly configured.

# 5. Universe Selection

The strategy must not scan every stock equally.

Only stocks meeting minimum liquidity and quality requirements may enter the candidate universe.



## 5.1 Minimum Filters

Recommended:

average_daily_trading_value_20d >= configured_minimum

Exclude:

Trading suspension
Administrative issues
Management issues
Excessively illiquid stocks
Stocks with insufficient historical data
Stocks with abnormal price gaps unless breakout mode is active
5.2 Relative Strength

Calculate:

relative_strength =
    stock_return_period
  - market_return_period

Recommended periods:

20D
60D
120D

Example:

stock_return_20d = +12%
market_return_20d = +3%

relative_strength_20d = +9%



## 5.3 Universe Score
universe_score =
    relative_strength_score * 0.30
  + trend_strength_score    * 0.25
  + volume_quality_score    * 0.20
  + momentum_score           * 0.15
  + liquidity_score          * 0.10

Normalize to:

0.0 ~ 1.0

Default candidate threshold:

universe_score >= 0.65



# 6. Trend Analysis


## 6.1 Primary Bullish Trend

Default bullish trend:

close > EMA20
EMA20 > EMA50
EMA50 > EMA200

This is the strongest trend classification.


##6.2 Intermediate Bullish Trend

For younger or rapidly emerging stocks:

close > EMA20
EMA20 > EMA50

may be accepted if:

relative_strength_score >= configured_threshold


## 6.3 Trend Structure

A valid bullish structure should preferably contain:

Higher High
Higher Low

The system should identify:

Recent swing high
Recent swing low
Previous swing high
Previous swing low

A bullish structure is:

recent_high > previous_high
AND
recent_low > previous_low



# 7. Setup Types

The skill supports three primary setup types.

PULLBACK
BREAKOUT
BREAKOUT_RETEST

Each setup must be independently detected.



# 8. Pullback Setup


## 8.1 Purpose

The pullback setup enters a strong bullish trend after a controlled correction.


## 8.2 Required Conditions
trend_is_bullish = true

Price must have recently experienced:

prior_uptrend
AND
controlled_pullback

The pullback should preferably show:

declining_volume


## 8.3 Preferred Support Areas

The pullback may approach:

EMA20
EMA50
previous_breakout_level
recent_swing_support


## 8.4 Pullback Quality

Good pullback:

price rising
    ↓
controlled correction
    ↓
volume decreases
    ↓
support holds
    ↓
momentum turns upward

Bad pullback:

price rising
    ↓
large bearish candles
    ↓
volume increases
    ↓
support breaks

The second pattern must not be classified as a valid pullback.



# 9. Breakout Setup


## 9.1 Breakout Definition

A breakout occurs when:

close > recent_resistance

with confirmation.


## 9.2 Required Confirmation

Recommended:

volume_ratio >= 1.5

where:

volume_ratio =
    current_volume
    / average_volume_20d

The exact threshold must be configurable.


## 9.3 Overextension Filter

Do not chase excessively extended breakouts.

Reject or downgrade the signal when:

distance_from_ema20 > configured_max_distance

Example:

close > EMA20 * 1.10

may be considered overextended.



# 10. Breakout Retest Setup

This is the preferred high-quality setup.

Sequence:

Resistance
    ↓
Breakout
    ↓
Retest
    ↓
Support Confirmation
    ↓
CCI(9) Reversal
    ↓
Entry

Required conditions:

previous_resistance_broken = true
AND
price_returns_near_breakout_level = true
AND
breakout_level_holds = true
AND
CCI9_turns_up = true

This setup should generally receive a higher setup quality score than a raw breakout.



# 11. CCI(9) Strategy

CCI(9) is used as a timing indicator.

It must not be used as a standalone buy signal.


## 11.1 CCI Role
Trend Direction → EMA Structure
Stock Strength  → Relative Strength
Entry Timing    → CCI(9)
Confirmation     → Volume / Price Action


## 11.2 CCI Reversal

A bullish CCI reversal is:

CCI9[t-1] < CCI9[t-2]
AND
CCI9[t] > CCI9[t-1]

Additional confirmation:

close[t] > close[t-1]

may be required.



## 11.3 Pullback CCI Zone

Preferred pullback zone:

CCI9 between -100 and +55

This range must be configurable.

The system should not require CCI to reach -100.

Strong stocks may reverse from:

CCI9 = +20

or:

CCI9 = +40

during shallow pullbacks.



## 11.4 CCI Extreme Reversal

Potential high-quality signal:

CCI9 previously < -100
AND
CCI9 crosses upward

This must still require:

bullish trend
AND
support

Otherwise it is not a valid swing entry.

# 12. Entry Score

The final technical score should be:

entry_score =
    trend_score           * 0.30
  + cci_score             * 0.25
  + relative_strength     * 0.20
  + volume_confirmation   * 0.15
  + market_regime_score   * 0.10

All scores:

0.0 ~ 1.0


## 12.1 Signal Threshold

Default:

entry_score >= 0.70

Then:

0.70+ → Candidate Entry
0.55~0.70 → Watchlist
<0.55 → No Trade

Thresholds must be configurable.

# 13. ML Confirmation Layer

The ML model must operate after technical setup detection.

Pipeline:

Technical Setup
    ↓
Entry Score
    ↓
ML Prediction
    ↓
Final Decision


## 13.1 ML Input

Recommended features:

entry_score
setup_type
market_regime
relative_strength
CCI9
CCI9_slope
EMA20_distance
EMA50_distance
volume_ratio
ATR14
ADX
RSI
recent_return_5d
recent_return_20d
gap_size
sector_strength


## 13.2 ML Output

Example:

success_probability = 0.72

The ML model should predict a clearly defined target.

Example:

target =
    future_return_4h > +1%

or:

future_return_5d > configured_threshold

The target must be consistent with the selected trading timeframe.

## 13.3 ML Decision

Example:

if technical_score >= 0.70
AND ml_probability >= 0.60:
    APPROVE

elif technical_score >= 0.70
AND ml_probability >= 0.50:
    REDUCE_SIZE

else:
    REJECT

The ML model must not override hard risk rules.



# 14. Stop Loss

Stop-loss must be based on structure and volatility.



## 14.1 Swing Low

For long positions:

swing_low =
most_recent_valid_swing_low


## 14.2 ATR

Use:

ATR14

Recommended volatility distance:

ATR14 * 1.5

The multiplier must be configurable.


## 14.3 Stop Calculation
structural_stop =
    swing_low - buffer

atr_stop =
    entry_price - ATR14 * atr_multiplier

The final stop must avoid being too close to normal market noise.

Recommended:

stop_distance =
max(
    entry_price - structural_stop,
    ATR14 * atr_multiplier
)

The final stop price:

stop_price =
    entry_price - stop_distance
# 15. Position Sizing

Use fixed fractional risk.


## 15.1 Risk Per Trade

Default:

risk_per_trade = 1.0%

This must be configurable.


## 15.2 Risk Amount
risk_amount =
account_equity * risk_per_trade


## 15.3 Position Size
risk_per_share =
entry_price - stop_price
quantity =
risk_amount / risk_per_share

For Korean stocks:

quantity = floor(quantity)

The system must also respect:

Available cash
Maximum position size
Maximum portfolio exposure
Minimum order quantity
Market-specific order rules



# 16. Portfolio Risk Limits

The strategy must not open unlimited simultaneous positions.

Recommended configuration:

max_positions = 5 ~ 10

The system must support:

max_total_exposure
max_sector_exposure
max_single_position_exposure
max_correlated_exposure


## 16.1 Correlation Control

Avoid concentrating the portfolio in highly correlated stocks.

Example:

5 positions
    ↓
4 positions from same sector

should be penalized or rejected depending on configuration.



# 17. Entry Execution

The system should support:

MARKET
LIMIT
SPLIT_ENTRY


## 17.1 Recommended Split Entry

Default:

Initial Entry: 50%
Confirmation Entry: 50%

For high-volatility stocks:

Initial Entry: 30%
Confirmation Entry: 30%
Breakout Confirmation: 40%

Do not automatically average down on losing positions.

Additional entries should normally occur only when:

position_is_profitable
OR
setup_strength_improves


# 18. Exit Strategy

The strategy supports:

STOP_LOSS
PARTIAL_TAKE_PROFIT
TRAILING_STOP
TREND_EXIT
TIME_EXIT


## 18.1 R-Multiple
R =
entry_price - stop_price

For a long position:

profit_multiple =
(current_price - entry_price) / R


## 18.2 Partial Take Profit

Default:

+1.5R → sell 25%
+2.5R → sell 25%

Remaining position:

trend-following mode


## 18.3 Trend Exit

Possible conditions:

close < EMA20

or:

recent_swing_low_break

or:

CCI9 < -100

The exact exit policy should depend on the setup type.



# 19. Trailing Stop

Recommended trailing logic:

highest_close_since_entry

Track:

highest_close

Then:

trailing_stop =
highest_close - ATR14 * trailing_atr_multiplier

The trailing stop must never move downward.

new_stop =
max(
    previous_stop,
    calculated_trailing_stop
)


# 20. Time-Based Exit

A position should be reviewed when:

days_since_entry >= max_holding_days

If the position has:

low_profit
AND
weak_momentum

then exit may be considered.

Example:

holding_days >= 15
AND
profit < 0.5R
AND
CCI9 < 0

→ consider time exit.



# 21. Signal Object

The skill must produce an explainable signal.

Example:

{
  "symbol": "005930",
  "action": "BUY",
  "setup_type": "PULLBACK",
  "market_regime": "BULL",
  "entry_price": 70000,
  "stop_price": 66500,
  "risk_per_share": 3500,
  "entry_score": 0.78,
  "ml_probability": 0.68,
  "position_size": 28,
  "confidence": 0.74,
  "reasons": [
    "Bullish market regime",
    "Relative strength in top 20%",
    "EMA20 > EMA50",
    "CCI9 bullish reversal",
    "Pullback volume contraction",
    "Price holding EMA20 support"
  ],
  "warnings": []
}


# 22. No-Trade Conditions

The system must reject a trade when:

market_regime == BEAR

unless explicitly overridden.

Also reject when:

universe_score < minimum

or:

trend_is_bullish == false

or:

risk_reward_ratio < minimum

or:

stop_distance > maximum_allowed_risk

or:

position_limit_reached

or:

liquidity_insufficient

or:

data_quality_invalid


# 23. Required Logging

Every signal must be logged.

Required fields:

timestamp
symbol
market_regime
setup_type
entry_score
ml_probability
entry_price
stop_price
position_size
risk_amount
signal_reasons
rejection_reasons

For rejected signals, the system must record:

why_signal_was_rejected

This is mandatory for future research.



# 24. Backtesting Requirements

The strategy must support:

walk-forward validation

Do not rely only on random train/test splits for time-series data.

Recommended:

Training Period
    ↓
Validation Period
    ↓
Test Period
    ↓
Walk Forward

Avoid:

future_data leakage


## 24.1 Required Backtest Metrics
total_return
annualized_return
max_drawdown
sharpe_ratio
sortino_ratio
win_rate
profit_factor
average_win
average_loss
expectancy
average_holding_period
number_of_trades

Also report:

performance_by_market_regime
performance_by_setup_type
performance_by_sector
performance_by_year


# 25. Parameter Optimization

Do not optimize every parameter simultaneously.

Use staged optimization.

Stage 1
CCI parameters
Stage 2
Trend parameters
Stage 3
Stop-loss parameters
Stage 4
Exit parameters
Stage 5
ML threshold

Avoid excessive parameter combinations.

The goal is:

Robustness, not maximum historical profit.



# 26. Memory Agent Integration

The strategy should store historical trade experience.

The Memory Agent should record:

setup_type
market_regime
entry_score
ml_probability
entry_reason
exit_reason
profit_loss
holding_period
maximum_favorable_excursion
maximum_adverse_excursion

Example:

{
  "symbol": "005930",
  "setup_type": "BREAKOUT_RETEST",
  "market_regime": "BULL",
  "entry_score": 0.82,
  "ml_probability": 0.74,
  "result": "WIN",
  "r_multiple": 2.4,
  "lesson": "Retest setups performed better than immediate breakouts during low-volatility bull regimes."
}

The Memory Agent must not directly alter strategy parameters without a controlled research process.

# 27. Agent Behavior

When analyzing a potential trade, the agent must follow this sequence:

1. Check data quality
2. Check market regime
3. Check portfolio risk
4. Check universe eligibility
5. Analyze trend
6. Detect setup
7. Evaluate CCI9 timing
8. Evaluate volume
9. Calculate technical score
10. Request ML confirmation
11. Calculate stop-loss
12. Calculate position size
13. Check risk/reward
14. Generate signal
15. Log reasoning
28. Decision Priority

The priority order is:

Risk Management
    >
Market Regime
    >
Trend
    >
Setup Quality
    >
Entry Timing
    >
ML Confirmation
    >
Position Size

A high ML probability must never override:

invalid market conditions
invalid trend
excessive risk
poor liquidity



# 29. Default Configuration
swing_trading:
  enabled: true

  timeframes:
    primary: "1d"
    secondary: "4h"

  indicators:
    cci_period: 9
    ema_fast: 20
    ema_medium: 50
    ema_slow: 200
    atr_period: 14
    adx_period: 14
    rsi_period: 14
    volume_ma_period: 20

  market_regime:
    bull_threshold: 0.65
    neutral_threshold: 0.40

  universe:
    min_score: 0.65
    min_relative_strength: 0.60

  entry:
    min_score: 0.70
    cci_pullback_min: -100
    cci_pullback_max: 55
    breakout_volume_ratio: 1.5

  risk:
    risk_per_trade: 0.01
    atr_multiplier: 1.5
    max_position_exposure: 0.20
    max_positions: 10

  exit:
    partial_take_profit:
      first_r: 1.5
      first_percent: 0.25
      second_r: 2.5
      second_percent: 0.25

    trailing:
      enabled: true
      atr_multiplier: 2.0

  ml:
    enabled: true
    minimum_probability: 0.60



# 30. Final Principle

The strategy must follow:

Do not predict.
Detect.

Do not chase.
Wait for structure.

Do not risk the account.
Risk a fixed fraction.

Do not optimize for the past.
Optimize for robustness.

Do not let ML replace strategy.
Use ML to filter strategy setups.

The core strategy is:

Market Regime
    +
Relative Strength
    +
Bullish Trend
    +
Pullback / Breakout / Retest
    +
CCI(9) Reversal
    +
Volume Confirmation
    +
ML Probability Filter
    +
ATR-Based Risk Management
    =
Swing Trading Signal




### 구현 시 중요한 점

이 `SKILL.md`는 **전략 정의서**이고, 실제 코드에서는 다음 모듈을 별도로 분리하는 것이 좋습니다.

```text
skills/
└── swing-trading/
    ├── SKILL.md
    ├── config.yaml
    ├── indicators.py
    ├── regime.py
    ├── universe.py
    ├── setups.py
    ├── signals.py
    ├── risk.py
    ├── exits.py
    └── tests/

특히 주인님의 기존 시스템에서는 SwingTradingSkill이 Trader를 직접 호출하지 않고 TradeSignal만 생성하도록 만드는 것이 좋습니다. 그러면:

SwingTradingSkill
    ↓ TradeSignal
ML Filter
    ↓ ApprovedSignal
Risk Manager
    ↓ OrderRequest
Trader

구조가 되어 백테스트와 실거래 로직을 동일하게 유지할 수 있습니다.