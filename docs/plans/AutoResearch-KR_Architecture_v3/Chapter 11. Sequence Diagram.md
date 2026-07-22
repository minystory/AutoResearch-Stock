# Chapter 11. Sequence Diagram

---

# 11.1 Overview

본 장에서는 AutoResearch-KR의 주요 Runtime Sequence를 정의한다.

Sequence Diagram은 시스템 구성요소(Component)가 시간 순서에 따라 어떻게 상호작용하는지를 설명한다.

모든 Sequence는 다음 원칙을 따른다.

- Event Driven
- Asynchronous Communication
- Loose Coupling
- Idempotent Processing
- Audit Logging
- Retry Support

---

# 11.2 Runtime Actors

Sequence에 등장하는 주요 Actor

- User
- Dashboard
- FastAPI
- Workflow Orchestrator
- Event Bus
- Collector
- Universe
- Indicator
- Research
- Rule Engine
- Portfolio
- Backtest
- Memory
- Reporting

---

# 11.3 Daily Research Sequence

```text
User
 │
 │ Run Daily Research
 ▼
Dashboard
 │
 ▼
FastAPI
 │
 ▼
Workflow Orchestrator
 │
 │ Publish WorkflowStarted
 ▼
Event Bus
 │
 ▼
Collector
 │
 │ Collect Market Data
 ▼
Raw Database
 │
 ▼
Collector
 │
 │ Publish MarketDataCollected
 ▼
Event Bus
 │
 ▼
Universe
 │
 │ Generate Universe
 ▼
Event Bus
 │
 ▼
Indicator
 │
 │ Calculate Indicators
 ▼
Feature Store
 │
 ▼
Research
 │
 │ Multi-Agent Analysis
 ▼
Event Bus
 │
 ▼
Rule Engine
 │
 │ Evaluate Strategy
 ▼
Portfolio
 │
 │ Position Sizing
 ▼
Reporting
 │
 ▼
Dashboard
```

---

# 11.4 Daily Trading Sequence

```text
Research

↓

ResearchCompleted

↓

Rule Engine

↓

BUY / SELL / HOLD

↓

Portfolio

↓

Trade Signal

↓

Dashboard
```

Trading은 Rule Engine에서 결정한다.

---

# 11.5 Backtest Sequence

```text
User

↓

Dashboard

↓

FastAPI

↓

Backtest Service

↓

Historical Database

↓

Feature Pipeline

↓

Rule Engine

↓

Trade Simulator

↓

Statistics

↓

Report

↓

Dashboard
```

---

# 11.6 Improvement Sequence

```text
Statistics

↓

Pattern Mining

↓

LLM Analysis

↓

Improvement Proposal

↓

Human Review

↓

Backtest

↓

Approval

↓

Strategy Update
```

AI는 직접 Strategy를 변경하지 않는다.

---

# 11.7 Research Agent Sequence

```text
Feature Store

↓

Technical Agent

↓

Fundamental Agent

↓

Sector Agent

↓

Market Agent

↓

Risk Agent

↓

News Agent

↓

Explain Agent

↓

Research Result
```

각 Agent는 병렬 실행 가능하다.

---

# 11.8 Parallel Research Sequence

```text
                Feature Store

                     │

      ┌──────────────┼──────────────┐

      ▼              ▼              ▼

Technical     Fundamental      Market

      │              │              │

      └──────────────┼──────────────┘

                     ▼

             Research Aggregator

                     ▼

              Research Result
```

Research Aggregator가 결과를 통합한다.

---

# 11.9 Rule Evaluation Sequence

```text
Research Result

↓

Strategy

↓

Rule Engine

↓

Entry Rule

↓

Exit Rule

↓

Risk Rule

↓

Signal

↓

Portfolio
```

---

# 11.10 Portfolio Sequence

```text
Signal

↓

Position Sizing

↓

Exposure Check

↓

Sector Allocation

↓

Cash Allocation

↓

Portfolio

↓

Trade Signal
```

