# Chapter 13. Deployment Architecture

---

# 13.1 Overview

Deployment Architecture는 AutoResearch-KR 시스템을 개발, 테스트 및 운영 환경에 배포하기 위한 구조를 정의한다.

본 시스템은 Container 기반 배포를 기본 원칙으로 하며, Docker Compose를 기본 환경으로 사용하고 향후 Kubernetes 환경으로 확장 가능하도록 설계한다.

Deployment Architecture는 다음 목표를 가진다.

- High Availability
- Scalability
- Maintainability
- Fault Isolation
- Observability
- Reproducibility

---

# 13.2 Deployment Principles

모든 배포는 다음 원칙을 따른다.

- Container First
- Immutable Infrastructure
- Infrastructure as Code
- Configuration as Code
- Stateless Services
- Environment Separation
- Health Check
- Graceful Shutdown

---

# 13.3 Deployment Environments

| Environment | Purpose |
|--------------|---------|
| Local Development | 개발 |
| Integration Test | 통합 테스트 |
| Staging | 운영 전 검증 |
| Production | 실제 운영 |

---

# 13.4 High-Level Deployment

```text
                    User
                     │
                     ▼
              Dashboard (Web)
                     │
                     ▼
                FastAPI Service
                     │
                     ▼
           Workflow Orchestrator
                     │
                     ▼
                 Event Bus
       ┌─────────────┼─────────────┐
       ▼             ▼             ▼
  Collector      Research      Portfolio
       │             │             │
       └─────────────┼─────────────┘
                     ▼
              PostgreSQL
                 Redis
                 MinIO
```

---

# 13.5 Container Architecture

```text
Docker Network

├── dashboard
├── api
├── workflow
├── collector
├── universe
├── indicator
├── research
├── rule-engine
├── portfolio
├── backtest
├── reporting
├── memory
├── postgres
├── redis
├── minio
├── prometheus
└── grafana
```

---

# 13.6 Service Deployment

| Service | Container |
|----------|-----------|
| Dashboard | dashboard |
| API | api |
| Workflow | workflow |
| Collector | collector |
| Universe | universe |
| Indicator | indicator |
| Research | research |
| Rule Engine | rule-engine |
| Portfolio | portfolio |
| Backtest | backtest |
| Reporting | reporting |
| Memory | memory |

모든 Service는 독립적으로 배포 가능해야 한다.

---

# 13.7 Infrastructure Deployment

## PostgreSQL

용도

- Raw Data
- Feature Store
- Portfolio
- Statistics
- Metadata

---

## Redis

용도

- Cache
- Distributed Lock
- Session
- Job Queue

---

## MinIO

저장 대상

- Reports
- Charts
- Research Artifact
- Export Files

---

## Event Bus

기능

- Publish
- Subscribe
- Retry
- Dead Letter Queue
- Replay

---

# 13.8 Network Architecture

```text
Internet
     │
     ▼
Dashboard
     │
     ▼
FastAPI
     │
────────────────────────────────
Internal Docker Network
────────────────────────────────
Collector
Research
Portfolio
Workflow
Reporting
Backtest
Memory
────────────────────────────────
     │
     ▼
PostgreSQL
Redis
MinIO
```

외부에서는 Dashboard와 API만 접근 가능하다.

---

# 13.9 Environment Variables

환경 변수는 코드에 포함하지 않는다.

예시

```text
POSTGRES_HOST
POSTGRES_PORT
POSTGRES_USER
POSTGRES_PASSWORD

REDIS_HOST

MINIO_ENDPOINT

OPENAI_API_KEY

NEWS_API_KEY

DART_API_KEY

LOG_LEVEL
```

Secrets는 별도 관리한다.

---

# 13.10 Configuration Management

설정은 계층적으로 관리한다.

```text
config/

base.yaml

development.yaml

staging.yaml

production.yaml

strategy.yaml

prompt.yaml
```

---

# 13.11 Volume Structure

Persistent Volume

```text
data/

postgres/

redis/

minio/

logs/

reports/

artifacts/

backtest/
```

---

# 13.12 Logging Architecture

모든 Container는 구조화된 로그를 출력한다.

로그 유형

- Application Log
- Audit Log
- Event Log
- Workflow Log
- Error Log

로그는 중앙에서 수집 가능해야 한다.

---

# 13.13 Monitoring Architecture

Prometheus가 Metrics를 수집한다.

```text
Service

↓

Metrics Endpoint

↓

Prometheus

↓

Grafana

↓

Dashboard
```

---

# 13.14 Health Check

모든 Container는 Health Endpoint를 제공한다.

예시

```text
GET /health

{
  "status": "UP"
}
```

Health Check 대상

- Database
- Redis
- Event Bus
- External API
- Storage

---

# 13.15 Resource Allocation

권장 최소 사양

| Component | CPU | Memory |
|------------|----:|-------:|
| Dashboard | 1 Core | 512MB |
| FastAPI | 2 Core | 2GB |
| Workflow | 2 Core | 2GB |
| Research | 4 Core | 4GB |
| PostgreSQL | 2 Core | 4GB |
| Redis | 1 Core | 1GB |
| MinIO | 1 Core | 2GB |

실제 운영 환경에 따라 조정 가능하다.

---

# 13.16 Startup Order

```text
PostgreSQL

↓

Redis

↓

MinIO

↓

Event Bus

↓

Workflow

↓

Collector

↓

Research

↓

Portfolio

↓

Reporting

↓

Dashboard
```

Infrastructure가 먼저 시작되어야 한다.

---

# 13.17 Shutdown Order

```text
Dashboard

↓

Reporting

↓

Research

↓

Workflow

↓

Collector

↓

Event Bus

↓

Redis

↓

PostgreSQL
```

진행 중인 Workflow는 정상 종료(Graceful Shutdown) 후 종료한다.

---

# 13.18 Backup Strategy

백업 대상

- PostgreSQL
- MinIO
- Configuration
- Strategy
- Reports

백업 정책

| Target | Frequency |
|----------|-----------|
| Database | Daily |
| MinIO | Daily |
| Config | Git Version |
| Reports | Weekly |

---

# 13.19 Disaster Recovery

장애 발생 시 절차

```text
Failure

↓

Health Check

↓

Restart Container

↓

Restore Volume

↓

Resume Workflow
```

Recovery는 마지막 성공 지점부터 재개한다.

---

# 13.20 Security Architecture

보안 원칙

- HTTPS
- RBAC
- Secret Management
- TLS
- Least Privilege
- Audit Logging

API Key는 이미지나 코드에 포함하지 않는다.

---

# 13.21 Scalability

확장 가능한 서비스

- Collector
- Research
- Backtest
- Reporting

수평 확장을 지원한다.

```text
Research-1

Research-2

Research-3
```

Event Bus가 부하를 분산한다.

---

# 13.22 Deployment Pipeline

```text
Git

↓

CI

↓

Test

↓

Build Docker Image

↓

Push Registry

↓

Deploy

↓

Health Check

↓

Ready
```

자동화된 배포를 권장한다.

---

# 13.23 Deployment Summary

AutoResearch-KR은 Container 기반의 Deployment Architecture를 채택한다.

모든 서비스는 독립적으로 배포 가능하며 Event Bus를 중심으로 통신한다.

Deployment는 Docker Compose를 기본으로 시작하며, 향후 Kubernetes 환경으로 확장 가능하도록 설계한다.

운영 환경은 고가용성, 관측성, 보안성 및 재현성을 목표로 하며, Infrastructure as Code와 Configuration as Code 원칙을 준수한다.