# 07_PERFORMANCE_ANALYZER.md

# Performance Analyzer 구현 가이드

## 1. 문서 목적

`Performance Analyzer`는 백테스트 또는 실거래 결과를 분석하여 전략의 성과, 위험, 거래 품질을 측정한다.

Performance Analyzer의 역할은 다음과 같다.

```text
Backtest Result
      │
      ▼
Performance Analyzer
      │
      ├── Portfolio Performance
      ├── Risk Metrics
      ├── Trade Statistics
      ├── Exit Analysis
      ├── Regime Analysis
      ├── Drawdown Analysis
      └── Strategy Diagnostics
```

Performance Analyzer는 다음을 수행하지 않는다.

* 매매 신호 생성
* 포지션 결정
* 주문 생성
* 주문 체결
* 전략 파라미터 자동 최적화
* 수익률이 좋은 설정을 임의로 선택

분석기는 **결과를 측정하고 설명하는 역할만 담당한다.**

---

# 2. 핵심 설계 원칙

## 2.1 성과 분석과 전략 로직을 분리한다

```text
Strategy
    ↓
Signal

Backtest Engine
    ↓
Trade / Portfolio Result

Performance Analyzer
    ↓
Analysis Report
```

Performance Analyzer가 전략 내부 로직을 참조해서는 안 된다.

잘못된 구조:

```python
analyzer.analyze_strategy_internal_state()
```

올바른 구조:

```python
result = backtest_engine.run()

report = analyzer.analyze(
    backtest_result=result
)
```

분석기는 결과 데이터만 입력으로 받는다.

---

## 2.2 모든 성과 지표는 동일한 기준을 사용한다

성과 계산에 사용되는 기준을 명확히 한다.

```text
Initial Capital
        │
        ▼
Portfolio Equity
        │
        ├── Realized P&L
        ├── Unrealized P&L
        ├── Fees
        ├── Taxes
        └── Slippage
```

성과 분석에서 다음을 혼동해서는 안 된다.

```text
Return
≠
Profit

Equity
≠
Cash

Gross P&L
≠
Net P&L
```

모든 최종 성과는 기본적으로 **실제 현금흐름과 포트폴리오 Equity를 기준**으로 계산한다.

---

## 2.3 성과 분석은 거래 수익률만으로 판단하지 않는다

최소한 다음 항목을 함께 분석한다.

```text
Return
Risk
Drawdown
Trade Quality
Capital Efficiency
Consistency
```

예를 들어:

```text
전략 A
수익률: +20%
MDD: -40%

전략 B
수익률: +15%
MDD: -8%
```

단순 수익률만 보면 전략 A가 우수하지만, 위험조정 성과는 전략 B가 더 우수할 수 있다.

---

# 3. 입력 데이터 계약

Performance Analyzer는 다음 입력을 받아야 한다.

```python
class BacktestResult:
    initial_capital: Decimal
    final_equity: Decimal

    equity_curve: list[EquityPoint]
    trades: list[TradeRecord]

    daily_returns: list[ReturnPoint]

    start_date: datetime
    end_date: datetime

    metadata: dict
```

---

## 3.1 EquityPoint

```python
@dataclass
class EquityPoint:
    timestamp: datetime

    cash: Decimal
    market_value: Decimal
    equity: Decimal

    realized_pnl: Decimal
    unrealized_pnl: Decimal

    exposure: Decimal
```

기본 관계:

```text
Equity
=
Cash
+
Market Value
```

---

## 3.2 TradeRecord

```python
@dataclass
class TradeRecord:
    trade_id: str
    symbol: str

    entry_time: datetime
    exit_time: datetime

    entry_price: Decimal
    exit_price: Decimal

    quantity: Decimal

    gross_pnl: Decimal
    net_pnl: Decimal

    fees: Decimal
    taxes: Decimal
    slippage: Decimal

    return_pct: Decimal

    exit_reason: str
```

추가 데이터가 존재하는 경우:

```python
@dataclass
class TradeRecord:
    ...
    max_favorable_excursion: Decimal
    max_adverse_excursion: Decimal

    holding_period: timedelta

    regime_at_entry: str
    signal_type: str
```

단, Performance Analyzer는 해당 필드가 없다고 해서 분석 전체가 실패해서는 안 된다.

