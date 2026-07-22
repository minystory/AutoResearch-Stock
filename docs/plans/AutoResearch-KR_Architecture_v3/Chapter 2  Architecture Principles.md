# Chapter 2. Architecture Principles

---

# 2.1 Overview

AutoResearch-KR은 단순한 자동매매 프로그램이 아니라 **AI Assisted Quant Research Platform**을 목표로 한다.

본 장에서는 시스템 전체가 반드시 따라야 하는 설계 원칙(Architecture Principles)을 정의한다.

모든 서비스, Agent, 데이터베이스, API, Rule Engine, Backtest Engine은 본 장의 원칙을 준수해야 한다.

---

# 2.2 Deterministic First

## Principle

투자 의사결정은 항상 **결정론적(Deterministic)** 이어야 한다.

동일한 입력 데이터에 대해서는 언제나 동일한 결과를 생성해야 한다.

AI는 확률적(Probabilistic) 특성을 가지므로 투자 판단에는 직접 참여하지 않는다.

---

## Objectives

- 결과 재현 가능
- 동일 입력 = 동일 출력
- 백테스트와 실거래 동일 로직
- 감사(Audit) 가능

---

## Allowed

- Rule Engine
- Technical Indicator
- Mathematical Formula
- Mapping Table
- Statistical Model

---

## Not Allowed

- LLM이 BUY 결정
- LLM이 SELL 결정
- LLM이 점수 계산
- LLM이 Rule 변경

---

## Example

GOOD

```
CCI < -120
AND
ADX > 20
```

BAD

```
GPT가 추천하므로 BUY
```

---

# 2.3 Explainable AI

## Principle

AI는 반드시 사람이 이해 가능한 결과만 생성해야 한다.

Explainability는 프로젝트의 핵심 가치이다.

---

## AI Responsibilities

허용되는 기능

- 뉴스 요약
- 리포트 작성
- 패턴 해석
- 전략 개선 제안
- 자연어 설명

---

허용되지 않는 기능

- 투자 판단
- Rule 변경
- Score 계산
- Order 생성

---

## Output Requirement

모든 AI 출력은

다음 정보를 포함해야 한다.

- 근거(Source)
- 사용 데이터
- 생성 시각
- 모델 버전
- Prompt Version

---

# 2.4 Event-Driven Architecture

## Principle

모든 서비스는 Event를 통해 통신한다.

직접 호출(Strong Coupling)을 최소화한다.

---

## Objectives

Loose Coupling

High Scalability

Retry

Parallel Processing

Fault Isolation

---

## Event Flow

```
Collector

↓

MarketDataCollected

↓

Universe Service

↓

UniverseUpdated

↓

Technical Service

↓

TechnicalCompleted

↓

Rule Engine
```

---

## Event Characteristics

모든 Event는

- Immutable
- Timestamp 포함
- Version 포함
- Correlation ID 포함

---

# 2.5 Domain Driven Design (DDD)

## Principle

비즈니스 도메인을 중심으로 시스템을 설계한다.

기술보다 비즈니스가 우선한다.

---

## Core Domains

- Market
- Universe
- Research
- Strategy
- Portfolio
- Trade
- Statistics
- Improvement

---

## Shared Kernel

공통 객체

- Stock
- Indicator
- Feature
- Signal
- Position

---

## Bounded Context

Research Context

↓

Rule Context

↓

Backtest Context

↓

Reporting Context

---

# 2.6 Layered Architecture

## Principle

각 Layer는 자신의 역할만 수행한다.

Layer 간 책임을 명확히 분리한다.

---

### Presentation Layer

Dashboard

REST API

CLI

---

### Application Layer

Workflow

Scheduler

Use Case

---

### Domain Layer

Rule Engine

Portfolio

Research

Statistics

---

### Infrastructure Layer

Database

Redis

Filesystem

LLM

Broker API

---

## Dependency Rule

상위 Layer는

하위 Layer를 사용할 수 있다.

하위 Layer는

상위 Layer를 참조하지 않는다.

---

# 2.7 Modular Architecture

## Principle

모든 Agent는 Plugin처럼 독립적으로 추가 가능해야 한다.

---

GOOD

```
agents/

technical/

news/

fundamental/

macro/

etf/
```

새로운 Agent 추가

↓

기존 코드 수정 없음

---

BAD

새로운 Agent 추가

↓

Rule Engine 수정

↓

Collector 수정

↓

Dashboard 수정

---

# 2.8 Stateless Service

## Principle

서비스는 가능한 Stateless하게 설계한다.

상태(State)는 Database 또는 Cache에 저장한다.

---

GOOD

