# V2 공통 타입 정합성 검증 — 00_DOMAIN_MODELS 기준

**작성일**: 2026-07-21
**분석 방법**: `00_DOMAIN_MODELS.md`가 정의하는 8개 공통 타입에 대해 01~12 각 문서의 정의·사용을 크로스 체크

---

## 1. 공통 타입 매트릭스

| # | 00_DOMAIN 타입 | 정의 문서 | 사용 문서 | 현재 코드 |
|---|---------------|----------|----------|----------|
| 1 | **Bar** | 01 §3, 08 §5.1 | 03, 05, 06, 09, 10 | `ExecutionBar`(execution), `Bar`(data_pipeline) |
| 2 | **FeatureSnapshot** | 05 §6, 09 §12 | 06, 08, 10 | `FeatureSet`(features) |
| 3 | **Signal** | 05 §14, 10 §4 | 02, 03, 04, 06, 08 | `strategy.Signal`, `signal.Signal` |
| 4 | **OrderIntent** | 03 §4 | 02, 04, 06, 09 | `OrderIntent`(execution) |
| 5 | **Order** | (미정의) | 06 §12 | 없음 |
| 6 | **Fill** | 02 §20, 03 §5 | 02, 03, 06, 09, 12 | `Fill`(common) |
| 7 | **Position** | 02 §6 | 05, 06, 11 | `Position`(portfolio) |
| 8 | **PortfolioSnapshot** | 02 §16, 04 §4.2 | 06, 07, 08, 11 | 2개: `PortfolioSnapshot`(portfolio) + `RiskPortfolioSnapshot`(risk) |

---

## 2. 타입별 정합성 상세 분석

### 2.1 Bar

| 문서 | 명칭 | 필드 | 타입 |
|------|------|------|------|
| 01_DATA_LAYER §3 | (OHLCV) | timestamp, symbol, open, high, low, close, volume | datetime64, string, float64 |
| 08_DATA_PIPELINE §5.1 | Bar | symbol, timestamp, open, high, low, close, volume | float |
| 03_EXECUTION_SIMULATOR §14 | ExecutionBar | symbol, timestamp, open, high, low, close, volume | **Decimal** |

**정합성 판정**: 🟡 **명칭 불일치 + 타입 불일치**
- 01/08은 `float`, 03은 `Decimal`. 03의 ExecutionBar가 금융 정밀도 우선인 반면, Feature/Data는 float64.
- **해소 방안**: `Bar`(float, Data/Feature 용)와 `ExecutionBar`(Decimal, Execution 용)로 **의도적 분리** 인정. 01 §3.1에 "가격·거래량은 정수 아닌 float64" 명시되어 있음.

### 2.2 FeatureSnapshot

| 문서 | 명칭 | 필드 수 | 설명 |
|------|------|---------|------|
| 05_STRATEGY_ENGINE §6 | **FeatureSnapshot** | 10개 (close, open, high, low, volume, returns_1d/3d, volatility, trend_strength, momentum) | 추상적 |
| 09_FEATURE_ENGINE §12 | **FeatureSet** | 20개 (Price 7 + Trend 5 + Momentum 2 + Volatility 3 + Volume 2) | 구체적 V1 |

**정합성 판정**: 🔴 **명칭 불일치 + 필드 불일치**
- 05는 `FeatureSnapshot`, 09는 `FeatureSet`. 서로 다른 이름, 서로 다른 필드.
- 05의 10개 필드는 추상적 예시, 09의 20개 필드는 V1 구체 명세.
- **해소 방안**: `FeatureSnapshot`으로 **통일 명칭** 결정. 05의 정의를 09의 V1 필드로 대체. 필드는 09 §29 목록을 SSOT로.

### 2.3 Signal

| 문서 | 명칭 | 스키마 | 용도 |
|------|------|--------|------|
| 05_STRATEGY_ENGINE §14 | Signal | action(BUY/SELL/HOLD), symbol, timestamp, reason, confidence, target_weight, metadata | 전략 결정 출력 |
| 10_SIGNAL_ENGINE §4 | Signal | signal_type(ENTRY/EXIT/HOLD), reason(SignalReason enum), code, timestamp, strength, confidence, metadata | 신호 생성 출력 |

