# 실전 스케줄러(`src/`) ↔ V2 백테스트 엔진(`trading_engine/`) 단일화(SSOT) 설계서 v2.0

- **상태**: v2.0 개정 완료 (코드 구현은 사용자 리뷰 승인 후 착수)
- **작성일**: `2026-12-22 KST`
- **근거**: ADR-040 (`trading_engine/` V2 정본), Phase 1 긴급 버그 수정 마감(`entry.py` 모순 제거·진입부 `DeprecationWarning`, `exit.py` `TREND_EXHAUST` 스킵·`TP1_BAILOUT`, `scheduler.py` `FILLED`/`PARTIAL` 엄격 커밋)
- **거버넌스**: `experiment_ledger.jsonl`(`n_trials=53`), `OOS(2024+)`, 동결 프리셋(`cci_tuned_fr_b60_defensive.json`) 무변경

---

## 0. v1 → v2.0 개정 반영 확인표

| # | 심각도 | 결함 | v2.0 반영 위치 |
|---:|:--|:--|:--|
| 1 | **CRITICAL** | 기존 `trading_engine/src/trading_engine/execution/live_bridge.py` (`LiveExecutionBridge`)와 이름·책임 충돌 | §1 (`V2StrategyAdapter` 분리 및 역할 경계 명시) |
| 2 | **HIGH** | `V2StrategyAdapter`와 `src/portfolio/manager.py::calculate_size()` 간 이중 사이징 | §1 (단일 수량 결정권 원칙) |
| 3 | **HIGH** | `Day 20 / Day 40` 재시작 시 5거래일 락아웃 및 인메모리 신호 큐 유실 | §2 (`stop_lockout` SQLite 테이블 + 영속 신호 큐/주문 상태 머신) |
| 4 | **HIGH** | `CRISIS` 강제청산, `Reconciler`, `KillSwitch`, `MarketDataFeed` 계약 누락 | §1·§3 (실행 루프 및 `MarketDataFeed` Protocol 명시) |
| 5 | **HIGH** | 단일 env 체크만 존재, SSOT 연결 시 Stage 2 미통과 전략의 실계좌 노출 위험 | §5 (`is_paper` 이중 fail-closed + `PAPER_ONLY`/`Stage 2 PASS` 화이트리스트) |
| 6 | **MEDIUM** | 실데이터 60일 슬라이스에서 희귀 분기 미발생 시 테스트 공백 | §4 (`test_v2_ssot_parity.py` Track P1 + Track P2 합성 시나리오) |

---

## 1. 목표 아키텍처 및 컴포넌트 책임 분리

```mermaid
flowchart TD
    KILL["0. KillSwitch 체크<br/>.halt_trading / KILL_SWITCH"] -->|"활성"| HALT["전 주문 중단 (Fail-Closed)"]
    KILL -->|"정상"| RECON["1. Reconciler 장부 대조<br/>불일치 시 allow_new_buy=False"]
    RECON --> FEED["2. MarketDataFeed (Protocol)<br/>로컬 OHLCV_DB / 배치 캐시<br/>2,800+종목 <= D 확정치"]
    FEED --> ADAPTER["3. V2StrategyAdapter (신규)<br/>src/executor/v2_strategy_adapter.py"]

    subgraph V2_DECISION["결정 계층 (trading_engine/ SSOT)"]
        REGIME["CoreRegimeEngine<br/>+ causal breadth_60"]
        FEAT["FeatureEngine (WARMUP=120)"]
        UNI["CciTunedUniverseSelector<br/>+ CandidateRanker"]
        STRAT["StrategyEngine<br/>(CciTuned Candidate/Entry/Exit)"]
        RISK["trading_engine.RiskManager<br/>★ 유일한 수량 결정권자 ★"]
        ADAPTER --> REGIME
        ADAPTER --> FEAT
        ADAPTER --> UNI
        ADAPTER --> STRAT
        ADAPTER --> RISK
    end

    REGIME -->|"CRISIS (forced_reduce_pct>=1.0)"| CRISIS_Q["보유 전량 crisis_liquidation 큐잉<br/>신규 매수 스킵"]
    ADAPTER -->|"OrderIntent list"| STORE["4. OrderStore (SQLite 영속)<br/>signal_queue / orders / position_meta / stop_lockout"]
    CRISIS_Q --> STORE

    STORE --> EXEC_BRIDGE["5. LiveExecutionBridge (기존 재사용)<br/>trading_engine/.../execution/live_bridge.py<br/>submit_intent / sync_order_fill / cancel_order"]
    EXEC_BRIDGE --> BROKER["BrokerAdapter (KIS / Paper)"]
    BROKER -->|"FILLED / PARTIAL 확정 시"| COMMIT["position_meta.tp1_taken=True<br/>전량 청산 시 stop_lockout 기록"]
    COMMIT --> STORE
```

