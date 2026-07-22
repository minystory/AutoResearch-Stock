# Chapter 7. Event-Driven Architecture

---

# 7.1 Overview

AutoResearch-KR은 서비스 간 결합도를 최소화하고 확장성과 장애 복원력을 높이기 위해 **Event-Driven Architecture (EDA)** 를 채택한다.

모든 핵심 서비스는 Event Bus를 통해 비동기적으로 통신하며, 서비스 간 직접 호출은 최소화한다.

Event는 시스템 내에서 발생하는 비즈니스 사실(Business Fact)을 표현하며, 각 서비스는 자신이 필요한 Event만 구독(Subscribe)하여 처리한다.

---

# 7.2 Design Goals

Event Architecture의 목표

- Loose Coupling
- High Cohesion
- Parallel Processing
- Fault Isolation
- Retry Support
- Auditability
- Scalability
- Replay Capability
- Event Versioning

---

# 7.3 High-Level Event Architecture

```text
                    +----------------------+
                    | Workflow Orchestrator|
                    +----------+-----------+
                               |
                               ▼
                       WorkflowStarted
                               |
                               ▼
+----------------------------------------------------------+
|                       Event Bus                          |
+----------------------------------------------------------+
      │          │            │            │
      ▼          ▼            ▼            ▼

 Collector   Universe   Indicator   Research

      │          │            │            │
      └──────────┴────────────┴────────────┘

                     Rule Engine

                          │

                    Portfolio Manager

                          │

                 Reporting / Dashboard

                          │

                     Backtest Engine

                          │

                    Memory Service

                          │

                 Improvement Service
```

---

# 7.4 Event Bus

## Purpose

Event Bus는 서비스 간 메시지를 전달하는 중앙 허브이다.

---

## Responsibilities

- Event Routing
- Event Delivery
- Retry
- Dead Letter Queue
- Ordering
- Event Logging
- Event Replay
- Event Version Management

---

## Characteristics

- 비동기 처리
- Publish / Subscribe
- Immutable Event
- At-Least-Once Delivery
- Idempotent Consumer

---

# 7.5 Event Lifecycle

```text
Business Action

↓

Event Created

↓

Publish

↓

Event Bus

↓

Subscribers

↓

Process

↓

New Event

↓

Complete
```

---

# 7.6 Event Categories

Event는 다음 네 가지로 구분한다.

| Category | Description |
|----------|-------------|
| Workflow Event | 작업 시작 및 종료 |
| Domain Event | 비즈니스 이벤트 |
| System Event | 시스템 상태 |
| Audit Event | 감사 및 추적 |

---

# 7.7 Workflow Events

Workflow 관리 이벤트

| Event | Description |
|--------|-------------|
| WorkflowStarted | 전체 Workflow 시작 |
| WorkflowCompleted | 전체 Workflow 종료 |
| DailyWorkflowStarted | 일간 작업 시작 |
| WeeklyWorkflowStarted | 주간 작업 시작 |
| MonthlyWorkflowStarted | 월간 작업 시작 |

---

# 7.8 Market Events

Collector가 발행한다.

| Event | Publisher |
|--------|-----------|
| MarketDataCollected | Collector |
| NewsCollected | Collector |
| FinancialDataCollected | Collector |
| MacroDataCollected | Collector |

---

# 7.9 Universe Events

Universe Service

| Event | Publisher |
|--------|-----------|
| UniverseUpdated | Universe |
| CandidateSelected | Universe |
| HistoricalUniverseBuilt | Universe |

---

# 7.10 Indicator Events

Indicator Service

| Event | Publisher |
|--------|-----------|
| IndicatorsCalculated | Indicator |
| FeatureGenerated | Indicator |
| FeatureValidated | Indicator |

---

# 7.11 Research Events

Research Service

| Event | Publisher |
|--------|-----------|
| TechnicalCompleted | Research |
| FundamentalCompleted | Research |
| MarketCompleted | Research |
| SectorCompleted | Research |
| RiskCompleted | Research |
| NewsCompleted | Research |
| ResearchCompleted | Research |

---

# 7.12 Rule Engine Events

| Event | Publisher |
|--------|-----------|
| RuleEvaluated | Rule Engine |
| EntrySignalGenerated | Rule Engine |
| ExitSignalGenerated | Rule Engine |

---

# 7.13 Portfolio Events

| Event | Publisher |
|--------|-----------|
| PortfolioUpdated | Portfolio |
| PositionOpened | Portfolio |
| PositionClosed | Portfolio |
| ExposureUpdated | Portfolio |

---

# 7.14 Trade Events

| Event | Publisher |
|--------|-----------|
| OrderCreated | Portfolio |
| OrderExecuted | Broker |
| TradeCompleted | Broker |

---

# 7.15 Backtest Events

| Event | Publisher |
|--------|-----------|
| BacktestStarted | Backtest |
| BacktestCompleted | Backtest |
| WalkForwardCompleted | Backtest |
| MonteCarloCompleted | Backtest |

---

# 7.16 Memory Events

