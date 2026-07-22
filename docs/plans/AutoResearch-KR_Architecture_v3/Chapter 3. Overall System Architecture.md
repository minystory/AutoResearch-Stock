# Chapter 3. Overall System Architecture

---

# 3.1 Overview

AutoResearch-KR은 한국 주식시장을 대상으로 하는 AI Assisted Quant Research Platform이다.

시스템은 **데이터 수집(Data Collection)**, **연구(Research)**, **전략 평가(Strategy Evaluation)**, **포트폴리오 관리(Portfolio Management)**, **백테스트(Backtesting)**, **리포트 생성(Reporting)** 그리고 **전략 개선(Continuous Improvement)** 의 전체 라이프사이클을 자동화한다.

전체 시스템은 Event-Driven Architecture(EDA)를 기반으로 구성되며, 각 서비스는 독립적으로 실행되고 이벤트(Event)를 통해 상호 통신한다.

AI는 연구와 설명만 수행하며, 투자 판단은 Rule Engine이 담당한다.

---

# 3.2 Architecture Goals

본 아키텍처의 목표는 다음과 같다.

- 높은 모듈성(Modularity)
- 낮은 결합도(Low Coupling)
- 높은 응집도(High Cohesion)
- 결정론적 투자 판단
- 설명 가능한 AI
- 재현 가능한 연구
- 통계 기반 전략 개선
- 서비스 독립 배포
- 수평 확장(Horizontal Scaling)

---

# 3.3 High-Level Architecture

전체 시스템은 다음과 같은 서비스(Service)로 구성된다.

```text
                   +----------------------+
                   |      Scheduler       |
                   +----------+-----------+
                              |
                              ▼
                     +------------------+
                     |    Event Bus     |
                     +--------+---------+
                              |
      +-----------------------+-----------------------+
      |                       |                       |
      ▼                       ▼                       ▼

Collector Service      Research Service      Backtest Service

      |                       |                       |
      +-----------+-----------+-----------+-----------+
                  |                       |
                  ▼                       ▼

            PostgreSQL             Feature Store

                  |
                  ▼

          Memory Service

                  |
                  ▼

      Improvement Service

                  |
                  ▼

         Reporting Service

                  |
                  ▼

        Dashboard / REST API
```

---

# 3.4 System Layers

AutoResearch-KR은 6계층 구조를 채택한다.

```text
Presentation Layer

↓

API Layer

↓

Application Layer

↓

Domain Layer

↓

Infrastructure Layer

↓

External Systems
```

각 Layer는 자신의 책임만 수행한다.

---

## Presentation Layer

사용자가 시스템과 상호작용하는 계층이다.

구성요소

- Dashboard
- Web UI
- CLI
- Report Viewer

주요 역할

- 결과 조회
- 리포트 확인
- 백테스트 실행
- 전략 비교

---

## API Layer

외부와 내부 서비스를 연결한다.

구성

- FastAPI
- REST API
- Authentication
- API Gateway

역할

- Request Validation
- Authorization
- API Versioning

---

## Application Layer

비즈니스 Workflow를 담당한다.

구성

- Scheduler
- Workflow Engine
- Event Dispatcher
- Job Manager

역할

- Daily Workflow
- Weekly Workflow
- Monthly Workflow

---

## Domain Layer

프로젝트 핵심 로직이 존재하는 계층이다.

구성

- Universe
- Research
- Rule Engine
- Portfolio
- Backtest
- Statistics

이 계층은 Infrastructure에 의존하지 않는다.

---

## Infrastructure Layer

외부 시스템과 연결되는 계층이다.

구성

- PostgreSQL
- Redis
- File Storage
- LLM API
- Broker API

---

## External Systems

외부 데이터 공급자

- KRX
- OpenDART
- 뉴스 API
- 환율 API
- 금리 API
- LLM Provider

---

# 3.5 Service Architecture

AutoResearch-KR은 Microservice 지향 Modular Architecture를 채택한다.

각 Service는 하나의 책임만 가진다.

| Service | Responsibility |
|----------|---------------|
| Scheduler Service | 전체 Workflow 실행 |
| Collector Service | 데이터 수집 |
| Universe Service | 종목 후보 선정 |
| Research Service | 정량 분석 |
| Rule Engine Service | 매수/매도 판단 |
| Portfolio Service | 계좌 관리 |
| Backtest Service | 전략 검증 |
| Memory Service | 통계 저장 |
| Improvement Service | 전략 개선 |
| Reporting Service | 리포트 생성 |
| Dashboard Service | 사용자 인터페이스 |

---

# 3.6 Core Domain Flow

전체 분석 흐름

```text
Market Data

↓

Collector

↓

Raw Database

↓

Universe Manager

↓

Indicator Engine

↓

Research Agents

↓

Rule Engine

↓

Portfolio Manager

↓

Trade Signal

↓

Backtest

↓

Memory

↓

Improvement

↓

Reporting
```

