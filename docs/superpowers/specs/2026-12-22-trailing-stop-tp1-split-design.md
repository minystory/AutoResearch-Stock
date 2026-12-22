# Stage 7 트레일링 스탑 + TP1 2분할 재구성 설계서

- 상태: 사용자 B안 + 러너 적용 범위(winner만) 확정. 빌더 체크 반영 완료.
  적대적 리뷰 FAIL(F-01~F-09) 개정 반영 완료, 재승인 대기.
- 기준 코드: `trading_engine` V2 (`FR+B60-FixedATR` / `cci_tuned_fr_b60_defensive`)
- 거버넌스: 단일 가설 변경, 동결 프리셋 동작 0-diff 보존, `OOS(2024+)` 봉인, `experiment_ledger.jsonl` 무변경

## 1. 의도와 목적

Stage 7(보유 중 MTM·청산)에 트레일링 스탑이 없고 익절이 기존 과열 조건
(`CCI_fast > cci_exit`, 기본값 CCI9 > 100) 시 100% 전량 청산뿐이다.
B안으로 Stage 7을 **2분할 청산**으로 재구성한다:

1. 1차: 기존 익절 시그널에서 **50%만 부분 익절(TP1)**
2. 2차: 잔량 50%만 **트레일링 스탑**(고점 종가 추적, 단조 상향)으로 추세 추종 청산

## 2. 현재 구조 (확인 완료)

- `CciTunedExitPolicy`(`strategy/cci_tuned.py`)는 무상태(stateless) 4단계 정책이다:
  ATR 손절 → 추세붕괴 → `CCI_fast > cci_exit` 전량 익절 → 시간손절.
- 진입 후 최고 종가(peak)를 추적하는 상태가 없고, 피처에도 없다. 절대 ATR이 없어
  `atr_pct`(및 진입 고정 `entry_atr_pct`)만 사용 가능하다.
- `BacktestEngine.run()`의 매도 주문은 항상 전량(`pos.quantity`)이며,
  `_fill_pending_orders()`는 매도 체결 시 `_open_trade_meta`를 즉시 `pop`한다.
  부분 매도가 들어오면 진입 시점·매수 수수료 정산이 유실되는 구조적 제약이 있다.
- 하위 회계 `PortfolioManager.apply_sell()`(`portfolio/portfolio_manager.py:183-228`)은
  부분 매도를 이미 지원한다: 평균 매입가는 유지되고
  `realized = gross_proceeds - 평균단가×수량 - 수수료 - 세금`으로 계산되며,
  잔량 수량은 포지션에 남는다.
- 매수 승인 수량은 `RiskManager`가 한도 나눗셈 결과의 최소값이라 분수 `Decimal`이
  될 수 있다(`risk/risk_manager.py:90-97,252-289`, 정수 절단 없음).
- 매도 수수료·세금은 거래대금 비례·무반올림·최소액 없음
  (`execution/cost_model.py:67-80`).
- 참고 구현 `src/research/h017_core.py`의 트레일링은
  `h_max_close - k_trail × ATR14(당일 롤링)`, TP1 이후 활성화, 스탑선 단조 상향이다.
  본 설계는 이 중 **TP1 이후 활성화 + 단조 상향**만 차용한다(§3 비목표 참조).

## 3. 목표 / 비목표

### 목표

- `trading_engine`에 opt-in 트레일링 스탑 + TP1 부분 익절을 정식 구현한다.
- 기본값 비활성으로 동결 프리셋 `FR+B60`의 주문·거래·자본곡선·지표가 기존과
  동일함을 보장한다(신규 파라미터만큼 직렬화 키가 늘어나는 것은 허용).
- `D` 종가 신호 → `D+1` 시가 체결 인과성을 유지한다(lookahead 0).

### 비목표

- `h017_core`의 arm/floor(본절 방어선), 롤링 ATR, 분할매수(scale-in) 이식.
- 부분 익절 외의 비중 조절(피라미딩, 2단 트레일링).
- 실전 스케줄러(`src/rule_engine/exit.py`, `src/executor/scheduler.py`) 패리티 변경.
- 동결 프리셋 JSON 변경, 신규 프리셋 파일 추가(CLI opt-in으로만 활성화).
- `OOS(2024+)` 열람, 원장 기록.

