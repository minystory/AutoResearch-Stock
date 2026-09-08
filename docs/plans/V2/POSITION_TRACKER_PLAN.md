# Paper Position Tracker — 정밀 설계 계획 (컨설팅 + 오라클 리뷰 + 사용자 승인 반영)

**전략**: S-003 Deep Pullback Recovery v1.0 (FROZEN — 이번 작업에서 전략 로직 변경 금지)
**목적**: Paper Trading 운영 인프라/관찰 계층 추가 (신호 생성 → 포지션 추적)
**상태**: ✅ 설계 확정 — 구현 명세서 (오라클 2차 리뷰 APPROVED + 사용자 승인 2026-08-24)
**기한**: 2026-08-25 첫 ENTRY 처리 전 구현 완료

---

## 0. 리뷰 이력

```
1차 오라클 리뷰 (2026-08-24): REQUEST_CHANGES — HIGH 3 / MEDIUM 5 / LOW 2 → 전부 반영
2차 오라클 리뷰 (2026-08-24): APPROVED — 신규 MEDIUM 2 / LOW 1 → 반영
사용자 승인 (2026-08-24): 구현 명세서 수준 인정, Acceptance Gate 확정, 구조 고정
```

---

## 0.5 구현 승인 기준 (Acceptance Gate — 사용자 확정)

> 최상위 제약조건: **"S-003 전략 코드는 동결되어 있으며 수정 대상이 아니다.
> Position Tracking Layer만 추가한다."**
> 첫 거래는 시스템 검증 거래로 취급한다.

| # | Gate | 기준 |
|---|------|------|
| 1 | 신규 Position Tracking Layer 구현 | position_tracker.py 완성 |
| 2 | S-003 Entry 조건 변경 | **0** |
| 3 | S-003 Exit 조건 변경 | **0** |
| 4 | 113 기존 테스트 | PASS |
| 5 | 신규 테스트 17개 | PASS |
| 6 | Expected/Actual 가격 분리 | 3중 가격 필드 유지 |
| 7 | Slippage 이중계산 없음 | total_cost = fee+tax만 |
| 8 | 20 Trading Day KRX calendar | D0~D20 거래일 계산 |
| 9 | Duplicate signal 방지 | (symbol, signal_date) |
| 10 | Open position 재진입 방지 | is_open() |
| 11 | Atomic JSON persistence | .tmp → os.replace() |
| 12 | Restart recovery | 시작 시 불일치 스캔 |
| 13 | Delayed fill 처리 | +1일 내 fill |
| 14 | Expired 처리 | +2일/거래정지 EXPIRED |
| 15 | Multi-symbol 처리 | 005930+005380 독립 |
| 16 | MTM 처리 | 매일 종가 갱신 |
| 17 | Exit/P&L 처리 | D20 청산 + net_pnl |
| 18 | 전략 코드 변경 없음 | **Diff 검증 필수** |

## 0.6 고정 구조 (사용자 확정)

```
S-003 FROZEN
    │
    │ Signal
    ▼
paper_trade.py
    │
    ├── signals.json
    │
    ▼
Position Tracking Layer
    │
    ├── PENDING
    │      ↓
    ├── OPEN
    │      ↓
    ├── CLOSED
    │
    └── EXPIRED
           │
           ▼
      trades.json
```

---

## 1. 핵심 원칙

```
S-003 Entry/Exit 조건: 단 한 줄도 변경하지 않음
이번 변경 범위: Paper Trading 관찰 계층 추가만
```

## 2. 데이터 구조 (positions.json)

### Position 필드 (Expected/Actual 완전 분리)

```json
{
  "signal_date": "2026-08-24",
  "symbol": "005930",
  "expected_entry_price": 270000,
  "entry_date": "2026-08-25",
  "market_open_price": 270000,
  "actual_entry_price": 270135,
  "quantity": 10,
  "expected_exit_date": "2026-09-22",
  "status": "OPEN",
  "exit_date": null,
  "exit_price": null,
  "gross_pnl": null,
  "buy_slippage_cost": 67.5,
  "sell_slippage_cost": null,
  "buy_fee": 40.5,
  "sell_fee": null,
  "tax": null,
  "total_cost": null,
  "net_pnl": null
}
```

### 3중 가격 분리 (Backtest ↔ Paper 비교 핵심)

