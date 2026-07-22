# Chapter 16. Monitoring

---

# 16.1 Overview

Monitoring Architecture는 AutoResearch-KR 시스템의 상태를 실시간으로 관찰하고, 이상 징후를 조기에 감지하며, 장애를 신속하게 분석하고 복구하기 위한 관측(Observability) 체계를 정의한다.

Monitoring은 다음 목표를 가진다.

- Real-time Monitoring
- End-to-End Observability
- Performance Analysis
- Capacity Planning
- Incident Detection
- Root Cause Analysis
- SLA Monitoring
- AI Runtime Monitoring

---

# 16.2 Monitoring Principles

모든 서비스는 다음 원칙을 따른다.

- Metrics First
- Everything Observable
- Structured Logging
- Distributed Tracing
- Alert Before Failure
- Dashboard Driven
- No Silent Failure
- SLO 기반 운영

---

# 16.3 Observability Architecture

```text
               Services

Collector
Universe
Indicator
Research
Rule Engine
Portfolio
Workflow
Backtest

        │
        ▼

+---------------------------+
| OpenTelemetry Collector   |
+-------------+-------------+
              │
   ┌──────────┼───────────┐
   ▼          ▼           ▼
Metrics     Logs       Traces
   │          │           │
   ▼          ▼           ▼
Prometheus   Loki       Tempo
   │          │           │
   └──────────┼───────────┘
              ▼
           Grafana
              │
              ▼
 Alert Manager
              │
 Telegram / Slack / Email
```

---

# 16.4 Monitoring Domains

| Domain | Description |
|---------|-------------|
| Infrastructure | 서버 및 컨테이너 |
| Application | 서비스 상태 |
| Workflow | Workflow 실행 |
| Event | Event Bus |
| Database | PostgreSQL |
| Cache | Redis |
| Storage | MinIO |
| AI | LLM Runtime |
| Business | Research 및 Portfolio |

---

# 16.5 Infrastructure Monitoring

모니터링 대상

- CPU Usage
- Memory Usage
- Disk Usage
- Network Throughput
- Container Restart
- File System
- Docker Health
- Process Count

---

# 16.6 Application Monitoring

각 서비스별 수집 항목

- Request Count
- Response Time
- Error Rate
- Active Requests
- Queue Length
- Processing Time
- Retry Count
- Exception Count

---

# 16.7 Workflow Monitoring

Workflow 실행 상태

- Workflow Started
- Workflow Running
- Workflow Completed
- Workflow Failed
- Workflow Duration
- Resume Count

Dashboard에서 Workflow 진행률을 확인할 수 있어야 한다.

---

# 16.8 Event Bus Monitoring

모니터링 항목

- Published Events
- Consumed Events
- Event Lag
- Queue Size
- Retry Queue
- Dead Letter Queue
- Replay Count

---

# 16.9 Database Monitoring

PostgreSQL

- Connection Count
- Query Time
- Slow Query
- Transaction Rate
- Lock Count
- WAL Size
- Replication Delay

---

# 16.10 Redis Monitoring

모니터링 항목

- Memory Usage
- Cache Hit Ratio
- Cache Miss Ratio
- Eviction Count
- Key Count
- Command Rate

---

# 16.11 Object Storage Monitoring

MinIO

- Bucket Size
- Object Count
- Upload Rate
- Download Rate
- Failed Upload
- Storage Usage

---

# 16.12 AI Runtime Monitoring

LLM 관련 Metrics

- Prompt Count
- Token Usage
- Response Time
- Model Used
- Cost
- Failure Rate
- Timeout
- Validation Failure

---

# 16.13 Research Monitoring

Research Pipeline

- Universe Size
- Feature Count
- Research Time
- Agent Execution Time
- Explain Generation
- Failed Research

---

# 16.14 Portfolio Monitoring

모니터링 항목

- Position Count
- Exposure
- Sector Allocation
- Cash Ratio
- Risk Score

---

# 16.15 Backtest Monitoring

모니터링

- Running Jobs
- Simulation Time
- Completed Jobs
- Failed Jobs
- Parameter Sweep Count
- Monte Carlo Progress

---

# 16.16 Business Metrics

비즈니스 KPI

- Daily Research
- Strategy Success Rate
- Signal Accuracy
- Portfolio Return
- Win Rate
- Sharpe Ratio
- MDD
- CAGR

---

# 16.17 Logging Architecture

모든 로그는 JSON 형식으로 기록한다.

```json
{
  "timestamp": "...",
  "service": "research",
  "workflow_id": "...",
  "event_id": "...",
  "level": "INFO",
  "message": "...",
  "duration_ms": 245
}
```

로그 유형

- Application
- Event
- Workflow
- Audit
- Security
- AI
- Infrastructure

---

# 16.18 Distributed Tracing

모든 요청은 Trace ID를 가진다.

```text
Dashboard

↓

FastAPI

↓

Workflow

↓

Research

↓

LLM

↓

Portfolio

↓

Reporting
```

Trace ID를 통해 전체 요청을 추적할 수 있다.

---

# 16.19 Alerting

Critical Alert

- Database Down
- Event Queue Overflow
- Workflow Failure
- API Timeout
- LLM Failure
- Storage Full

Warning

- CPU > 80%
- Memory > 85%
- Retry 증가
- Slow Query

---

# 16.20 Notification Channels

지원 채널

- Telegram
- Slack
- Email
- Webhook

Alert Severity

| Level | Action |
|--------|--------|
| INFO | Dashboard |
| WARNING | Slack |
| ERROR | Telegram |
| CRITICAL | Telegram + Email |

---

# 16.21 Dashboard

Grafana Dashboard

- Infrastructure
- Workflow
- Research
- AI
- Database
- Event Bus
- Portfolio
- Backtest
- Alerts

---

# 16.22 SLI / SLO

Service Level Indicators

| Metric | Target |
|----------|--------|
| API Availability | 99.9% |
| Workflow Success | >99% |
| Event Delivery | >99.99% |
| Dashboard Availability | 99.9% |
| LLM Success Rate | >98% |

---

# 16.23 Capacity Planning

수집 항목

- CPU Trend
- Memory Trend
- Storage Growth
- Database Growth
- Event Volume
- Prompt Volume

이를 기반으로 리소스를 증설한다.

---

# 16.24 Monitoring Summary

AutoResearch-KR은 Metrics, Logs, Traces를 통합한 Observability Architecture를 채택한다.

모든 서비스는 OpenTelemetry 기반으로 계측되며, Prometheus, Loki, Tempo 및 Grafana를 통해 실시간 상태를 시각화한다.

Monitoring은 단순한 장애 감지가 아니라 시스템의 성능, 신뢰성, AI Runtime 및 비즈니스 KPI까지 포함하는 통합 운영 체계를 제공한다.