---

# 4. 분석 결과 모델

분석 결과는 하나의 거대한 Dictionary로 반환하지 않는다.

잘못된 방식:

```python
{
    "return": ...,
    "sharpe": ...,
    "mdd": ...,
    "win_rate": ...
}
```

권장 방식:

```python
@dataclass
class PerformanceReport:
    summary: SummaryMetrics
    risk: RiskMetrics
    trades: TradeMetrics
    drawdown: DrawdownMetrics
    breakdown: BreakdownMetrics
    diagnostics: Diagnostics
```

---

# 5. Summary Metrics

## 5.1 기본 성과 지표

```python
@dataclass
class SummaryMetrics:
    initial_capital: Decimal
    final_equity: Decimal

    total_return_pct: Decimal
    total_profit: Decimal

    annualized_return_pct: Decimal

    start_date: datetime
    end_date: datetime
    trading_days: int
```

---

## 5.2 Total Return

```text
Total Return
=
(Final Equity / Initial Capital - 1) × 100
```

단, 실제 시스템에서는 다음을 반드시 확인한다.

```text
Initial Capital
+
External Deposits
-
External Withdrawals
```

입출금이 존재하는 경우 단순히:

```text
Final Equity / Initial Capital
```

을 사용하면 안 된다.

---

# 6. Risk Metrics

```python
@dataclass
class RiskMetrics:
    volatility_pct: Decimal
    downside_deviation_pct: Decimal

    sharpe_ratio: Decimal
    sortino_ratio: Decimal

    max_drawdown_pct: Decimal
    max_drawdown_amount: Decimal

    calmar_ratio: Decimal
```

---

## 6.1 Volatility

일별 수익률 기준으로 계산한다.

```text
Volatility
=
StdDev(Daily Returns)
×
√Annualization Factor
```

한국 주식 일봉 기준:

```text
Annualization Factor = 252
```

다만 실제 거래일 수가 시장별로 다른 경우 설정값으로 관리한다.

---

## 6.2 Sharpe Ratio

```text
Sharpe
=
(Annualized Return - Risk Free Rate)
/
Annualized Volatility
```

기본 MVP에서는:

```text
Risk Free Rate = 0
```

으로 설정할 수 있다.

중요:

```text
Sharpe는 거래별 수익률이 아니라
Equity Curve의 시간순 수익률을 사용한다.
```

잘못된 방식:

```text
Sharpe = Mean(Trade Returns) / Std(Trade Returns)
```

권장 방식:

```text
Daily Equity Returns
        ↓
Mean / Std
        ↓
Annualized Sharpe
```

---

## 6.3 Sortino Ratio

하락 변동성만 위험으로 계산한다.

```text
Sortino
=
(Annualized Return - Target Return)
/
Downside Deviation
```

전략이 수익률은 높지만 하락 변동성이 큰 경우 Sharpe와 Sortino의 차이를 확인한다.

---

# 7. Drawdown Analysis

Drawdown은 Performance Analyzer의 핵심 기능이다.

```text
Equity Curve
     │
     ▼
Running Peak
     │
     ▼
Drawdown Curve
```

---

## 7.1 Drawdown 계산

```text
Peak(t)
=
max(Equity[0:t])
```

```text
Drawdown(t)
=
Equity(t) / Peak(t) - 1
```

---

## 7.2 Maximum Drawdown

```python
@dataclass
class DrawdownMetrics:
    max_drawdown_pct: Decimal
    max_drawdown_amount: Decimal

    peak_time: datetime
    trough_time: datetime

    recovery_time: datetime | None
    recovery_days: int | None
```

---

## 7.3 모든 Drawdown 구간 기록

최대 MDD 하나만 기록하지 않는다.

```python
@dataclass
class DrawdownPeriod:
    peak_time: datetime
    trough_time: datetime
    recovery_time: datetime | None

    peak_equity: Decimal
    trough_equity: Decimal

    drawdown_pct: Decimal
    duration_days: int
    recovery_days: int | None
```

예:

```text
Drawdown #1
Peak: 2023-03-10
Trough: 2023-04-02
Recovery: 2023-04-21
MDD: -8.2%

Drawdown #2
Peak: 2023-06-15
Trough: 2023-07-04
Recovery: 미회복
MDD: -11.4%
```

