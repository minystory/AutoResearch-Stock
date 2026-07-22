# AutoResearch-KR (Pilot) 설계서 v2

> 원본 설계서(v1) 검토 결과를 반영한 수정안입니다. 변경/추가된 항목은 **[수정]** 표시했습니다.

## 프로젝트 목표

한국 주식시장(KOSPI/KOSDAQ)을 대상으로 CCI(9) 기반의 스윙 전략을 운용하는 AI Assisted AutoResearch 플랫폼을 개발한다.

핵심 철학:

> **규칙 기반 시스템이 매매를 결정하고, AI는 연구·평가·설명·개선만 담당한다.**

---

# 개발 원칙

- LLM은 주문을 내리지 않는다.
- LLM은 점수를 계산하지 않는다. **[수정] → LLM은 라벨/요약만 출력하고, 점수화는 항상 결정론적 규칙(매핑 테이블·수식)이 담당한다.**
- LLM은 백테스트 결과를 수정하지 않는다.
- LLM은 설명과 분석만 한다.
- 최종 매매는 Rule Engine이 수행한다.
- **[신규] 신호 계산과 주문 체결 시점은 항상 분리한다 (Look-ahead bias 방지).**
- **[신규] 백테스트는 거래비용(수수료·거래세·슬리피지)을 반드시 포함한다.**
- **[신규] Auto Improvement 제안은 통계적 유의성 검증을 통과한 것만 사람에게 제시한다.**

---

# 전체 아키텍처 **[수정]**

기존 구조에서 Score Aggregator의 역할을 "게이트 통과 후 랭킹"으로 좁히고, Portfolio Manager 계층을 신설했다.

```text
Data Collector
        │
        ▼
Price DB + News DB + Historical Universe DB (상장폐지 종목 포함)
        │
        ▼
Universe Manager
        │
후보 종목(약 100개)
        │
 ├─ Technical Agent   (정량, LLM 미사용)
 ├─ Fundamental Agent (정량, LLM 미사용)
 ├─ Sector Agent      (정량, LLM 미사용)
 ├─ Market Agent      (정량, LLM 미사용)
 ├─ Risk Agent        (정량, LLM 미사용)
 ├─ News Agent        (LLM: 라벨/요약만 생성, 점수화 X)
 └─ Explain Agent     (LLM: 사람이 읽는 보고서만 생성)
        │
        ▼
Rule Engine — 1단계: 하드 필터 (매수/매도 조건)
        │
   조건 통과 종목만 전달
        │
        ▼
Score Aggregator — 2단계: 통과 종목 간 가중합 랭킹 (매수 우선순위 결정용)
        │
        ▼
Portfolio Manager — 포지션 사이징 / 동시보유 상한 / 섹터 집중도 제한
        │
        ▼
Trade Signal (진입 시점: 당일 종가 확정 → 익일 시가 체결)
        │
        ▼
Backtester (거래비용 반영, AI 사용 금지)
        │
        ▼
Memory Agent — 통계 검증 → Auto Improvement 제안 (사람 승인 필요)
```

---

# 프로젝트 구조

```text
autoresearch/
├── collector/
├── universe/
│   └── historical_universe/     # [신규] 생존편향 방지용 시점별 유니버스 스냅샷
├── indicators/
├── agents/
│   ├── technical/                # 정량
│   ├── fundamental/               # 정량
│   ├── sector/                    # 정량
│   ├── market/                    # 정량
│   ├── risk/                      # 정량
│   ├── news/                      # LLM: 라벨/요약만
│   └── explain/                   # LLM: 리포트만
├── rule_engine/
│   ├── entry_rules/
│   └── exit_rules/                # [신규] 청산 규칙 명시적 분리
├── score_aggregator/              # [신규] 별도 모듈로 분리
├── portfolio_manager/             # [신규]
├── backtest/
│   └── cost_model/                # [신규] 수수료/세금/슬리피지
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
- **[신규] 백테스트 시에는 해당 과거 시점의 Historical Universe 스냅샷을 사용 (생존편향 방지)**

2500개 → 약 100개 후보 선별

## Technical Agent (정량, Rule 기반)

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
- Technical Score (0~100) — 수식으로만 산출, LLM 미개입
- 기술적 분석 근거 (수치 데이터)

## Fundamental Agent (정량)

분석
- ROE
- 영업이익
- EPS
- 부채비율
- FCF
- PER

출력
- Fundamental Score — 수식/규칙 기반
- 요약 리포트 (수치 표)

## News Agent **[수정: LLM 역할 축소]**

- 뉴스 수집
- 중복 제거
- 요약 (LLM)
- 감성 분류 (LLM) → **호재/악재/중립 라벨만 출력**
- **[수정] News Score는 LLM이 계산하지 않는다. Rule Engine이 관리하는 고정 매핑표로 점수화한다.**
  - 예: 호재 = +1, 악재 = -1, 중립 = 0, 복수 기사 시 가중평균

출력
- News Label (호재/악재/중립)
- Summary (LLM 생성 텍스트)
- Risk 태그 (유상증자/횡령/소송 등 키워드 기반 규칙 매칭)

## Sector Agent (정량)

- 업종 강도
- 업종 순위
- 섹터 로테이션

출력
- Sector Score

## Market Agent (정량)

분석
- KOSPI / KOSDAQ
- 환율
- 금리
- 외국인 / 기관 수급
- 선물

출력
- Market Score

## Risk Agent (정량)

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

## Explain Agent (LLM, 점수 미생성)

사람이 읽는 보고서 생성 — Rule Engine과 Score Aggregator가 이미 확정한 결과를 설명하는 역할만 수행

예시
- 추천 종목 및 산출된 점수 (인용만, 재계산 금지)
- 매수 이유 요약
- 리스크 요약
- 뉴스 요약

---

# Score Aggregator **[신규 — 명시적 설계]**

Rule Engine의 하드 필터를 통과한 종목에 대해서만 가중합 랭킹을 적용한다. Score 자체가 매수 여부를 뒤집지 못하며, "후보 중 우선순위"에만 관여한다.

```
1단계: Rule Engine 하드 필터 통과 종목만 후보로 진입
2단계: Final Score = w1·Technical + w2·Fundamental + w3·NewsScore
                    + w4·Sector + w5·Market − w6·Risk
