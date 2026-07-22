# Chapter 4. Service Architecture

---

# 4.1 Overview

AutoResearch-KR은 **Service-Oriented Modular Architecture(SOMA)**를 채택한다.

각 서비스(Service)는 단일 책임(Single Responsibility Principle)을 가지며, 서비스 간 직접 호출을 최소화하고 Event Bus를 통한 비동기 통신을 기본 원칙으로 한다.

서비스는 다음의 특성을 가진다.

- 독립적인 실행
- 독립적인 테스트
- 독립적인 배포
- 명확한 책임
- 낮은 결합도(Low Coupling)
- 높은 응집도(High Cohesion)

---

# 4.2 Service Catalog

| Service | Primary Responsibility | Event Publisher | Event Subscriber |
|----------|------------------------|-----------------|------------------|
| Scheduler Service | Workflow 실행 | WorkflowStarted | 없음 |
| Collector Service | 데이터 수집 | MarketDataCollected | WorkflowStarted |
| Universe Service | 투자 대상 선정 | UniverseUpdated | MarketDataCollected |
| Indicator Service | 기술지표 계산 | IndicatorsCalculated | UniverseUpdated |
| Research Service | 정량 분석 | ResearchCompleted | IndicatorsCalculated |
| Rule Engine Service | 투자 판단 | RuleEvaluated | ResearchCompleted |
| Portfolio Service | 포트폴리오 관리 | PortfolioUpdated | RuleEvaluated |
| Backtest Service | 전략 검증 | BacktestCompleted | RuleEvaluated |
| Memory Service | Feature 및 통계 저장 | MemoryUpdated | BacktestCompleted |
| Improvement Service | 전략 개선 | ImprovementSuggested | MemoryUpdated |
| Reporting Service | 리포트 생성 | ReportGenerated | PortfolioUpdated |
| Dashboard Service | UI 제공 | 없음 | ReportGenerated |

---

# 4.3 Service Dependency

서비스는 다음 순서로 연결된다.

```text
Scheduler
      │
      ▼
Collector
      │
      ▼
Universe
      │
      ▼
Indicator
      │
      ▼
Research
      │
      ▼
Rule Engine
      │
      ▼
Portfolio
      │
      ├──────────────┐
      ▼              ▼
Reporting      Backtest
                      │
                      ▼
                  Memory
                      │
                      ▼
               Improvement
```

서비스 간 직접 참조는 최소화하며 Event Bus를 통해 통신한다.

---

# 4.4 Scheduler Service

## Purpose

시스템 전체 Workflow를 실행한다.

---

## Responsibilities

- Daily Workflow 실행
- Weekly Workflow 실행
- Monthly Workflow 실행
- Event 발행
- 작업 상태 관리

---

## Input

없음

---

## Output

WorkflowStarted

---

## Trigger

- Cron
- Manual API
- Dashboard

---

## Events

Publish

- WorkflowStarted
- DailyWorkflowStarted
- WeeklyWorkflowStarted
- MonthlyWorkflowStarted

Subscribe

없음

---

## Failure Strategy

- Retry
- Skip
- Alert

---

# 4.5 Collector Service

## Purpose

외부 데이터를 수집한다.

---

## Responsibilities

- Price
- OHLCV
- Corporate Action
- Financial Statement
- News
- Macro Data

---

## Data Sources

- KRX
- OpenDART
- News API
- 환율 API
- 금리 API

---

## Publish

- MarketDataCollected

---

## Subscribe

- WorkflowStarted

---

## Output

Raw Database

---

## Failure Strategy

Retry

API Failover

Rate Limit

---

# 4.6 Universe Service

## Purpose

투자 가능한 종목을 선정한다.

---

## Responsibilities

- 거래대금 필터
- ETF 제외
- SPAC 제외
- 관리종목 제외
- 거래정지 제외
- Historical Universe 생성

---

## Publish

UniverseUpdated

---

## Subscribe

MarketDataCollected

---

## Output

Candidate Universe

---

# 4.7 Indicator Service

## Purpose

기술지표 계산

---

## Responsibilities

- CCI
- ADX
- ATR
- RSI
- MA
- EMA
- MACD
- Bollinger Band

---

## Publish

IndicatorsCalculated

---

## Subscribe

UniverseUpdated

---

## Output

Feature Store

---

# 4.8 Research Service

## Purpose

후보 종목을 다각도로 분석한다.

---

## Internal Components

- Technical Agent
- Fundamental Agent
- Market Agent
- Sector Agent
- Risk Agent
- News Agent
- Explain Agent

---

## Publish

ResearchCompleted

---

## Subscribe

IndicatorsCalculated

---

## Output

Research Result

---

## AI Usage

허용

- Summary
- Label
- Explain

금지