---

# 8. Trade Metrics

```python
@dataclass
class TradeMetrics:
    total_trades: int

    winning_trades: int
    losing_trades: int

    win_rate_pct: Decimal

    average_win: Decimal
    average_loss: Decimal

    largest_win: Decimal
    largest_loss: Decimal

    profit_factor: Decimal
    expectancy: Decimal

    average_holding_period: timedelta
```

---

## 8.1 Win Rate

```text
Win Rate
=
Winning Trades / Total Trades
```

단, 손익분기 거래를 어떻게 처리할지 명시한다.

권장:

```text
Net P&L > 0 → Win
Net P&L < 0 → Loss
Net P&L = 0 → Break-even
```

---

## 8.2 Profit Factor

```text
Profit Factor
=
Gross Profit / Absolute Gross Loss
```

예:

```text
Gross Profit = 1,500,000
Gross Loss = -1,000,000

Profit Factor = 1.5
```

---

## 8.3 Expectancy

거래당 기대값:

```text
Expectancy
=
(Win Rate × Average Win)
-
(Loss Rate × Average Loss)
```

여기서 `Average Loss`는 양수 절대값으로 계산한다.

예:

```text
Win Rate = 40%
Average Win = 5%

Loss Rate = 60%
Average Loss = 2%

Expectancy
=
0.4 × 5
-
0.6 × 2

= +0.8%
```

Expectancy는 전략의 핵심 진단 지표다.

---

# 9. Return Distribution

평균 수익률만 사용하지 않는다.

```python
@dataclass
class ReturnDistribution:
    mean: Decimal
    median: Decimal

    stddev: Decimal

    percentile_5: Decimal
    percentile_25: Decimal
    percentile_75: Decimal
    percentile_95: Decimal

    skewness: Decimal
    kurtosis: Decimal
```

특히 다음을 반드시 비교한다.

```text
Mean Return
vs
Median Return
```

예:

```text
Mean: +1.2%
Median: -0.4%
```

이 경우:

> 소수의 대박 거래가 전략의 평균 수익률을 끌어올리고 있을 가능성이 있다.

따라서 평균만 보고 전략을 판단하면 안 된다.

---

# 10. Exit Analysis

청산 사유별 성과를 분리한다.

```python
@dataclass
class ExitBreakdown:
    exit_reason: str

    count: int
    win_rate_pct: Decimal

    average_return_pct: Decimal
    total_pnl: Decimal

    average_holding_period: timedelta
```

예:

```text
Exit Reason        Count   Avg Return   Total P&L
-------------------------------------------------
STOP_LOSS           37      -2.00%       -500K
TAKE_PROFIT         25      +4.30%       +800K
TREND_EXHAUST       16      +0.20%        +50K
```

이 분석은 다음 질문에 답해야 한다.

```text
손실의 원인은 무엇인가?

1. 손절이 너무 빠른가?
2. 손절이 너무 늦은가?
3. 이익을 너무 빨리 청산하는가?
4. Trend Exhaust가 수익을 보호하는가?
5. 특정 청산 사유가 전체 수익을 훼손하는가?
```

---

# 11. Regime Analysis

전략이 시장 국면별로 어떻게 작동하는지 분석한다.

```python
@dataclass
class RegimePerformance:
    regime: str

    trade_count: int
    win_rate_pct: Decimal

    average_return_pct: Decimal
    median_return_pct: Decimal

    total_pnl: Decimal
    expectancy: Decimal

    max_drawdown_pct: Decimal
```

예:

```text
Regime       Trades   Win%   Avg Ret   Expectancy
--------------------------------------------------
BULLISH         40     52%    +0.8%       +0.3%
RANGE           35     48%    +0.2%       +0.1%
TRANSITION      18     39%    -0.4%       -0.6%
BEARISH         25     28%    -1.4%       -1.2%
```

중요한 원칙:

> Regime별 성과를 분석하되, 분석 결과를 자동으로 전략 규칙으로 변환하지 않는다.

예:

```text
BEARISH 성과가 나쁨
        ↓
자동으로 BEARISH 진입 금지
```

이렇게 하면 안 된다.

분석 결과는 다음 실험의 가설로만 사용한다.