## 4. 설계

### 4-1. 파라미터 (`CciTuningParameters`, 기본값 전부 비활성)

| 파라미터 | 기본값 | 의미 | 검증 |
|:--|:--|:--|:--|
| `tp1_sell_ratio` | `None` | `None`이면 기존 전량 익절, 값이면 `(0, 1]` 구간 부분 익절 비율 | `(0, 1]` 범위 |
| `trail_atr_mult` | `None` | `None`이면 트레일링 비활성, 값이면 `k_trail` 배수 | 양수 (> 0) |

조합 규칙(fail-closed, 로더 검증):

- `trail_atr_mult`가 설정됐는데 `tp1_sell_ratio`가 `None`이거나 `1.0`이면 거부한다.
  전량 익절이 먼저 발동해 트레일링이 무의미해지는 조합을 차단한다.
- `tp1_sell_ratio`만 설정되고 `trail_atr_mult`가 `None`인 경우는 허용한다.
  이 경우 잔량은 다음 과열 조건에서 전량 청산된다(§4-2 fallback).
- `tp1_sell_ratio == 1.0`(단독)은 허용하되 정책에서는 기존 전량 익절 경로와
  동일하게 처리한다(사유 `cci_overbought`, 래치 없음).

로더(`strategy_def/loader.py`): 허용 키 목록에 2종 추가, 기존 `_opt_float` 패턴으로
`null` → `None` 파싱(bool·문자열·NaN·Inf 거부), `_validate_cci_tuning()`에
범위·조합 검증 추가.

### 4-2. 청산 정책 단계 (`CciTunedExitPolicy.evaluate`)

정책 인스턴스에 종목별 래치 상태
(`peak_close`, `tp1_taken`, `trail_level`, 진입 식별자)를 유지한다.

- **진입 식별자**: `StrategyContext.entry_timestamp: datetime | None = None`
  필드를 additive로 추가하고, 상태 키는 `(symbol, entry_timestamp)`로 한다.
  연구 러너는 보유 포지션의 `entry_timestamp`를 공급한다.
  식별자가 없는 호출자(기타 러너·테스트)에서는 `(symbol, entry_price)`로
  폴백하며, 이 경우 `bars_since_entry == 0` 리셋에 의존하는 한계가 문서화된다.
- **상태 수명주기**: 상태는 청산 *결정* 시점이 아닌 진입 식별자 교체 시점에
  정리한다. 같은 종목에 다른 식별자의 상태가 생기면 기존 상태를 제거(GC)한다.
  따라서 거부된 전량·부분 주문 후에도 동일 포지션의 래치는 유지되며,
  TP1의 이중 발동(F-03)이 차단된다. 위기청산·상장폐지처럼 정책을 거치지 않는
  전량 종료도 다음 진입의 새 식별자로 정리된다(F-02).
- **게이팅**: `tp1_sell_ratio`와 `trail_atr_mult`가 모두 `None`이면 상태 추적을
  일절 수행하지 않는다(기존 무상태 결정성 유지).
- 리셋 시 `peak_close` 초기값은 `max(entry_price, current_price)`로 한다.
  TP1 발동 시에는 peak를 재설정하지 않는다(진입부터 누적된 고점 종가를 유지).

평가 순서:

- **(준비)** `current_price > 0`이면 1단계보다 먼저
  `peak_close = max(peak_close, current_price)`로 갱신한다(`D` 종가까지만, 인과적).
  1·2단계에서 반환되는 봉은 청산 봉이라 peak 갱신 누락이 결과에 영향이 없다.
- 단, 위기 봉(`forced_reduce_pct >= 1.0`)은 엔진이 정책 평가 전에 `continue`하므로
  그날 종가가 peak에 반영되지 않는다. 위기 주문이 거부돼 포지션이 생존하는
  경우에만 영향이 남는 알려진 한계로 §7에 명시한다(F-08).
