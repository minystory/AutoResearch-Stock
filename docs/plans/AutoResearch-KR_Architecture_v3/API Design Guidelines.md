# API Design Guidelines

---

# Document Information

| Item | Value |
|------|-------|
| Document | API Design Guidelines |
| Architecture Version | AutoResearch-KR v3 |
| Version | 1.0 |
| Status | Approved |
| Owner | Architecture Board |
| Last Updated | 2026-07-15 |

---

# 1. Overview

## Purpose

본 문서는 AutoResearch-KR의 모든 HTTP API에 대한 설계 원칙과 구현 표준을 정의한다.

API는 다음 목표를 만족해야 한다.

- Consistency
- Simplicity
- Predictability
- Backward Compatibility
- Security
- Observability
- Scalability

본 문서는 AutoResearch-KR뿐 아니라 Orchestra-FI Platform 전체에서 공통 API 표준으로 사용한다.

---

# 2. API Principles

모든 API는 다음 원칙을 따른다.

- API First
- RESTful Design
- Resource Oriented
- Stateless
- Secure by Default
- Versioned
- Idempotent
- Observable

---

# 3. API Architecture

```text
Client
    │
    ▼
API Gateway
    │
    ▼
FastAPI
    │
    ▼
Application Service
    │
    ▼
Domain Layer
    │
    ▼
Repository
```

---

# 4. Base URL

```
/api/v1
```

예

```
/api/v1/research
/api/v1/strategy
/api/v1/workflow
/api/v1/feature
```

---

# 5. Resource Naming

Resource는 복수형 명사를 사용한다.

예

```
/strategies
/workflows
/researches
/features
/models
/prompts
```

금지

```
/getStrategy
/doResearch
```

---

# 6. HTTP Methods

| Method | Purpose |
|----------|---------|
| GET | 조회 |
| POST | 생성 |
| PUT | 전체 수정 |
| PATCH | 부분 수정 |
| DELETE | 삭제 |

---

# 7. URI Design

좋은 예

```
GET /strategies

GET /strategies/{id}

POST /strategies
```

나쁜 예

```
GET /getStrategy

POST /createStrategy
```

---

# 8. Versioning

URI Versioning 사용

```
/api/v1
```

Major 변경 시

```
/api/v2
```

---

# 9. Request Format

JSON 사용

예

```json
{
  "strategy_name": "Momentum",
  "market": "KR"
}
```

---

# 10. Response Format

모든 응답은 동일한 구조를 사용한다.

```json
{
  "success": true,
  "data": {},
  "message": "",
  "timestamp": "2026-07-15T12:00:00Z",
  "request_id": "uuid"
}
```

---

# 11. Error Response

```json
{
  "success": false,
  "error": {
    "code": "RESEARCH_NOT_FOUND",
    "message": "Research not found"
  },
  "request_id": "uuid"
}
```

---

# 12. HTTP Status Codes

| Code | Meaning |
|------|---------|
| 200 | OK |
| 201 | Created |
| 202 | Accepted |
| 204 | No Content |
| 400 | Bad Request |
| 401 | Unauthorized |
| 403 | Forbidden |
| 404 | Not Found |
| 409 | Conflict |
| 422 | Validation Error |
| 429 | Too Many Requests |
| 500 | Internal Server Error |

---

# 13. Pagination

Request

```
?page=1&size=20
```

Response

```json
{
  "items": [],
  "page": 1,
  "size": 20,
  "total": 135
}
```

---

# 14. Filtering

예

```
?status=ACTIVE

?market=KR

?type=ETF
```

---

# 15. Sorting

```
?sort=name

?sort=-created_at
```

---

# 16. Search

```
?q=momentum
```

---

# 17. Validation

Pydantic 사용

모든 입력값 Validation

필수

- Length
- Range
- Enum
- Pattern

---

# 18. Authentication

표준

JWT Bearer Token

```
Authorization:

Bearer <token>
```

---

# 19. Authorization

RBAC 적용

예

- Admin
- Researcher
- Operator
- Viewer

---

# 20. Idempotency

POST 재시도는 Idempotency-Key 지원

```
Idempotency-Key:

uuid
```

---

# 21. Correlation ID

모든 요청

```
X-Request-ID
```

지원

---

# 22. API Documentation

OpenAPI 3.1 사용

Swagger UI 자동 생성

Redoc 지원

---

# 23. Rate Limiting

예

```
100 requests/min
```

429 반환

---

# 24. Caching

GET

ETag

Cache-Control

지원

---

# 25. Async API

장시간 작업

```
POST

/workflows
```

응답

```
202 Accepted
```

결과 조회

```
GET

/workflows/{id}
```

---

# 26. AI API Guidelines

AI 응답은 반드시

- Prompt Version
- Model Version
- Confidence Score

포함

예

```json
{
  "answer": "...",
  "confidence": 0.94,
  "model_version": "gpt-5.5",
  "prompt_version": "v3.2"
}
```

---

# 27. Workflow API

예

```
POST

/workflows

GET

/workflows/{id}

POST

/workflows/{id}/cancel
```

---

# 28. Event API

Event Publish

```
POST

/events
```

Event 조회

```
GET

/events
```

---

# 29. Strategy API

```
GET

/strategies

POST

/strategies

GET

/strategies/{id}

PATCH

/strategies/{id}
```

---

# 30. Research API

```
POST

/research

GET

/research/{id}

POST

/research/{id}/approve
```

---

# 31. Feature API

```
GET

/features

POST

/features
```

---

# 32. Monitoring API

```
GET

/health

GET

/metrics

GET

/version
```

---

# 33. Security

필수

- HTTPS
- JWT
- RBAC
- Input Validation
- Output Encoding
- Secret Management

---

# 34. Observability

모든 API

Metrics

Logs

Trace

Request ID

수집

---

# 35. API Lifecycle

```text
Design
   │
Review
   │
Develop
   │
Test
   │
Deploy
   │
Monitor
   │
Deprecate
```

---

# 36. Version Compatibility

Minor Version

Backward Compatible

Major Version

Breaking Change 허용

---

# 37. API Deprecation

Deprecated Header 사용

최소 6개월 유지

Migration Guide 제공

---

# 38. Testing

필수

- Unit Test
- Integration Test
- Contract Test
- Load Test
- Security Test

---

# 39. Quality Gate

배포 조건

- OpenAPI Validation Pass
- Contract Test Pass
- Security Scan Pass
- Performance Test Pass
- Documentation Updated

---

# 40. Anti-Patterns

금지

- Verb 기반 URI
- HTTP Status 오용
- 비일관된 Response
- Hard-coded Error Message
- API Version 미관리
- Business Logic를 Controller에 구현

---

# 41. Architecture Compliance

API는 다음 문서를 준수한다.

- Architecture v3
- ADR
- Coding Standards
- Technology Stack Specification
- Architecture Review Checklist

---

# 42. Future Evolution

Phase 1

- REST API

Phase 2

- Async Workflow API
- Event API

Phase 3

- GraphQL (선택)
- WebSocket

Phase 4

- gRPC Internal API
- API Gateway Federation
- Service Mesh Integration

---

# 43. Summary

API Design Guidelines는 AutoResearch-KR의 공식 API 설계 표준이다.

모든 API는 본 문서의 설계 원칙과 표준을 준수해야 하며, RESTful 구조, 일관된 응답 형식, 강력한 보안, OpenAPI 기반 문서화 및 관찰성을 기본으로 한다.

본 표준은 AutoResearch-KR뿐 아니라 Orchestra-FI ETF, Stock, Crypto 프로젝트까지 공통으로 적용 가능한 Enterprise API Governance Standard로 유지한다.