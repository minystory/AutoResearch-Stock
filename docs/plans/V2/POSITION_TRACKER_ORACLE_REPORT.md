# Paper Position Tracker — 오라클 리뷰 최종 보고서

**작성일**: 2026-08-24
**문서**: `docs/plans/V2/POSITION_TRACKER_PLAN.md` (2차 리뷰 반영 완료)
**결과**: ✅ **APPROVED** (2차 리뷰 통과)

---

## 1. 개요

S-003 첫 ENTRY 신호(08-24: 005930, 005380) 발생에 따라, Paper Trading의 핵심 검증 항목(진입가 차이/보유기간/손익/청산)을 측정하기 위한 **포지션 추적 기능** 계획. 신호 생성만 하던 기존 시스템에 관찰 계층을 추가한다.

**핵심 제약**: S-003 전략 조건(FROZEN)은 0줄 변경. 추가는 운영 인프라에 한정.

## 2. 리뷰 프로세스

| 단계 | 내용 | 결과 |
|------|------|------|
| 1차 리뷰 | 컨설팅 반영 초안 검증 (oracle, qwen3.7-max) | REQUEST_CHANGES (H3/M5/L2) |
| 반영 | 10건 모두 계획 문서에 수정 반영 | — |
| 2차 리뷰 | 수정안 검증 (동일 oracle 세션) | ✅ APPROVED (M2/L1 신규) |
| 반영 | 신규 3건 추가 반영 + TEST-PT 3건 추가 | 완료 |

## 3. 리뷰 발견 사항 및 해결 내역

### 1차 리뷰 (10건) — 전부 해결

| # | 심각도 | 발견 | 해결 |
|---|:---:|------|------|
| H-1 | HIGH | 매수 슬리피지 **이중 차감** (gross에 이미 반영 + total_cost에 재계산 → ~₩1,350/포지션 과소평가) | `total_cost = fee + tax만`, 슬리피지는 `buy/sell_slippage_cost` 정보용 필드로 분리 |
| H-2 | HIGH | `paper_trade.py:108` `Timedelta(days=20)` = calendar days → 09-14(월) 도출, 정답 09-22(화)와 8일 차이. `:104`도 +1일 = 금요일→토요일 버그 | §6 필수 수정 3건 표로 명시 |
| H-3 | HIGH | `expected_entry_price` 의미론 불일치 (계획=종가, 코드=시가) | 신호일 **종가** `c[-1]`로 통일, `:113` 수정 명시 |
| M-1 | MEDIUM | Idempotency 키 미지정 | `(symbol, signal_date)` 복합 키 + `has_signal()` API |
| M-2 | MEDIUM | `--check-only` 의미 미정의 (scheduler가 항상 전달) | "상태 갱신 허용 / fill·exit는 --execute"로 정의 |
| M-3 | MEDIUM | 원자적 쓰기 없음 (크래시 시 상태 불일치) | `.tmp → os.replace()` + 시작 시 CLOSED/trades 불일치 스캔 |
| M-4 | MEDIUM | 15:30 종가 발표 경쟁 (pykrx 미발표 위험) | scheduler 15:45로 버퍼 |
| M-5 | MEDIUM | 매도 슬리피지 미추적 | `sell_slippage_cost` 필드 추가 |
| L-1 | LOW | quantity 미규정 | 10주 고정 명시 |
| L-2 | LOW | 저장된 exit_date 신뢰 (임시공휴일) | cron 실행마다 재계산 |

### 2차 리뷰 (3건) — 반영 완료

| # | 심각도 | 발견 | 해결 |
|---|:---:|------|------|
| N-1 | MEDIUM | `--check-only 유지` vs `cron 복귀` 모순 — 검증 후 자동 fill/exit 경로 미지정 | **검증 후 scheduler에서 --check-only 제거 → --execute 모드 전환** 절차 명시 |
| N-2 | MEDIUM | PENDING fill 시 시가 누락 (NAS 재부팅/pykrx 장애/거래정지) 에러 처리 없음 | 지연 규칙: +1일 내 다음 시가 fill, +2일 EXPIRED, 거래정지 즉시 EXPIRED |
| N-3 | LOW | signals.json vs 기존 log.json 명명 모호 | **signals.json = log.json rename** 으로 명시 |

## 4. 확정 설계 요약

### 4.1 데이터 구조 (3중 가격 분리)

```
expected_entry_price = 신호일 종가 (c[-1])
market_open_price    = 실행일 KRX 시가 (실제 수집)
actual_entry_price   = market_open × (1 + 0.0005)  ← Paper Fill
```

### 4.2 손익 공식 (슬리피지 이중 차감 없음)

```
gross_pnl  = (actual_exit - actual_entry) × qty      ← 양방향 슬리피지 반영됨
total_cost = buy_fee + sell_fee + tax                ← 슬리피지 제외
net_pnl    = gross_pnl - total_cost
slippage   = buy_slippage_cost + sell_slippage_cost  ← 정보용 별도 필드
```

### 4.3 20 거래일 (KRX 캘린더)

```
D0 = entry_date → pykrx get_next_trading_day × 20 → D20 = exit
08-25(화) → 09-22(화) ✅ (calendar days 09-14(월) ❌)
추석 2026 (~09-25)이 D20 이후라 해당 포지션 영향 없음
```

### 4.4 Idempotency

```
같은 날 중복: has_signal(symbol, signal_date) → 스킵
연속일 신호:  is_open() → PENDING/OPEN이면 재진입 차단
```

### 4.5 운영 전환

```
배포 → 수동 --execute 1회 (첫 ENTRY fill 검증)
     → scheduler --check-only 제거 (자동 fill/exit)
     → 매일 15:45 cron: 신호 + fill + MTM + exit + P&L
```

## 5. 테스트 기준 (TEST-PT-001~017)

| 범위 | 테스트 |
|------|--------|
| 기본 | 001 ENTRY 생성, 002 Expected/Actual 분리, 003 Slippage, 004 Fee, 005 20거래일 |
| 운용 | 006 MTM, 007 EXIT, 008 Tax, 009 Net P&L, 010 2종목 동시, 011 재시작 복구 |
| 안전 | 012 중복 ENTRY, 013 OPEN 재진입, 014 휴장일 |
| 2차 추가 | 015 PENDING 지연 fill, 016 PENDING EXPIRED, 017 --execute 모드 |

**기존 113 tests 유지 필수.**

## 6. 파일 구조

```
scripts/
├── paper_trade.py        (기존 — 신호 생성, 필수 수정 3건)
└── position_tracker.py   (신규 — 포지션 상태 관리)

reports/paper_trading/
├── signals.json          (기존 log.json rename)
├── positions.json        (신규)
└── trades.json           (신규)
```

## 7. 리스크 및 남은 과제

| 리스크 | 완화 |
|--------|------|
| 08-25 NAS 재부팅/pykrx 장애로 첫 fill 실패 | PENDING 지연 규칙 (+1일 fill / +2일 EXPIRED) |
| cron 중복 실행 | (symbol, signal_date) 복합 키 |
| S-003 조건 오수정 | 필수 수정 3건 = 메타데이터만, diff 검증 |
| 종가 발표 지연 | 15:45 버퍼 |

## 8. 결론

**APPROVED** — 2차 리뷰 통과. 10건(1차) + 3건(2차) 모두 계획 문서에 반영 완료. 설계는 구현 가능 상태이며, 다음 단계(테스트 작성 → 구현 → 배포 → 08-25 첫 ENTRY 처리)는 사용자 지시 대기 중.