| 필드 | 의미 | 시점 |
|------|------|------|
| `expected_entry_price` | **신호일 종가** (`c[-1]`) 기준 예상 진입가 | 08-24 |
| `market_open_price` | 실행일 실제 KRX 시가 | 08-25 |
| `actual_entry_price` | 시가 × (1 + slippage) = Paper Fill가 | 08-25 |

> **오라클 반영 (HIGH-3)**: `expected_entry_price` 의미론을 **신호일 종가**로 통일.
> 기존 `paper_trade.py:113`이 `o[-1]`(시가) 사용 → `c[-1]`(종가)로 수정 필수 (§6).

### quantity 규정 (오라클 반영 LOW-1)

```
quantity = 10 주 고정 (1계약당 10주, 초기 자본 기준 시뮬레이션)
추후 자본 기반 사이징 필요 시 별도 작업으로 분리
```

## 3. Paper Fill 계산 (비용 완전 분리 — 오라클 HIGH-1 반영)

### 매수 (08-25)

```
market_open_price  = KRX 시가 (실제 수집)
actual_entry_price = market_open × (1 + 0.0005)   ← slippage 분리
buy_fee            = actual_entry_price × qty × 0.00015
buy_slippage_cost  = (actual_entry_price - market_open) × qty   ← 정보용 필드
```

### 매도 (D+20 거래일 종가)

```
market_close_price = KRX 종가 (실제 수집)
actual_exit_price  = market_close × (1 - 0.0005)
sell_fee           = actual_exit_price × qty × 0.00015
tax                = actual_exit_price × qty × 0.0018
sell_slippage_cost = (market_close - actual_exit_price) × qty   ← 정보용 필드
```

### 손익 계산 (슬리피지 이중 차감 방지)

> **오라클 반영 (HIGH-1)**: `gross_pnl`은 이미 양방향 슬리피지가 반영된
> `actual_*` 가격으로 계산. `total_cost`에 슬리피지를 다시 넣으면
> **매수 슬리피지 이중 차감** 발생 (예: 005930 10주 기준 ~₩1,350 과소평가).

```
gross_pnl = (actual_exit_price - actual_entry_price) × qty   ← 양방향 슬리피지 포함
total_cost = buy_fee + sell_fee + tax                        ← 슬리피지 제외 (이미 gross에 반영)
net_pnl   = gross_pnl - total_cost
```

| 항목 | 기록 방식 |
|------|----------|
| Gross P&L | `gross_pnl` 필드 (actual 가격 기준) |
| Fee | `buy_fee` + `sell_fee` (total_cost에 포함) |
| Tax | `tax` (total_cost에 포함) |
| Slippage | `buy_slippage_cost` + `sell_slippage_cost` (정보용, total_cost 제외) |
| Net P&L | `net_pnl` = gross - total_cost |

## 4. 20 거래일 계산 (KRX Trading Calendar — 오라클 HIGH-2 반영)

### 오류 수정: calendar days 금지

```
2026-08-25(화) → +20 calendar days = 09-14(월) ❌ (기존 코드: pd.Timedelta(days=20) = 09-14)
→ KRX 거래일 기준 D0 + 20 거래일 = 09-22(화) ✅
```

### 구현

```
D0 = entry_date (거래일)
D1, D2, ..., D20 = 이후 20번째 거래일
거래일 정의: 평일(월~금) + KRX 휴장일 제외
KRX 휴장일: 한국 공휴일, 임시공휴일, 연휴 대체휴무
```

### 휴장일 데이터 소스

- pykrx `get_previous_trading_day` / `get_next_trading_day` 반복 호출 (최대 20회)
- 또는 KRX 휴장일 목록 상수 + 공휴일 계산 (테스트 데이터 포함)

### expected_exit_date 재계산 (오라클 반영 LOW-2)

```
저장된 expected_exit_date를 신뢰하지 않고, cron 실행마다
현재 거래일 캘린더로 재계산 → 임시공휴일 선언 등에 안전
```

### 실행 시간 버퍼 (오라클 반영 MEDIUM-4)

```
기존 scheduler 15:30 시작 = KRX 종가 발표 직후 → pykrx 종가 미발표 경쟁 위험
→ 15:45 이후 실행으로 버퍼 확보 (scheduler.py market_close = time(15, 45))
```

## 5. 파일 구조

```
scripts/
├── paper_trade.py        (기존 — 신호 생성만, 수정 최소화)
└── position_tracker.py   (신규 — 포지션 상태 관리)

reports/paper_trading/
├── signals.json          (신호 로그 — 기존 log.json rename, 2차 리뷰 반영)
├── positions.json        (포지션 상태 — 신규)
└── trades.json           (완료 거래 — 신규)
```

