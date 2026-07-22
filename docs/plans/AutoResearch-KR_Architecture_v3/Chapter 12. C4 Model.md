# Chapter 12. C4 Model

---

# 12.1 Overview

AutoResearch-KR은 시스템의 구조를 명확하게 설명하기 위해 **C4 Model**을 채택한다.

C4 Model은 다음 5단계의 추상화 수준으로 시스템을 표현한다.

| Level | Name | Purpose |
|--------|------|---------|
| Level 1 | System Context | 시스템과 외부 환경 |
| Level 2 | Container | 주요 실행 단위 |
| Level 3 | Component | 내부 구성요소 |
| Level 4 | Code | 클래스 및 패키지 |
| Level 5 | Deployment | 운영 인프라 |

---

# 12.2 Design Principles

모든 C4 Diagram은 다음 원칙을 따른다.

- Business First
- Domain Driven
- Event Driven
- Loose Coupling
- High Cohesion
- Technology Independent
- Clear Responsibilities

---

# 12.3 Level 1 - System Context

AutoResearch-KR은 AI 기반 투자 연구 플랫폼이다.

```text
                    +---------------------+
                    |      Researcher     |
                    +----------+----------+
                               |
                               ▼
                 +----------------------------+
                 |     AutoResearch-KR        |
                 +----------------------------+
                    ▲         ▲         ▲
                    │         │         │
            +-------+     +---+---+ +---+------+
            | KRX   |     | DART | | News API |
            +-------+     +-------+ +----------+
                    ▲
                    │
              +------------+
              | LLM Models |
              +------------+
```

---

## External Actors

### User

- 투자 연구
- 전략 실행
- 리포트 조회

### External Systems

- KRX
- OpenDART
- News API
- Macro API
- LLM
- Broker API

---

# 12.4 Context Relationships

| External System | Purpose |
|-----------------|---------|
| KRX | 시세 데이터 |
| OpenDART | 재무 데이터 |
| News API | 뉴스 |
| LLM | 설명 및 분석 |
| Broker | 주문 연동 |

---

# 12.5 Level 2 - Container Diagram

시스템은 다음 Container로 구성된다.

```text
+-------------------------------------------------------------+
|                    AutoResearch-KR                          |
|-------------------------------------------------------------|
| Dashboard                                                   |
| FastAPI                                                     |
| Workflow Orchestrator                                       |
| Event Bus                                                   |
| Collector Service                                           |
| Universe Service                                            |
| Indicator Service                                           |
| Research Service                                            |
| Rule Engine                                                 |
| Portfolio Service                                           |
| Backtest Service                                            |
| Memory Service                                              |
| Reporting Service                                           |
+-------------------------------------------------------------+

                 │

     PostgreSQL
     Redis
     MinIO
```

---

# 12.6 Container Responsibilities

| Container | Responsibility |
|------------|----------------|
| Dashboard | 사용자 인터페이스 |
| FastAPI | REST API |
| Workflow | Workflow 실행 |
| Event Bus | 이벤트 전달 |
| Collector | 데이터 수집 |
| Universe | 종목 선정 |
| Indicator | Feature 생성 |
| Research | 종목 분석 |
| Rule Engine | 전략 평가 |
| Portfolio | 포트폴리오 |
| Backtest | 전략 검증 |
| Memory | Knowledge 저장 |
| Reporting | 리포트 생성 |

---

# 12.7 Container Communication

```text
Dashboard

↓

FastAPI

↓

Workflow Orchestrator

↓

Event Bus

↓

Services
```

서비스는 Event Bus를 통해 통신한다.

---

# 12.8 Level 3 - Component Diagram

Research Service 내부 예시

```text
Research Service

│

├── Technical Agent

├── Fundamental Agent

├── Market Agent

├── Sector Agent

├── Risk Agent

├── News Agent

├── Explain Agent

└── Research Aggregator
```

---

Rule Engine