3단계: Final Score 상위 N개만 실제 매수 대상으로 선정
```

- 가중치(w1~w6)는 LLM이 아니라 Walk-Forward 백테스트로 최적화하고, 변경 시 Auto Improvement 통계 검증 절차를 거친다.

---

# Rule Engine

## 매수 조건 (기존 유지)

- 20MA > 60MA
- 20MA 상승
- CCI9 < -120
- CCI 상승 전환
- ADX > 20
- 거래량 감소
- Market Score > 60
- Risk Score < 40

## 청산 조건 **[신규]**

- **손절**: 진입가 − 2×ATR(14) 하회 시 즉시 SELL
- **익절**: CCI9가 +100 재돌파 시, 또는 사전 설정 목표수익률 도달 시
- **시간 손절**: 보유일수가 사전 설정 상한(N일) 초과 시 강제 청산
- **추세 이탈**: 20MA가 60MA 아래로 재하향 돌파 시 SELL

## 체결 규칙 **[신규]**

- 신호 계산: 당일 종가 확정 후
- 체결: 익일 시가 기준 (백테스트/실전 동일 규칙 적용, Look-ahead bias 차단)

출력

- BUY
- HOLD
- SELL

---

# Portfolio Manager **[신규]**

개별 종목 판단(Rule Engine)과 계좌 전체 리스크 관리(Portfolio Manager)를 분리한다.

- **포지션 사이징**: 계좌자산 × 고정비율 ÷ (진입가 − 손절가) 기준 변동성 조정 사이징
- **동시 보유 종목 수 상한**
- **동일 섹터 비중 상한(%)**
- **계좌 전체 MDD 임계치 도달 시 신규 진입 중단 (circuit breaker)**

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

## 거래비용 모델 **[신규]**

- 매매수수료율 반영
- 매도 시 거래세율 반영
- 슬리피지 가정치 반영 (예: 체결가 대비 ±0.2%)
- 비용 반영 전/후 성과 비교표를 표준 리포트 항목으로 포함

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
- **[신규] 거래비용 차감 후 순수익률 (Net Return)**

---

# Strategy Versioning

- v0.1 : CCI
- v0.2 : CCI + ADX
- v0.3 : CCI + ADX + News
- v0.4 : CCI + ADX + Memory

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

# Auto Improvement **[수정: 통계적 가드레일 추가]**

Memory Agent는 전략을 직접 변경하지 않는다.

제안만 생성한다.

예시

- CCI Threshold -120 → -135
- ADX Threshold 20 → 24

## 제안 승인 전 필수 검증 조건 **[신규]**

사람에게 제시되기 전, 다음 3가지를 모두 통과한 제안만 "승인 후보"로 표시한다.

1. **최소 표본 수**: 관련 트레이드 건수 N ≥ 30
2. **Out-of-sample 검증**: Walk-Forward 테스트에서 재현되는지 확인
3. **통계적 유의성**: 신뢰구간(예: 95%) 기준으로 기존 파라미터 대비 유의미한 개선

최종 적용은 사람 승인.

---

# 개발 로드맵 **[수정: 순서 조정]**

## Phase 1

- PostgreSQL
- Collector (Historical Universe DB 포함)
- Universe Manager
- Technical Agent
- Rule Engine (매수 + 매도 조건 동시 구현)
- Backtest (거래비용 모델 + 체결 타이밍 규칙 포함)

## Phase 2

- Fundamental Agent
- Sector Agent
- Market Agent
- Risk Agent
- Score Aggregator
- Portfolio Manager

## Phase 3

- News Agent (라벨/요약 전용)
- Explain Agent
- Memory Agent
- Pattern Statistics
- Auto Improvement (통계 가드레일 포함)

## Phase 4

- Dashboard
- Daily Research Report
- Paper Trading
- Broker API 연동

---

# v1 → v2 주요 변경 사항 요약

| 구분 | v1 | v2 |
|---|---|---|
| LLM 점수 계산 | 모든 Agent가 Score 출력 (원칙과 모순) | News/Explain Agent는 라벨·텍스트만, 점수화는 결정론적 규칙 |
| Score Aggregator | 결합 방식 미정의, Rule Engine과 경로 충돌 | 하드 필터 → 가중합 랭킹의 2단계 구조로 명확화 |
| 청산 로직 | 매수 조건만 존재 | 손절/익절/시간손절/추세이탈 4종 명시 |
| 포트폴리오 리스크 | 종목 단위 Risk Score만 존재 | Portfolio Manager 신설 (사이징/상한/circuit breaker) |
| 생존편향 | 현재 유니버스만 사용 | Historical Universe DB로 시점별 스냅샷 관리 |
| 거래비용 | 백테스트 지표에 미포함 | 수수료/세금/슬리피지 반영, Net Return 지표 추가 |
| 체결 타이밍 | 미정의 | 당일 종가 신호 → 익일 시가 체결로 고정 |
| Auto Improvement | 사람 승인만 있고 통계 기준 없음 | 표본 수/Out-of-sample/유의성 3중 가드레일 추가 |
| 로드맵 순서 | Technical → News/Explain/Sector → Memory | 청산+비용모델을 Phase 1에 포함하도록 조정 |