### position_tracker.py API

```python
class PositionTracker:
    def __init__(self, positions_path: str, trades_path: str): ...
    def load(self) -> None: ...                    # 재시작 복구
    def create_entry(self, signal: dict, market_open: float) -> Position: ...
    def mark_to_market(self, symbol: str, price: float) -> None: ...
    def close_position(self, symbol: str, exit_price: float) -> Trade: ...
    def is_open(self, symbol: str) -> bool: ...    # 중복 ENTRY 방지
    def has_signal(self, symbol: str, signal_date: str) -> bool: ...  # (symbol, signal_date) 중복 검사
    def get_entry_signal_date(self, symbol: str) -> str: ...
    def save(self) -> None: ...                    # 원자적 쓰기: .tmp 작성 후 os.replace()
```

### 원자적 쓰기 (오라클 반영 MEDIUM-3)

```
모든 JSON 저장: {file}.json.tmp → os.replace({file}.json.tmp, {file}.json)
시작 시 복구: positions.json에서 status=CLOSED인데 trades.json에 없는 레코드 스캔
→ 닫힘 직전 크래시 감지, 재청산 재시도
```

## 6. paper_trade.py 연동 (필수 수정 목록 명시 — 오라클 HIGH-2/HIGH-3 반영)

### 필수 수정 (버그 수정 — 전략 조건 아님)

| 행 | 현재 | 수정 | 근거 |
|----|------|------|------|
| :104 | `exec_date = timestamp + Timedelta(days=1)` | 다음 **거래일** 계산 | 금요일 신호 → 토요일 실행일 버그 |
| :108 | `expected_exit_date = timestamp + Timedelta(days=20)` | **20 거래일** 계산 | 09-14(월) vs 09-22(화) 오류 |
| :113 | `expected_entry_price = o[-1]` (시가) | `c[-1]` (**종가**) | 계획 §2 의미론 통일 |

> ⚠️ S-003 **Entry/Exit 조건** (BEAR 판정, r20/r5 임계값)은 변경 금지.
> 위 3건은 신호 **메타데이터** 수정일 뿐 전략 조건 아님.

### 추가 흐름 (신호 생성 이후)

```
기존: 신호 생성 → signals.json 저장
추가:
  1. ENTRY 신호 → position_tracker에 PENDING 등록
     (expected_entry_price=종가 기록, entry_date=다음 거래일)
  2. PENDING 포지션 → 오늘 시가로 paper fill
     (market_open_price, actual_entry_price 기록)
  3. OPEN 포지션 → 오늘 종가로 MTM
  4. D+20 도래 포지션 → 종가로 청산 + 손익 기록
```

### --check-only 의미 정의 (오라클 반영 MEDIUM-2 + 2차 리뷰 반영)

```
scheduler.py가 항상 --check-only 전달 (현재 무의미한 플래그)
→ 의미 부여: "신호 생성 + 포지션 상태 파일 갱신 (MTM 포함) 허용,
              단 신규 ENTRY fill/EXIT 실행은 별도 플래그 --execute 필요"
→ 배포 직후: 수동 1회 --execute로 첫 ENTRY fill 검증
→ 검증 후: scheduler.py에서 --check-only 제거 (--execute 모드로 전환)
  = cron이 이후 자동으로 fill/exit 수행
→ 전환 시점까지 PENDING 포지션은 수동 --execute로 처리
```

### 첫 ENTRY 수동 검증 절차 (사용자 확정 — 시스템 검증 거래)

```
08-25 (005930 + 005380 — 자동 실행 금지, 수동 검증 우선)
   ↓
1. 첫 Fill 수동 실행 (--execute)
   ↓
2. 실제 Open 확인 (market_open_price vs 신호일 종가)
   ↓
3. Expected vs Actual 검증 (expected_entry_price ≠ actual_entry_price 확인)
   ↓
4. positions.json 확인 (PENDING → OPEN 전환, 3중 가격 필드 기록)
   ↓
5. P&L 계산 구조 확인 (gross = actual 기준, total_cost = fee+tax)
   ↓
6. 문제 없음 확인
   ↓
7. Execution Mode 전환 (scheduler --check-only 제거)
```

### PENDING fill 에러 처리 (2차 리뷰 반영 MEDIUM)