```text
Rule Engine

│

├── Entry Rule

├── Exit Rule

├── Risk Rule

├── Signal Generator

└── Rule Validator
```

---

Portfolio

```text
Portfolio

│

├── Position Sizing

├── Allocation

├── Risk Manager

├── Exposure Manager

└── Cash Manager
```

---

# 12.9 Component Relationships

Research Component

↓

Rule Engine

↓

Portfolio

↓

Reporting

모든 Component는 Interface를 통해 연결된다.

---

# 12.10 Level 4 - Code Diagram

Python Package 구조

```text
app/

├── api/

├── application/

├── domain/

│   ├── market/

│   ├── research/

│   ├── strategy/

│   └── portfolio/

├── infrastructure/

├── integration/

├── agents/

├── workflow/

├── reporting/

└── shared/
```

---

# 12.11 Domain Package Example

```text
domain/

research/

├── entities.py

├── value_objects.py

├── aggregates.py

├── events.py

├── services.py

├── repository.py

└── exceptions.py
```

---

# 12.12 Application Layer Example

```text
application/

├── commands/

├── handlers/

├── workflows/

├── services/

├── dto/

└── events/
```

---

# 12.13 Infrastructure Layer Example

```text
infrastructure/

├── database/

├── cache/

├── storage/

├── adapters/

├── messaging/

└── logging/
```

---

# 12.14 Level 5 - Deployment Diagram

```text
               User

                │

                ▼

         Dashboard (Web)

                │

                ▼

         FastAPI Container

                │

                ▼

        Workflow Container

                │

                ▼

           Event Bus

      ┌─────────┼──────────┐

      ▼         ▼          ▼

 Collector  Research   Portfolio

      │         │          │

      └─────────┼──────────┘

                ▼

 PostgreSQL

 Redis

 MinIO
```

---

# 12.15 Deployment Nodes

| Node | Purpose |
|------|---------|
| Dashboard | Web UI |
| FastAPI | API |
| Workflow | Job 실행 |
| Event Bus | 이벤트 |
| PostgreSQL | 데이터 |
| Redis | Cache |
| MinIO | Artifact |

---

# 12.16 Technology Mapping

| Component | Technology |
|-----------|------------|
| API | FastAPI |
| Database | PostgreSQL |
| Cache | Redis |
| Object Storage | MinIO |
| Dashboard | React (예정) |
| Messaging | Event Bus |
| Container | Docker |
| Monitoring | Prometheus |
| Visualization | Grafana |

---

# 12.17 Cross-Cutting Components

모든 Container가 사용하는 공통 기능

- Configuration
- Logging
- Monitoring
- Audit
- Metrics
- Security
- Version Management

---

# 12.18 Dependency Rules

의존성 방향

```text
Presentation

↓

Application

↓

Domain

↓

Infrastructure
```

Domain은 Infrastructure를 참조하지 않는다.

---

# 12.19 C4 Consistency Rules

모든 Level은 동일한 구조를 유지한다.

- 동일한 명명 규칙
- 동일한 Domain
- 동일한 Event
- 동일한 Service

---

# 12.20 C4 Traceability

모든 C4 요소는 다음 문서와 연결된다.

| C4 Level | Related Document |
|----------|------------------|
| Context | Architecture |
| Container | Service Architecture |
| Component | Component Diagram |
| Code | Development Guide |
| Deployment | Deployment Guide |

---

# 12.21 Architecture Mapping

```text
C4 Context

↓

Service Architecture

↓

Domain Model

↓

Component

↓

Sequence

↓

Deployment
```

---

# 12.22 C4 Summary

AutoResearch-KR은 C4 Model을 통해 시스템을 다섯 단계로 표현한다.

- Level 1 : System Context
- Level 2 : Container
- Level 3 : Component
- Level 4 : Code
- Level 5 : Deployment

이를 통해 비즈니스 관점부터 코드 구조까지 일관된 아키텍처를 제공하며, 모든 설계 문서는 동일한 Domain Model과 Event-Driven Architecture를 기반으로 유지된다.