**정합성 판정**: 🔴 **완전 불일치 — 서로 다른 두 Signal**

| 필드 | 05_Signal | 10_Signal |
|------|----------|-----------|
| 액션 | `action` (SignalAction enum) | `signal_type` (SignalType enum) |
| 심볼 | `symbol` (str) | `code` (str) |
| 강도 | `confidence` (float) | `strength` (float) + `confidence` (float) |
| 이유 | `reason` (str) | `reason` (SignalReason enum) |

- **해소 방안**: 두 Signal을 **의도적 계층 분리**로 인정. 10_Signal은 하위 신호 생성기 출력, 05_Signal은 상위 전략 결정 출력. 10→05 변환 레이어 명시: `10_ENTRY → 05_BUY`, `10_EXIT → 05_SELL`, `10_HOLD → 05_HOLD`.

### 2.4 OrderIntent

| 문서 | 명칭 | 필드 |
|------|------|------|
| 03_EXECUTION_SIMULATOR §4 | OrderIntent | order_id, symbol, side(Side enum), quantity(Decimal), order_type, created_at |

**정합성 판정**: ✅ **일관**
- 03에서만 정의. 모든 모듈(02, 04, 06)이 03의 OrderIntent를 참조.
- 현재 코드: `execution/execution_models.py`에 구현됨.

### 2.5 Order

| 문서 | 명칭 | 상태 |
|------|------|------|
| 06_BACKTEST_ENGINE §12 | Order | SIGNAL → RISK_CHECK → ORDER_CREATED → PENDING → FILLED |

**정합성 판정**: 🟡 **미정의**
- 06이 Order 생명주기를 설명하지만 구체적 dataclass 정의 없음.
- 00_DOMAIN_MODELS가 요구하는 "Order" 타입은 **현재 코드에 없음**. OrderIntent가 Order 역할을 겸함.
- **해소 방안**: 초기 버전에서는 OrderIntent로 충분. PENDING/FILLED 상태는 Backtest Engine 내부에서 관리.

### 2.6 Fill

| 문서 | 명칭 | 필드 |
|------|------|------|
| 02_PORTFOLIO_MANAGER §20 | Fill | order_id, symbol, side, quantity, price, fee, tax, timestamp |
| 03_EXECUTION_SIMULATOR §5 | Fill | fill_id, order_id, symbol, side, quantity, price, **gross_value**, fee, tax, **slippage**, timestamp |

**정합성 판정**: ✅ **해결 완료** (ANALYSIS.md §5에서 식별)
- 02(6필드) vs 03(9필드). 03이 더 완전.
- 현재 코드: `common.py`에 03 기준 통합 정의. ✅

### 2.7 Position

| 문서 | 명칭 | 필드 |
|------|------|------|
| 02_PORTFOLIO_MANAGER §6 | Position | symbol, quantity(Decimal), average_entry_price, current_price, realized_pnl, unrealized_pnl |

**정합성 판정**: ✅ **일관**
- 02에서만 정의. 모든 모듈이 02의 Position을 참조.
- 현재 코드: `portfolio/position.py`에 구현됨.

### 2.8 PortfolioSnapshot

| 문서 | 명칭 | 필드 |
|------|------|------|
| 02_PORTFOLIO_MANAGER §16 | PortfolioSnapshot | timestamp, cash, equity, realized_pnl, unrealized_pnl, total_exposure, position_count, peak_equity, drawdown |
| 04_RISK_MANAGER §4.2 | PortfolioSnapshot | equity, cash, invested_value, positions, open_orders, daily_pnl, total_pnl |

**정합성 판정**: 🔴 **심각한 불일치 — 동일 이름, 완전히 다른 스키마**

| 필드 | 02_PortfolioSnapshot | 04_PortfolioSnapshot |
|------|---------------------|---------------------|
| timestamp | ✅ | ❌ |
| cash | ✅ | ✅ |
| equity | ✅ | ✅ |
| realized_pnl | ✅ | ❌ (total_pnl로 대체) |
| unrealized_pnl | ✅ | ❌ |
| total_exposure | ✅ | ❌ (invested_value로 대체) |
| position_count | ✅ | ❌ |
| peak_equity | ✅ | ❌ |
| drawdown | ✅ | ❌ |
| invested_value | ❌ | ✅ |
| positions (list) | ❌ | ✅ |
| open_orders | ❌ | ✅ |
| daily_pnl | ❌ | ✅ |