### 역할 경계 (충돌 제거 및 단일 사이징)
- **`src/executor/v2_strategy_adapter.py` (`V2StrategyAdapter`, 신규)**:
  - `StrategyDefinition` JSON 로드 → `FeatureEngine` → `CoreRegimeEngine`(상태 영속: `core_regime.save_regime_state`) → `CciTunedUniverseSelector` → `CandidateRanker` → `StrategyEngine` → `trading_engine.RiskManager` → **`list[OrderIntent]`** 산출.
  - **단일 수량 결정권**: V2 SSOT 모드에서 주문 수량(`OrderIntent.quantity`)은 오직 `V2StrategyAdapter` + `trading_engine.RiskManager`가 결정합니다. `src/portfolio/manager.py`의 `calculate_size()`는 V2 SSOT 모드에서 **호출 금지**(`submit_intent` 경유 집행만 담당).
- **`trading_engine/src/trading_engine/execution/live_bridge.py` (`LiveExecutionBridge`, 기존 재사용)**:
  - 이미 VTS Stage 2를 통과한 집행 브리지로서 `OrderIntent`를 KIS 지정가/호가/체결 동기화(`submit_intent`, `sync_order_fill`, `cancel_order`)로 변환하는 집행 책임만 보유.
- **패키징/import 계약**: `trading_engine/`은 별도 패키지 루트(`trading_engine/src`)이므로 Docker/실행 환경에서 `pip install -e trading_engine` 또는 `PYTHONPATH=/app:/app/trading_engine/src`를 고정합니다.

---

## 2. 재시작 불변성(`Day 20 / Day 40`) SQLite 영속 스키마

15:45 평가 ~ 익일 09:00 체결 사이 또는 보유 중 컨테이너 재시작 시에도 상태가 유실되지 않도록 `OrderStore`를 아래와 같이 확장합니다.

1. **`stop_lockout` 테이블 (신규)**:
   ```sql
   CREATE TABLE IF NOT EXISTS stop_lockout (
       code TEXT PRIMARY KEY,
       lockout_until_date TEXT NOT NULL,  -- 거래일 캘린더 기준 5거래일 후 날짜(ISO)
       reason TEXT NOT NULL,
       updated_at TEXT NOT NULL
   );
   ```
   - 전량 청산(`atr_stop`, `hard_stop`, `trend_break`, 또는 `roundtrip_net_pnl < 0`) 확정 시 `stop_lockout`에 기록.
   - `V2StrategyAdapter`가 유니버스 필터링 시 `OrderStore.list_active_lockouts(target_date)`로 조회하여 재시작 후에도 5거래일 락아웃을 유지.
2. **영속 신호 큐 및 주문 상태 머신**:
   - `ExecutionScheduler`의 인메모리 `self._queue` 대신 `OrderStore.signal_queue`(`upsert_signal` / `list_signals` / `remove_signal`)를 정본으로 사용.
   - `orders` 상태 머신(`PENDING → SUBMITTED → PARTIAL → FILLED / CANCELLED / FAILED`)을 통해 `tp1_taken=True` 영속 커밋은 **`FILLED` 또는 `PARTIAL`(`filled_quantity > 0`) 확정 시점에만** 수행.

---

## 3. 운영 컴포넌트 및 `MarketDataFeed` Protocol

