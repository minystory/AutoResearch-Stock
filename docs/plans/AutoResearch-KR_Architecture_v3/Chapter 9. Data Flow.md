# Chapter 9. Data Flow

---

# 9.1 Overview

Data Flow는 AutoResearch-KR 내부에서 데이터가 생성, 저장, 변환, 분석, 활용되는 전체 생명주기(Data Lifecycle)를 정의한다.

본 시스템은 Event-Driven Architecture를 기반으로 하며, 모든 데이터는 다음 원칙을 따른다.

- Single Source of Truth (SSOT)
- Immutable Raw Data
- Versioned Feature
- Reproducible Research
- Explainable Data Pipeline
- Auditability
- Traceability

데이터는 원본(Raw)에서 시작하여 Feature, Signal, Portfolio, Report까지 단계적으로 변환된다.

---

# 9.2 Data Lifecycle

전체 데이터 흐름

```text
External Data

↓

Raw Data

↓

Validation

↓

Normalization

↓

Feature Generation

↓

Research

↓

Rule Evaluation

↓

Portfolio

↓

Trade

↓

Statistics

↓

Knowledge

↓

Report
```

---

# 9.3 High-Level Data Flow

```text
KRX
DART
News
Macro

        │

        ▼

Collector Service

        │

        ▼

Raw Database

        │

        ▼

Data Validation

        │

        ▼

Feature Pipeline

        │

        ▼

Feature Store

        │

        ▼

Research Agents

        │

        ▼

Rule Engine

        │

        ▼

Portfolio

        │

        ▼

Statistics

        │

        ▼

Knowledge Base

        │

        ▼

Reporting
```

---

# 9.4 External Data Sources

지원하는 데이터 공급원

| Source | Data |
|---------|------|
| KRX | OHLCV |
| OpenDART | 재무제표 |
| News API | 뉴스 |
| Bank of Korea | 금리 |
| Exchange Rate API | 환율 |
| ETF Provider | ETF 구성 |
| Broker API | 체결 데이터 |

---

# 9.5 Raw Data Layer

Raw Data는 변경하지 않는다.

## 저장 대상

- OHLCV
- Corporate Action
- Financial Statement
- News
- Macro
- ETF Holdings

---

## Rules

Immutable

Append Only

Timestamp Required

Version Required

---

# 9.6 Data Validation Flow

Raw Data는 Feature 생성 전에 검증한다.

```text
Raw

↓

Schema Validation

↓

Null Check

↓

Duplicate Check

↓

Outlier Detection

↓

Corporate Action Check

↓

Validated Data
```

---

# 9.7 Data Normalization

정규화 수행

- Date Format
- Currency
- Symbol
- Split Adjustment
- Dividend Adjustment
- Missing Value 처리

---

# 9.8 Feature Pipeline

Validated Data

↓

Indicator Engine

↓

Feature Engineering

↓

Normalization

↓

Feature Validation

↓

Feature Store

---

## Generated Features

Technical

Fundamental

Market

Sector

Risk

Liquidity

Momentum

Volatility

Quality

Value

Growth

---

# 9.9 Feature Store

Feature Store는 모든 Feature의 SSOT이다.

---

저장 대상

- Indicator
- Factor
- Technical Feature
- Fundamental Feature
- Macro Feature
- Risk Feature

---

Version 관리

Feature Version

Calculation Version

---

# 9.10 Research Data Flow

Feature Store

↓

Technical Agent

Fundamental Agent

Market Agent

Sector Agent

Risk Agent

News Agent

↓

Research Result

↓

Explain Agent

↓

Research Report

---

# 9.11 Rule Evaluation Flow

Research Result

↓

Strategy

↓

Rule Engine

↓

BUY

SELL

HOLD

↓

Signal

---

Rule Engine은

Feature를 수정하지 않는다.

---

# 9.12 Portfolio Flow

Signal

↓

Position Sizing

↓

Risk Control

↓

Exposure

↓

Portfolio

↓

Trade Signal

---

# 9.13 Backtest Flow

Historical Data

↓

Feature Generation

↓

Rule Evaluation

↓

Trade Simulation

↓

Performance

↓

Statistics

↓

Report

---

# 9.14 Statistics Flow

Trade History

↓

Performance Metrics

↓

Pattern Mining

↓

Statistical Validation

↓

Knowledge Base

---

Metrics

- CAGR
- MDD
- Sharpe
- Sortino
- Win Rate
- Profit Factor
- Expectancy

---

# 9.15 Knowledge Flow

Research

↓

Statistics

↓

LLM Analysis

↓

Knowledge

↓

Improvement

Knowledge Base에는 저장한다.

- Pattern
- Insight
- Report
- Summary
- Prompt Version
- Model Version

---

# 9.16 Reporting Flow

Research

↓

Portfolio

↓

Statistics

↓

Improvement

↓

Markdown

↓

HTML

↓

PDF

↓

Dashboard

---

# 9.17 Data Ownership

| Data | Owner |
|--------|-------|
| Raw Data | Collector |
| Feature | Indicator Service |
| Research | Research Service |
| Signal | Rule Engine |
| Portfolio | Portfolio Service |
| Trade | Portfolio Service |
| Statistics | Backtest Service |
| Knowledge | Memory Service |
| Report | Reporting Service |

---

# 9.18 Data Versioning

Version 관리 대상

- Raw Data Version
- Feature Version
- Rule Version
- Strategy Version
- Prompt Version
- Model Version
- Report Version

---

# 9.19 Data Lineage

모든 데이터는 생성 경로를 추적한다.

```text
OHLCV

↓

CCI

↓

Technical Feature

↓

Research

↓

BUY Signal

↓

Trade

↓

Performance
```

모든 Feature는

원본 데이터를 추적 가능해야 한다.

---

# 9.20 Data Quality

품질 검증

- Missing Rate
- Duplicate
- Schema
- Range
- Consistency
- Timestamp
- Completeness

Quality Score를 기록한다.

---

# 9.21 Data Retention

| Data | Retention |
|--------|-----------|
| Raw Data | Permanent |
| Feature | Permanent |
| Research | Permanent |
| Trade | Permanent |
| Statistics | Permanent |
| Logs | 1 Year |
| Cache | Configurable |

---

# 9.22 Data Security

원칙

- Encryption at Rest
- Encryption in Transit
- RBAC
- Least Privilege
- Audit Logging

민감 정보는 Feature Store에 저장하지 않는다.

---

# 9.23 Data Monitoring

모니터링 대상

- Data Freshness
- Missing Data
- Pipeline Duration
- Feature Count
- Validation Error
- Storage Usage
- Data Quality Score

Prometheus + Grafana에서 시각화한다.

---

# 9.24 Data Flow Summary

AutoResearch-KR의 데이터는 다음 순서로 흐른다.

```text
External Data

↓

Raw Data

↓

Validation

↓

Normalization

↓

Feature Store

↓

Research

↓

Rule Engine

↓

Portfolio

↓

Statistics

↓

Knowledge

↓

Report
```

모든 데이터는 Immutable, Versioned, Auditable 원칙을 따르며, Data Lineage를 통해 원본부터 최종 결과까지 완전한 추적성을 제공한다.