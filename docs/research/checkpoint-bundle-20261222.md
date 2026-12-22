# Checkpoint 제출 패키지 (`2026-12-22 KST`)

- 포함 항목: ① Phase 1 최종 `git diff` + 테스트 결과, ② SSOT 설계서 v2.0, ③ Track A / Track B Step0 리포트 2건
- 거버넌스: `docs/research/experiment_ledger.jsonl` (`n_trials=53`), `cci_tuned_fr_b60_defensive.json`, `src/regime/core_regime.py` **0줄 변경**, `OOS(2024+)` 봉인, 외부 API **0건**

---

## ① Phase 1 최종 `git diff` + 테스트 결과

### 테스트/타입 체크 결과
- `pytest tests/test_scheduler_trailing_tp1.py tests/test_rule_exit.py tests/test_rule_entry.py tests/test_phase2_execution_safety.py tests/test_stop_retry.py -q --no-cov`: **42 passed, 3 warnings in 1.33s** (`DeprecationWarning: LEGACY_RULE_ENGINE`)
- `mypy src/rule_engine/entry.py src/rule_engine/exit.py src/executor/scheduler.py --ignore-missing-imports`: **Success: no issues found in 3 source files**

### 최종 `git diff`
```diff
diff --git a/src/executor/scheduler.py b/src/executor/scheduler.py
index 79b3695..99330a4 100644
--- a/src/executor/scheduler.py
+++ b/src/executor/scheduler.py
@@ -98,6 +98,8 @@ class ExecutionScheduler:
         stop_loss_pct: float = 0.03,
         tp1_sell_ratio: float | None = None,
         trail_atr_mult: float | None = None,
+        tp1_require_net_profit: bool = False,
+        tp1_cost_buffer_pct: float = 0.008,
     ) -> None:
         if not (0.0 < stop_loss_pct < 1.0):
             raise ValueError(f"stop_loss_pct must be in (0, 1): {stop_loss_pct}")
@@ -121,6 +123,8 @@ class ExecutionScheduler:
         self._stop_loss_pct = stop_loss_pct
         self._tp1_sell_ratio = tp1_sell_ratio
         self._trail_atr_mult = trail_atr_mult
+        self._tp1_require_net_profit = tp1_require_net_profit
+        self._tp1_cost_buffer_pct = tp1_cost_buffer_pct
         self._queue = SignalQueue()
         self._execution_log: list[OrderResult] = []
         self._rejected_log: list[OrderResult] = []
@@ -196,6 +200,8 @@ class ExecutionScheduler:
                     init_state,
                     tp1_sell_ratio=self._tp1_sell_ratio,
                     trail_atr_mult=self._trail_atr_mult,
+                    tp1_require_net_profit=self._tp1_require_net_profit,
+                    tp1_cost_buffer_pct=self._tp1_cost_buffer_pct,
                     sl_pct=self._stop_loss_pct,
                     days_held=bars_held,
                     trading_bars_time_stop=True,
@@ -355,7 +361,7 @@ class ExecutionScheduler:
                 sig.is_tp1_partial
                 and self._order_store is not None
                 and result is not None
-                and result.status not in failed_statuses
+                and result.status in (OrderStatusKind.FILLED, OrderStatusKind.PARTIAL)
             ):
                 meta = self._order_store.get_position_meta(sig.code)
                 if meta is not None:
diff --git a/src/rule_engine/entry.py b/src/rule_engine/entry.py
index 476880e..226603c 100644
--- a/src/rule_engine/entry.py
+++ b/src/rule_engine/entry.py
@@ -17,19 +17,24 @@ from src.indicators.technical import adx, bb, cci, ma, macd, rsi
 
 
 def evaluate_entry(features: pd.DataFrame, cci_period: int = 9) -> str:
-    """Evaluate all 8 buy conditions on a feature DataFrame.
+    """Evaluate legacy entry buy conditions on a feature DataFrame (deprecated, ADR-040).
 
     Args:
-        features: DataFrame with a single row (latest day) containing
-            all required indicator columns. Must have at least 60 rows
-            of history to compute all indicators.
+        features: DataFrame containing at least 60 rows of OHLCV history.
 
     Returns:
-        "BUY" if all 8 conditions are True, "HOLD" otherwise.
+        "BUY" if all conditions for the matched branch are True, "HOLD" otherwise.
     """
     if len(features) < 60:
         return "HOLD"
 
+    warnings.warn(
+        "LEGACY_RULE_ENGINE: src.rule_engine.entry.evaluate_entry is deprecated; "
+        "migrate to trading_engine V2 (ADR-040).",
+        DeprecationWarning,
+        stacklevel=2,
+    )
+
     cci_oversold = _condition_cci_oversold(features, cci_period)
     cci_cross_up = _condition_cci_cross_up(features, cci_period)
 
@@ -46,12 +51,6 @@ def evaluate_entry(features: pd.DataFrame, cci_period: int = 9) -> str:
         # Cross-up entry: require trend confirmation.
         # _condition_bb_support(close <= bb_middle == ma20)는
         # _condition_price_above_ma20(close > ma20)와 수학적 모순이므로 제거한다.
-        warnings.warn(
-            "LEGACY_RULE_ENGINE: src.rule_engine.entry.evaluate_entry is deprecated; "
-            "migrate to trading_engine V2 (ADR-040).",
-            DeprecationWarning,
-            stacklevel=2,
-        )
         conditions = [
             _condition_price_above_ma20(features),
             _condition_volume_confirmation(features),
diff --git a/src/rule_engine/exit.py b/src/rule_engine/exit.py
index e076ddf..66cb607 100644
--- a/src/rule_engine/exit.py
+++ b/src/rule_engine/exit.py
@@ -33,6 +33,7 @@ class ExitReason(Enum):
     PORTFOLIO_STOP = "portfolio_stop"
     TP1_PARTIAL = "tp1_partial"
     TRAILING_STOP = "trailing_stop"
+    TP1_BAILOUT = "tp1_bailout"
 
 
 @dataclass(frozen=True)
@@ -188,7 +189,7 @@ def evaluate_exit_with_trail(  # noqa: PLR0911, PLR0913
                 if tp1_require_net_profit:
                     est_net_pnl = current_price / entry_price - 1.0 - tp1_cost_buffer_pct
                     if est_net_pnl <= 0.0:
-                        return ExitSignal(ExitReason.TAKE_PROFIT, current_price, sell_ratio=1.0), next_state
+                        return ExitSignal(ExitReason.TP1_BAILOUT, current_price, sell_ratio=1.0), next_state
                 next_state = PositionTrailState(
                     peak_close=peak_close,
                     tp1_taken=True,
diff --git a/tests/test_rule_entry.py b/tests/test_rule_entry.py
index 7b1b2a9..4836eec 100644
--- a/tests/test_rule_entry.py
+++ b/tests/test_rule_entry.py
@@ -159,3 +159,18 @@ class TestEvaluateEntry:
         monkeypatch.setattr(entry_mod, "_condition_macd_momentum", lambda *a, **kw: True)
         # close(105) > ma20(100.25) AND bb_middle == ma20(100.25)이므로 기존 코드는 항상 HOLD 반환
         assert evaluate_entry(df) == "BUY"
+
+    def test_deprecation_warning_on_oversold_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
+        """DeprecationWarning이 evaluate_entry() 진입부 공통에서 발생하는지 확인."""
+        import src.rule_engine.entry as entry_mod
+
+        df = pd.DataFrame({
+            "open": [100.0] * 60,
+            "high": [102.0] * 60,
+            "low": [98.0] * 60,
+            "close": [100.0] * 60,
+            "volume": [1000.0] * 60,
+        })
+        monkeypatch.setattr(entry_mod, "_condition_cci_oversold", lambda *_, **__: True)
+        with pytest.warns(DeprecationWarning, match="LEGACY_RULE_ENGINE"):
+            evaluate_entry(df)
diff --git a/tests/test_scheduler_trailing_tp1.py b/tests/test_scheduler_trailing_tp1.py
index 07df7cb..a153419 100644
--- a/tests/test_scheduler_trailing_tp1.py
+++ b/tests/test_scheduler_trailing_tp1.py
@@ -247,8 +247,13 @@ class TestSchedulerTrailingIntegration:
 
     def test_bug2_tp1_taken_skips_trend_exhaust_below_100(self) -> None:
         """버그 2 재현: tp1_taken=True + trail 활성 시 CCI9 100 하향돌파가 TREND_EXHAUST로 잔량을 청산하면 안 된다."""
+        from src.indicators.technical import cci as calc_cci
+
         closes = [10000.0] * 60 + [10200.0, 10600.0, 11000.0, 10950.0, 10900.0]
         df = _make_ohlcv(closes, spread=100.0)
+        cci_vals = calc_cci(df, period=9)
+        assert float(cci_vals.iloc[-2]) >= 100.0 > float(cci_vals.iloc[-1])
+
         entry_dt = df.index[-5].date()
         pos = RulePosition("005930", entry_dt, 10000, 5, current_price=10900)
         st = PositionTrailState(
@@ -269,7 +274,7 @@ class TestSchedulerTrailingIntegration:
         assert sig is None
 
     def test_bug2_tp1_require_net_profit_guard_exits_full(self) -> None:
-        """버그 2 보강: tp1_require_net_profit=True이고 순손익<=0이면 TP1_PARTIAL 대신 전량 청산."""
+        """버그 2 보강: tp1_require_net_profit=True이고 순손익<=0이면 TP1_BAILOUT 전량 청산."""
         closes = [10000.0] * 60 + [10010.0, 10020.0, 10030.0, 10040.0, 10050.0]
         df = _make_ohlcv(closes, spread=50.0)
         entry_dt = df.index[-5].date()
@@ -286,7 +291,7 @@ class TestSchedulerTrailingIntegration:
         )
         assert sig is not None
         assert sig.sell_ratio == 1.0
-        assert sig.reason != ExitReason.TP1_PARTIAL
+        assert sig.reason == ExitReason.TP1_BAILOUT
         assert next_st.tp1_taken is False
 
     @pytest.mark.asyncio
@@ -340,3 +345,126 @@ class TestSchedulerTrailingIntegration:
         meta_after_reject = store.get_position_meta("005930")
         assert meta_after_reject is not None
         assert meta_after_reject.tp1_taken is False
+
+    @pytest.mark.asyncio
+    async def test_pending_tp1_does_not_persist_latch(self, tmp_path: Path) -> None:
+        """PENDING(미체결) 반환 시에도 tp1_taken=False 유지 (버그 3 완결)."""
+        db = tmp_path / "sched_pending.db"
+        store = OrderStore(db)
+        closes = [10000.0] * 60 + [10200.0, 10500.0, 10800.0, 11200.0, 11500.0]
+        df = _make_ohlcv(closes, spread=100.0)
+        store.set_position_meta(
+            PositionMeta(
+                code="005930",
+                entry_date=df.index[-5].date(),
+                sector="IT",
+                avg_price=10000,
+                quantity=10,
+            )
+        )
+        broker = AsyncMock()
+        broker.get_positions.return_value = [
+            Position(code="005930", name="삼성전자", quantity=10, avg_price=10000, current_price=11500)
+        ]
+        broker.place_sell_order.return_value = OrderResult(
+            order_id="TP1-PEND",
+            code="005930",
+            side=OrderSide.SELL,
+            quantity=5,
+            price=11500,
+            status=OrderStatusKind.PENDING,
+        )
+        pm = PortfolioManager(broker)
+        sched = ExecutionScheduler(
+            pm, broker, order_store=store, tp1_sell_ratio=0.5, trail_atr_mult=2.0
+        )
+        assert await sched.evaluate_and_queue({"005930": df}, {}, df.index[-1].date()) == 1
+        await sched.execute_queued()
+        meta_after = store.get_position_meta("005930")
+        assert meta_after is not None and meta_after.tp1_taken is False
+
+    @pytest.mark.asyncio
+    async def test_pending_after_stop_reprice_does_not_persist_latch(self, tmp_path: Path) -> None:
+        """enable_stop_reprice=True 후 최종 미체결(PENDING) 종료 시 tp1_taken=False 유지."""
+        from unittest.mock import patch
+
+        from src.executor.stop_retry import StopRetryResult
+
+        db = tmp_path / "sched_reprice_pending.db"
+        store = OrderStore(db)
+        closes = [10000.0] * 60 + [10200.0, 10500.0, 10800.0, 11200.0, 11500.0]
+        df = _make_ohlcv(closes, spread=100.0)
+        store.set_position_meta(
+            PositionMeta(
+                code="005930",
+                entry_date=df.index[-5].date(),
+                sector="IT",
+                avg_price=10000,
+                quantity=10,
+            )
+        )
+        broker = AsyncMock()
+        broker.get_positions.return_value = [
+            Position(code="005930", name="삼성전자", quantity=10, avg_price=10000, current_price=11500)
+        ]
+        broker.place_sell_order.return_value = OrderResult(
+            order_id="TP1-PEND2",
+            code="005930",
+            side=OrderSide.SELL,
+            quantity=5,
+            price=11500,
+            status=OrderStatusKind.PENDING,
+        )
+        pm = PortfolioManager(broker)
+        sched = ExecutionScheduler(
+            pm, broker, order_store=store, tp1_sell_ratio=0.5, trail_atr_mult=2.0
+        )
+        assert await sched.evaluate_and_queue({"005930": df}, {}, df.index[-1].date()) == 1
+        fake_retry = StopRetryResult(
+            filled=False,
+            final_order_id="TP1-PEND2-R3",
+            remaining_qty=5,
+            attempts=3,
+            last_price=11300,
+            reason="max_reprices_exhausted",
+        )
+        with patch("src.executor.scheduler.cancel_and_reprice_sell", AsyncMock(return_value=fake_retry)):
+            await sched.execute_queued(enable_stop_reprice=True)
+        meta_after = store.get_position_meta("005930")
+        assert meta_after is not None and meta_after.tp1_taken is False
+
+    @pytest.mark.asyncio
+    async def test_scheduler_wires_tp1_require_net_profit(self, tmp_path: Path) -> None:
+        """ExecutionScheduler가 tp1_require_net_profit=True를 evaluate_exit_with_trail에 전달."""
+        db = tmp_path / "sched_bail.db"
+        store = OrderStore(db)
+        closes = [10000.0] * 60 + [10010.0, 10020.0, 10030.0, 10040.0, 10050.0]
+        df = _make_ohlcv(closes, spread=50.0)
+        store.set_position_meta(
+            PositionMeta(
+                code="005930",
+                entry_date=df.index[-5].date(),
+                sector="IT",
+                avg_price=10000,
+                quantity=10,
+            )
+        )
+        broker = AsyncMock()
+        broker.get_positions.return_value = [
+            Position(code="005930", name="삼성전자", quantity=10, avg_price=10000, current_price=10050)
+        ]
+        pm = PortfolioManager(broker)
+        sched = ExecutionScheduler(
+            pm,
+            broker,
+            order_store=store,
+            tp1_sell_ratio=0.5,
+            trail_atr_mult=2.0,
+            tp1_require_net_profit=True,
+            tp1_cost_buffer_pct=0.008,
+        )
+        assert await sched.evaluate_and_queue({"005930": df}, {}, df.index[-1].date()) == 1
+        sig = sched.queue.get("005930")
+        assert sig is not None
+        assert sig.sell_ratio == 1.0
+        assert sig.is_tp1_partial is False
```