```text
Analysis
    ↓
Hypothesis
    ↓
New Experiment
    ↓
Validation
```

---

# 12. Symbol Analysis

종목별 성과를 분석한다.

```python
@dataclass
class SymbolPerformance:
    symbol: str

    trade_count: int
    win_rate_pct: Decimal

    total_pnl: Decimal
    average_return_pct: Decimal

    profit_factor: Decimal
    expectancy: Decimal

    contribution_pct: Decimal
```

예:

```text
Symbol     Trades   P&L
-------------------------
000660        15    +628K
000270        12    +241K
068270        10    +107K
207940        10    -581K
373220         8    -509K
```

이 데이터는 다음을 분석하는 데 사용한다.

```text
특정 종목이 전략 성과를 지배하는가?
```

단, 특정 종목을 자동으로 제거하지 않는다.

---

# 13. Time Analysis

시간에 따른 성과를 분석한다.

분석 단위:

```text
Year
Quarter
Month
Weekday
Market Regime
```

예:

```python
@dataclass
class TimePerformance:
    period: str
    trade_count: int

    return_pct: Decimal
    total_pnl: Decimal

    win_rate_pct: Decimal
    max_drawdown_pct: Decimal
```

예:

```text
Year   Return   MDD
--------------------
2023   +2.86%  -4.2%
2024   -2.31%  -8.1%
```

이 분석을 통해 다음을 확인한다.

```text
전략의 edge가 특정 기간에만 존재하는가?
```

---

# 14. MFE / MAE 분석

TradeRecord가 MFE와 MAE를 제공하는 경우 분석한다.

```text
MFE
=
Maximum Favorable Excursion

MAE
=
Maximum Adverse Excursion
```

---

## 14.1 MFE / MAE 기본 분석

```python
@dataclass
class ExcursionMetrics:
    average_mfe_pct: Decimal
    median_mfe_pct: Decimal

    average_mae_pct: Decimal
    median_mae_pct: Decimal

    mfe_capture_pct: Decimal
```

---

## 14.2 MFE Capture

```text
MFE Capture
=
Realized Return / MFE
```

예:

```text
MFE = +10%
Realized Return = +6%

MFE Capture = 60%
```

단, 손실 거래의 MFE Capture는 별도로 해석한다.

```text
MFE = +5%
Final Return = -2%

```

이는 다음을 의미할 수 있다.

```text
진입은 성공했지만
수익 보호 또는 청산이 실패했을 가능성
```

---

# 15. Trade Lifecycle Analysis

거래의 시간 경과에 따른 상태를 분석한다.

```text
Entry
  │
  ├── Day 1
  ├── Day 3
  ├── Day 5
  ├── Day 10
  └── Exit
```

가능한 데이터:

```python
@dataclass
class TradeLifecycle:
    return_1d: Decimal | None
    return_3d: Decimal | None
    return_5d: Decimal | None
    return_10d: Decimal | None

    mfe_1d: Decimal | None
    mfe_3d: Decimal | None
    mfe_5d: Decimal | None

    mae_1d: Decimal | None
    mae_3d: Decimal | None
    mae_5d: Decimal | None
```

목적:

```text
손실 거래는 언제 실패하는가?
수익 거래는 언제 수익이 발생하는가?
```

중요:

> 사후 분석용 데이터와 실시간 전략 입력 데이터를 구분해야 한다.

`return_10d`는 과거 거래를 분석하는 데 사용할 수 있지만, 진입 시점 전략의 feature로 사용하면 안 된다.

---

# 16. Strategy Diagnostics

Performance Analyzer는 단순한 성과표를 넘어 전략 진단을 제공한다.

```python
@dataclass
class Diagnostics:
    concentration_risk: ConcentrationRisk
    regime_dependency: RegimeDependency
    trade_quality: TradeQuality
    exit_quality: ExitQuality
```

---

## 16.1 Concentration Risk

전체 수익 중 상위 거래가 차지하는 비율:

```text
Top 1 Trade Contribution
Top 5 Trade Contribution
Top 10 Trade Contribution
```

예:

```text
Total Profit = +1,000K
Top 3 Trades = +900K
```

이 경우 전략의 수익이 소수 거래에 지나치게 의존한다.

