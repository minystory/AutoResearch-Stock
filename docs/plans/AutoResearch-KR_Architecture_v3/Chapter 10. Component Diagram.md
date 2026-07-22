# Chapter 10. Component Diagram

---

# 10.1 Overview

본 장에서는 AutoResearch-KR을 구성하는 주요 컴포넌트(Component)의 역할과 상호작용을 정의한다.

Component는 하나 이상의 Domain과 Service를 구현하는 실행 가능한 소프트웨어 단위이며, 명확한 인터페이스를 통해 다른 Component와 통신한다.

본 시스템은 다음 원칙을 따른다.

- High Cohesion
- Low Coupling
- Interface First
- Dependency Inversion
- Event Driven
- Stateless Service
- Replaceable Component

---

# 10.2 High-Level Component Diagram

```text
                    +----------------------+
                    |     Dashboard UI     |
                    +----------+-----------+
                               |
                               ▼
                    +----------------------+
                    |      FastAPI API     |
                    +----------+-----------+
                               |
                               ▼
                    +----------------------+
                    | Workflow Orchestrator|
                    +----------+-----------+
                               |
                               ▼
                         Event Bus
                               │
 ┌───────────────┬──────────────┼──────────────┬───────────────┐
 ▼               ▼              ▼              ▼               ▼
Collector     Universe      Indicator     Research      Rule Engine
                                                        │
                                                        ▼
                                                  Portfolio
                                                        │
                                 ┌──────────────────────┼──────────────────────┐
                                 ▼                      ▼                      ▼
                             Reporting             Backtest               Memory
                                 │                      │                      │
                                 └──────────────┬───────┴──────────────┬──────┘
                                                ▼                      ▼
                                          Improvement            Knowledge
```

---

# 10.3 Component Categories

전체 Component는 다음 범주로 구분한다.

| Category | Components |
|----------|------------|
| Presentation | Dashboard, CLI |
| API | FastAPI |
| Workflow | Workflow Orchestrator, Scheduler |
| Core Services | Collector, Universe, Indicator, Research, Rule Engine, Portfolio |
| Analysis | Backtest, Statistics, Improvement |
| Knowledge | Memory, Knowledge Store |
| Reporting | Report Generator |
| Infrastructure | PostgreSQL, Redis, MinIO, Event Bus |
| External | KRX, OpenDART, News API, LLM, Broker API |

---

# 10.4 Presentation Components

## Dashboard

### Responsibilities

- Dashboard UI
- Portfolio View
- Report Viewer
- Strategy Explorer
- Workflow Status

### Depends On

- FastAPI

---

## CLI

### Responsibilities

- Manual Workflow 실행
- Backtest 실행
- Strategy 검증
- 관리자 기능

---

# 10.5 API Components

## FastAPI

### Responsibilities

- REST API
- Request Validation
- Authentication
- Authorization
- API Versioning
- OpenAPI Documentation

### Interfaces

- REST
- WebSocket (선택)
- Health Check

---

# 10.6 Workflow Components

## Workflow Orchestrator

### Responsibilities

- Workflow 시작
- Job Scheduling
- Event Dispatch
- Retry
- Resume
- Dependency 관리

### Publishes

- WorkflowStarted
- WorkflowCompleted

---

## Scheduler

### Responsibilities

- Cron Trigger
- Manual Trigger
- Workflow Trigger

---

# 10.7 Collector Component

### Responsibilities

- KRX 데이터 수집
- OpenDART 수집
- News 수집
- Macro 데이터 수집
- Raw Data 저장

### Publishes

- MarketDataCollected

### Uses

- Data Validation
- Data Adapter

---

# 10.8 Universe Component

### Responsibilities

- Universe 생성
- 유동성 필터
- 거래정지 제외
- 상장폐지 제외

### Publishes

- UniverseUpdated

---

# 10.9 Indicator Component

### Responsibilities

- Technical Indicator 계산
- Feature Engineering
- Feature Validation
- Feature Store 저장

### Outputs

- Technical Feature
- Fundamental Feature
- Risk Feature

---

# 10.10 Research Component

### Internal Components

- Technical Agent
- Fundamental Agent
- Market Agent
- Sector Agent
- Risk Agent
- News Agent
- Explain Agent

### Responsibilities

- 종목 분석
- Feature 해석
- 설명 생성
- 리서치 결과 생성

