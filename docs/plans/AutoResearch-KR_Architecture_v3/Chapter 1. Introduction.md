# Chapter 1. Introduction

---

# 1.1 Purpose

AutoResearch-KR은 한국 주식시장(KOSPI/KOSDAQ)을 대상으로 하는 AI Assisted Research Platform이다.

본 프로젝트의 목적은 규칙 기반(Rule-Based) 투자 전략과 AI 기반 연구(Research)를 결합하여 다음과 같은 목표를 달성하는 것이다.

- 투자 아이디어 자동 연구
- 정량 데이터 기반 종목 분석
- 반복 가능한(Repeatable) 전략 검증
- 전략 개선을 위한 통계 분석
- 사람이 이해 가능한 리포트 자동 생성

본 문서는 **AutoResearch-KR Software Design Document(SDD)** 의 최상위 아키텍처 문서이며, 시스템 전체의 설계 원칙과 구성 요소를 정의한다.

향후 작성될 Database, Agent, Rule Engine, Backtest, Development Guide 문서는 본 문서를 기준으로 작성된다.

---

# 1.2 Scope

본 문서에서 다루는 범위는 다음과 같다.

## 포함 범위

- 시스템 전체 아키텍처
- 서비스 구조
- Layer Architecture
- Domain Architecture
- Event Driven Architecture
- Workflow
- Data Flow
- Component Architecture
- Deployment Architecture
- Reliability
- Security
- Monitoring
- Scalability

## 제외 범위

다음 내용은 별도 문서에서 정의한다.

| 문서 | 내용 |
|------|------|
| AutoResearch-KR_Database_v3.md | Database, ERD, Feature Store |
| AutoResearch-KR_Agents_v3.md | Agent 상세 설계 |
| AutoResearch-KR_RuleEngine_v3.md | Rule DSL 및 Portfolio Logic |
| AutoResearch-KR_Backtest_v3.md | Backtest Engine 및 검증 |
| AutoResearch-KR_Development_Guide_v3.md | 개발 표준 및 프로젝트 구조 |

---

# 1.3 Project Vision

AutoResearch-KR의 비전은

> **"AI가 매매를 수행하는 시스템이 아니라, AI가 연구를 수행하는 시스템"**

이다.

AI는 연구를 수행하고

규칙은 의사결정을 수행한다.

최종 투자 의사결정은

Deterministic Rule Engine이 담당한다.

이를 통해

- Explainability
- Repeatability
- Auditability
- Reliability

를 동시에 확보하는 것을 목표로 한다.

---

# 1.4 Project Goals

프로젝트의 핵심 목표는 다음과 같다.

## Goal 1

규칙 기반 투자 연구 자동화

모든 투자 전략은

재현 가능한 규칙으로 표현되어야 한다.

---

## Goal 2

AI Assisted Research

AI는

- 뉴스 요약
- 리포트 생성
- 패턴 해석
- 전략 개선 제안

만 수행한다.

AI는

- 주문
- 점수 계산
- 백테스트 수정

을 수행하지 않는다.

---

## Goal 3

Statistical Validation

모든 전략 개선은

통계적 검증을 통과해야 한다.

예시

- Walk Forward
- Monte Carlo
- Cross Validation
- Out-of-sample Test

---

## Goal 4

Explainable Investment

모든 투자 판단은

사람이 이해할 수 있어야 한다.

Rule Engine이 생성한 결과는

Explain Agent가 자연어로 설명한다.

---

## Goal 5

Extensible Architecture

향후

- ETF
- Crypto
- Futures
- Overseas Stocks

등으로 쉽게 확장 가능한 구조를 목표로 한다.

---

# 1.5 Non-Goals

다음 내용은 본 프로젝트의 목적이 아니다.

## AI Trading

LLM이

직접

BUY/SELL를 결정하지 않는다.

---

## Black Box Decision

설명할 수 없는 AI 의사결정은 허용하지 않는다.

---

## AI Score Generation

LLM이

Technical Score

Fundamental Score

Risk Score

등을 계산하지 않는다.

---

## Reinforcement Learning Trading

강화학습 기반 자동매매는

현재 프로젝트 범위에 포함되지 않는다.

---

## High Frequency Trading

본 프로젝트는

초단타 거래(HFT)를 목표로 하지 않는다.

---

# 1.6 Intended Audience

본 문서의 대상 독자는 다음과 같다.

| 대상 | 목적 |
|------|------|
| System Architect | 전체 구조 설계 |
| Backend Developer | 서비스 구현 |
| Quant Developer | 전략 개발 |
| AI Engineer | LLM Agent 구현 |
| Database Engineer | DB 설계 |
| DevOps Engineer | Docker 및 운영 |
| Project Maintainer | 유지보수 |

---

# 1.7 Assumptions

본 프로젝트는 다음 가정을 기반으로 설계한다.

- Python 기반 개발
- PostgreSQL 사용
- Docker 기반 배포
- FastAPI 사용
- Event Driven Architecture 적용
- Local + API LLM 혼합 사용 가능
- Linux Server 운영 환경

---

# 1.8 Constraints

프로젝트의 제약사항은 다음과 같다.

## Technical Constraints

- 모든 전략은 Rule Engine에서 수행한다.
- AI는 투자 판단을 수행하지 않는다.
- 백테스트는 AI 영향을 받지 않는다.
- 모든 전략은 재현 가능해야 한다.

---

## Business Constraints

- 한국 주식시장(KRX) 대상
- Daily Swing Trading
- CCI 기반 전략부터 시작
- 사람 승인 없는 전략 변경 금지

---

## Performance Constraints

Daily Research 수행 시간

목표

30분 이내

Backtest

10년 데이터 기준

1시간 이내 완료를 목표로 한다.

---

# 1.9 Success Criteria

프로젝트가 성공했다고 판단하기 위한 기준이다.

### Functional

- Daily Research 자동 수행
- Strategy Backtest 자동 수행
- Daily Report 생성
- Pattern Analysis 수행
- Improvement Proposal 생성

---

### Quality

- Explainable
- Deterministic
- Reproducible
- Modular
- Testable

---

### Operational

- Docker 기반 실행
- 장애 복구 가능
- 로그 추적 가능
- 모니터링 가능

---

# 1.10 Terminology

| 용어 | 설명 |
|------|------|
| Agent | 특정 연구 기능을 수행하는 독립 모듈 |
| Rule Engine | 최종 투자 판단 수행 엔진 |
| Event | 서비스 간 전달되는 메시지 |
| Feature | 분석에 사용되는 데이터 |
| Feature Store | Feature 저장소 |
| Strategy | 투자 규칙 집합 |
| Portfolio | 계좌 단위 투자 상태 |
| Backtest | 과거 데이터 기반 검증 |
| Walk Forward | 구간별 학습/검증 방식 |
| Memory | 통계 및 패턴 저장소 |
| Improvement | 전략 개선 제안 |

---

# 1.11 References

프로젝트 설계의 기반이 되는 문서

- AutoResearch-KR_Pilot_Design_v1.md
- AutoResearch-KR_Pilot_Design_v2.md
- AutoResearch-KR_Architecture_v3.md
- AutoResearch-KR_Database_v3.md
- AutoResearch-KR_Agents_v3.md
- AutoResearch-KR_RuleEngine_v3.md
- AutoResearch-KR_Backtest_v3.md
- AutoResearch-KR_Development_Guide_v3.md

---

# 1.12 Version History

| Version | Date | Author | Description |
|----------|------|--------|-------------|
| v1.0 | 2026-07 | Project Team | Initial Architecture Document |