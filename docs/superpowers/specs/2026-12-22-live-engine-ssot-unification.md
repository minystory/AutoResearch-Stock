# 실전 스케줄러(`src/`) ↔ V2 백테스트 엔진(`trading_engine/`) 단일화(SSOT) 설계서

- **상태**: 설계 초안 (Phase 2 코드 구현은 사용자 승인 후 착수)
- **작성일**: `2026-12-22 KST`
- **근거**: ADR-040 (`trading_engine/` V2 정본), Phase 1 긴급 버그 수정(`entry.py` 모순 제거, `exit.py` `TREND_EXHAUST` 스킵, `scheduler.py` `tp1_taken` 체결 확인 커밋)
- **거버넌스**: `experiment_ledger.jsonl`, `OOS(2024+)`, 동결 프리셋(`cci_tuned_fr_b60_defensive.json`) 무변경

---

## 1. 목적 및 목표 의존성 그래프

현재 실전/페이퍼 스케줄러(`src/executor/scheduler.py`)는 구형 `src/rule_engine/{entry,exit}.py`를 호출하여 V2 백테스트 정본(`trading_engine/`)과 매수·레짐·손절·사이징 규칙이 불일치합니다. Phase 2의 목표는 **실전·페이퍼·백테스트가 단일 전략 정의 JSON(`StrategyDefinition`)과 단일 엔진(`StrategyEngine`)을 공유하는 SSOT 구조**로 전환하는 것입니다.

```mermaid
flowchart TD
    CFG["StrategyDefinition JSON<br/>(cci_tuned_fr_b60_*.json)"] --> LOADER["trading_engine.strategy_def.loader<br/>load_strategy_definition()"]
    LOADER --> BRIDGE["LiveExecutionBridge (신규)<br/>src/executor/live_bridge.py"]

    subgraph V2["trading_engine / 정본 로직 (SSOT)"]
        REGIME["CoreRegimeEngine<br/>+ causal breadth_60"]
        FEAT["FeatureEngine<br/>(WARMUP_BARS=120)"]
        UNI["CciTunedUniverseSelector<br/>+ CandidateRanker"]
        STRAT["StrategyEngine<br/>(CciTunedCandidate / Entry / Exit)"]
        RISK["RiskManager<br/>(ATR Risk Budget)"]
    end

    BRIDGE --> REGIME
    BRIDGE --> FEAT
    BRIDGE --> UNI
    BRIDGE --> STRAT
    BRIDGE --> RISK

    SCHED["ExecutionScheduler<br/>src/executor/scheduler.py"] --> BRIDGE
    SCHED --> STORE["OrderStore (SQLite)<br/>entry_date / peak_close / tp1_taken / trail_level"]
    SCHED --> PM["PortfolioManager<br/>(부분 매도·섹터 유지·멱등 가드)"]
    PM --> BROKER["BrokerAdapter (KIS / Paper)"]

    GUARD{"KIS_ACCOUNT_TYPE == 'real'<br/>& legacy_mode?"} -- "YES" --> FAIL["RuntimeError (Fail-Closed)"]
    GUARD -- "NO" --> SCHED
```

### 핵심 어댑터 책임 (`LiveExecutionBridge`)
1. **데이터 변환**: `prices: dict[str, pd.DataFrame]` + `target_date` → `FeatureEngine` 계산 및 `StrategyContext` 조립(`entry_timestamp`, `entry_atr_pct`, `bars_since_entry`).
2. **레짐/유니버스 평가**: `CoreRegimeEngine` 스냅샷(및 영속 상태 `core_regime.save_regime_state`) + `CciTunedUniverseSelector` + `CandidateRanker`로 당일 후보 확정.
3. **시그널·수량 산출**: `StrategyEngine.on_bar()` 결과(`BUY` / `SELL` / `HOLD`, `sell_ratio`, `reason`)와 ATR 리스크 예산 기반 정수 주문 수량 산출.
4. **상태 영속화 연동**: `OrderStore`의 `position_meta`에서 `entry_atr_pct`·`peak_close`·`tp1_taken`·`trail_level`을 복원·주입합니다. `tp1_taken=True` 커밋은 Phase 1의 `not failed_statuses`에서 더 강화하여 **주문 상태 머신 `FILLED` 또는 `PARTIAL`(`filled_quantity > 0`) 확정 시점에만** 수행합니다 (`RV-03`).
5. **패키징/import 계약 (`RV-02`)**: `trading_engine/`은 별도 패키지 루트(`trading_engine/src`)이므로 Docker 이미지/실행 환경에서 `pyproject.toml` editable install(`pip install -e trading_engine`) 또는 명시적 `PYTHONPATH=/app:/app/trading_engine/src`를 고정해 `ModuleNotFoundError`를 방지합니다.

---

## 2. `src/rule_engine/` 폐기(Deprecation) 단계 및 테스트 마이그레이션