| Event | Publisher |
|--------|-----------|
| MemoryUpdated | Memory |
| PatternDiscovered | Memory |
| StatisticsCalculated | Memory |

---

# 7.17 Improvement Events

| Event | Publisher |
|--------|-----------|
| ImprovementSuggested | Improvement |
| ValidationCompleted | Improvement |
| HumanApprovalRequested | Improvement |

---

# 7.18 Reporting Events

| Event | Publisher |
|--------|-----------|
| ReportGenerated | Reporting |
| DashboardUpdated | Reporting |

---

# 7.19 Event Payload Standard

모든 Event는 동일한 구조를 따른다.

```json
{
  "event_id": "uuid",
  "event_name": "ResearchCompleted",
  "event_version": "1.0",
  "timestamp": "2026-07-14T09:30:00Z",
  "correlation_id": "uuid",
  "causation_id": "uuid",
  "source_service": "Research Service",
  "aggregate_id": "005930",
  "aggregate_type": "Stock",
  "payload": {}
}
```

---

# 7.20 Event Versioning

Event Schema 변경 시

기존 Consumer가 영향을 받지 않도록 Version을 관리한다.

예시

```
ResearchCompleted v1

↓

ResearchCompleted v2
```

기존 Consumer는 v1 사용 가능

신규 Consumer는 v2 사용

---

# 7.21 Event Ordering

동일 Aggregate에 대해서는

Event 순서를 보장한다.

```
MarketCollected

↓

UniverseUpdated

↓

IndicatorsCalculated

↓

ResearchCompleted

↓

RuleEvaluated

↓

PortfolioUpdated
```

---

# 7.22 Event Idempotency

모든 Consumer는 동일 Event를 여러 번 받아도 동일한 결과를 생성해야 한다.

GOOD

```
Event

↓

Check Event ID

↓

Already Processed?

↓

Ignore
```

---

BAD

```
Event

↓

Insert Again
```

---

# 7.23 Retry Strategy

Retry 정책

| Attempt | Delay |
|----------|------:|
| 1 | 즉시 |
| 2 | 5초 |
| 3 | 30초 |
| 4 | 2분 |
| 5 | Dead Letter Queue |

---

# 7.24 Dead Letter Queue

Retry 실패 시

Dead Letter Queue(DLQ)에 저장한다.

```text
Event

↓

Retry

↓

Retry

↓

Retry

↓

DLQ

↓

Administrator Review
```

---

# 7.25 Event Replay

Memory 구축

Backtest

Debug

복구

등을 위해

모든 Event는 Replay 가능해야 한다.

```
Historical Event

↓

Replay

↓

Research

↓

Rule

↓

Portfolio
```

---

# 7.26 Event Audit

모든 Event는 기록한다.

Audit 정보

- Event ID
- Timestamp
- Publisher
- Consumer
- Duration
- Status
- Retry Count

---

# 7.27 Event Security

모든 Event는

- Signed
- Versioned
- Immutable
- Audit Logged

되어야 한다.

민감 정보(API Key, Token, Secret)는 Event Payload에 포함하지 않는다.

---

# 7.28 Event Monitoring

모니터링 항목

- Publish Rate
- Consume Rate
- Processing Time
- Retry Count
- DLQ Count
- Failed Events
- Event Lag

Prometheus + Grafana를 통해 시각화한다.

---

# 7.29 Event Naming Convention

형식

```
<Aggregate><Action>
```

예시

```
MarketDataCollected
UniverseUpdated
IndicatorsCalculated
ResearchCompleted
RuleEvaluated
PortfolioUpdated
TradeExecuted
BacktestCompleted
MemoryUpdated
ImprovementSuggested
ReportGenerated
```

모든 Event는 과거형(Past Tense)을 사용한다.

---

# 7.30 Event Flow Example

일간 Workflow

```text
WorkflowStarted
        │
        ▼
MarketDataCollected
        │
        ▼
UniverseUpdated
        │
        ▼
IndicatorsCalculated
        │
        ▼
ResearchCompleted
        │
        ▼
RuleEvaluated
        │
        ▼
PortfolioUpdated
        │
        ├─────────────┐
        ▼             ▼
ReportGenerated   BacktestStarted
                        │
                        ▼
                BacktestCompleted
                        │
                        ▼
                  MemoryUpdated
                        │
                        ▼
             ImprovementSuggested
```

---

# 7.31 Event-Driven Architecture Summary

AutoResearch-KR의 모든 서비스는 Event를 중심으로 연결된다.

핵심 원칙은 다음과 같다.

- Publish / Subscribe 기반 통신
- Immutable Event
- Versioned Schema
- Idempotent Consumer
- Retry & Dead Letter Queue
- Event Replay 지원
- Audit Logging
- 비동기 병렬 처리
- 서비스 간 느슨한 결합(Low Coupling)

이 구조를 통해 AutoResearch-KR은 서비스 추가, Agent 확장, 전략 확장, 시장(ETF, Crypto, US Stock) 확장을 최소한의 영향으로 수용할 수 있는 Event-Driven Quant Research Platform을 구현한다.