### 실행 순서 (일일 사이클)
1. **`KillSwitch`** ([kill_switch.py](file:///D:/Agent%20Project/AutoResearchStock/src/executor/kill_switch.py)): `.halt_trading` 파일 또는 `KILL_SWITCH` 환경변수 감지 시 모든 신규/청산 자동 주문 중단(fail-closed).
2. **`Reconciler`** ([reconciler.py](file:///D:/Agent%20Project/AutoResearchStock/src/executor/reconciler.py)): 브로커 잔고/보유 포지션과 `OrderStore` 장부 대조. 불일치 발견 시 `allow_new_buy = False` 강제(청산만 허용).
3. **`core_regime.guard_stale_snapshot()`**: 기준 지수(`102110`) 데이터 결측·지연·미래일 감지 시 `UNKNOWN` fail-closed.
4. **`CRISIS` 분기**: `regime.forced_reduce_pct >= 1.0`이면 보유 전량 `crisis_liquidation`을 영속 큐에 등록하고 당일 신규 매수 스킵.

### `MarketDataFeed` Protocol (KIS API 일 20,000회 상한 보호)
```python
class MarketDataFeed(Protocol):
    """매일 15:45 시점 2,800+종목 <= D 확정 일봉을 로컬 배치 저장소에서 공급."""
    def load_daily_bars(
        self,
        *,
        as_of: date,
        warmup_bars: int = 120,
    ) -> dict[str, pd.DataFrame]: ...

    def load_benchmark_bars(self, *, as_of: date, symbol: str = "102110") -> pd.DataFrame: ...
```
- **구현 원칙**: `breadth_60` 및 유니버스 2,800+종목 조회를 KIS 개별 종목 API 루프로 호출하지 않고, 장 마감 배치 수집된 **로컬 `OHLCV_DB` 또는 공유 캐시**에서 1회 배치 쿼리로 로드(`ADR-038` 준수).

---

## 4. 2트랙 패리티 테스트 (`tests/test_v2_ssot_parity.py`)

| 트랙 | 데이터/구성 | 검증 항목 (허용 오차 `0`) |
|:--|:--|:--|
| **Track P1** (실데이터) | `IS` 구간 고정 60거래일 슬라이스 + 보통주 30종목(`krx_stocks_v3`, `OOS 2024+` 미사용) | 일별 피처·`MarketState`·유니버스·랭킹·`OrderIntent.quantity` 종단 `0-diff` |
| **Track P2** (합성 시나리오) | 결정론적 OHLCV 합성 픽스처 | `atr_stop`, `cci_trend_break`, `tp1_partial`, `tp1_bailout`, `trailing_stop`, `time_stop`, `crisis_liquidation`, `5일 락아웃`, **`Day 20/40 프로세스 재시작` (`OrderStore` SQLite만 보존 후 인스턴스 재생성)** 전 분기 `0-diff` |

---

## 5. 이중 실계좌 차단 및 전략 승격 화이트리스트

**"SSOT 브리지 연결" ≠ "실계좌 허용"** 원칙을 코드로 강제합니다.

```python
_is_real_account = (
    settings.kis_account_type.strip().lower() == "real"
    or not getattr(broker, "is_paper", False)
)
if _is_real_account:
    if not using_v2_ssot_bridge:
        raise RuntimeError("SAFETY BLOCK: Legacy src/rule_engine/ forbidden on real account.")
    if not (allow_real_trading and strategy_fingerprint in STAGE2_PASSED_WHITELIST):
        raise RuntimeError(
            f"SAFETY BLOCK: Strategy {strategy_fingerprint[:12]} is PAPER_ONLY "
            "(Stage 2 PASS + explicit allow_real_trading=True required)."
        )
```
- `FR+B60` 등 Stage 2 미통과 전략은 SSOT 전환 후에도 **`PAPER_ONLY` 강제**.
- 실계좌 + `tp1_sell_ratio` 활성 시 `order_store is None`이면 경고 대신 **`RuntimeError` fail-closed**.

---

## 6. `src/rule_engine/` 폐기 단계

1. **Stage 2-A (완료)**: `entry.py` 모순 제거·함수 진입부 `DeprecationWarning`, `exit.py` `TREND_EXHAUST` 스킵·`TP1_BAILOUT`, `scheduler.py` `FILLED`/`PARTIAL` 엄격 커밋.
2. **Stage 2-B**: `src/executor/v2_strategy_adapter.py` 구현 + `stop_lockout`/영속 큐 + 이중 실계좌 차단 가드.
3. **Stage 2-C**: `tests/test_v2_ssot_parity.py` (Track P1 + P2) 통과 및 레거시 테스트 `@pytest.mark.legacy` 분리.
4. **Stage 2-D (완료 — 삭제 금지, 실전 경계 격리·연구용 레거시 동결)**: 전수 감사 결과(`git grep -n "rule_engine" src/ scripts/ tests/ trading_engine/`) `src/rule_engine/`은 **40개 이상 파일(약 75곳)**에서 `ExitReason`·`factor_library`·`s003_proxy` 등을 공유하므로 물리 삭제하지 않고 연구 호환 레거시로 동결합니다. 대신 AST 기반 정적 가드 테스트(`tests/test_no_legacy_rule_engine_in_live.py`)로 `src/executor/`(`scheduler.py` 레거시 호환 제외) 및 `src/broker/` 내 `src.rule_engine` import **0건**을 강제합니다.
