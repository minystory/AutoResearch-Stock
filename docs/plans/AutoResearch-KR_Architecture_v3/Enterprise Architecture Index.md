# Enterprise Architecture Index

---

# Document Information

| Item | Value |
|------|-------|
| Document | Enterprise Architecture Index |
| Architecture Version | AutoResearch-KR v3 |
| Version | 1.0 |
| Status | Approved |
| Owner | Architecture Board |
| Last Updated | 2026-07-15 |

---

# 1. Overview

## Purpose

본 문서는 AutoResearch-KR Enterprise Architecture Repository의 최상위 인덱스 문서이다.

모든 아키텍처 문서, ADR, Appendix, 개발 표준, 운영 표준 및 Governance 문서를 연결하는 Navigation Portal 역할을 수행한다.

목표는 다음과 같다.

- Architecture Repository Navigation
- Document Governance
- Traceability
- Version Management
- Enterprise Knowledge Base

---

# 2. Architecture Repository Structure

```text
Enterprise Architecture
│
├── Architecture v3
├── Chapters
├── Appendix
├── ADR
├── Development Standards
├── Operations
├── Governance
├── Review
└── Roadmap
```

---

# 3. Architecture Documents

## Core Architecture

| No | Document | Status |
|----|----------|--------|
| 01 | Chapter 1. Introduction | ✅ |
| 02 | Chapter 2. Architecture Principles | ✅ |
| 03 | Chapter 3. Overall System Architecture | ✅ |
| 04 | Chapter 4. Service Architecture | ✅ |
| 05 | Chapter 5. Domain Model | ✅ |
| 06 | Chapter 6. Layer Architecture | ✅ |
| 07 | Chapter 7. Event Driven Architecture | ✅ |
| 08 | Chapter 8. Workflow | ✅ |
| 09 | Chapter 9. Data Flow | ✅ |
| 10 | Chapter 10. Component Diagram | ✅ |
| 11 | Chapter 11. Sequence Diagram | ✅ |
| 12 | Chapter 12. C4 Model | ✅ |
| 13 | Chapter 13. Deployment Architecture | ✅ |
| 14 | Chapter 14. Reliability | ✅ |
| 15 | Chapter 15. Security | ✅ |
| 16 | Chapter 16. Monitoring | ✅ |
| 17 | Chapter 17. Scalability | ✅ |
| 18 | Chapter 18. Future Expansion | ✅ |

---

# 4. Appendix Documents

| Appendix | Document | Status |
|-----------|----------|--------|
| A | Architecture Decision Records | ✅ |
| B | Design Patterns Catalog | ✅ |
| C | Non-Functional Requirements | ✅ |
| D | Technology Standards | ✅ |
| E | Glossary & Terminology | ✅ |
| F | Risk Register | ✅ |
| G | Data Governance & AI Governance | ✅ |
| H | Operations Runbook & Disaster Recovery | ✅ |

---

# 5. Architecture Decision Records

## Core Design Decisions

| ADR | Title | Status |
|------|-------|--------|
| ADR-001 | Domain Driven Design | Approved |
| ADR-002 | Layered Architecture | Approved |
| ADR-003 | Event Driven Architecture | Approved |
| ADR-004 | Workflow Orchestrator | Approved |
| ADR-005 | CQRS | Approved |
| ADR-006 | Repository Pattern | Approved |
| ADR-007 | PostgreSQL | Approved |
| ADR-008 | Redis | Approved |
| ADR-009 | MinIO | Approved |
| ADR-010 | Feature Store | Approved |

---

## AI Platform

| ADR | Title |
|------|------|
| ADR-011 | Knowledge Graph |
| ADR-012 | Prompt Management |
| ADR-013 | Model Router |
| ADR-014 | AI Guardrail |
| ADR-015 | Multi-Agent Architecture |
| ADR-016 | Strategy DSL |

---

## Platform

| ADR | Title |
|------|------|
| ADR-017 | Plugin Architecture |
| ADR-018 | OpenTelemetry |
| ADR-019 | Prometheus + Grafana |
| ADR-020 | Docker Compose |
| ADR-021 | Future Kubernetes |

---

## Reliability

| ADR | Title |
|------|------|
| ADR-022 | Retry Policy |
| ADR-023 | Circuit Breaker |
| ADR-024 | Dead Letter Queue |
| ADR-025 | Event Replay |

---

## Governance

| ADR | Title |
|------|------|
| ADR-026 | Human Approval |
| ADR-027 | Versioning Strategy |
| ADR-028 | Security Model |
| ADR-029 | Governance Framework |
| ADR-030 | Shared Runtime Platform |

---

# 6. Development Standards