---

## 16.2 Loss Concentration

손실도 분석한다.

```text
Top 5 Losses
```

특히 다음을 확인한다.

```text
전체 손실 중
특정 종목이 차지하는 비율
```

---

# 17. Robustness Analysis

Performance Analyzer는 단일 결과만 보여주지 않는다.

가능한 경우 다음을 비교한다.

```text
Baseline
        │
        ├── Cost Variation
        ├── Slippage Variation
        ├── Parameter Variation
        ├── Time Period
        └── Symbol Universe
```

예:

```text
Cost Model A: +0.8%
Cost Model B: +0.3%
Cost Model C: -0.4%
```

이 경우 전략은 거래비용에 민감하다.

---

# 18. Walk-Forward Analysis

Walk-forward 결과는 별도 분석한다.

```text
Training Period
        ↓
Validation Period
        ↓
Out-of-Sample Period
```

결과:

```python
@dataclass
class WalkForwardResult:
    period: str

    is_return_pct: Decimal
    oos_return_pct: Decimal

    is_sharpe: Decimal
    oos_sharpe: Decimal

    is_mdd_pct: Decimal
    oos_mdd_pct: Decimal
```

핵심 비교:

```text
In-Sample Performance
vs
Out-of-Sample Performance
```

---

# 19. Report Generation

최종 분석 결과는 다음 구조를 권장한다.

```text
Performance Report
│
├── Executive Summary
│
├── Portfolio Performance
│   ├── Return
│   ├── Equity
│   └── Profit
│
├── Risk
│   ├── Volatility
│   ├── Sharpe
│   ├── Sortino
│   └── Drawdown
│
├── Trade Statistics
│   ├── Win Rate
│   ├── Profit Factor
│   └── Expectancy
│
├── Exit Analysis
│
├── Regime Analysis
│
├── Symbol Analysis
│
├── Time Analysis
│
├── MFE / MAE Analysis
│
├── Robustness
│
└── Diagnostics
```

---

# 20. Executive Summary

Executive Summary는 다음 질문에 답해야 한다.

```text
1. 돈을 벌었는가?
2. 얼마나 벌었는가?
3. 얼마나 위험했는가?
4. 수익이 안정적인가?
5. 어떤 거래가 성과를 만들었는가?
6. 어떤 조건에서 전략이 실패했는가?
```

예:

```text
Strategy Performance Summary
============================

Total Return:       +8.4%
Net Profit:         +840,000 KRW
Sharpe Ratio:       1.21
Max Drawdown:       -6.3%

Total Trades:       142
Win Rate:           48.6%
Profit Factor:      1.42
Expectancy:         +0.31%

Best Regime:        RANGE
Worst Regime:       BEARISH

Best Symbol:        000660
Worst Symbol:       373220
```

---

# 21. Analyzer API

권장 API:

```python
class PerformanceAnalyzer:

    def analyze(
        self,
        result: BacktestResult
    ) -> PerformanceReport:
        ...
```

세부 분석기는 분리한다.

```python
class ReturnAnalyzer:
    ...

class RiskAnalyzer:
    ...

class TradeAnalyzer:
    ...

class DrawdownAnalyzer:
    ...

class RegimeAnalyzer:
    ...

class ExcursionAnalyzer:
    ...
```

통합:

```python
class PerformanceAnalyzer:

    def __init__(self):
        self.return_analyzer = ReturnAnalyzer()
        self.risk_analyzer = RiskAnalyzer()
        self.trade_analyzer = TradeAnalyzer()
        self.drawdown_analyzer = DrawdownAnalyzer()
        self.regime_analyzer = RegimeAnalyzer()
        self.excursion_analyzer = ExcursionAnalyzer()

    def analyze(self, result):
        return PerformanceReport(
            summary=self.return_analyzer.analyze(result),
            risk=self.risk_analyzer.analyze(result),
            trades=self.trade_analyzer.analyze(result),
            drawdown=self.drawdown_analyzer.analyze(result),
            breakdown=self.regime_analyzer.analyze(result),
            diagnostics=self.excursion_analyzer.analyze(result),
        )
```

---

# 22. 테스트 요구사항

## 22.1 Return Tests