1. **ATR/하드 손절** — 기존 그대로 100% 전량.
2. **추세붕괴** — 기존 그대로 100% 전량.
3. **TP1/트레일링 분기** (2단계 이후, 시간손절 이전). 전제는
   `entry_price > 0 and current_price > 0`(종가 0 봉에서는 트레일링·TP1 판정 보류, F-04):
   - `tp1_sell_ratio`가 `None`이거나 `1.0`이면 기존 과열 전량 익절(0-diff).
   - 설정되고(`(0, 1)`) 아직 `tp1_taken`이 아니면: 기존 익절 조건
     (`bars_since_entry >= min_hold_bars_for_tp`이고 `CCI_fast > cci_exit`)에서
     `ExitDecision(should_exit=True, sell_ratio=tp1_sell_ratio, reason="tp1_partial: ...")`
     반환, `tp1_taken = True` 래치.
   - `tp1_taken`이고 `trail_atr_mult`가 설정됐고 ATR 참조값
     (`entry_atr_pct` 우선, 없으면 당일 `atr_pct` — 기존 `_resolve_stop_limit`의
     raw 우선순위만 차용하며 floor/cap은 적용하지 않음)이 양수이면 후보 레벨
     `peak_close - k_trail × atr_ref × entry_price`를 계산하고
     `trail_level = max(trail_level, 후보)`로 단조 상향 갱신한다.
     `current_price <= trail_level`이면 `reason="trailing_stop: ..."` 전량 청산 반환.
     ATR 참조값이 없으면 트레일링은 fail-safe로 비활성(미발동) 유지한다.
   - **fallback**: `tp1_taken`이고 `trail_atr_mult`가 `None`이면 다음 과열 조건에서
     `sell_ratio=1.0`, 사유 `cci_overbought` 전량 청산을 반환한다.
4. **시간손절** — 기존 그대로 100% 전량(TP1 이후에도 적용).

같은 봉에서 TP1이 발동한 경우 트레일링 이탈은 평가하지 않고 다음 봉부터 평가한다
(실행이 `D+1` 시가이므로 하루 지연 영향은 문서화된 순서).

### 4-3. 모델·엔진 전달 (additive, 하위 호환)

- `ExitDecision.sell_ratio: float = 1.0`, `Signal.sell_ratio: float = 1.0` 필드를
  각 dataclass 맨 뒤에 추가한다. 기존 생성자 호출은 전부 무변경으로 동작한다.
- `StrategyEngine.on_bar()`: `ExitDecision.sell_ratio`를 `Signal`로 그대로 전달한다.
- `BacktestEngine` Exit 우선 평가(시그널에는 `getattr(signal, "sell_ratio", 1.0)`로 접근):
  - 비율이 유한하고 `0 < sell_ratio < 1.0`이면 `Decimal(str(sell_ratio))` 변환 후
    `floor(pre_qty × sell_ratio)`의 **정수 수량** 부분 주문을 생성한다
    (`pre_qty`는 분수일 수 있음 — §2. floor 결과 0이면 전량 수량으로 대체하고
    사유는 `tp1_partial`을 유지하되 회계는 전량 경로로 처리한다, §4-4).
  - 그 외(`>= 1.0`, `<= 0`, NaN/Inf 등 유효하지 않은 비율)는 기존 경로 그대로
    전량(`pos.quantity`)으로 fail-safe 처리한다(미청산 방지가 우선, F-09).

### 4-4. 체결 정산 (`_fill_pending_orders`)

`apply_sell()` 전에 체결 전 보유 수량 `pre_qty`와 메타를 캡처하고,
부분/전량 판정은 **수량 기준** `fill.quantity < pre_qty`로 한다
(reason 문자열 기준이 아님 — floor 0 대체 전량 주문의 오판을 방지).
매도 체결 시 `_pending_exit_reasons`는 부분·전량 모두 `pop`한다.

- **전량(기존)**: `_open_trade_meta.pop()` + 전액 매수 수수료 차감 + `on_trade_closed` 호출.
- **부분(TP1)**: 메타를 pop하지 않고 유지한다(`entry_timestamp`, `entry_price` 보존).
  매수 수수료는 수량 비례로 안분한다:
  `share = buy_fee × fill.quantity / pre_qty`,
  `Trade.net_pnl = realized_pnl - share`, 메타 잔액 `buy_fee -= share`.
  `Trade` 레코드는 `exit_reason="tp1_partial: ..."`으로 append하되
  `on_trade_closed`는 호출하지 않는다(포지션이 닫히지 않았으므로 락아웃·종료 콜백 없음).
  메타가 없는 경우에는 기존 전량 fallback(수수료 0)을 유지한다(항등식 예외, 아래).
