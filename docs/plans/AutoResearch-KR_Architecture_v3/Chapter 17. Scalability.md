# Chapter 17. Scalability

---

# 17.1 Overview

Scalability Architecture는 AutoResearch-KR이 데이터 증가, 사용자 증가, AI Agent 증가 및 프로젝트 확장에 대응하여 안정적으로 성능을 유지하도록 설계하는 기준을 정의한다.

본 시스템은 다음 목표를 가진다.

- Horizontal Scaling
- Elastic Computing
- Distributed Processing
- Stateless Services
- Workload Isolation
- Resource Efficiency
- Multi-Project Runtime

---

# 17.2 Scalability Principles

모든 서비스는 다음 원칙을 따른다.

- Scale Out First
- Stateless Service
- Event Driven
- Async Processing
- Queue Based Communication
- Shared-Nothing Architecture
- Independent Deployment
- Independent Scaling

---

# 17.3 Scalability Architecture

```text
                    Load Balancer
                          │
          ┌───────────────┴───────────────┐
          ▼                               ▼
      FastAPI-1                      FastAPI-2
          │                               │
          └───────────────┬───────────────┘
                          ▼
                Workflow Orchestrator
                          │
                     Event Bus
      ┌───────────┬───────────┬───────────┐
      ▼           ▼           ▼           ▼
 Collector   Research-1  Research-2  Research-3
      │           │           │           │
      └───────────┴───────────┴───────────┘
                          ▼
                     PostgreSQL
                     Redis
                     MinIO
```

---

# 17.4 Scaling Dimensions

시스템은 다음 네 가지 방향으로 확장 가능해야 한다.

| Dimension | Description |
|-----------|-------------|
| Users | 사용자 증가 |
| Data | 데이터 증가 |
| Compute | AI 및 Backtest 연산 증가 |
| Projects | KR / ETF / Stock / Crypto |

---

# 17.5 Horizontal Scaling

기본 확장 전략은 Scale-Out이다.

확장 가능한 서비스

- FastAPI
- Collector
- Research
- Backtest
- Reporting
- Workflow Worker

예시

```text
Research

↓

Research-1

Research-2

Research-3

Research-4
```

모든 인스턴스는 동일한 기능을 수행한다.

---

# 17.6 Vertical Scaling

다음 구성요소는 Scale-Up도 지원한다.

- PostgreSQL
- Redis
- MinIO

CPU와 Memory를 증설하여 처리량을 향상시킬 수 있다.

---

# 17.7 Stateless Services

모든 Application Service는 Stateless를 유지한다.

```text
Client

↓

API

↓

Worker

↓

Database
```

Session 및 상태 정보는 Redis 또는 Database에 저장한다.

---

# 17.8 Independent Scaling

서비스별 독립 확장을 지원한다.

| Service | Scale Strategy |
|----------|----------------|
| Collector | Horizontal |
| Universe | Vertical |
| Indicator | Horizontal |
| Research | Horizontal |
| Rule Engine | Horizontal |
| Portfolio | Horizontal |
| Reporting | Horizontal |
| Backtest | Horizontal |

---

# 17.9 Event Bus Scaling

Event Bus는 Producer와 Consumer를 분리한다.

```text
Publisher

↓

Event Bus

↓

Consumer Group A

Consumer Group B

Consumer Group C
```

Consumer Group을 추가하여 처리량을 향상시킨다.

---

# 17.10 Queue-Based Processing

모든 장시간 작업은 Queue를 사용한다.

대상

- Research
- LLM
- Backtest
- Report
- Feature Generation

---

# 17.11 Workflow Scaling

Workflow는 Worker Pool 기반으로 실행한다.

```text
Workflow Queue

↓

Worker-1

Worker-2

Worker-3

Worker-4
```

---

# 17.12 AI Agent Scaling

Research Agent는 병렬 실행한다.