```
시나리오: entry_date 당일 cron 실패/시가 누락 (NAS 재부팅, pykrx 장애, 거래정지)
규칙:
  - entry_date + 1 거래일 이내: 다음 가용 시가로 fill (경고 로그)
  - entry_date + 2 거래일 이상 경과: EXPIRED 상태로 마킹 (수동 검토 필요 로그)
  - 거래정지(시가 0/N/A)는 EXPIRED로 즉시 마킹
```

## 7. 테스트 계획 (TEST-PT 시리즈)

| ID | 테스트 | 검증 |
|----|--------|------|
| TEST-PT-001 | ENTRY 생성 | PENDING → OPEN 전환 |
| TEST-PT-002 | Expected/Actual 분리 | 3중 가격 필드 구분 |
| TEST-PT-003 | Slippage 계산 | buy = open × 1.0005 |
| TEST-PT-004 | Fee 계산 | 0.015% 정확 |
| TEST-PT-005 | 20 Trading Day 계산 | 09-13(일) 배제, 09-22 도출 |
| TEST-PT-006 | MTM | unrealized P&L 갱신 |
| TEST-PT-007 | EXIT | D+20 종가 청산 |
| TEST-PT-008 | Tax 계산 | 매도 0.18% |
| TEST-PT-009 | Net P&L | gross - fee - tax (슬리피지 이중 차감 없음) |
| TEST-PT-010 | 2종목 동시 ENTRY | 005930+005380 독립 추적 |
| TEST-PT-011 | 재시작 복구 | positions.json 로드 + CLOSED/trades 불일치 스캔 |
| TEST-PT-012 | 중복 ENTRY 방지 | 같은 날 2회 실행 → 1건만 |
| TEST-PT-013 | OPEN 종목 재진입 방지 | is_open 체크 |
| TEST-PT-014 | 휴장일 처리 | 공휴일 건너뜀 |
| TEST-PT-015 | PENDING 지연 fill | entry_date+1일 내 시가 fill (경고 로그) |
| TEST-PT-016 | PENDING EXPIRED | entry_date+2일 경과 → EXPIRED 마킹 |
| TEST-PT-017 | --execute 모드 | cron 전환 후 자동 fill/exit 동작 |

### Idempotency (중요 — 오라클 MEDIUM-1 반영)

```
중복 검사 키: (symbol, signal_date) 복합 키
cron이 하루 2회 실행되어도:
  005930 ENTRY → 005930 ENTRY (중복) ❌ 금지
  → has_signal(symbol, signal_date) 검사 → 이미 처리됨 → 스킵

연속 거래일 신호 (정상 케이스):
  08-24 005930 ENTRY → 08-25 005930 ENTRY (정상, 별개 signal_date)
  → is_open() 검사 → PENDING/OPEN 상태면 재진입 차단
```

## 10. 구현 순서 (사용자 확정)

```
① position_tracker.py 구현
② 신규 테스트 17개 작성
③ paper_trade.py 통합
④ 113 + 17 전체 테스트
⑤ Diff 검증 (S-003 전략 코드 변경 0)
⑥ Docker 재빌드 → NAS 배포
⑦ 08-25 첫 ENTRY 수동 검증 (위 절차)
⑧ Execution Mode 전환
⑨ 매일 MTM 기록
⑩ D+20 실제 EXIT (09-22)
⑪ Backtest ↔ Paper 비교
```

## 9. 완료 기준 (Acceptance Gate 통합)

```
[ ] 신규 Position Tracking Layer 구현 완료
[ ] S-003 Entry 조건 변경 0 (diff 검증)
[ ] S-003 Exit 조건 변경 0 (diff 검증)
[ ] 113 기존 테스트 PASS
[ ] 신규 TEST-PT-001~017 모두 PASS
[ ] Expected/Actual 가격 분리 (3중 가격 필드)
[ ] Slippage 이중계산 없음 (total_cost = fee+tax만)
[ ] 20 Trading Day KRX calendar 적용 (09-22 도출 확인)
[ ] Duplicate signal 방지 ((symbol, signal_date))
[ ] Open position 재진입 방지 (is_open())
[ ] Atomic JSON persistence (.tmp → os.replace())
[ ] Restart recovery (CLOSED/trades 불일치 스캔)
[ ] Delayed fill 처리 (+1일 내 fill)
[ ] Expired 처리 (+2일/거래정지)
[ ] Multi-symbol 처리 (005930+005380 독립)
[ ] MTM 처리 (매일 종가 갱신)
[ ] Exit/P&L 처리 (D20 청산 + net_pnl)
[ ] 08-25 첫 ENTRY 수동 검증 → Execution Mode 전환 절차 적용
```