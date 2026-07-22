# Chapter 8. Workflow

---

# 8.1 Overview

Workflow는 AutoResearch-KR의 전체 실행 절차(Runtime Execution Flow)를 정의한다.

Workflow는 단순한 작업 순서가 아니라 Event-Driven Architecture 기반의 비즈니스 프로세스이다.

Workflow는 Workflow Orchestrator가 관리하며, 각 Service는 자신의 책임만 수행한 후 Event를 발행한다.

Workflow는 다음 원칙을 따른다.

- Event Driven
- Stateless
- Retryable
- Idempotent
- Recoverable
- Observable
- Auditable

---

# 8.2 Workflow Categories

AutoResearch-KR은 다음 Workflow를 제공한다.

| Workflow | Purpose |
|-----------|---------|
| Daily Research | 일일 투자 연구 |
| Daily Trading | 투자 의사결정 |
| Weekly Analysis | 주간 성과 분석 |
| Monthly Optimization | 전략 최적화 |
| Backtest Workflow | 전략 검증 |
| Improvement Workflow | 전략 개선 |
| Reporting Workflow | 보고서 생성 |
| Recovery Workflow | 장애 복구 |

---

# 8.3 Daily Research Workflow

매 거래일 수행되는 핵심 Workflow이다.

```text
WorkflowStarted
      │
      ▼
Collector
      │
      ▼
Universe
      │
      ▼
Indicator
      │
      ▼
Research
      │
      ▼
Rule Engine
      │
      ▼
Portfolio
      │
      ▼
Report
      │
      ▼
WorkflowCompleted
```

---

# 8.4 Daily Trading Workflow

매수/매도 신호 생성 절차

```text
ResearchCompleted
        │
        ▼
Rule Engine
        │
        ▼
Risk Evaluation
        │
        ▼
Portfolio Allocation
        │
        ▼
Trade Signal
```

최종 결과

- BUY
- SELL
- HOLD

---

# 8.5 Weekly Analysis Workflow

주간 성과를 분석한다.

```text
Trade History
      │
      ▼
Statistics
      │
      ▼
Pattern Mining
      │
      ▼
LLM Analysis
      │
      ▼
Weekly Report
```

산출물

- 승률
- MDD
- Sharpe
- 실패 패턴
- 개선 후보

---

# 8.6 Monthly Optimization Workflow

매월 전략을 검증한다.

```text
Strategy
      │
      ▼
Walk Forward
      │
      ▼
Monte Carlo
      │
      ▼
Scenario Test
      │
      ▼
Parameter Sweep
      │
      ▼
Improvement Proposal
```

전략 변경은 자동 적용하지 않는다.

---

# 8.7 Backtest Workflow

전략 검증 Workflow

```text
Load Strategy
      │
      ▼
Load Historical Data
      │
      ▼
Feature Generation
      │
      ▼
Rule Evaluation
      │
      ▼
Portfolio Simulation
      │
      ▼
Performance Calculation
      │
      ▼
Report Generation
```

---

# 8.8 Improvement Workflow

전략 개선 Workflow

```text
Statistics
      │
      ▼
Pattern Discovery
      │
      ▼
LLM Interpretation
      │
      ▼
Improvement Proposal
      │
      ▼
Human Review
      │
      ▼
Backtest
      │
      ▼
Approval
```

AI는 제안만 수행한다.

---

# 8.9 Reporting Workflow

```text
Research Result
      │
      ▼
Portfolio Result
      │
      ▼
Statistics
      │
      ▼
Markdown Report
      │
      ▼
HTML Report
      │
      ▼
Dashboard
```

지원 형식

- Markdown
- HTML
- PDF
- Dashboard

---

# 8.10 Workflow Orchestrator

Workflow Orchestrator는 전체 실행을 관리한다.

Responsibilities

- Workflow 시작
- Job Scheduling
- Event Dispatch
- Retry
- Timeout
- Dependency 관리
- Recovery

---

# 8.11 Job States

모든 Workflow는 동일한 상태를 가진다.

```text
Pending

↓

Running

↓

Completed
```

실패 시

```text
Running

↓

Retry

↓

Failed

↓

Dead Letter

↓

Manual Recovery
```

---

# 8.12 Parallel Workflow

병렬 가능한 작업

```text
Market Data

├────────────┐
│            │
▼            ▼

News      Financial

│            │
└──────┬─────┘
       ▼

Research
```

Research Agent도 병렬 수행한다.

```text
Technical

Fundamental

Sector

Market

Risk

News

Explain
```

---

# 8.13 Workflow Dependencies

```text
Collector

↓

Universe

↓

Indicator

↓

Research

↓

Rule Engine

↓

Portfolio

↓

Reporting
```

Research 완료 전

Rule Engine은 실행되지 않는다.

---

# 8.14 Workflow Retry Policy

| Attempt | Delay |
|----------|------:|
| 1 | 즉시 |
| 2 | 10초 |
| 3 | 1분 |
| 4 | 5분 |
| 5 | Manual Review |

---

# 8.15 Failure Recovery Workflow

```text
Workflow Failed

↓

Retry

↓

Retry

↓

Retry

↓

Dead Letter Queue

↓

Administrator

↓

Resume Workflow
```

Workflow는 실패 지점부터 재개할 수 있어야 한다.

---

# 8.16 Scheduled Workflows

| Workflow | Schedule |
|-----------|----------|
| Daily Research | 거래일 장 종료 후 |
| Daily Trading | Daily Research 완료 직후 |
| Weekly Analysis | 매주 주말 |
| Monthly Optimization | 매월 말 |
| Backtest | 필요 시 또는 승인 후 |
| Improvement | Monthly Optimization 이후 |

---

# 8.17 Human-in-the-Loop Workflow

전략 변경은 반드시 사람의 승인을 거친다.

```text
Improvement Proposal
      │
      ▼
Review
      │
      ├──────────┐
      ▼          ▼
Approve      Reject
      │
      ▼
Backtest
      │
      ▼
Deploy
```

자동 반영은 허용하지 않는다.

---

# 8.18 Workflow Monitoring

모니터링 대상

- Workflow Duration
- Success Rate
- Failure Rate
- Retry Count
- Queue Length
- Active Jobs
- Pending Jobs
- Average Runtime

Prometheus + Grafana에서 시각화한다.

---

# 8.19 Workflow Audit

모든 Workflow는 다음 정보를 기록한다.

- Workflow ID
- Correlation ID
- Start Time
- End Time
- Status
- Service List
- Event List
- Retry Count
- Version

---

# 8.20 Workflow Summary

Workflow는 AutoResearch-KR의 Runtime Architecture를 정의한다.

핵심 Workflow는 다음과 같다.

- Daily Research
- Daily Trading
- Weekly Analysis
- Monthly Optimization
- Backtest
- Improvement
- Reporting
- Recovery

모든 Workflow는 Event-Driven Architecture를 기반으로 실행되며, Workflow Orchestrator가 실행 순서와 상태를 관리한다.

Workflow는 재시도(Retry), 재실행(Resume), 감사(Audit), 모니터링(Monitoring)을 기본 기능으로 제공하여 안정적이고 재현 가능한 연구 환경을 제공한다.