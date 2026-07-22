# Technology Stack Specification

---

# Document Information

| Item | Value |
|------|-------|
| Document | Technology Stack Specification |
| Architecture Version | AutoResearch-KR v3 |
| Version | 1.0 |
| Status | Approved |
| Owner | Architecture Board |
| Last Updated | 2026-07-15 |

---

# 1. Overview

## Purpose

본 문서는 AutoResearch-KR에서 사용하는 기술 스택, 프레임워크, 라이브러리 및 인프라 표준을 정의한다.

목표는 다음과 같다.

- 기술 표준화
- 개발 환경 일관성 확보
- 운영 안정성 향상
- 유지보수성 향상
- 향후 Orchestra Platform 전체에서 재사용 가능한 Enterprise Technology Baseline 제공

---

# 2. Technology Principles

모든 기술은 다음 원칙에 따라 선정한다.

- Open Source First
- Python First
- Container First
- API First
- Cloud Native Ready
- Event Driven
- AI Native
- Observability by Default
- Security by Default

---

# 3. Architecture Stack

```text
Presentation
        │
Application
        │
Workflow
        │
Domain
        │
Infrastructure
        │
Data Platform
        │
AI Platform
        │
Runtime Platform
```

---

# 4. Programming Language

| Technology | Standard |
|------------|----------|
| Python | 3.12 LTS 이상 |
| SQL | PostgreSQL 16 |
| YAML | Docker / CI Configuration |
| Markdown | Architecture Documentation |
| Bash | Linux Automation |
| PowerShell | Windows Automation (선택) |

### Coding Style

- PEP8
- Type Hint 필수
- Ruff
- Black
- isort

---

# 5. Backend Framework

| Technology | Purpose |
|------------|---------|
| FastAPI | REST API |
| Uvicorn | ASGI Server |
| Pydantic v2 | Validation |
| SQLAlchemy 2.x | ORM |
| Alembic | Migration |
| Dependency Injector | DI (선택) |

---

# 6. Workflow Platform

| Technology | Purpose |
|------------|---------|
| Internal Workflow Engine | Workflow Orchestration |
| AsyncIO | Async Execution |
| APScheduler | Scheduler |
| Celery (Optional) | Background Tasks |

---

# 7. Database Platform

| Technology | Version |
|------------|---------|
| PostgreSQL | 16.x |
| pgvector | 최신 안정 버전 |
| Redis | 7.x |
| MinIO | 최신 LTS |

### PostgreSQL Extensions

- pgvector
- uuid-ossp
- pgcrypto

---

# 8. AI Platform

| Component | Technology |
|------------|------------|
| Model Router | Internal Router |
| Prompt Registry | PostgreSQL |
| Agent Runtime | Python |
| Explain Engine | Internal |
| Strategy Engine | Python |
| Knowledge Graph | PostgreSQL + Graph Layer |

지원 모델

- GPT
- Claude
- Gemini
- Qwen
- GLM
- DeepSeek
- Kimi
- MiniMax
- Local GGUF Models (선택)

---

# 9. Data Platform

| Component | Technology |
|------------|------------|
| Feature Store | PostgreSQL |
| Metadata Registry | PostgreSQL |
| Object Storage | MinIO |
| Data Validation | Great Expectations (선택) |
| Data Lineage | OpenLineage (향후) |

---

# 10. Event Platform

| Technology | Purpose |
|------------|---------|
| Internal Event Bus | Domain Events |
| Redis Pub/Sub | Event Distribution |
| RabbitMQ (Future) | Message Queue |
| Kafka (Enterprise) | High Throughput Streaming |

---

# 11. API Standards

| Technology | Purpose |
|------------|---------|
| REST API | 기본 인터페이스 |
| OpenAPI 3.1 | API 문서 |
| JSON | 데이터 포맷 |
| JWT | 인증 |
| OAuth2 | 향후 외부 인증 |

---

# 12. Security Stack

| Technology | Purpose |
|------------|---------|
| JWT | Authentication |
| RBAC | Authorization |
| TLS 1.3 | Transport Encryption |
| Docker Secrets | Secret Management |
| bcrypt | Password Hashing |
| HTTPS | Secure Communication |

향후

- OIDC
- Vault
- OPA (Open Policy Agent)

---

# 13. Observability Stack