---

## ② SSOT 설계서 v2.0 (`docs/superpowers/specs/2026-12-22-live-engine-ssot-unification.md`)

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
4. **Stage 2-D**: 모든 엔트리포인트 전환 완료 및 참조 0건 확인 후 `src/rule_engine/` 격리/폐기.

---

## ③-A Track A Step0 리포트 (`docs/research/step0-alpha-a-mom-flow-20261222.md`)

# Alpha Track A — Step0 진단 보고서 (`Mom6-1 + Flow20 + CoreRegime v2`)

- **작성일**: `2026-12-22 KST` | **0-Trial** | `OOS(2024+)` 봉인 | `prefix_invariance_ok=True`
- **판정**: **`NOGO`**

## 1. H20 Rank IC (HAC t)
- `Mom_6_1`: IC `-0.0327`, HAC t `-2.11` (n=377)
- `Flow20`: IC `-0.0275`, HAC t `-2.71` (n=377)
- `Combined (0.5+0.5)`: IC `-0.0407`, HAC t `-2.98` (n=377)

## 2. IS-Train / IS-Val 성과표

| 구간 | `1x` Ret% / MDD% / SR | `2x` Ret% / SR | KRW PF | Top편중% | 연회전율 | 비용드래그%/yr | `130730` 결합 Ret% | Placebo 중앙값% | `defended_core` 상관 |
|:--|:--|:--|:--|:--|:--|:--|:--|:--|:--|
| `IS-Train` | `+4.40% / -20.13% / +0.14` | `-7.59% / -0.06` | `1.31` | `7.34%` | `3.69` | `2.51` | `+8.14%` | `-10.82%` | `0.347` |
| `IS-Val` | `-21.04% / -35.81% / -0.49` | `-26.11% / -0.64` | `0.74` | `11.43%` | `3.51` | `1.97` | `-18.31%` | `-8.53%` | `0.231` |