---

# 3.7 Component Responsibilities

## Scheduler

전체 Workflow 실행

---

## Collector

시장 데이터 수집

뉴스 수집

공시 수집

---

## Universe Manager

후보 종목 선정

생존편향 제거

Historical Universe 관리

---

## Indicator Engine

모든 Indicator 계산

CCI

ADX

ATR

RSI

MACD

MA

Bollinger Band

---

## Research Agents

각 도메인을 독립 분석한다.

Technical

Fundamental

Sector

Market

Risk

News

Explain

---

## Rule Engine

최종 투자 판단

BUY

SELL

HOLD

---

## Portfolio Manager

계좌 단위 리스크 관리

Position Sizing

Exposure

Sector Allocation

Circuit Breaker

---

## Backtest Engine

과거 데이터 검증

Walk Forward

Monte Carlo

Scenario Test

Parameter Sweep

---

## Memory

패턴 저장

Feature 저장

Trade History 저장

---

## Improvement

전략 개선 제안

통계 검증

LLM 해석

---

## Reporting

Daily Report

Research Report

Strategy Report

---

# 3.8 Event-Driven Architecture

서비스 간 직접 호출을 최소화한다.

```text
Collector

↓

MarketDataCollected

↓

UniverseUpdated

↓

IndicatorsCalculated

↓

ResearchCompleted

↓

RuleEvaluated

↓

PortfolioUpdated

↓

BacktestCompleted

↓

ImprovementSuggested

↓

ReportGenerated
```

모든 이벤트는

- Immutable
- Versioned
- Timestamp 포함
- Correlation ID 포함

---

# 3.9 Data Architecture

데이터는 다음과 같이 흐른다.

```text
External APIs

↓

Raw Database

↓

Indicator Engine

↓

Feature Store

↓

Research

↓

Rule Engine

↓

Portfolio

↓

Trade History

↓

Statistics

↓

Memory

↓

Report
```

Raw Data는 절대 수정하지 않는다.

---

# 3.10 Workflow Architecture

## Daily Workflow

```text
Scheduler

↓

Collector

↓

Universe

↓

Research

↓

Rule Engine

↓

Portfolio

↓

Report
```

---

## Weekly Workflow

```text
Walk Forward

↓

Monte Carlo

↓

Pattern Analysis

↓

Improvement
```

---

## Monthly Workflow

```text
Parameter Sweep

↓

Scenario Test

↓

Strategy Review

↓

Version Update
```

---

# 3.11 Dependency Rules

서비스 간 의존성은 다음 규칙을 따른다.

```text
Presentation

↓

Application

↓

Domain

↓

Infrastructure
```

역방향 의존은 금지한다.

예시

Rule Engine은 Dashboard를 참조하지 않는다.

Database는 Rule Engine을 참조하지 않는다.

---

# 3.12 Deployment Overview

기본 배포 구성

```text
Nginx

↓

FastAPI

↓

Scheduler

↓

Worker

↓

PostgreSQL

↓

Redis

↓

MinIO

↓

Grafana

↓

Prometheus
```

Docker Compose를 기본 배포 방식으로 사용한다.

---

# 3.13 Scalability Overview

향후 다음 기능으로 확장 가능하도록 설계한다.

- ETF Research
- Crypto Research
- US Market
- Futures
- Multi Strategy
- Multi Portfolio
- Multi Broker
- Reinforcement Learning Research (Research Only)

---

# 3.14 Architecture Characteristics

| Attribute | Description |
|-----------|-------------|
| Architecture Style | Event-Driven Modular Architecture |
| Design Pattern | Domain Driven Design (DDD) |
| Service Style | Service-Oriented Modular Architecture |
| Communication | Event Bus |
| API | REST API (FastAPI) |
| Database | PostgreSQL |
| Cache | Redis |
| Storage | MinIO |
| Deployment | Docker Compose |
| Monitoring | Prometheus + Grafana |
| Logging | Structured JSON Logging |
| Strategy Engine | Deterministic Rule Engine |
| AI Role | Research / Explain / Improvement |
| Decision Engine | Rule Engine Only |

---

# 3.15 Architecture Summary

AutoResearch-KR은 AI 기반 자동매매 시스템이 아니라 **AI Assisted Quant Research Platform**이다.

시스템은 다음의 원칙을 따른다.

- Event-Driven Architecture
- Domain-Driven Design
- Layered Architecture
- Modular Service Architecture
- Deterministic Decision Making
- Explainable AI
- Statistical Validation
- Continuous Improvement

모든 서비스는 독립적으로 배포 및 확장 가능하며, AI는 연구와 설명을 담당하고 최종 투자 판단은 Rule Engine이 수행한다.