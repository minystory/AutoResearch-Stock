# AutoResearch-KR (Pilot) 설계서

## 프로젝트 목표

한국 주식시장(KOSPI/KOSDAQ)을 대상으로 CCI(9) 기반의 스윙 전략을 운용하는 AI Assisted AutoResearch 플랫폼을 개발한다.

핵심 철학:

> **규칙 기반 시스템이 매매를 결정하고, AI는 연구·평가·설명·개선만 담당한다.**

---

# 개발 원칙

- LLM은 주문을 내리지 않는다.
- LLM은 점수를 계산하지 않는다.
- LLM은 백테스트 결과를 수정하지 않는다.
- LLM은 설명과 분석만 한다.
- 최종 매매는 Rule Engine이 수행한다.

---

# 전체 아키텍처

```text
Data Collector
        │
        ▼
Price DB + News DB
        │
        ▼
Universe Manager
        │
후보 종목(약 100개)
        │
 ├─ Technical Agent
 ├─ Fundamental Agent
 ├─ News Agent
 ├─ Sector Agent
 ├─ Market Agent
 ├─ Risk Agent
 ├─ Explain Agent
 └─ Memory Agent
        │
        ▼
Score Aggregator
        │
        ▼
Rule Engine
        │
        ▼
Trade Signal
        │
        ▼
Backtester
```

---

# 프로젝트 구조

```text
autoresearch/
├── collector/
├── universe/
├── indicators/
├── agents/
│   ├── technical/
│   ├── fundamental/
│   ├── news/
│   ├── sector/
│   ├── market/
│   ├── risk/
│   ├── explain/
│   └── memory/
├── rule_engine/
├── backtest/
├── database/
├── report/
└── config/
```

---

# Agent 설계

## Universe Manager
- 거래대금 100억 이상
- 관리종목 제외
- ETF/SPAC 제외
- 거래정지 제외

2500개 → 약 100개 후보 선별

## Technical Agent (Rule 기반)
계산 항목
- CCI(9)
- ADX
- ATR
- 20MA
- 60MA
- RSI
- Bollinger Band
- MACD

출력
- Technical Score (0~100)
- 기술적 분석 근거

## Fundamental Agent
분석
- ROE
- 영업이익
- EPS
- 부채비율
- FCF
- PER

출력
- Fundamental Score
- 요약 리포트

## News Agent
- 뉴스 수집
- 중복 제거
- 요약
- 감성 분석
- 호재/악재 분류

출력
- News Score
- Summary
- Risk

## Sector Agent
- 업종 강도
- 업종 순위
- 섹터 로테이션

출력
- Sector Score

## Market Agent
분석
- KOSPI
- KOSDAQ
- 환율
- 금리
- 외국인
- 기관
- 선물

출력
- Market Score

## Risk Agent
분석
- ATR
- 갭
- 공매도
- 변동성
- 유상증자
- CB/BW
- 실적 발표 일정

출력
- Risk Score

## Explain Agent
사람이 읽는 보고서 생성

예시
- 추천 점수
- 매수 이유
- 리스크
- 뉴스 요약

---

# Memory Agent

## 목적
거래 패턴을 지속적으로 축적하고 통계적으로 검증한다.

### 저장 데이터

- Trade History
- Feature Snapshot
- Entry Snapshot
- Exit Snapshot
- Backtest Result
- Strategy Version
- Pattern Statistics

### Feature Snapshot 예시

- Date
- Code
- CCI9
- ADX
- ATR
- RSI
- MA20
- MA60
- Volume Ratio
- Sector Score
- Market Score
- Risk Score
- News Score
- Holding Days
- Profit(%)

### 패턴 분석

예시

- CCI < -150 → 승률 72%
- ADX > 25 → 평균수익 +8.4%
- 거래량 40~60% → 승률 증가
- 외국인 순매수 3일 이상 → 평균수익 증가

Memory Agent는
- 통계 엔진
- LLM 해석

두 계층으로 구성한다.

---

# Rule Engine

매수 조건

- 20MA > 60MA
- 20MA 상승
- CCI9 < -120
- CCI 상승 전환
- ADX > 20
- 거래량 감소
- Market Score > 60
- Risk Score < 40

출력

- BUY
- HOLD
- SELL

---

# Backtest Engine

AI 사용 금지

지원 기능

- Walk Forward Test
- Rolling Test
- Monte Carlo
- Parameter Sweep
- Heat Map
- Cross Validation

평가 지표

- CAGR
- MDD
- Sharpe Ratio
- Sortino Ratio
- Profit Factor
- Expectancy
- Win Rate
- Average Win
- Average Loss
- Holding Days
- Turnover

---

# Strategy Versioning

- v0.1 : CCI
- v0.2 : CCI + ADX
- v0.3 : CCI + ADX + News
- v0.4 : CCI + ADX + Memory

---

# Auto Improvement

Memory Agent는 전략을 직접 변경하지 않는다.

제안만 생성한다.

예시

- CCI Threshold -120 → -135
- ADX Threshold 20 → 24

최종 적용은 사람 승인.

---

# 개발 로드맵

## Phase 1
- PostgreSQL
- Collector
- Universe Manager
- Technical Agent
- Rule Engine
- Backtest

## Phase 2
- News Agent
- Explain Agent
- Sector Agent

## Phase 3
- Memory Agent
- Pattern Statistics
- Auto Improvement

## Phase 4
- Dashboard
- Daily Research Report
- Paper Trading
- Broker API 연동