---

## ③-B Track B Step0 리포트 (`docs/research/step0-alpha-b-trend-cci9-20261222.md`)

# Alpha Track B — Step0 진단 보고서 (`NORMAL_TREND + VCP + Flow과열배제 + CCI9`)

- **작성일**: `2026-12-22 KST` | **0-Trial** | `OOS(2024+)` 봉인 | `prefix_invariance_ok=True`
- **`NORMAL_TREND` 일수**: `156` | **판정**: **`NOGO`**

## 1. `CCI9 -100 상향 돌파` (`cci9_cross_minus100`)
- 총 신호: `50`건 | 연도별: `{'2016': 0, '2017': 26, '2018': 0, '2019': 4, '2020': 16, '2021': 1, '2022': 0, '2023': 3}` | 0신호 연도: `[2016, 2018, 2022]`
- 호라이즌: `t+10`={'n': 50, 'raw_mean_pct': 2.68, 'raw_med_pct': 0.16, 'excess_mean_pct': -0.44, 'excess_med_pct': -1.19} | `t+20`={'n': 50, 'raw_mean_pct': 3.9, 'raw_med_pct': 0.7, 'excess_mean_pct': -1.17, 'excess_med_pct': -2.98} | `t+40`={'n': 50, 'raw_mean_pct': 4.47, 'raw_med_pct': 0.43, 'excess_mean_pct': -1.67, 'excess_med_pct': -4.46}
- H20 `IS-Train`: `1x`={'n': 45, 'sum_pnl_krw': 17157022.0, 'avg_net_ret_pct': 3.81, 'krw_profit_factor': 2.32, 'top_symbol_pnl_share_pct': 17.03} | `2x`={'n': 45, 'sum_pnl_krw': 13947022.0, 'avg_net_ret_pct': 3.1, 'krw_profit_factor': 1.96, 'top_symbol_pnl_share_pct': 17.91}
- H20 `IS-Val`: `1x`={'n': 5, 'sum_pnl_krw': -1210253.0, 'avg_net_ret_pct': -2.42, 'krw_profit_factor': 0.41, 'top_symbol_pnl_share_pct': 100.0} | `2x`={'n': 5, 'sum_pnl_krw': -1531253.0, 'avg_net_ret_pct': -3.06, 'krw_profit_factor': 0.34, 'top_symbol_pnl_share_pct': 100.0}

