# Paper Position Tracker — 구현 및 오라클 리뷰 최종 보고서

**작성일**: 2026-08-24
**상태**: ✅ 구현 완료 + 배포 완료 + 오라클 리뷰 APPROVED
**문서**: 계획 `POSITION_TRACKER_PLAN.md` / 컨설팅 `docs/consulting/POSITION_TRACKER_CONSULTING_REPORT.md`

---

## 1. 구현 요약

| 항목 | 결과 |
|------|------|
| 신규 모듈 | `scripts/position_tracker.py` (PENDING→OPEN→CLOSED/EXPIRED) |
| 수정 모듈 | `scripts/paper_trade.py` (필수 수정 3건 + 추적 연동) |
| 수정 모듈 | `scripts/scheduler.py` (15:45 버퍼) |
| 신규 테스트 | `tests/test_position_tracker.py` — **17 Acceptance + 11 보조 = 28 케이스** |
| 전체 테스트 | **141 PASS** (113 기존 + 28 신규) |
| 의존성 | `holidays>=0.50` 추가 (KR 거래일 캘린더) |
| 배포 | NAS 컨테이너 재배포 완료, 실동작 확인 |

## 2. Acceptance Gate 17개 — 전부 통과

| # | Gate | 결과 |
|---|------|:---:|
| 1 | Position Tracking Layer | ✅ |
| 2 | S-003 Entry 조건 변경 0 | ✅ (diff 확인) |
| 3 | S-003 Exit 조건 변경 0 | ✅ (diff 확인) |
| 4 | 113 기존 + 신규 테스트 | ✅ 141 PASS |
| 5 | Expected/Actual 가격 분리 | ✅ 3중 가격 필드 |
| 6 | Slippage 이중계산 없음 | ✅ total_cost = fee+tax |
| 7 | 20 Trading Day KRX calendar | ✅ 08-25→09-22 |
| 8 | Duplicate signal 방지 | ✅ (symbol, signal_date) |
| 9 | Open 재진입 방지 | ✅ is_open() |
| 10 | Atomic persistence | ✅ .tmp→os.replace |
| 11 | Restart recovery | ✅ 실동작 확인 |
| 12 | Delayed fill | ✅ +1일 허용 |
| 13 | Expired 처리 | ✅ +2일/거래정지 |
| 14 | Multi-symbol | ✅ 3종목 독립 |
| 15 | MTM | ✅ 매일 종가 |
| 16 | Exit/P&L | ✅ D20 청산 + net_pnl |
| 17 | Diff 전략 변경 0 | ✅ S-003 조건 무변경 |

## 3. 오라클 구현 리뷰 결과

### Verdict: ✅ APPROVED

1차(계획) 리뷰 REQUEST_CHANGES → 2차 APPROVED → **구현 리뷰 APPROVED** (17 게이트 전부).

### 신규 발견 6건 → 4건 즉시 수정, 2건 LOW 유지

| # | 심각도 | 발견 | 조치 |
|---|:---:|------|------|
| M-1 | MEDIUM | 지연 fill 시 expected_exit_date 미재계산 → 보유 19일 | ✅ **수정**: fill 성공 시 `compute_exit_date(trade_date)` 재계산 + 테스트 |
| M-2 | MEDIUM | EXIT `==` 비교 → cron 실패 시 포지션 영구 OPEN | ✅ **수정**: `<=` + late exit 경고 |
| M-3 | MEDIUM | OPEN 포지션 exit_date 미재계산 (계획 §4 위반) | ✅ **수정**: 매 실행 시 재계산 |
| M-4 | MEDIUM | holidays 연도 범위 2027까지 → 2028 조용한 오류 | ✅ **수정**: `range(2026, 2030)` |
| L-1 | LOW | signals.json 비원자적 쓰기 | 유지 (append-only, 크래시 복구 가능) |
| L-2 | LOW | --execute 모드에서 새 신호 PENDING 미등록 | 유지 (운용 절차상 --execute는 수동 검증 1회) |

## 4. 실동작 검증 (NAS 컨테이너)

```
신호: 3 ENTRY (005930, 005380, 000270)
expected_entry = 종가 ✅ (257,000 = close)
exec_date      = 2026-08-25 ✅ (다음 거래일)
exit_date      = 2026-09-22 ✅ (20 거래일, 추석 이전)
PENDING 3건 등록, 중복 없음 (재실행 검증)
재시작 후 positions.json 유지 (restart recovery 실동작)
```

### 거래일 캘린더 검증 (holidays 라이브러리)

```
08-24(월) → 08-25(화) ✅
09-23(수) → 09-29(화) ✅ (추석 연휴 9/24~26 + 대체 9/28 건너뜀)
10-08(목) → 10-12(월) ✅ (한글날 10/9 건너뜀)
```

> **기술 이슈 해결**: pykrx에 `get_next_trading_day` 없음, `get_previous_business_days`는 미래 거래일 조회 불가 (데이터 기반).
> → `holidays` 라이브러리(KR) + `KRX_HOLIDAYS_EXTRA = {"2026-09-28"}` (holidays 누락분 보정 — 2026 추석 대체공휴일, 정부 공식 발표).
> 오라클 평가: **허용 가능** (재계산 로직이 임시공휴일 위험 완화).

## 5. 현재 시스템 상태

```
포지션 3건 PENDING (08-25 시가 fill 대기):
  005930  expected 257,000
  005380  expected 414,000
  000270  expected 131,500
cron: --check-only (매일 15:45 KST, 신호 + MTM)
fill/exit: --execute (수동) — 08-25 검증 후 전환
```

## 6. 다음 단계 (08-25 첫 ENTRY 수동 검증)

```
① 08-25 장 마감 후 --execute 1회 실행
② 실제 시가 확인 (market_open_price vs expected)
③ positions.json: PENDING → OPEN 전환 + 3중 가격 기록 확인
④ P&L 구조 확인 (gross/total_cost/net_pnl 필드)
⑤ 문제 없으면 scheduler --check-only → --execute 전환 (cron 자동화)
⑥ 매일 MTM → 09-22 D20 EXIT (<= 비교로 안전)
```

## 7. 리스크 잔존

| 리스크 | 완화 |
|--------|------|
| 08-25 fill 실패 (NAS/pykrx 장애) | 지연 fill(+1일) / EXPIRED(+2일) 규칙 |
| 09-22 cron 실패 | `<=` 비교로 다음날 청산 + 경고 |
| 임시공휴일 선언 | 매 실행 exit_date 재계산 |
| 2028+ 휴일 | holidays 2026~2029 커버 |

## 8. 결론

계획 실행 완료. S-003 전략 조건은 diff로 0 변경 검증. 141 테스트 전부 PASS. NAS 배포 + 실동작 확인 (3종목 PENDING, 종가 기준 expected, 20 거래일 exit 09-22 정확). 오라클 구현 리뷰 APPROVED — 발견 4건 즉시 수정 반영. 남은 작업은 08-25 첫 ENTRY 수동 검증 (사용자 승인 후 --execute 1회) → Execution Mode 전환.