- **라운드트립 순손익**: 메타에 leg별 `net_pnl` 합산(`leg_pnl_sum`)을 누적하고,
  최종 leg의 `Trade`에 additive 필드 `roundtrip_net_pnl`(마지막 필드, 기본 `None`)로
  합산값을 실어 보낸다. 부분 leg는 `None`이다. 연구 러너의 lockout 판정은
  이 값이 있으면 이를 사용하고 없으면 leg `net_pnl`을 사용한다(F-01).
- **회계 항등식(정정)**: 메타가 있는 경로에서 두 leg 합은
  `gross1 + gross2 - 총원가 - 매수수수료 총액 - Σ매도수수료 - Σ매도세금`과
  일치한다. 매도 수수료·세금은 비례·최소액 없음이므로 leg 분리가 총액을
  왜곡하지 않는다. 메타 부재 fallback 경로는 매수 수수료가 양 leg에서
  누락되어 항등식이 깨지므로 테스트는 메타 존재 경로로 한정한다(F-06).
- 위기 강제청산(`crisis_liquidation`)·상장폐지 강제청산 경로는 전량 그대로 무변경.

### 4-5. 실험 러너 연동 (`run_cci_tuned_study.py`)

- CLI 옵션 `--tp1-sell-ratio`, `--trail-atr-mult` 추가(기본 `None` = 기존 동작 100% 동일).
- 적용 범위(**사용자 확정: winner만**): Train의 ablation·선정은 기존대로 불변으로 두고,
  Val에서 winner의 `cci_tuning`을 병합한 스펙과 winner 직접 실행
  (비용 2배·10M 민감도 포함)에만 CLI 오버라이드를 적용한다.
  오버라이드 후 `validate_strategy_definition()`으로 재검증한다.
  이로써 flag on/off의 선정(winner 상위 2종)이 동일해 Val 비교가 깨끗하다.
- `--diagnose-entry` 경로는 Val 단계 이전에 종료하므로 오버라이드의 영향을 받지 않는다.
- 컨텍스트에 `entry_timestamp`(보유 포지션)를 공급한다(§4-2).
- lockout 판정: `on_trade_closed`의 판정을 헬퍼 함수로 분리하고
  `roundtrip_net_pnl` 우선 규칙을 적용한다(기존 사유·부호 규칙은 무변경, F-01).
- 진단 지표 보강:
  - `_build_entry_diagnostics()`의 `exit_groups`에 `net_pnl` 누적을 추가하고
    `exit_summary`에 `net_pnl_sum` 필드를 노출한다(additive).
  - TP1 진입 코호트 합산 `tp1_cohort_net_pnl_sum`을 추가한다: TP1 leg가 존재하는
    `(symbol, entry_timestamp)` 진입의 전 leg `net_pnl` 합.
    잔량이 `time_stop`/`trend_break`로 닫힌 경우도 포함되므로 그룹별 합만으로는
    누락되지 않는다(F-07).
  - 진입 CCI·갭·보유일 등 기존 진단 통계와 leg 평균 `avg_hold_bars`·승률·PF·기대값은
    leg 단위 집계라 B 활성화 시 기준선과 직접 비교할 수 없음을 명시하고
    판정 지표에서 제외한다.
- 판정은 자본곡선 지표(수익률·MDD·Sharpe)와 `tp1_cohort_net_pnl_sum` 및
  청산 사유 그룹별 `net_pnl_sum` 전표(그룹 누락 없음)로 수행한다.

### 4-6. 영향도 분석 (GitNexus, 구현 전 수행 완료)

| 심볼 | 위험도 | 직접 영향 | 비고 |
|:--|:--|:--|:--|
| `StrategyEngine.on_bar` | **CRITICAL** | 15개 심볼, 7개 흐름 | additive 필드+기본값으로 무변경 경로 보장. 테스트/스크립트 호출자 |
| `ExitDecision` | MEDIUM | 15개 심볼 | 기본값 `sell_ratio=1.0`으로 전 생성자 하위 호환 |
| `CciTunedExitPolicy`, `_fill_pending_orders` | UNKNOWN | 인덱스 미등록 | grep·직접 읽기로 호출자 확인: 팩토리(`create_cci_tuned`)·테스트, 엔진 내부 호출로 국한 |