- Buy
- Sell
- Score

---

# 4.9 Rule Engine Service

## Purpose

최종 투자 의사결정

---

## Responsibilities

- Entry Rule
- Exit Rule
- Rule Evaluation
- Signal Generation

---

## Publish

RuleEvaluated

---

## Subscribe

ResearchCompleted

---

## Output

BUY

SELL

HOLD

---

## Design Rules

결정론적

재현 가능

Audit 가능

---

# 4.10 Portfolio Service

## Purpose

계좌 단위 리스크 관리

---

## Responsibilities

- Position Sizing
- Exposure Control
- Sector Allocation
- Cash Allocation
- Circuit Breaker

---

## Publish

PortfolioUpdated

---

## Subscribe

RuleEvaluated

---

## Output

Trade Signal

---

# 4.11 Backtest Service

## Purpose

전략 검증

---

## Responsibilities

- Walk Forward
- Rolling Test
- Monte Carlo
- Scenario Test
- Parameter Sweep

---

## Publish

BacktestCompleted

---

## Subscribe

RuleEvaluated

---

## Output

Performance Metrics

---

# 4.12 Memory Service

## Purpose

모든 Feature 및 통계 저장

---

## Responsibilities

- Feature Snapshot
- Trade History
- Pattern Statistics
- Strategy History

---

## Publish

MemoryUpdated

---

## Subscribe

BacktestCompleted

---

## Output

Knowledge Base

---

# 4.13 Improvement Service

## Purpose

전략 개선안 생성

---

## Responsibilities

- Pattern Mining
- Statistical Validation
- LLM Interpretation
- Proposal Generation

---

## Publish

ImprovementSuggested

---

## Subscribe

MemoryUpdated

---

## Output

Improvement Proposal

---

## Guardrails

N ≥ 30

Walk Forward 통과

95% Confidence

Human Approval

---

# 4.14 Reporting Service

## Purpose

사람이 읽는 문서 생성

---

## Responsibilities

- Daily Report
- Weekly Report
- Monthly Report
- Research Report
- Strategy Report

---

## Publish

ReportGenerated

---

## Subscribe

PortfolioUpdated

ImprovementSuggested

---

## Output

PDF

HTML

Markdown

Dashboard

---

# 4.15 Dashboard Service

## Purpose

사용자 인터페이스 제공

---

## Responsibilities

- Portfolio View
- Daily Report
- Strategy Explorer
- Backtest Viewer
- Statistics Dashboard

---

## Subscribe

ReportGenerated

---

## Output

REST API

Web UI

---

# 4.16 Service Communication

서비스 간 통신 원칙

```text
Scheduler

↓

WorkflowStarted

↓

Collector

↓

MarketDataCollected

↓

Universe

↓

UniverseUpdated

↓

Indicator

↓

IndicatorsCalculated

↓

Research

↓

ResearchCompleted

↓

Rule Engine

↓

RuleEvaluated

↓

Portfolio

↓

PortfolioUpdated

↓

Reporting

↓

Dashboard
```

서비스 간 직접 호출은 최소화한다.

---

# 4.17 Cross-Cutting Services

모든 서비스에서 공통으로 사용하는 기능

| Component | Purpose |
|------------|---------|
| Configuration Service | 환경설정 관리 |
| Logging Service | JSON Logging |
| Audit Service | 의사결정 추적 |
| Event Bus | 이벤트 전달 |
| Cache Service | Redis Cache |
| Secret Manager | API Key 관리 |
| Monitoring | Prometheus |
| Alert Manager | 장애 알림 |

---

# 4.18 Service Design Principles

모든 서비스는 다음 원칙을 따른다.

- Single Responsibility
- Stateless
- Idempotent
- Event Driven
- Versioned Event
- Retry 가능
- 독립 테스트 가능
- 독립 배포 가능
- Audit Logging 지원
- Structured Logging 지원

---

# 4.19 Service Lifecycle

각 서비스는 동일한 생명주기를 가진다.

```text
Initialize

↓

Load Configuration

↓

Connect Resources

↓

Subscribe Events

↓

Process Request

↓

Publish Event

↓

Health Check

↓

Shutdown
```

---

# 4.20 Service Architecture Summary

AutoResearch-KR은 총 11개의 핵심 서비스와 공통 인프라 서비스로 구성된다.

서비스는 Event Bus를 통해 느슨하게 결합되며, 각 서비스는 독립적으로 실행·배포·확장 가능하도록 설계한다.

이를 통해 다음 목표를 달성한다.

- 높은 유지보수성(Maintainability)
- 높은 확장성(Scalability)
- 높은 재사용성(Reusability)
- 높은 장애 격리성(Fault Isolation)
- 높은 테스트 용이성(Testability)
- 높은 운영 안정성(Reliability)