```text
[ ] Initial Capital = Final Equity
    → Return = 0%

[ ] Final Equity > Initial Capital
    → Positive Return

[ ] Final Equity < Initial Capital
    → Negative Return
```

---

## 22.2 Drawdown Tests

```text
[ ] Equity가 계속 상승
    → MDD = 0%

[ ] Peak 이후 하락
    → 정확한 MDD 계산

[ ] 새로운 고점 회복
    → Drawdown 종료
```

---

## 22.3 Trade Tests

```text
[ ] 모든 거래가 수익
    → Win Rate = 100%

[ ] 모든 거래가 손실
    → Win Rate = 0%

[ ] Gross Profit = 0
    → Profit Factor 처리

[ ] 거래가 0건
    → 모든 통계값 안전 처리
```

---

## 22.4 Edge Cases

반드시 처리한다.

```text
[ ] 거래 0건
[ ] 수익 거래 0건
[ ] 손실 거래 0건
[ ] MDD 0
[ ] 변동성 0
[ ] Sharpe 분모 0
[ ] 초기 자본 0
[ ] 결측 Equity
[ ] 중복 timestamp
```

분석기는 예외를 무조건 발생시키기보다 의미 있는 결과를 반환해야 한다.

예:

```python
sharpe_ratio = None
```

또는:

```python
sharpe_ratio = Decimal("0")
```

프로젝트의 통계 정책에 따라 일관되게 처리한다.

---

# 23. 금지사항

## 23.1 Analyzer가 전략을 변경하면 안 된다

금지:

```python
if sharpe < 0:
    strategy.disable()
```

금지:

```python
if regime_loss > 100000:
    remove_regime()
```

Performance Analyzer는 분석만 수행한다.

---

## 23.2 사후 데이터를 전략에 전달하지 않는다

금지:

```text
Backtest
   ↓
Analyzer
   ↓
Strategy
```

전략이 Analyzer 결과를 다시 읽어 다음 거래에 사용하는 구조는 허용하지 않는다.

---

## 23.3 단일 지표로 전략을 판단하지 않는다

금지:

```text
Sharpe > 1
→ 좋은 전략
```

또는:

```text
Win Rate > 50%
→ 좋은 전략
```

전략 평가는 최소한 다음을 종합한다.

```text
Return
+
Drawdown
+
Expectancy
+
Profit Factor
+
Robustness
```

---

# 24. 구현 순서

## Phase 1 — Core Metrics

먼저 구현한다.

```text
1. Total Return
2. Total Profit
3. Win Rate
4. Average Win / Loss
5. Profit Factor
6. Expectancy
7. Max Drawdown
```

---

## Phase 2 — Risk Metrics

```text
1. Volatility
2. Sharpe
3. Sortino
4. Calmar
```

---

## Phase 3 — Breakdown

```text
1. Exit Reason
2. Symbol
3. Regime
4. Time Period
```

---

## Phase 4 — Diagnostics

```text
1. MFE / MAE
2. Trade Lifecycle
3. Concentration Risk
4. Loss Concentration
```

---

## Phase 5 — Robustness

```text
1. Cost Sensitivity
2. Slippage Sensitivity
3. Walk-Forward
4. Out-of-Sample Comparison
```

---

# 25. 최종 설계 원칙

Performance Analyzer의 가장 중요한 역할은 다음이다.

```text
"전략이 수익을 냈는가?"
```

보다 중요한 질문은:

```text
"왜 수익을 냈는가?"

"왜 손실을 냈는가?"

"어떤 조건에서 작동하는가?"

"어떤 조건에서 무너지는가?"

"그 결과가 다른 기간에도 유지되는가?"
```

이다.

따라서 Performance Analyzer는 단순한 통계 계산기가 아니라:

```text
Backtest Result
      ↓
Measurement
      ↓
Diagnosis
      ↓
Hypothesis
```

의 첫 번째 분석 계층으로 설계한다.

단, 다음 원칙을 반드시 지킨다.

```text
Analyzer
    ≠
Strategy Optimizer
```

분석 결과는 전략을 자동으로 변경하지 않는다.

모든 전략 변경은:

```text
Analysis
    ↓
Explicit Hypothesis
    ↓
New Experiment
    ↓
Out-of-Sample Validation
```

과정을 거쳐야 한다.