---

# 11.11 Reporting Sequence

```text
Research

↓

Statistics

↓

Portfolio

↓

Markdown

↓

HTML

↓

PDF

↓

Dashboard
```

---

# 11.12 Event Publish Sequence

```text
Collector

↓

Publish

↓

Event Bus

↓

Subscriber

↓

Processing

↓

Publish New Event
```

모든 Service는 동일한 Event 흐름을 따른다.

---

# 11.13 Retry Sequence

```text
Service

↓

Failure

↓

Retry

↓

Retry

↓

Retry

↓

Success
```

실패 시 Exponential Backoff를 적용한다.

---

# 11.14 Dead Letter Sequence

```text
Failure

↓

Retry

↓

Retry

↓

Retry

↓

Dead Letter Queue

↓

Administrator
```

---

# 11.15 Workflow Resume Sequence

```text
Workflow Failed

↓

Load Workflow State

↓

Restore Context

↓

Resume

↓

Complete
```

Resume은 마지막 성공 지점부터 시작한다.

---

# 11.16 Human Approval Sequence

```text
Improvement Proposal

↓

Review

↓

Approve

↓

Backtest

↓

Production
```

Reject 시

```text
Improvement Proposal

↓

Reject

↓

Archive
```

---

# 11.17 LLM Interaction Sequence

```text
Research Service

↓

Prompt Builder

↓

Context Builder

↓

LLM Router

↓

LLM

↓

Response Validator

↓

Research Result
```

LLM 응답은 Validation을 거친다.

---

# 11.18 Data Collection Sequence

```text
Scheduler

↓

Collector

↓

KRX API

↓

OpenDART

↓

News API

↓

Macro API

↓

Validation

↓

Raw Database
```

---

# 11.19 Startup Sequence

```text
Configuration

↓

Database

↓

Redis

↓

Event Bus

↓

Services

↓

Scheduler

↓

Dashboard

↓

Ready
```

---

# 11.20 Shutdown Sequence

```text
Stop Scheduler

↓

Finish Jobs

↓

Flush Queue

↓

Disconnect Database

↓

Close Event Bus

↓

Shutdown
```

---

# 11.21 Health Check Sequence

```text
Dashboard

↓

FastAPI

↓

Health Service

↓

Database

↓

Redis

↓

Event Bus

↓

Service Status

↓

Dashboard
```

---

# 11.22 Monitoring Sequence

```text
Service

↓

Metrics Exporter

↓

Prometheus

↓

Grafana

↓

Dashboard
```

---

# 11.23 Audit Sequence

```text
Business Event

↓

Audit Service

↓

Audit Log

↓

Archive
```

모든 주요 Event는 Audit 대상으로 기록한다.

---

# 11.24 Error Handling Sequence

```text
Error

↓

Exception Handler

↓

Logging

↓

Retry

↓

Alert

↓

Recovery
```

---

# 11.25 Complete Runtime Sequence

```text
User

↓

Dashboard

↓

FastAPI

↓

Workflow Orchestrator

↓

Event Bus

↓

Collector

↓

Universe

↓

Indicator

↓

Research

↓

Rule Engine

↓

Portfolio

↓

Reporting

↓

Dashboard
```

---

# 11.26 Sequence Design Principles

모든 Sequence는 다음 원칙을 따른다.

- Event Driven
- Stateless
- Retryable
- Idempotent
- Observable
- Auditable
- Recoverable
- Human Approval 지원

---

# 11.27 Sequence Summary

AutoResearch-KR은 Sequence Diagram을 통해 Runtime 상호작용을 정의한다.

핵심 Sequence는 다음과 같다.

- Daily Research
- Daily Trading
- Backtest
- Improvement
- Reporting
- Event Publish
- Retry
- Recovery
- Startup
- Shutdown

모든 Runtime Sequence는 Workflow Orchestrator와 Event Bus를 중심으로 동작하며, 서비스 간 직접 호출을 최소화한다.