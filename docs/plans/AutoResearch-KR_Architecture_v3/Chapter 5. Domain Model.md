# Chapter 5. Domain Model

---

# 5.1 Overview

AutoResearch-KR은 Domain-Driven Design(DDD)을 기반으로 설계된다.

시스템은 기술(Technology)이 아닌 **투자 연구(Research)** 라는 비즈니스 도메인을 중심으로 구성된다.

각 Domain은 독립적인 책임(Bounded Context)을 가지며, 명확한 데이터 소유권과 비즈니스 규칙을 가진다.

---

# 5.2 Domain Design Principles

Domain Model은 다음 원칙을 따른다.

- Single Source of Truth
- High Cohesion
- Low Coupling
- Explicit Business Rules
- Event Driven
- Immutable Event
- Version Controlled
- Reproducible Research

---

# 5.3 Core Domain Overview

전체 시스템은 다음 Domain으로 구성된다.

```text
                    Market Domain
                          │
                          ▼
                  Universe Domain
                          │
                          ▼
                  Research Domain
                          │
                          ▼
                  Strategy Domain
                          │
                          ▼
                 Portfolio Domain
                          │
                          ▼
                    Trade Domain
                          │
                          ▼
                 Statistics Domain
                          │
                          ▼
                Improvement Domain
```

---

# 5.4 Domain Relationship

```text
Market
   │
   ▼
Universe
   │
   ▼
Research
   │
   ▼
Strategy
   │
   ▼
Portfolio
   │
   ▼
Trade
   │
   ▼
Statistics
   │
   ▼
Improvement
```

각 Domain은 이전 Domain의 결과를 기반으로 동작한다.

---

# 5.5 Market Domain

## Purpose

시장 데이터를 관리한다.

---

## Responsibilities

- Price
- OHLCV
- Corporate Action
- Dividend
- Split
- News
- Financial Statement
- Macro Data

---

## Aggregate Root

MarketData

---

## Entities

- Stock
- MarketIndex
- TradingCalendar
- Exchange

---

## Value Objects

- Price
- Volume
- Currency
- TradingDate

---

## Published Events

- MarketDataCollected

---

# 5.6 Universe Domain

## Purpose

투자 가능한 종목을 관리한다.

---

## Responsibilities

- Candidate Selection
- Liquidity Filter
- Delisted Management
- Historical Universe

---

## Aggregate Root

Universe

---

## Entities

- UniverseSnapshot
- CandidateStock

---

## Value Objects

- LiquidityScore
- ListingStatus

---

## Published Events

UniverseUpdated

---

# 5.7 Research Domain

## Purpose

후보 종목을 다각도로 분석한다.

---

## Responsibilities

- Technical Analysis
- Fundamental Analysis
- Sector Analysis
- Market Analysis
- Risk Analysis
- News Analysis
- Explain Analysis

---

## Aggregate Root

ResearchResult

---

## Entities

TechnicalAnalysis

FundamentalAnalysis

SectorAnalysis

MarketAnalysis

RiskAnalysis

NewsAnalysis

ExplainAnalysis

---

## Value Objects

TechnicalScore

FundamentalScore

SectorScore

MarketScore

RiskScore

NewsLabel

---

## Published Events

ResearchCompleted

---

# 5.8 Strategy Domain

## Purpose

투자 규칙을 관리한다.

---

## Responsibilities

- Entry Rule
- Exit Rule
- Rule Version
- Strategy Version
- Rule Evaluation

---

## Aggregate Root

Strategy

---

## Entities

Rule

EntryRule

ExitRule

Signal

---

## Value Objects

RuleCondition

Threshold

StrategyVersion

---

## Published Events

RuleEvaluated

---

# 5.9 Portfolio Domain

## Purpose

계좌 단위 리스크를 관리한다.

---

## Responsibilities

- Position Sizing
- Exposure
- Sector Allocation
- Cash Management
- Circuit Breaker

---

## Aggregate Root

Portfolio

---

## Entities

Position

Holding

Allocation

Cash

---

## Value Objects

PositionSize

Weight

RiskLevel

---

## Published Events

PortfolioUpdated

---

# 5.10 Trade Domain

## Purpose

거래 기록을 관리한다.

---

## Responsibilities

