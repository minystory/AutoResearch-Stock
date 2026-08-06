# S-003 Paper Trading Plan

**Strategy**: S-003 Deep Pullback Recovery v1.0 (FROZEN)
**Phase**: Paper Trading (운영 관찰)
**Date**: 2026-07-24
**Status**: ACTIVE

---

## 1. 대상 전략 (변경 금지)

```
ENTRY:  Market != BEAR AND 20d Return > 0 AND 5d Return <= -5%
EXIT:   Hold 20 Trading Days
SL:     None
COST:   0.015% fee + 0.18% tax + 0.05% slippage
UNIVERSE: 005930, 000660, 005380, 000270, 035420
```

## 2. Paper Trading 일정

| Phase | 기간 | 목표 |
|-------|------|------|
| Warm-up | Day 1~10 | 시스템 안정화, 신호 생성 검증 |
| Observation | Day 11~30 | 첫 ENTRY/EXIT 사이클 관찰 |
| Validation | Day 31~60 | Backtest vs Paper 비교 |
| Decision | Day 60+ | Live 전환 여부 판단 |

## 3. 일일 운영 절차

```
장 마감 후 (15:30)
  1. KRX 종가 수집 (5종목)
  2. Benchmark 계산 (5종목 평균)
  3. S-003 신호 생성
  4. 로그 저장

장 시작 전 (08:30)
  1. 전일 신호 확인
  2. 보유 포지션 만기 확인 (D+20)
  3. 진입/청산 주문 준비

장 시작 후 (09:00)
  1. 시가 진입/청산
  2. 체결 확인
  3. 슬리피지 기록
```

## 4. 관찰 항목

| # | 항목 | 측정 방법 | 판정 기준 |
|---|------|---------|----------|
| 1 | 신호 일치성 | Backtest 신호 = Paper 신호 | 100% 일치 |
| 2 | 진입가 차이 | Actual / Expected - 1 | ±0.5% 이내 |
| 3 | 슬리피지 | Actual / 시가 - 1 | ±0.1% 이내 |
| 4 | 보유기간 | Exit일 - Entry일 | 20거래일 ±0 |
| 5 | 동시신호 처리 | 당일 진입 종목 수 | 자본 배분 정상 |

## 4.1 실행 순서 (Signal → Execution 분리)

```
Signal Date (T):
  signal_close = 종가[T]
  signal 생성

Execution Date (T+1):
  expected_entry = 시가[T+1]
  actual_entry = 실제 체결가
  slippage = actual / expected - 1
```

### 로그 예시

| 항목 | 값 |
|------|-----|
| strategy_id | S-003 |
| strategy_version | 1.0 (FROZEN) |
| signal_date | 2026-07-24 |
| signal_close | 72,000 |
| symbol_20d_return | +8.2% |
| symbol_5d_return | -6.1% |
| market_regime | NEUTRAL |
| benchmark_20d_return | +3.4% |
| execution_date | 2026-07-25 |
| expected_entry_price | 72,500 |
| actual_entry_price | 72,600 |
| slippage_pct | +0.14% |
| expected_exit_date | 2026-08-14 |

## 5. 중단 조건

| 조건 | 조치 |
|------|------|
| Backtest ≠ Paper 신호 | 원인 분석 완료까지 중단 |
| 연속 3회 손실 | 신규 진입 중단, 원인 분석 |
| 단일 종목 -15% 이상 | 즉시 청산 |
| 데이터 누락 | 당일 신호 생성 중단 |
| KOSPI -5% 급락 | 모든 신규 진입 보류 |

## 6. Go/No-Go 판정 (Day 60 기준)

### Go 조건 (모두 충족)

- [ ] 60일간 Paper Trading 정상 운영
- [ ] 신호 일치성 100%
- [ ] 진입가 차이 ±0.5% 이내
- [ ] 슬리피지 ±0.1% 이내
- [ ] 최소 5회 이상 ENTRY/EXIT 사이클 완료
- [ ] Paper Net P&L이 Backtest 기대치의 ±30% 이내
- [ ] 동시 신호 처리 오류 0건

### No-Go (하나라도 해당)

- [ ] 신호 불일치 발생
- [ ] 진입가 1% 이상 차이
- [ ] Paper P&L이 Backtest 대비 -50% 이하
- [ ] 시스템 오류로 3회 이상 거래 누락
- [ ] 자본 배분 오류 발생

## 7. 현재 상태 (2026-07-24)

```
Market: BEAR (bench 20d = -20.6%)
Signal: ALL HOLD (정상)
Phase: Warm-up (Day 1)
Next: Market BEAR 해제 시 첫 ENTRY 대기
```