| Document | Purpose |
|-----------|---------|
| Technology Stack Specification | 기술 표준 |
| Coding Standards | 개발 표준 |
| API Design Guidelines | API 표준 |
| Architecture Review Checklist | 품질 검증 |
| Implementation Plan | 구현 계획 |
| Architecture Roadmap | 기술 로드맵 |

---

# 7. Architecture Traceability

```text
Business Requirements
          │
          ▼
Architecture Principles
          │
          ▼
Architecture Chapters
          │
          ▼
ADR
          │
          ▼
Implementation
          │
          ▼
Testing
          │
          ▼
Deployment
          │
          ▼
Operations
```

---

# 8. Architecture Dependency Map

```text
Architecture Principles
        │
        ▼
Domain Model
        │
        ▼
Layer Architecture
        │
        ▼
Workflow
        │
        ▼
Event Driven
        │
        ▼
Deployment
        │
        ▼
Monitoring
        │
        ▼
Operations
```

---

# 9. Governance Documents

| Category | Document |
|-----------|----------|
| AI Governance | Appendix G |
| Data Governance | Appendix G |
| Security | Chapter 15 |
| Monitoring | Chapter 16 |
| Reliability | Chapter 14 |
| Operations | Appendix H |

---

# 10. Quality Assurance

Architecture 품질은 다음 문서를 기준으로 검증한다.

- Architecture Review Checklist
- ADR
- Coding Standards
- API Design Guidelines
- Technology Stack Specification
- NFR
- Risk Register

---

# 11. Standards & Compliance

본 Architecture는 다음 표준을 참조한다.

| Standard | Scope |
|----------|-------|
| TOGAF | Enterprise Architecture |
| ISO/IEC 25010 | Software Quality |
| ISO/IEC 42001 | AI Management |
| NIST AI RMF | AI Risk Management |
| OWASP ASVS | Application Security |
| OpenTelemetry | Observability |
| OpenAPI 3.1 | API Standard |

---

# 12. Document Lifecycle

```text
Draft
   │
Review
   │
Approval
   │
Release
   │
Maintenance
   │
Archive
```

---

# 13. Versioning Policy

| Item | Policy |
|------|--------|
| Architecture | Semantic Versioning |
| ADR | Sequential Numbering |
| API | Major/Minor Version |
| Documents | Semantic Versioning |

---

# 14. Repository Organization

```text
docs/
│
├── architecture/
│   ├── chapters/
│   ├── appendix/
│   ├── adr/
│   ├── diagrams/
│   └── roadmap/
│
├── standards/
│
├── governance/
│
├── operations/
│
└── development/
```

---

# 15. Architecture Review Cycle

| Activity | Frequency |
|-----------|-----------|
| ADR Review | Monthly |
| Architecture Review | Quarterly |
| Security Review | Quarterly |
| Technology Review | Semi-Annual |
| Governance Review | Annual |

---

# 16. Enterprise Platform Scope

본 Architecture는 다음 프로젝트에서 공통으로 활용한다.

- AutoResearch-KR
- Orchestra-FI ETF
- Orchestra-FI Stock
- Orchestra-FI Crypto

공통 플랫폼 구성 요소

- Event Bus
- Workflow Engine
- Feature Store
- Knowledge Graph
- Prompt Registry
- Model Router
- Monitoring Platform
- Shared Runtime

---

# 17. Future Documentation

향후 추가 예정 문서

- Developer Guide
- User Guide
- Operations Manual
- Security Handbook
- AI Evaluation Guide
- Performance Benchmark Guide
- Plugin SDK Guide
- Data Catalog
- API Reference

---

# 18. Architecture Navigation Matrix

| 목적 | 참조 문서 |
|------|-----------|
| 전체 구조 이해 | Chapters 1~18 |
| 설계 의사결정 | ADR-001~030 |
| 개발 표준 | Coding Standards |
| API 설계 | API Design Guidelines |
| 기술 선택 | Technology Stack Specification |
| 구현 일정 | Implementation Plan |
| 중장기 계획 | Architecture Roadmap |
| 품질 검증 | Architecture Review Checklist |
| 운영 | Appendix H |
| AI/Data 거버넌스 | Appendix G |

---

# 19. Summary

Enterprise Architecture Index는 AutoResearch-KR의 모든 설계 산출물을 통합하는 최상위 Navigation Portal이다.

본 문서는 Architecture Repository의 단일 진입점(Single Entry Point)으로 사용되며, 설계, 개발, 테스트, 운영, 거버넌스 전 과정에서 필요한 문서를 체계적으로 연결한다.

또한 본 인덱스는 AutoResearch-KR뿐 아니라 Orchestra-FI ETF, Stock, Crypto 프로젝트까지 확장 가능한 Enterprise Architecture Repository의 기준 문서로 유지한다.