- Entry
- Exit
- Order
- Execution
- Trade History

---

## Aggregate Root

Trade

---

## Entities

Order

Execution

PositionHistory

---

## Value Objects

OrderPrice

OrderQuantity

Commission

Slippage

---

## Published Events

TradeExecuted

TradeClosed

---

# 5.11 Statistics Domain

## Purpose

전략 성과를 계산한다.

---

## Responsibilities

- CAGR
- MDD
- Sharpe
- Sortino
- Win Rate
- Profit Factor
- Expectancy
- Holding Days

---

## Aggregate Root

BacktestResult

---

## Entities

Performance

TradeStatistics

EquityCurve

---

## Value Objects

Metric

Percentage

Return

---

## Published Events

StatisticsCalculated

---

# 5.12 Improvement Domain

## Purpose

전략 개선안을 생성한다.

---

## Responsibilities

- Pattern Mining
- Statistical Validation
- Improvement Proposal
- Human Approval

---

## Aggregate Root

ImprovementProposal

---

## Entities

Proposal

Experiment

Validation

---

## Value Objects

ConfidenceInterval

SampleSize

PValue

---

## Published Events

ImprovementSuggested

---

# 5.13 Shared Kernel

모든 Domain이 공유하는 공통 객체

---

## Entities

Stock

Strategy

Indicator

Feature

Trade

Position

Portfolio

Market

---

## Value Objects

Ticker

Date

Price

Volume

Percentage

Money

Currency

---

# 5.14 Domain Events

모든 Domain은 Event를 통해 통신한다.

| Domain | Published Event |
|----------|----------------|
| Market | MarketDataCollected |
| Universe | UniverseUpdated |
| Research | ResearchCompleted |
| Strategy | RuleEvaluated |
| Portfolio | PortfolioUpdated |
| Trade | TradeExecuted |
| Statistics | StatisticsCalculated |
| Improvement | ImprovementSuggested |

---

# 5.15 Domain Boundaries

각 Domain은 자신의 데이터만 수정할 수 있다.

```text
Market
    │
    ▼
Universe
    │
    ▼
Research
    │
    ▼
Strategy
    │
    ▼
Portfolio
    │
    ▼
Trade
```

역방향 수정은 허용하지 않는다.

예)

Trade Domain이 Rule을 수정하는 것은 금지된다.

---

# 5.16 Domain Lifecycle

```text
Market

↓

Universe

↓

Research

↓

Strategy

↓

Portfolio

↓

Trade

↓

Statistics

↓

Improvement
```

모든 Domain은 자신의 작업을 완료한 후 Event를 발행한다.

---

# 5.17 Domain Ownership

| Domain | Owner Service |
|---------|---------------|
| Market | Collector Service |
| Universe | Universe Service |
| Research | Research Service |
| Strategy | Rule Engine Service |
| Portfolio | Portfolio Service |
| Trade | Portfolio Service |
| Statistics | Backtest Service |
| Improvement | Improvement Service |

---

# 5.18 Domain Rules

모든 Domain은 다음 규칙을 따른다.

- Aggregate Root를 통해서만 수정 가능
- Value Object는 Immutable
- Domain Event는 Immutable
- Aggregate 간 직접 참조 금지
- Event를 통한 상태 전달
- Version 관리 필수

---

# 5.19 Domain Evolution

향후 추가 가능한 Domain

```text
ETF Domain

Crypto Domain

US Market Domain

Macro Domain

Options Domain

Futures Domain

AI Research Domain

Factor Investing Domain

Alternative Data Domain
```

기존 Domain 수정 없이 추가 가능해야 한다.

---

# 5.20 Domain Model Summary

AutoResearch-KR의 Domain Model은 투자 연구 프로세스를 중심으로 설계된다.

핵심 Domain은 다음과 같다.

1. Market
2. Universe
3. Research
4. Strategy
5. Portfolio
6. Trade
7. Statistics
8. Improvement

각 Domain은 명확한 책임과 데이터 소유권을 가지며 Event를 통해 연결된다.

이를 통해

- 높은 확장성
- 높은 유지보수성
- 높은 재현성
- 높은 테스트 용이성
- 높은 설명 가능성

을 제공하는 AI Assisted Quant Research Platform을 구현한다.