- **해소 방안**: 02의 PortfolioSnapshot을 **SSOT**로 채택. 04의 RiskManager는 02의 PortfolioSnapshot을 직접 사용하거나, `to_risk_snapshot()` 변환 함수로 호환 (현재 코드에 이미 구현됨 `_to_risk_snapshot`).

---

## 3. 불일치 종합

| # | 심각도 | 항목 | 불일치 내용 |
|---|--------|------|------------|
| 1 | 🔴 | **Signal 이중 정의** | 05_Signal(action) ≠ 10_Signal(signal_type). 서로 다른 schema. |
| 2 | 🔴 | **PortfolioSnapshot 이중 정의** | 02(8필드) ≠ 04(7필드). 동일 이름, 완전히 다른 구조. |
| 3 | 🔴 | **FeatureSnapshot ≠ FeatureSet** | 05는 FeatureSnapshot(10필드), 09는 FeatureSet(20필드). 이름·필드 모두 불일치. |
| 4 | 🟡 | **Bar vs ExecutionBar** | float(Data) vs Decimal(Execution). 의도적 분리 가능. |
| 5 | 🟡 | **Order 타입 미정의** | 00_DOMAIN이 요구하나 01~12 어디에도 dataclass 정의 없음. |
| 6 | 🟢 | **Fill 통합** | 02/03 간 불일치 → common.py로 해결 완료 ✅ |

---

## 4. 해소 계획

### 우선순위 1: Signal 통합 (🔴)

```
현재:  strategy/models.py::Signal(SignalAction)
       signal/models.py::Signal(SignalType)

계획:  10_Signal → 05_Signal 변환 레이어 명시
       SignalEngine.evaluate() → strategy.Signal 변환
       코드 변경: signal/engine.py에 변환 추가
```

### 우선순위 2: PortfolioSnapshot 통일 (🔴)

```
현재:  portfolio/portfolio_snapshot.py::PortfolioSnapshot (02 기준)
       risk/risk_manager.py → _to_risk_snapshot() 변환

계획:  02 PortfolioSnapshot을 SSOT로 선언
       기존 _to_risk_snapshot() 유지 (이미 구현됨)
       문서: 04_RISK_MANAGER의 PortfolioSnapshot을 02 참조로 변경
```

### 우선순위 3: FeatureSnapshot 통일 (🔴)

```
현재:  strategy/models.py → (미정의, 05 추상적 예시만)
       features/engine.py::FeatureSet (09 기준, 20개 필드)

계획:  FeatureSet → FeatureSnapshot으로 rename
       strategy/models.py에 FeatureSnapshot import
       05_STRATEGY_ENGINE의 FeatureSnapshot 필드를 09_V1 목록으로 대체
```

### 우선순위 4: Bar/ExecutionBar 관계 명시 (🟡)

```
현재:  data_pipeline/models.py::Bar (float)
       execution/execution_models.py::ExecutionBar (Decimal)

계획:  의도적 분리로 문서화
       Bar = Feature/Data 용 (float, pandas 호환)
       ExecutionBar = Execution/Risk 용 (Decimal, 금융 정밀도)
```

### 우선순위 5: Order 타입 추가 (🟡)

```
계획:  Phase 2+에서 추가 (초기 버전에서는 OrderIntent로 충분)
       06_BACKTEST_ENGINE의 Order lifecycle을 참조하여 나중에 정의
```

---

## 5. 구현 영향도

| 변경 | 영향 파일 | 위험 |
|------|---------|------|
| Signal 통합 | `signal/engine.py`, `strategy/engine.py` | Low (기존 테스트가 Signal 타입에 의존하므로 주의) |
| PortfolioSnapshot 통일 | 없음 (이미 해결됨) | - |
| FeatureSnapshot rename | `features/engine.py`, `strategy/engine.py` | Low (import 변경만) |
| Bar/ExecutionBar 문서화 | 없음 (코드 변경 불필요) | - |
| Order 추가 | 없음 (Phase 2+) | - |