CRITICAL 경고에 대한 대응: 시그널 객체의 기존 필드·동작은 일절 변경하지 않고
신규 필드는 기본값 경로에서 기존 코드와 동일한 값을 반환한다.
전체 `trading_engine/tests` 회귀로 0-diff를 검증한다.

## 5. 변경 파일 목록

1. `trading_engine/src/trading_engine/strategy_def/schemas.py` — 파라미터 2종
2. `trading_engine/src/trading_engine/strategy_def/loader.py` — 허용 키·파싱·검증
3. `trading_engine/src/trading_engine/strategy/models.py` — `sell_ratio` 필드 2종
4. `trading_engine/src/trading_engine/strategy/context.py` — `entry_timestamp` 필드
5. `trading_engine/src/trading_engine/strategy/engine.py` — 전달 1줄
6. `trading_engine/src/trading_engine/strategy/cci_tuned.py` — 래치 상태·TP1/트레일링 단계
7. `trading_engine/src/trading_engine/backtest/engine.py` — 부분 수량 주문·메타 비례 정산·
   `Trade.roundtrip_net_pnl`
8. `trading_engine/scripts/run_cci_tuned_study.py` — CLI 옵션 2종·winner 적용·
   `entry_timestamp` 공급·lockout 헬퍼·`net_pnl_sum`/`tp1_cohort_net_pnl_sum`
9. `trading_engine/tests/test_v2_engine_conditions.py` 외 — 정책·엔진·로더 테스트

동결 프리셋 `cci_tuned_fr_b60_defensive.json`은 변경하지 않는다.

## 6. 검증 계획

### 단위·통합 테스트

- 정책: TP1 1회만 발동(래치), 거부 후 재평가에도 이중 발동 없음, 잔량 트레일링
  이탈 시 전량, 레벨 단조 상향(ATR 확대 시에도 하향 금지), ATR 결측·종가 0 시
  미발동, 신규 진입 식별자 시 상태 GC, 기본값(`None`)에서는 기존 과열 전량 익절과
  동일(상태 추적 없음), 조합 검증(trail 단독 설정 거부).
- 엔진(수치 시나리오, F-01/F-06): 매수 10주@10,000·매수수수료 15에서
  TP1 5@12,000(net +9,863.5), 최종 5@11,000(net −5,104.25) →
  두 leg 합 `roundtrip_net_pnl` = +4,759.25로 lockout이 발동하지 않음,
  그리고 합이 §4-4 항등식과 일치함을 단언한다.
- 로더: `null`/값 파싱, 범위 밖 값·잘못된 조합 fail-closed.
- 러너 헬퍼: lockout 헬퍼가 `roundtrip_net_pnl` 우선 규칙과 기존 사유 규칙을
  지키는 단위 테스트.
- 회귀: `trading_engine/tests` 전체 통과, 동결 프리셋의 주문·거래·자본곡선 무변경 확인.

### IS 실험 (구현 후, 별도 승인 범위)

- `IS-Val (2021~2023)` winner 동결 스펙에서 기준선 대비 B안
  (`tp1_sell_ratio=0.5`, `trail_atr_mult=2.0`) 1회 비교. `OOS(2024+)` 미로드, 원장 무변경.
- 판정: 자본곡선 지표 + `tp1_cohort_net_pnl_sum` + 그룹별 `net_pnl_sum` 전표(§4-5).

## 7. 알려진 한계 (v1)

- TP1 주문이 `D+1`에 거부(거래정지·결측 봉)되면 래치는 유지되되 TP1은 재시도되지
  않고 잔량은 트레일링 무장 상태의 전량 포지션으로 남는다. 전량 주문 거부 시에도
  래치는 유지되어 TP1 이중 발동은 차단된다(F-03 대응). 트레일링 이탈 시 전량
  청산되므로 방치 방향이 아닌 fail-safe이다.