| 단계 | 범위 | 조치 | 완료 기준 |
|:--|:--|:--|:--|
| **Stage 2-A** (완료/현행) | `src/rule_engine/entry.py` | `LEGACY_RULE_ENGINE` `DeprecationWarning` 명시, `cci_cross_up` 모순 제거 | Phase 1 테스트 통과 |
| **Stage 2-B** | `src/executor/scheduler.py` + `live_bridge.py` | opt-in `strategy_definition_path` 주입 경로 추가 (기본값은 레거시 유지하되 **실계좌 차단 가드** 적용) | 패리티 테스트 0-diff 통과 |
| **Stage 2-C** | `tests/` 마이그레이션 | `test_rule_entry.py`, `test_rule_exit.py`는 레거시 회귀용 `@pytest.mark.legacy` 분리, 신규 `test_live_bridge_parity.py` 추가 | 전체 스위트 통과 |
| **Stage 2-D** | `src/rule_engine/` 삭제 또는 `legacy/` 격리 | 모든 스케줄러/페이퍼/엔트리포인트가 `LiveExecutionBridge` 사용 완료 시 폐기 | grep 참조 0건 |

- **기존 레거시 백테스트/WFO 스크립트 영향**: `src/rule_engine/exit.py`의 `evaluate_exit()` 기본 시그니처(`trading_bars_time_stop=False`)를 참조하는 레거시 스크립트가 남아 있는 동안은 삭제하지 않고 `legacy` 마킹만 유지합니다.

---

## 3. 실전 승격 전 필수 패리티 테스트 (60거래일 `0-diff`)

실전 투입 또는 페이퍼 트레이더 전환 전, 아래 **자동화 패리티 테스트**(`tests/test_live_bridge_parity.py`) 통과를 의무화합니다.

1. **입력 데이터**: `IS` 구간 내 고정 60거래일 슬라이스 + 대표 보통주 30종목(`krx_stocks_v3` 캐시, `OOS 2024+` 미사용) + 동결 프리셋 JSON.
2. **동일 조건 강제**:
   - 수수료·세금·슬리피지: 동일 `CostModel` 요율(또는 0비용 시그널 패리티 → 비용 포함 체결 패리티 2단계).
   - 초기 자본(`50M`), `slot_count=5`, `max_daily_new_positions=2`, `CoreRegimeConfig(enable_fast_reclaim=True)`.
3. **비교 항목 (허용 오차 `0`)**:
   - 일별 `MarketState` / `allow_new_entry` / `forced_reduce_pct`
   - 일별 `BUY`/`SELL` 시그널 `(date, symbol, side, reason_key)`
   - 주문 수량 `quantity` (부분 매도 `sell_ratio` floor 결과 포함)
   - `TP1` 발동일·래치 상태 및 최종 청산 사유(`atr_stop`, `cci_trend_break`, `tp1_partial`, `trailing_stop`, `time_stop`)
4. **재시작 불변성 테스트**: 60거래일 중간(예: Day 20, Day 40)에 `OrderStore` SQLite만 남기고 `ExecutionScheduler`·`LiveExecutionBridge` 인스턴스를 재생성해도 **무중단 실행과 0-diff**임을 단언.

---

## 4. 실계좌 실행 차단 가드 (Fail-Closed Safety Guard)

`src/rule_engine/` 레거시 경로가 실계좌(`KIS_ACCOUNT_TYPE == "real"`)에서 실행되는 사고를 원천 차단합니다.

- **위치**: `ExecutionScheduler.__init__()` 및 페이퍼/실전 실행 엔트리포인트(`scripts/run_paper_trading.py` 등). 정본 설정값은 `src/core/settings.py`의 `settings.kis_account_type` (`alias="KIS_ACCOUNT_TYPE"`, `RV-02`)을 참조합니다.
- **규칙**:
  ```python
  if settings.kis_account_type.strip().lower() == "real" and not using_v2_ssot_bridge:
      raise RuntimeError(
          "SAFETY BLOCK: Legacy src/rule_engine/ is forbidden when KIS_ACCOUNT_TYPE=real. "
          "Configure trading_engine V2 LiveExecutionBridge (ADR-040) and pass parity checks first."
      )
  ```
- **추가 방어 조건**:
  - `KIS_ACCOUNT_TYPE=real` + `tp1_sell_ratio` 활성 시 `order_store is None`이면 경고 대신 **`RuntimeError` fail-closed 거부**.
  - `core_regime.guard_stale_snapshot()` 실패(지연/결측/미래일) 시 당일 신규 매수 전면 차단(`UNKNOWN`).

---

## 5. 다음 단계 (승인 후 진행)

1. 본 설계서 승인 및 `2차 리뷰`
2. `src/executor/live_bridge.py` 구현 + 실계좌 차단 가드 추가
3. `tests/test_live_bridge_parity.py` (60거래일 `0-diff` + 재시작 불변성) 통과
4. 페이퍼 트레이더(`s003-paper-trader` 후속) 전환 검증
