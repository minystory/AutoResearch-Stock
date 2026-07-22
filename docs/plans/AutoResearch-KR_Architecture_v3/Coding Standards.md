# Coding Standards

---

# Document Information

| Item | Value |
|------|-------|
| Document | Coding Standards |
| Architecture Version | AutoResearch-KR v3 |
| Version | 1.0 |
| Status | Approved |
| Owner | Architecture Board |
| Last Updated | 2026-07-15 |

---

# 1. Overview

## Purpose

본 문서는 AutoResearch-KR 프로젝트의 소스 코드 품질, 일관성 및 유지보수성을 확보하기 위한 공식 Coding Standards를 정의한다.

본 표준은 다음 영역에 적용된다.

- Python Code
- API
- AI Agent
- Workflow
- Event
- Database
- Infrastructure
- Test Code
- Documentation

---

# 2. Coding Principles

모든 코드는 다음 원칙을 따른다.

- Readability First
- Simplicity
- SOLID
- DRY
- KISS
- YAGNI
- Explicit over Implicit
- Testability
- Maintainability

---

# 3. Python Standard

지원 버전

- Python 3.12+

필수 규칙

- PEP8
- PEP257
- Type Hint 필수
- UTF-8 Encoding

---

# 4. Formatting

자동 포맷터 사용

- Black
- Ruff Format

설정

```python
line-length = 100
```

---

# 5. Import Rules

Import 순서

```python
# Standard Library

import os
import pathlib

# Third Party

import fastapi
import sqlalchemy

# Local

from app.domain.user import User
```

isort 사용

---

# 6. Naming Convention

## Module

```text
snake_case.py
```

예

```
strategy_service.py
```

---

## Package

```
workflow
strategy
research
```

---

## Class

```python
class StrategyEngine:
```

PascalCase 사용

---

## Function

```python
def calculate_score():
```

snake_case 사용

---

## Variable

```python
strategy_name
```

---

## Constant

```python
MAX_RETRY
```

UPPER_CASE 사용

---

## Private

```python
_internal_method()
```

---

# 7. Type Hint

필수

```python
def calculate(
    value: float
) -> float:
```

금지

```python
def calculate(value):
```

---

# 8. Docstring

Google Style 사용

```python
def predict(data: DataFrame) -> Prediction:
    """
    Execute prediction.

    Args:
        data:

    Returns:
        Prediction
    """
```

---

# 9. Class Design

한 클래스는 하나의 책임만 가진다.

좋은 예

```python
StrategyService
```

나쁜 예

```python
StrategyServiceAndRepository
```

---

# 10. Function Rules

함수는

- 30줄 이하 권장
- 한 가지 역할
- 부작용 최소화

---

# 11. Exception Handling

사용

```python
try:
    ...
except StrategyError:
    ...
```

금지

```python
except:
```

---

# 12. Logging

print() 사용 금지

사용

```python
logger.info()

logger.warning()

logger.error()
```

---

# 13. Configuration

환경 변수 사용

```python
DATABASE_URL
```

코드 내부에 비밀번호 금지

---

# 14. Dependency Injection

직접 생성 금지

```python
service = StrategyService()
```

권장

```python
Depends()

Factory
```

---

# 15. Domain Rules

Domain은

- FastAPI 의존 금지
- Database 의존 금지
- Redis 의존 금지

Domain은 Pure Python 유지

---

# 16. Repository Pattern

Repository는

- CRUD만 담당

비즈니스 로직 금지

---

# 17. Service Layer

Service는

- Business Logic

담당

Repository 직접 호출

---

# 18. API Layer

API는

- Validation
- Authentication
- Response

만 담당

---

# 19. Workflow

Workflow는

- Orchestration

만 담당

Business Logic 금지

---

# 20. Event

Event는 Immutable

예

```python
ResearchCompleted
```

---

# 21. Async Rules

I/O 작업은

```python
async
await
```

사용

CPU 작업은 Worker 사용

---

# 22. Database

ORM

SQLAlchemy

Migration

Alembic

Raw SQL 최소화

---

# 23. SQL Rules

항상 Parameter Binding

금지

```sql
SELECT * FROM USER WHERE ID="""+id
```

---

# 24. Security

금지

- Hard Coding Password
- Secret Commit
- Plain Text Token

필수

- JWT
- HTTPS
- RBAC

---

# 25. AI Development Rules

Prompt

Version 관리

Model

Version 관리

Output

Schema Validation

Hallucination

Confidence Score 기록

---

# 26. Multi-Agent Rules

Agent는

Stateless

통신은

Event 기반

---

# 27. Testing Standards

Framework

pytest

Coverage

85% 이상

---

# 28. Unit Test

AAA Pattern

Arrange

Act

Assert

---

# 29. Integration Test

Repository

Workflow

API

Event

모두 테스트

---

# 30. Performance

N+1 Query 금지

Cache 고려

Bulk Insert 사용

---

# 31. Documentation

Public Method

Docstring 필수

ADR 변경 시

문서 업데이트

---

# 32. Git Rules

Branch

```
feature/
bugfix/
hotfix/
```

Commit

Conventional Commits

예

```
feat:

fix:

docs:

refactor:
```

---

# 33. Code Review Checklist

- Readability
- Type Hint
- Test
- Security
- Performance
- Logging
- Documentation

---

# 34. Static Analysis

필수

- Ruff
- mypy
- Bandit

권장

- SonarQube

---

# 35. Quality Gate

Merge 조건

- Ruff Pass
- Black Pass
- mypy Pass
- Test Pass
- Coverage 85%
- Security Scan Pass

---

# 36. Anti-Patterns

금지

- God Object
- Long Method
- Deep Nesting
- Duplicate Code
- Circular Dependency
- Hidden Side Effect
- Hard Coding

---

# 37. AI Code Review

AI가 생성한 코드는 반드시 사람이 검토한다.

검토 항목

- 정확성
- 보안
- 성능
- 유지보수성
- Architecture 준수

---

# 38. Architecture Compliance

모든 코드는 다음 문서를 준수한다.

- Architecture v3
- ADR
- Technology Stack Specification
- API Design Guidelines
- Architecture Review Checklist

---

# 39. Continuous Improvement

분기마다 Coding Standards를 검토한다.

변경은 ADR 승인 후 적용한다.

---

# 40. Summary

Coding Standards는 AutoResearch-KR 프로젝트의 공식 개발 표준이다.

모든 코드는 본 문서와 Architecture v3, ADR 및 Technology Stack Specification을 준수해야 하며, 자동화된 품질 게이트와 코드 리뷰를 통해 지속적으로 관리한다.

본 표준은 AutoResearch-KR뿐 아니라 Orchestra-FI ETF, Stock, Crypto 프로젝트에서도 공통으로 적용 가능한 Enterprise Coding Standard로 유지한다.