```
Request

↓

Service

↓

DB

↓

Response
```

---

BAD

```
Request

↓

Memory

↓

Process

↓

Global Variable
```

---

# 2.9 Immutable Data

## Principle

원본 데이터는 절대 수정하지 않는다.

Raw Data는 영구 보존한다.

---

Data Flow

```
Raw

↓

Processed

↓

Feature

↓

Signal

↓

Trade
```

---

Raw Data 수정

금지

---

# 2.10 Single Source of Truth (SSOT)

## Principle

동일 데이터는 한 곳에서만 관리한다.

---

Examples

Price

↓

Price DB

Indicator

↓

Feature Store

Strategy

↓

Strategy Repository

Rule

↓

Rule Engine

---

Duplicated Data

금지

---

# 2.11 Separation of Concerns

각 서비스는

하나의 책임만 가진다.

---

Collector

↓

수집

---

Research

↓

분석

---

Rule

↓

판단

---

Portfolio

↓

리스크

---

Report

↓

문서 생성

---

혼합 금지

---

# 2.12 Reproducibility

모든 연구는

재현 가능해야 한다.

---

필수 저장 정보

- 데이터 버전
- Strategy Version
- Rule Version
- Feature Version
- Prompt Version
- Model Version

---

동일 버전

↓

동일 결과

---

# 2.13 Auditability

모든 의사결정은

추적 가능해야 한다.

---

Audit 대상

- Rule 실행
- Feature 생성
- AI 출력
- Prompt
- Event
- Strategy 변경

---

Audit Log

```
Timestamp

Strategy Version

Feature Version

Rule Version

Prompt Version

Model Version

Decision

Reason
```

---

# 2.14 Security by Design

보안은

개발 완료 후 추가하는 기능이 아니다.

설계 단계부터 포함한다.

---

원칙

Least Privilege

Secret Management

Encryption

RBAC

Audit Log

API Authentication

---

# 2.15 Reliability

서비스 장애가

전체 시스템 장애가 되어서는 안 된다.

---

필수 기능

Retry

Circuit Breaker

Timeout

Fallback

Health Check

Graceful Shutdown

Dead Letter Queue

---

# 2.16 Scalability

AutoResearch-KR은

향후

ETF

Crypto

US Stock

Futures

등으로 확장 가능해야 한다.

---

Scale Strategy

Horizontal Worker

Async Queue

Distributed Backtest

Parallel Research

Plugin Agent

---

# 2.17 Performance First

성능 목표

---

Daily Research

30분 이내

---

Backtest

10년 데이터

1시간 이내

---

Dashboard

응답시간

2초 이내

---

API

평균

500ms 이하

---

# 2.18 Testability

모든 모듈은

테스트 가능해야 한다.

---

지원

Unit Test

Integration Test

Performance Test

Regression Test

Simulation Test

---

Coverage 목표

80% 이상

---

# 2.19 Continuous Improvement

프로젝트는

지속적으로 개선된다.

---

개선 절차

```
Statistics

↓

Pattern Analysis

↓

LLM Interpretation

↓

Improvement Proposal

↓

Human Review

↓

Rule Update

↓

Backtest

↓

Deploy
```

AI는

제안만 수행한다.

최종 승인은 사람이 수행한다.

---

# 2.20 Architecture Governance

모든 신규 기능은 다음 질문을 통과해야 한다.

- 결정론적인가?
- 설명 가능한가?
- 재현 가능한가?
- 감사 가능한가?
- 독립적인가?
- Event 기반인가?
- 테스트 가능한가?
- 기존 서비스와 결합도를 높이지 않는가?

위 조건을 만족하지 못하는 기능은 Architecture Review를 통과할 수 없다.

---

# 2.21 Architecture Summary

AutoResearch-KR은 다음 10가지 핵심 원칙을 기반으로 설계된다.

| No | Principle | Description |
|----|-----------|-------------|
| 1 | Deterministic First | Rule Engine만 투자 판단 수행 |
| 2 | Explainable AI | AI는 설명과 연구만 수행 |
| 3 | Event-Driven | 서비스 간 이벤트 기반 통신 |
| 4 | Domain Driven Design | 도메인 중심 설계 |
| 5 | Layered Architecture | 계층별 책임 분리 |
| 6 | Modular Design | Plugin 형태의 Agent 확장 |
| 7 | Reproducibility | 동일 입력은 동일 결과 보장 |
| 8 | Auditability | 모든 의사결정 추적 가능 |
| 9 | Reliability | 장애 격리 및 복구 지원 |
| 10 | Scalability | 다양한 시장과 전략으로 확장 가능 |