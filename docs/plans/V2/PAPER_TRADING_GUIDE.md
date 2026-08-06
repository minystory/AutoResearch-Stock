# S-003 Paper Trading Operation Guide

**Strategy**: S-003 Deep Pullback Recovery
**Status**: VALIDATED CANDIDATE → Paper Trading Phase
**Date**: 2026-07-21

---

## 1. Signal Timing (미래 데이터 절대 금지)

### 규칙

```
Day T Close 확정 → Feature 계산 → Signal 생성 → Day T+1 Open 진입
```

### 구현 검증

- [x] `close[t]`만 사용 (high[t], low[t] 포함)
- [x] `close[t+1]` 절대 사용하지 않음
- [x] 20d return = close[t] / close[t-20] - 1
- [x] 5d return = close[t] / close[t-5] - 1
- [x] Benchmark 20d return = bench[t] / bench[t-20] - 1

### 주의사항

- 장 마감 전(15:30 이전)에는 Signal 생성 금지
- 당일 종가가 확정된 후에만 Feature 계산
- 다음 거래일 시가로 진입 (당일 종가 체결 금지)

---

## 2. Entry Price 정의

### 백테스트와 Paper Trading 통일

| 항목 | 백테스트 | Paper Trading |
|------|---------|--------------|
| 진입가 | Day T+1 시가 | Day T+1 시가 |
| 슬리피지 | +0.05% (매수) | 실제 체결가와 비교 |
| 수수료 | 0.015% (매수/매도) | 실제 수수료와 비교 |
| 세금 | 0.18% (매도 시) | 실제 세금과 비교 |

### 검증 포인트

- Paper 진입가가 Day T+1 시가 ±0.5% 이내인지 확인
- 0.5% 이상 차이 발생 시 갭 원인 분석 (공시, 배당, 뉴스)

---

## 3. 20-Day Exit 정의

### Day 0 = 진입일 (Day T)

```
Day 0: 진입 신호 발생 (Day T close)
Day 1: 실제 진입 (Day T+1 open)
...
Day 20: 종가에 청산 (Day T+20 close)
```

### 두 가지 정의 (선택 필요)

| 정의 | 보유기간 | 장점 | 단점 |
|------|---------|------|------|
| A: 자연일 20일 | 거래일 약 14~16일 | 단순 | 휴장일 포함 |
| B: 거래일 20일 | 자연일 약 28~30일 | 백테스트와 일치 | 실제 달력 관리 필요 |

**권장: 정의 A (자연일 20일)** — 백테스트가 이 정의를 사용했으며, 단순하고 오차 최소화.

### Exit 시점

- Day 20 종가 기준 청산
- Day 20이 휴장일인 경우: 직전 거래일 종가로 청산
- Day 20이 주말인 경우: 금요일 종가로 청산

---

## 4. Capital Competition (동시 신호 처리)

### 문제

5개 종목에서 동시에 신호 발생 시 자본 부족 가능성.

### 규칙 (우선순위)

```
1. 가장 먼저 발생한 신호 우선
2. 동시 신호: Signal Strength 기준 (5d return 절대값이 큰 순서)
3. 자본 부족 시: 후순위 신호 Skip (다음 기회 대기)
```

### 예시

```
Day T:
  005930: 5d=-7.2% → 우선순위 1
  000660: 5d=-5.8% → 우선순위 2
  005380: 5d=-6.1% → 우선순위 3

Portfolio Cash: 3,000,000
  005930: 900,000 (진입 가능)
  000660: 800,000 (진입 가능, 잔액 1,300,000)
  005380: 1,500,000 (진입 불가, 잔액 부족 → Skip)
```

### 포지션 사이징

- 기본: 10주 고정
- 최대 동시 보유: 5종목
- 종목당 최대 배분: 총 자본의 20%

---

## 5. Daily Operation Procedure

### 장 마감 후 (15:30~16:00)

```
1. KRX 종가 데이터 수집 (5종목)
2. Benchmark 20d return 계산 (5종목 평균)
3. Market Regime 확인 (Bear → Skip)
4. 각 종목별:
   a. 20d return > 0?
   b. 5d return <= -5%?
   → YES: 신호 생성 → 다음날 시가 진입 예약
```

### 장 시작 전 (08:30~09:00)

```
1. 전일 예약된 신호 확인
2. 현재 보유 포지션 확인
3. 20일 도래 포지션 확인 → 당일 종가 청산
4. 신규 진입 주문 준비 (시가 지정)
```

### 장 시작 후 (09:00~09:05)

```
1. 시가 확인
2. 진입 주문 실행 (Market Order)
3. 체결 확인
4. 로그 기록: symbol, entry_price, entry_date, expected_exit_date
```

---

## 6. Monitoring Log

### Daily Log Format

```json
{
  "date": "2026-07-21",
  "signals_generated": 2,
  "entries": [
    {"symbol": "005930", "entry_price": 72000, "quantity": 10, "exit_date": "2026-08-10"},
    {"symbol": "000270", "entry_price": 95000, "quantity": 10, "exit_date": "2026-08-10"}
  ],
  "exits": [
    {"symbol": "005380", "entry_price": 88000, "exit_price": 92000, "pnl": 40000, "holding_days": 20}
  ],
  "open_positions": 3,
  "total_equity": 10500000,
  "cash": 3000000
}
```

---

## 7. Backtest vs Paper Comparison

### 30일 후 비교 항목

| 항목 | Backtest 기대값 | Paper 실제값 | 차이 |
|------|:------------:|:----------:|:----:|
| 신호 발생 수 | ~8~10건/월 | | |
| 진입 체결률 | 100% | | |
| 평균 슬리피지 | 0.05% | | |
| 평균 수수료 | 0.015% | | |
| Win Rate | 55~66% | | |
| Net Return (월) | +1~5% | | |

### 허용 오차

- 슬리피지: 실제가 예상의 2배 이내 (0.1% 이하)
- 체결률: 90% 이상
- 수익률: Paper가 Backtest의 ±30% 이내

---

## 8. Emergency Procedures

- **연속 3회 손실**: 신규 진입 중단, 원인 분석
- **단일 종목 -15% 이상**: 즉시 청산 (시스템 알림)
- **현금 부족**: 신규 진입 자동 Skip
- **데이터 누락**: 당일 모든 신호 생성 중단
- **시장 급락 (KOSPI -5% 이상)**: 모든 신규 진입 보류
