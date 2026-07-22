# Chapter 14. Reliability

---

# 14.1 Overview

Reliability는 AutoResearch-KR이 장시간 안정적으로 동작하고, 장애 발생 시에도 데이터 손실 없이 서비스를 지속할 수 있도록 보장하는 아키텍처를 정의한다.

본 시스템은 다음 목표를 가진다.

- High Availability
- Fault Tolerance
- Graceful Degradation
- Automatic Recovery
- Data Integrity
- Idempotent Processing
- Observability
- Auditability

---

# 14.2 Reliability Principles

모든 서비스는 다음 원칙을 따른다.

- Fail Fast
- Retry Automatically
- Recover Automatically
- No Single Point of Failure
- Event Replay
- Immutable Data
- Stateless Service
- Idempotent Processing

---

# 14.3 Reliability Architecture

```text
                Workflow

                    │

                    ▼

               Event Bus

     ┌──────────────┼───────────────┐

     ▼              ▼               ▼

Collector      Research      Portfolio

     │              │               │

     └──────────────┼───────────────┘

                    ▼

              Retry Manager

                    ▼

           Dead Letter Queue

                    ▼

           Recovery Manager
```

---

# 14.4 Failure Categories

| Category | Example |
|-----------|---------|
| External Failure | API Timeout |
| Infrastructure Failure | Database Down |
| Service Failure | Exception |
| Event Failure | Publish 실패 |
| Data Failure | Invalid Data |
| AI Failure | LLM Timeout |
| Workflow Failure | Job 실패 |

---

# 14.5 Failure Detection

모든 서비스는 장애를 즉시 감지해야 한다.

감지 방법

- Health Check
- Timeout
- Exception
- Metrics
- Missing Event
- Queue Monitoring

---

# 14.6 Retry Policy

Retry는 Exponential Backoff를 사용한다.

| Attempt | Delay |
|----------|------:|
| 1 | 즉시 |
| 2 | 5초 |
| 3 | 30초 |
| 4 | 2분 |
| 5 | Dead Letter Queue |

Retry 가능한 작업

- API 호출
- Event Publish
- Database Connection
- Object Storage
- LLM 요청

---

# 14.7 Timeout Policy

모든 외부 요청에는 Timeout을 적용한다.

| Service | Timeout |
|----------|---------|
| KRX API | 30 sec |
| DART API | 30 sec |
| News API | 20 sec |
| LLM API | 120 sec |
| Database | 10 sec |

Timeout 이후 Retry를 수행한다.

---

# 14.8 Circuit Breaker

외부 서비스 장애 시 Circuit Breaker를 적용한다.

```text
Closed

↓

Failure

↓

Open

↓

Wait

↓

Half Open

↓

Success

↓

Closed
```

Circuit Breaker 대상

- LLM
- News API
- DART
- KRX
- Broker API

---

# 14.9 Dead Letter Queue

Retry 실패한 Event는 DLQ에 저장한다.

```text
Event

↓

Retry

↓

Retry

↓

Retry

↓

Dead Letter Queue

↓

Administrator Review
```

---

# 14.10 Event Replay

모든 Event는 Replay 가능해야 한다.

목적

- Recovery
- Debugging
- Audit
- Backtest
- Reprocessing

```text
Stored Event

↓

Replay

↓

Subscriber
```

---

# 14.11 Workflow Recovery

Workflow는 실패한 지점부터 재개한다.

```text
Workflow

↓

Failure

↓

Save State

↓

Restart

↓

Resume
```

---

# 14.12 Data Integrity

모든 데이터는 무결성을 유지해야 한다.

원칙

- Immutable Raw Data
- Append Only
- Version Control
- Foreign Key
- Check Constraint
- Validation

---

# 14.13 Idempotency

동일 Event가 여러 번 전달되어도 결과는 동일해야 한다.

```text
Receive Event

↓

Check Event ID

↓

Already Processed?

↓

Ignore
```

---

# 14.14 Graceful Degradation

일부 서비스 장애 시 핵심 기능은 계속 제공한다.

예시

| Failure | Action |
|----------|--------|
| News API Down | 뉴스 분석 제외 |
| LLM Timeout | 규칙 기반 분석 수행 |
| Dashboard Down | Workflow 지속 |
| Reporting 실패 | Report 재생성 예약 |

---

# 14.15 High Availability

중요 서비스는 고가용성을 지원한다.

- PostgreSQL Replication
- Redis Persistence
- MinIO Replication
- Multi-Instance API
- Event Replay

---

# 14.16 Backup Strategy

백업 대상

- Database
- Configuration
- Strategy
- Reports
- Feature Store

주기

| Target | Frequency |
|----------|-----------|
| Database | Daily |
| Reports | Weekly |
| Config | Git Version |
| Feature Store | Daily |

---

# 14.17 Disaster Recovery

복구 절차

```text
Failure

↓

Restore Database

↓

Restore Storage

↓

Replay Events

↓

Resume Workflow

↓

Validation
```

---

# 14.18 Monitoring

모니터링 항목

- Service Health
- Queue Length
- Event Lag
- Workflow Duration
- Retry Count
- Error Rate
- CPU
- Memory
- Disk

Prometheus와 Grafana에서 시각화한다.

---

# 14.19 Alerting

알림 조건

- Workflow Failure
- API Failure
- Database Failure
- Event Queue 증가
- Retry 초과
- Storage 부족

지원 채널

- Telegram
- Slack
- Email

---

# 14.20 Audit Logging

모든 주요 작업을 기록한다.

기록 대상

- Workflow
- Event
- Strategy
- Prompt
- User Action
- Configuration

---

# 14.21 Consistency Model

시스템은 다음 일관성 모델을 따른다.

- Strong Consistency (Database)
- Eventual Consistency (Event Bus)
- Read-Your-Writes (Application)

---

# 14.22 Reliability Metrics

| Metric | Target |
|----------|--------|
| Availability | 99.9% |
| Workflow Success Rate | > 99% |
| Event Delivery Success | > 99.99% |
| Recovery Time (RTO) | < 15 min |
| Recovery Point (RPO) | < 5 min |
| Data Integrity | 100% |

---

# 14.23 Reliability Testing

다음 테스트를 수행한다.

- Retry Test
- Timeout Test
- Event Replay Test
- Recovery Test
- Database Failover Test
- API Failure Test
- Load Test
- Chaos Test

---

# 14.24 Reliability Summary

AutoResearch-KR은 Event-Driven Architecture를 기반으로 높은 신뢰성을 제공한다.

핵심 전략은 다음과 같다.

- Retry
- Timeout
- Circuit Breaker
- Dead Letter Queue
- Event Replay
- Workflow Resume
- Backup
- Disaster Recovery
- Monitoring
- Audit Logging

이를 통해 장시간 무중단 운영과 장애 복구를 지원하며, AI 기반 연구 플랫폼의 안정성을 확보한다.