| Technology | Purpose |
|------------|---------|
| OpenTelemetry | Metrics / Logs / Traces |
| Prometheus | Metrics |
| Grafana | Dashboard |
| Loki (Future) | Log Aggregation |
| Tempo (Future) | Distributed Tracing |

---

# 14. DevOps Stack

| Technology | Purpose |
|------------|---------|
| Git | Version Control |
| GitHub | Source Repository |
| GitHub Actions | CI/CD |
| Docker Compose | Local Runtime |
| Kubernetes (Future) | Orchestration |
| Helm (Future) | Deployment |

---

# 15. Development Tools

| Tool | Purpose |
|------|---------|
| VS Code | IDE |
| Cursor (Optional) | AI IDE |
| OpenCode | AI Coding Agent |
| Ruff | Linter |
| Black | Formatter |
| isort | Import Sorting |
| mypy | Static Type Checking |
| pre-commit | Git Hooks |

---

# 16. Testing Stack

| Technology | Purpose |
|------------|---------|
| pytest | Unit Test |
| pytest-asyncio | Async Test |
| pytest-cov | Coverage |
| httpx | API Test |
| Faker | Test Data |
| Locust | Load Test |
| k6 (Future) | Performance Test |

---

# 17. Documentation Stack

| Technology | Purpose |
|------------|---------|
| Markdown | Documentation |
| Mermaid | Diagram |
| PlantUML (Optional) | Architecture Diagram |
| MkDocs (Future) | Documentation Site |

---

# 18. Runtime Environment

## Development

- Windows 11
- Ubuntu 24.04 LTS (WSL2 가능)
- Docker Desktop

## Test

- Ubuntu Server 24.04 LTS
- Docker Compose

## Production

- Ubuntu Server 24.04 LTS
- Docker Compose
- Kubernetes (Future)

---

# 19. Version Management

| Component | Strategy |
|------------|----------|
| Python | Minor Version Lock |
| FastAPI | Stable Release |
| PostgreSQL | LTS |
| Redis | Stable |
| Docker | Stable |
| API | Semantic Versioning |
| ADR | Sequential Numbering |

---

# 20. Technology Selection Criteria

기술 선정 기준

- 장기 지원(LTS)
- 오픈소스 우선
- 활발한 커뮤니티
- 높은 안정성
- Python 생태계 호환성
- Enterprise 적용 사례
- 확장성
- 보안성

---

# 21. Technology Lifecycle

```text
Evaluate
     │
     ▼
Prototype
     │
     ▼
Architecture Review
     │
     ▼
Approval
     │
     ▼
Production
     │
     ▼
Deprecation
```

---

# 22. Approved Technology Matrix

| Category | Standard | Status |
|----------|----------|--------|
| Language | Python 3.12 | Approved |
| Backend | FastAPI | Approved |
| Database | PostgreSQL 16 | Approved |
| Cache | Redis 7 | Approved |
| Storage | MinIO | Approved |
| Container | Docker Compose | Approved |
| Monitoring | OpenTelemetry | Approved |
| Metrics | Prometheus | Approved |
| Dashboard | Grafana | Approved |

---

# 23. Future Technology Roadmap

## Phase 1

- Docker Compose
- FastAPI
- PostgreSQL
- Redis
- MinIO

## Phase 2

- Prompt Registry
- Feature Store
- Knowledge Graph
- Multi-Agent Runtime

## Phase 3

- OpenTelemetry
- Grafana
- AI Governance
- Event Replay

## Phase 4

- Kubernetes
- Helm
- GitOps
- Service Mesh
- Open Policy Agent
- OpenLineage
- Vector Database Scaling

---

# 24. Technology Deprecation Policy

기술 스택 변경은 Architecture Review Board의 승인 후 진행한다.

다음 조건에서 교체를 검토한다.

- 보안 취약점
- LTS 종료
- 성능 문제
- 유지보수 중단
- 상위 대체 기술 등장

모든 변경은 ADR 및 Version Registry에 기록한다.

---

# 25. Summary

Technology Stack Specification은 AutoResearch-KR의 공식 기술 표준 문서이다.

모든 개발과 운영은 본 문서에서 정의한 기술 스택과 버전 정책을 준수하며, Architecture Review 및 ADR 절차를 통해 변경을 관리한다.

이 문서는 AutoResearch-KR뿐 아니라 Orchestra-FI ETF, Stock, Crypto 프로젝트까지 공통으로 적용 가능한 Enterprise Technology Standard를 제공한다.