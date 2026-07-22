# Chapter 6. Layer Architecture

---

# 6.1 Overview

AutoResearch-KR은 유지보수성(Maintainability), 확장성(Scalability), 테스트 용이성(Testability), 그리고 도메인 독립성(Domain Independence)을 확보하기 위해 **Layered Architecture**를 채택한다.

본 시스템은 Domain-Driven Design(DDD), Clean Architecture, Hexagonal Architecture의 장점을 결합한 7계층 구조를 사용한다.

각 Layer는 명확한 책임을 가지며, 상위 계층은 하위 계층에만 의존한다.

---

# 6.2 Layer Overview

전체 Layer 구조는 다음과 같다.

```text
┌─────────────────────────────────────────────┐
│            Presentation Layer               │
├─────────────────────────────────────────────┤
│                 API Layer                   │
├─────────────────────────────────────────────┤
│             Application Layer               │
├─────────────────────────────────────────────┤
│               Domain Layer                  │
├─────────────────────────────────────────────┤
│              Integration Layer              │
├─────────────────────────────────────────────┤
│            Infrastructure Layer             │
├─────────────────────────────────────────────┤
│             External Systems                │
└─────────────────────────────────────────────┘
```

---

# 6.3 Layer Responsibilities

| Layer | Primary Responsibility |
|--------|------------------------|
| Presentation | UI 및 사용자 인터페이스 |
| API | REST API 및 인증 |
| Application | Workflow 및 Use Case |
| Domain | 핵심 비즈니스 로직 |
| Integration | 서비스 간 연결 및 Event 처리 |
| Infrastructure | Database, Cache, Storage |
| External | 외부 API 및 Broker |

---

# 6.4 Presentation Layer

## Purpose

사용자와 시스템 간 인터페이스를 제공한다.

---

## Components

- Dashboard
- Web UI
- CLI
- Report Viewer

---

## Responsibilities

- 데이터 조회
- 전략 실행 요청
- 백테스트 요청
- 리포트 표시
- 시스템 상태 확인

---

## Does NOT

- Rule 계산
- Indicator 계산
- Database 직접 접근

---

# 6.5 API Layer

## Purpose

외부 요청을 내부 서비스로 전달한다.

---

## Components

- FastAPI
- REST API
- Authentication
- Authorization
- Validation

---

## Responsibilities

- Request Validation
- Response Formatting
- API Versioning
- JWT Authentication
- Rate Limiting

---

## Example

```
GET /api/v1/report

↓

Validation

↓

Application Layer
```

---

# 6.6 Application Layer

## Purpose

비즈니스 Workflow를 관리한다.

---

## Responsibilities

- Workflow
- Scheduler
- Job Execution
- Event Dispatch
- Use Case

---

## Components

Workflow Manager

Scheduler

Job Manager

Command Handler

Event Dispatcher

---

## Example

```
Run Daily Research

↓

Collector

↓

Universe

↓

Research

↓

Portfolio
```

---

# 6.7 Domain Layer

## Purpose

시스템의 핵심 비즈니스 로직이 존재하는 계층이다.

Infrastructure에 의존하지 않는다.

---

## Domains

Market

Universe

Research

Strategy

Portfolio

Trade

Statistics

Improvement

Knowledge

Workflow

Configuration

Audit

---

## Components

Aggregate

Entity

Value Object

Domain Event

Repository Interface

Domain Service

Factory

---

## Responsibilities

- Rule Engine
- Portfolio Logic
- Research Logic
- Strategy Evaluation

---

## Forbidden

Database Access

REST API

Filesystem

Redis

Broker API

---

# 6.8 Integration Layer

## Purpose

서비스와 서비스 사이를 연결한다.

---

## Components

Event Bus

Event Handler

Message Dispatcher

Event Consumer

Event Publisher

---

## Responsibilities

- Event Routing
- Event Serialization
- Retry
- Dead Letter
- Event Versioning

---

## Example

```
ResearchCompleted

↓

Rule Engine
```

---

# 6.9 Infrastructure Layer

## Purpose

외부 자원과 연결한다.

---

## Components

PostgreSQL

Redis

MinIO

Filesystem

LLM Adapter

Broker Adapter

News Adapter

DART Adapter

---

## Responsibilities

- Persistence
- Cache
- External API
- Logging
- Monitoring

---

## Repository Example

```
PortfolioRepository

FeatureRepository

TradeRepository
```

---

# 6.10 External Systems

외부 서비스

---

Market

KRX

OpenDART

News API

환율 API

금리 API

---

AI

OpenAI

Claude

Gemini

로컬 LLM

---

Broker

한국투자

키움

미래에셋

증권 API

---

# 6.11 Dependency Rule

Layer는 아래 방향으로만 의존한다.

```text
Presentation

↓

API

↓

Application

↓

Domain

↓

Integration

↓

Infrastructure

↓

External
```

역방향 의존은 금지한다.

---

# 6.12 Clean Architecture Principle

Domain은

어떤 Framework도 알지 못한다.

---

GOOD

```
Strategy

↓

Rule

↓

Portfolio
```

---

BAD

```
Strategy

↓

FastAPI

↓

SQLAlchemy
```

---

# 6.13 Hexagonal Architecture

Domain은

Port를 통해 외부와 연결한다.

```
Rule Engine

↓

PortfolioRepository

↓

PostgreSQL
```

Repository는 Interface를 구현한다.

---

# 6.14 Event Flow Across Layers

```
Presentation

↓

API

↓

Workflow

↓

Collector

↓

Research

↓

Rule Engine

↓

Portfolio

↓

Reporting
```

모든 Event는

Application Layer에서 관리한다.

---

# 6.15 Cross-Cutting Concerns

모든 Layer에서 공통 사용하는 기능

- Configuration
- Logging
- Monitoring
- Metrics
- Audit
- Exception
- Security
- Cache
- Version

---

# 6.16 Layer Isolation

Layer는 자신의 책임만 수행한다.

| Layer | Allowed |
|--------|----------|
| Presentation | View |
| API | Request |
| Application | Workflow |
| Domain | Business Logic |
| Integration | Event |
| Infrastructure | Resource Access |

---

# 6.17 Testing Strategy

각 Layer는 독립적으로 테스트한다.

Presentation

↓

UI Test

---

API

↓

Integration Test

---

Application

↓

Workflow Test

---

Domain

↓

Unit Test

---

Infrastructure

↓

Repository Test

---

# 6.18 Layer Scalability

향후 추가 가능한 Layer

AI Agent Layer

Feature Engineering Layer

ML Layer

Optimization Layer

Distributed Compute Layer

---

# 6.19 Layer Summary

AutoResearch-KR은 7계층 구조를 채택한다.

```text
Presentation

↓

API

↓

Application

↓

Domain

↓

Integration

↓

Infrastructure

↓

External
```

이를 통해 다음 목표를 달성한다.

- Domain 독립성
- 높은 테스트 용이성
- 낮은 결합도
- 높은 확장성
- 높은 유지보수성
- Event 기반 서비스 분리
- Framework 독립성