## 2. 대조군 `CCI9 -50..0` (`cci9_minus50_to_0`)
- 총 신호: `34`건 | 연도별: `{'2016': 1, '2017': 12, '2018': 0, '2019': 2, '2020': 16, '2021': 2, '2022': 0, '2023': 1}` | 0신호 연도: `[2018, 2022]`
- 호라이즌: `t+10`={'n': 34, 'raw_mean_pct': 3.95, 'raw_med_pct': 2.29, 'excess_mean_pct': 0.79, 'excess_med_pct': -0.61} | `t+20`={'n': 34, 'raw_mean_pct': 4.8, 'raw_med_pct': -0.6, 'excess_mean_pct': -1.1, 'excess_med_pct': -2.53} | `t+40`={'n': 34, 'raw_mean_pct': 5.36, 'raw_med_pct': 4.9, 'excess_mean_pct': -1.09, 'excess_med_pct': -0.56}
- H20 `IS-Train`: `1x`={'n': 28, 'sum_pnl_krw': 13126727.0, 'avg_net_ret_pct': 4.69, 'krw_profit_factor': 2.3, 'top_symbol_pnl_share_pct': 20.72} | `2x`={'n': 28, 'sum_pnl_krw': 11147727.0, 'avg_net_ret_pct': 3.98, 'krw_profit_factor': 2.0, 'top_symbol_pnl_share_pct': 21.26}
- H20 `IS-Val`: `1x`={'n': 6, 'sum_pnl_krw': 812002.0, 'avg_net_ret_pct': 1.35, 'krw_profit_factor': 1.38, 'top_symbol_pnl_share_pct': 70.79} | `2x`={'n': 6, 'sum_pnl_krw': 419002.0, 'avg_net_ret_pct': 0.7, 'krw_profit_factor': 1.18, 'top_symbol_pnl_share_pct': 71.77}