```text
Research

│

├── Technical Agent

├── Fundamental Agent

├── News Agent

├── Market Agent

├── Sector Agent

└── Risk Agent
```

모든 Agent는 독립적으로 확장 가능하다.

---

# 17.13 Database Scaling

PostgreSQL

지원 전략

- Read Replica
- Partitioning
- Connection Pool
- Index Optimization

```text
          Primary
             │
    ┌────────┴────────┐
    ▼                 ▼
Read Replica     Read Replica
```

---

# 17.14 Redis Scaling

Redis는 다음 전략을 사용한다.

- Cache Sharding
- Persistence
- Connection Pool
- Expiration Policy

---

# 17.15 Object Storage Scaling

MinIO

지원 기능

- Multi Bucket
- Object Versioning
- Replication
- Lifecycle Policy

---

# 17.16 Feature Store Scaling

Feature Store는 종목 및 기간 단위로 확장한다.

```text
Feature Store

├── Price Features

├── Technical Features

├── Fundamental Features

├── Risk Features

└── AI Features
```

---

# 17.17 LLM Scaling

AI Runtime은 Model Router를 통해 분산 처리한다.

```text
Prompt

↓

Model Router

↓

OpenAI

Claude

Gemini

Local LLM
```

모델 장애 시 다른 모델로 Failover할 수 있다.

---

# 17.18 Multi-Project Runtime

공통 Runtime을 사용한다.

```text
                  Shared Runtime

                         │

      ┌──────────────────┼──────────────────┐

      ▼                  ▼                  ▼

 AutoResearch-KR     Orchestra ETF     Orchestra Stock

                         │

                         ▼

                 Orchestra Crypto
```

Infrastructure는 공유한다.

---

# 17.19 Capacity Planning

다음 항목을 지속적으로 모니터링한다.

- CPU
- Memory
- Storage
- Event Volume
- Workflow Count
- Token Usage
- Prompt Count
- Active Research

---

# 17.20 Scaling Metrics

| Metric | Target |
|----------|--------|
| API Response | < 300 ms |
| Event Processing | < 1 sec |
| Workflow Queue | < 100 |
| Research Throughput | > 100 Jobs/hour |
| Backtest Throughput | > 20 Jobs/hour |
| CPU Utilization | < 70% |
| Memory Utilization | < 80% |

---

# 17.21 Auto Scaling Policy

자동 확장 조건

| Metric | Action |
|----------|--------|
| CPU > 70% | Add Worker |
| Queue > 100 | Add Worker |
| Memory > 80% | Scale Out |
| Event Lag > 1 min | Increase Consumers |

Scale-In은 일정 시간 동안 부하가 감소한 후 수행한다.

---

# 17.22 Resource Isolation

서비스 간 자원 격리

- Collector Pool
- Research Pool
- Backtest Pool
- Reporting Pool
- AI Pool

과도한 Backtest가 Research를 방해하지 않도록 한다.

---

# 17.23 Bottleneck Management

주요 병목 대상

- Database
- Event Bus
- LLM API
- Feature Store
- Object Storage

병목 발생 시

1. Metrics 확인
2. Scale Out
3. Load Redistribution
4. Capacity Increase

---

# 17.24 Scalability Testing

다음 테스트를 수행한다.

- Load Test
- Stress Test
- Spike Test
- Endurance Test
- Capacity Test
- Parallel Research Test
- Massive Backtest Test

---

# 17.25 Scalability Summary

AutoResearch-KR은 Event-Driven Architecture와 Stateless Service를 기반으로 수평 확장을 우선하는 구조를 채택한다.

모든 핵심 서비스는 독립적으로 확장 가능하며, Workflow와 Event Bus를 중심으로 병렬 처리한다.

공통 Runtime을 기반으로 AutoResearch-KR뿐 아니라 Orchestra-FI ETF, Stock, Crypto 프로젝트까지 동일한 플랫폼에서 운영할 수 있도록 설계한다.