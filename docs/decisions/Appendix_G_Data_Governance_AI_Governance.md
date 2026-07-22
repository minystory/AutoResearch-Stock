

------------------------------------------------

# G.1 Overview

목적

AutoResearch-KR에서 생성되는 모든 데이터와 AI 자산을
일관되고 신뢰성 있게 관리하기 위한 정책을 정의한다.

관리 대상

Market Data
Feature
Prompt
Strategy
Model
Knowledge
Report
Workflow
Event

------------------------------------------------

# G.2 Governance Principles

Single Source of Truth

↓

Version Everything

↓

Reproducibility

↓

Auditability

↓

Human Approval

↓

Continuous Validation


핵심 원칙

Immutable Data
Version Control
Metadata First
Traceability
Explainability
Least Privilege

------------------------------------------------


# G.3 Governance Scope

Data

↓

Feature

↓

Knowledge

↓

Prompt

↓

Model

↓

Strategy

↓

Workflow

↓

Deployment


------------------------------------------------


# G.4 Data Governance

관리 대상

Raw Data

Market Data

Fundamental Data

Macro Data

News

Alternative Data

Corporate Action

------------------------------------------------

데이터 품질 기준

Accuracy

Completeness

Consistency

Timeliness

Validity

Uniqueness

------------------------------------------------


데이터 생명주기

Collect

↓

Validate

↓

Normalize

↓

Store

↓

Feature

↓

Archive

↓

Retire

------------------------------------------------

# G.5 Feature Store Governance

Feature 종류

Price

Technical

Fundamental

Sector

Macro

Risk

AI Feature

Alternative

------------------------------------------------

Feature Metadata

Feature ID

Description

Owner

Version

Created Date

Validation Result

------------------------------------------------

Feature Approval

Draft

↓

Review

↓

Validation

↓

Approved

↓

Production

------------------------------------------------

# G.6 Knowledge Governance


Knowledge Graph

Embedding

Research Result

Pattern

Explain

Memory

------------------------------------------------

Knowledge Version

Knowledge

↓

Embedding

↓

Version

↓

Audit

------------------------------------------------

Knowledge Validation

Freshness

Accuracy

Coverage

Confidence

------------------------------------------------

# G.7 Prompt Governance

Prompt는 Source Code와 동일하게 관리한다.

관리 항목

Prompt ID

Prompt Version

Owner

Approval

Model Compatibility

Temperature

Context Policy

------------------------------------------------

Prompt Workflow

Draft

↓

Review

↓

Approval

↓

Testing

↓

Production

------------------------------------------------

Prompt Quality

Consistency

Determinism

Reproducibility

Injection Safety

Explainability


------------------------------------------------

# G.8 Model Governance


관리 대상

OpenAI

Claude

Gemini

Local Model

Fine-tuned Model

------------------------------------------------


Model Registry

Model Name

Version

Capability

Owner

Approval

Lifecycle

------------------------------------------------

Model 상태

Experimental

Testing

Approved

Deprecated

Retired

------------------------------------------------

# G.9 AI Governance


AI 정책

Human in the Loop

Human Approval

Responsible AI

Transparent AI

Auditable AI

No Autonomous Trading

------------------------------------------------

AI Workflow

Prompt

↓

Model

↓

Validation

↓

Explain

↓

Human Approval

↓

Strategy

------------------------------------------------

# G.10 Strategy Governance


전략 관리

Draft

Research

Backtest

Walk Forward

Monte Carlo

Review

Approval

Production

------------------------------------------------

전략 변경 정책

Semantic Version

Major

Minor

Patch

------------------------------------------------

# G.11 Data Lineage


KRX

↓

Collector

↓

Feature

↓

Research

↓

Strategy

↓

Portfolio

↓

Report

모든 데이터는 Lineage를 가진다.

------------------------------------------------

# G.12 Metadata Management


Metadata

Dataset

Feature

Prompt

Workflow

Strategy

Knowledge

Model

------------------------------------------------

# G.13 Data Quality Framework


Validation Rule

Missing Data

Duplicate

Outlier

Schema

Timestamp

Consistency

------------------------------------------------

Quality Score

A

B

C

D

Rejected

------------------------------------------------

# G.14 AI Quality Governance


평가 지표

Hallucination

Explain Score

Confidence

Validation Pass

Human Override

Prompt Retry

------------------------------------------------

# G.15 Governance Dashboard


Dashboard

Data Quality

Feature Health

Prompt Version

Model Version

Knowledge Freshness

Strategy Status

Approval Queue

------------------------------------------------

# G.16 Compliance


Audit

Prompt History

Model History

Feature History

Strategy History

Deployment History


------------------------------------------------

Metric	Target
Data Completeness	>99%
Feature Validation	100%
Prompt Approval	100%
Model Approval	100%
Knowledge Freshness	<24h
Strategy Audit Coverage	100%

------------------------------------------------

# G.18 Governance Summary


AutoResearch-KR은 데이터, Feature, Prompt, Model, Knowledge 및 Strategy를 하나의 Governance Framework로 통합 관리한다.

모든 AI 결과는 재현 가능하고 추적 가능하며, 운영 환경에서는 반드시 승인 절차를 거친다.