### Publishes

- ResearchCompleted

---

# 10.11 Rule Engine Component

### Responsibilities

- Rule Evaluation
- Entry Rule
- Exit Rule
- Signal 생성
- Rule Validation

### Outputs

- BUY
- SELL
- HOLD

---

# 10.12 Portfolio Component

### Responsibilities

- Position Sizing
- Risk Control
- Exposure
- Allocation
- Cash Management

### Publishes

- PortfolioUpdated

---

# 10.13 Backtest Component

### Responsibilities

- Historical Simulation
- Walk Forward
- Monte Carlo
- Scenario Test
- Parameter Sweep

### Outputs

- Performance Metrics
- Trade History

---

# 10.14 Statistics Component

### Responsibilities

- Sharpe Ratio
- Sortino Ratio
- CAGR
- MDD
- Win Rate
- Expectancy
- Profit Factor

### Publishes

- StatisticsCalculated

---

# 10.15 Memory Component

### Responsibilities

- Feature History
- Research History
- Trade History
- Pattern History
- Prompt History

### Outputs

- Knowledge Base

---

# 10.16 Improvement Component

### Responsibilities

- Pattern Mining
- Strategy Comparison
- Statistical Validation
- Improvement Proposal

### Guardrails

- Human Approval Required
- Statistical Significance Required

---

# 10.17 Reporting Component

### Responsibilities

- Markdown Report
- HTML Report
- PDF Report
- Dashboard Data

### Outputs

- Daily Report
- Weekly Report
- Monthly Report

---

# 10.18 Infrastructure Components

## PostgreSQL

저장 대상

- Raw Data
- Feature
- Portfolio
- Statistics
- Metadata

---

## Redis

용도

- Cache
- Session
- Distributed Lock
- Queue

---

## MinIO

저장 대상

- Report
- PDF
- HTML
- Research Artifact
- Chart

---

## Event Bus

기능

- Publish
- Subscribe
- Retry
- Dead Letter Queue
- Replay

---

# 10.19 External Components

외부 시스템

- KRX
- OpenDART
- News API
- Exchange Rate API
- AI Model API
- Broker API

Adapter Pattern을 통해 연결한다.

---

# 10.20 Component Dependencies

```text
Presentation
      │
      ▼
FastAPI
      │
      ▼
Workflow Orchestrator
      │
      ▼
Event Bus
      │
      ├───────────────┬───────────────┬───────────────┐
      ▼               ▼               ▼               ▼
Collector        Universe       Indicator      Research
                                                     │
                                                     ▼
                                               Rule Engine
                                                     │
                                                     ▼
                                                Portfolio
                                                     │
                           ┌─────────────────────────┼────────────────────────┐
                           ▼                         ▼                        ▼
                      Reporting                 Backtest                 Memory
                                                                             │
                                                                             ▼
                                                                      Improvement
```

---

# 10.21 Component Communication Rules

모든 Component는 다음 규칙을 따른다.

- Event 기반 통신
- Interface 기반 의존성
- 직접 Database 공유 금지
- 상태(State) 공유 금지
- Versioned API 사용
- Idempotent 처리

---

# 10.22 Component Lifecycle

모든 Component는 동일한 생명주기를 따른다.

```text
Initialize
      │
      ▼
Load Configuration
      │
      ▼
Connect Dependencies
      │
      ▼
Start Service
      │
      ▼
Process Request/Event
      │
      ▼
Publish Event
      │
      ▼
Health Check
      │
      ▼
Graceful Shutdown
```

---

# 10.23 Component Design Principles

모든 Component는 다음 원칙을 따른다.

- Single Responsibility Principle
- Open/Closed Principle
- Dependency Inversion Principle
- Interface Segregation Principle
- Stateless Processing
- Event-Driven Communication
- Audit Logging
- Version Management

---

# 10.24 Component Summary

AutoResearch-KR은 독립적인 Component들의 집합으로 구성되며, 각 Component는 하나의 명확한 책임을 가진다.

Component 간 직접 의존을 최소화하고 Event Bus를 중심으로 연결함으로써 높은 확장성, 유지보수성, 장애 격리성 및 테스트 용이성을 확보한다.

Component 구조는 향후 ETF, Stock, Crypto 프로젝트에서도 공통 Core Platform으로 재사용할 수 있도록 설계한다.