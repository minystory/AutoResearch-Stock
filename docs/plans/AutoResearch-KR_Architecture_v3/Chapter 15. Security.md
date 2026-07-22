# Chapter 15. Security

---

# 15.1 Overview

Security Architecture는 AutoResearch-KR의 데이터, 서비스, 인프라 및 AI 자산을 보호하기 위한 보안 원칙과 기술을 정의한다.

본 시스템은 다음 보안 목표를 가진다.

- Confidentiality
- Integrity
- Availability
- Accountability
- Auditability
- Least Privilege
- Zero Trust

---

# 15.2 Security Principles

모든 서비스는 다음 원칙을 따른다.

- Zero Trust
- Defense in Depth
- Least Privilege
- Secure by Default
- Secure by Design
- Immutable Infrastructure
- Encryption Everywhere
- Continuous Monitoring

---

# 15.3 Security Architecture

```text
                    User
                     │
             Authentication
                     │
             Authorization
                     │
              FastAPI Gateway
                     │
      ┌──────────────┼──────────────┐
      ▼              ▼              ▼
 Workflow       Research       Portfolio
      │              │              │
      └──────────────┼──────────────┘
                     ▼
            Infrastructure Layer
                     │
      PostgreSQL / Redis / MinIO
```

---

# 15.4 Security Domains

보안은 다음 영역으로 구분한다.

| Domain | Description |
|---------|-------------|
| Identity | 사용자 인증 |
| Access Control | 권한 관리 |
| Network | 네트워크 보안 |
| Application | 애플리케이션 보안 |
| Data | 데이터 보안 |
| Infrastructure | 인프라 보안 |
| AI Security | AI 및 Prompt 보안 |
| Audit | 감사 및 추적 |

---

# 15.5 Authentication

사용자 인증 방식

- OAuth2
- OpenID Connect (선택)
- API Token
- Personal Access Token (PAT)

서비스 간 통신은 서비스 계정을 사용한다.

---

# 15.6 Authorization

RBAC(Role-Based Access Control)를 적용한다.

기본 역할

| Role | Permission |
|------|------------|
| Administrator | 전체 권한 |
| Researcher | 연구 및 실행 |
| Operator | 운영 및 모니터링 |
| Viewer | 조회 전용 |
| Service Account | 서비스 간 통신 |

---

# 15.7 API Security

FastAPI는 다음 정책을 적용한다.

- HTTPS Only
- JWT Authentication
- Rate Limiting
- Request Validation
- Response Validation
- Input Sanitization

---

# 15.8 Network Security

네트워크 원칙

- Internal Network 분리
- Public API 최소화
- Firewall
- TLS
- Private Container Network

외부 접근은 Dashboard와 API Gateway만 허용한다.

---

# 15.9 Secret Management

다음 정보는 Secret으로 관리한다.

- OpenAI API Key
- News API Key
- DART API Key
- Database Password
- Redis Password
- MinIO Access Key
- JWT Secret

Secret은 코드나 Git Repository에 저장하지 않는다.

---

# 15.10 Data Security

데이터 보안 원칙

- Encryption at Rest
- Encryption in Transit
- Backup Encryption
- Immutable Raw Data
- Version Control

민감 정보는 암호화하여 저장한다.

---

# 15.11 Database Security

PostgreSQL 정책

- TLS Connection
- Least Privilege User
- Read / Write 분리
- Backup Encryption
- Audit Logging

직접 SQL 접근은 제한한다.

---

# 15.12 Storage Security

MinIO 정책

- Bucket Policy
- Object Versioning
- Server-side Encryption
- Access Logging

---

# 15.13 Event Security

모든 Event는

- Immutable
- Versioned
- Signed
- Audit Logged

Payload에는 Secret을 포함하지 않는다.

---

# 15.14 AI Security

LLM 사용 시 다음 원칙을 따른다.

- Prompt Validation
- Response Validation
- Prompt Versioning
- Model Versioning
- Output Filtering

AI는 투자 결정을 직접 수행하지 않는다.

---

# 15.15 Prompt Security

Prompt는 자산(Asset)으로 관리한다.

관리 대상

- Prompt Version
- Prompt Owner
- Approval Status
- Last Modified

승인되지 않은 Prompt는 운영 환경에서 사용할 수 없다.

---

# 15.16 Strategy Security

전략 변경 정책

```text
Draft

↓

Review

↓

Approval

↓

Backtest

↓

Production
```

운영 전략은 승인 없이 변경할 수 없다.

---

# 15.17 Logging and Audit

감사 대상

- Login
- Strategy Update
- Prompt Update
- Workflow
- Event
- Configuration
- Deployment

Audit Log는 삭제할 수 없다.

---

# 15.18 Security Monitoring

모니터링 항목

- Failed Login
- Unauthorized Access
- API Error
- Secret Access
- Event Tampering
- Configuration Change

Prometheus 및 Grafana와 연계하여 시각화한다.

---

# 15.19 Security Incident Response

보안 사고 발생 시 절차

```text
Detection

↓

Classification

↓

Containment

↓

Investigation

↓

Recovery

↓

Post Incident Review
```

모든 사고는 Incident Report를 작성한다.

---

# 15.20 Supply Chain Security

외부 의존성 관리

- Dependency Scan
- License Check
- Image Scan
- SBOM(Software Bill of Materials)

정기적으로 취약점을 점검한다.

---

# 15.21 Container Security

Docker 정책

- Non-root User
- Read-only Filesystem (가능한 경우)
- Minimal Base Image
- Image Signing
- Vulnerability Scan

---

# 15.22 Configuration Security

설정 파일은 다음 원칙을 따른다.

- Version Control
- Environment Separation
- Secret 분리
- Change Audit

운영 환경 설정은 Git에 Secret을 포함하지 않는다.

---

# 15.23 Security Metrics

| Metric | Target |
|----------|--------|
| Failed Login Rate | < 1% |
| Secret Exposure | 0 |
| Critical Vulnerability | 0 |
| Unauthorized Access | 0 |
| TLS Coverage | 100% |
| Audit Coverage | 100% |

---

# 15.24 Security Testing

다음 테스트를 수행한다.

- Static Analysis (SAST)
- Dependency Scan
- Secret Scan
- Dynamic Analysis (DAST)
- Penetration Test
- Container Scan
- API Security Test

CI/CD 파이프라인에 통합하는 것을 권장한다.

---

# 15.25 Security Summary

AutoResearch-KR은 Zero Trust Architecture와 Defense in Depth 전략을 기반으로 보안 체계를 구성한다.

핵심 원칙은 다음과 같다.

- 인증(Authentication)
- 권한 관리(Authorization)
- 데이터 암호화
- Secret Management
- Prompt 및 AI 보안
- Audit Logging
- 공급망 보안
- 지속적인 모니터링
- 정기적인 보안 테스트

이를 통해 금융 데이터와 AI 연구 자산을 보호하고, 안정적이고 신뢰할 수 있는 AI 기반 투자 연구 플랫폼을 구현한다.