- 위기 봉(`forced_reduce_pct >= 1.0`)의 종가는 peak에 반영되지 않는다.
  위기 주문이 거부돼 포지션이 생존하는 경우에만 이후 트레일링 레벨이 과소해진다(F-08).
- `entry_timestamp`를 공급하지 않는 호출자에서는 상태 키가
  `(symbol, entry_price)`로 폴백되어 동일 가격 재진입 시 래치가 남을 수 있다(F-02).
  연구 러너 경로는 식별자를 공급하므로 해당 없음.
- 소량 포지션에서 floor 결과가 0이면 TP1 주문이 전량으로 대체된다
  (사유는 `tp1_partial` 유지, 회계는 전량 경로, §4-3·§4-4).
- 트레일링 레벨에 본절(`entry_price`) 하한은 두지 않는다(`h017` arm/floor는 비목표).
- 래치 상태는 정책 인스턴스 메모리 상태이므로 프로세스 재시작 시 초기화된다.
  백테스트·페이퍼(기본 비활성) 경로에 영향은 없다.

## 8. 빌더 체크 처리 기록 (2026-12-22)

독립 빌더 체크에서 제기된 항목의 처리:

- 사용자 결정 완료: 러너 적용 범위 = winner만(§4-5).
- 빌더 판단으로 확정: 파라미터 조합 검증(§4-1), 잔량 fallback(§4-2),
  peak 초기값·상태 리셋 규칙(§4-2), 부분 판정식(§4-4),
  그룹 `net_pnl_sum` 추가(§4-5), `(0, 1]` 표기·`_opt_float` 재활용(§4-1),
  필드 위치·`Decimal(str(...))` 변환(§4-3).
- 코드 불일치 정정: 러너 프리셋 로드 구조(§4-5), 0-diff 범위(§3),
  `CCI_fast > cci_exit` 표기(§1·§2), peak 갱신 위치(§4-2),
  `apply_sell()` 전제 검증 출처 명기(§2).

## 9. 적대적 리뷰 처리 기록 (2026-12-22, plan-review FAIL → 개정)

판정: FAIL (High 2건 확정으로 수정 전 구현 부적합). 아래 개정으로 전 항목을
설계에 반영했다. 재검증은 개정 후 사용자 승인 시 구현 단계에서 수행한다.

| ID | 심각도/상태 | 처리 |
|:--|:--|:--|
| F-01 | High/CONFIRMED | `roundtrip_net_pnl` 누적 + lockout 우선 규칙(§4-4·§4-5), 수치 테스트(§6) |
| F-02 | High/CONFIRMED | 진입 식별자 `entry_timestamp` 도입, 식별자 교체 시 GC(§4-2). 미공급 호출자 폴백은 §7 명시 |
| F-03 | Medium/CONFIRMED | 상태 제거를 결정 시점이 아닌 식별자 교체로 변경(§4-2) |
| F-04 | Medium/설계상 CONFIRMED | 트레일링·TP1 분기에 `current_price > 0` 전제 명시(§4-2). 패널 0종가 존재 여부는 구현 시 확인 |
| F-05 | Medium/CONFIRMED | 분수 승인 수량 전제 명시, 부분 수량은 정수 floor (§2·§4-3) |
| F-06 | Medium/CONFIRMED | 항등식 정정(§4-4), 메타 부재 예외 명시, §6 수치 단언 |
| F-07 | Medium/CONFIRMED | `tp1_cohort_net_pnl_sum` 추가, fallback 사유 고정(§4-5), leg 기준 진단의 판정 제외 명시 |
| F-08 | Medium/CONFIRMED | §7 알려진 한계로 명시(위기 거부시에만 영향) |
| F-09 | Low/CONFIRMED | ratio=1.0 전량 취급, 무효 비율 전량 fail-safe, floor0 대체 규정(§4-1·§4-3) |

반증 확인됨(DISPROVED): 본선 인과성(lookahead 없음), winner-only 적용 지점
완전성(병합 3종+비용2배+10M 커버, Train 선정·진단 경로 기술 일치),
`_pending_exit_reasons` 잔존 실해 없음(단 pop 명시는 §4-4에 추가),
기본값 비활성 0-diff(타 러너·페이퍼 경로 깨짐 없음).
