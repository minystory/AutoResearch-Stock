# V2 전략 엔진 — 문서 분석 및 개발 계획

**작성일**: 2026-07-20
**분석 대상**: `docs/plans/V2/` 디렉터리 내 5개 문서 (00~04)
**상태**: 분석 완료

---

## 1. 문서 인벤토리

| # | 파일명 | 줄 수 | 유형 | 구현 순서 |
|---|--------|-------|------|----------|
| 00 | `00_AI 에이전트 기반 주식 자동매매 전략 엔진 개발 가이드.md` | 742 | 전체 가이드/철학/아키텍처 | 선행 (모든 구현의 기준) |
| 01 | `01_DATA_LAYER.md.md` | 543 | Implementation Spec | 1/6 |
| 02 | `02_PORTFOLIO_MANAGER.md.md` | 1,009 | Implementation Spec | 2 |
| 03 | `03_EXECUTION_SIMULATOR.md.md` | 1,386 | Implementation Spec | 3 |
| 04 | `04_RISK_MANAGER.md.md` | 1,168 | Implementation Spec | 4 (권장순서) |

---

## 2. 문서별 분석 및 개발 계획

### 2.0 — 00_AI 에이전트 기반 주식 자동매매 전략 엔진 개발 가이드 (742줄)

#### 핵심 내용
- **§1.1 기존 전략 재사용 금지**: V1의 모든 컴포넌트(진입조건/Regime Entry/CCI-RSI조합/SL/TP/TrendExhaust/MFE보호/Portfolio/Backtest엔진/전략코드)를 **절대 재사용하지 않음** — 빈 설계에서 시작
- **§2 핵심 목표**: "단순한 전략을 정확하게 검증하고, 실제 수익성이 확인된 경우에만 복잡도 증가"
- **§3 AI 에이전트 규칙**: (1) 한 번에 하나의 가설만 변경, (2) 성능 미개선 시 폐기, (3) 복잡도를 성과보다 먼저 증가시키지 않음
- **§4 시스템 아키텍처**: 7계층 (DATA→FEATURES→STRATEGY→PORTFOLIO→EXECUTION→BACKTEST→EVALUATION)
- **§5 디렉터리 구조**: `src/` 아래 6개 서브패키지 (data/features/strategy/portfolio/execution/backtest/evaluation)
- **§6~13**: 각 계층별 세부 명세
- **§14 실험 프로토콜**: Experiment ID / Hypothesis / Baseline / Single Change / Data Period / Universe / Transaction Cost / Result / Conclusion
- **§15 검증 순서**: IS → OOS → Walk-Forward → Paper Trading → Live Trading
- **§18 개발 우선순위**: Phase 1(Engine: Data+Backtest+Portfolio+Execution+Cost+Evaluation) → Phase 2(Baseline) → Phase 3(Validation) → Phase 4(Research) → Phase 5(Paper Trading)

#### 개발 계획

| 단계 | 작업 | 산출물 | 01~04 연계 |
|------|------|--------|-----------|
| **Pre-0** | `trading_engine/` 디렉터리 + `risk/` 서브패키지 추가 | 디렉터리 구조 정합화 | 04_RISK_MANAGER 위치 해소 |
| **Phase 0** | 공통 타입 정의 (Money=Decimal, Side Enum, OrderType) | `src/trading_engine/common.py` | 01~04 전역 의존 |
| **Phase 1** | Data Layer (01), Portfolio Manager (02), Execution Simulator (03), Risk Manager (04) | 각 명세대로 구현 | 01→02→03→04 순차 |
| **Phase 2** | Baseline 전략 (단일 진입+청산) | `strategy/baseline.py` | Portfolio+Execution 완료 후 |
| **Phase 3** | Backtest Engine (이벤트 기반 9-step) | `backtest/engine.py` | 모든 하위 모듈 완료 후 |
| **Phase 4** | Evaluation (metrics, trade_analysis, walk_forward) | `evaluation/` | Backtest 완료 후 |
| **Phase 5** | 실험 프로토콜 적용 (단일 가설 → 검증 → 폐기/보존) | `experiments/` | Baseline 완료 후 |

---

### 2.1 — 01_DATA_LAYER.md (543줄)

#### 핵심 명세
- **역할**: 외부 데이터 수집 → 정규화 → 검증 → 표준 데이터 구조. 전략 판단 절대 금지.
- **표준 구조**: OHLCV (timestamp, symbol, open, high, low, close, volume)
- **데이터 타입**: datetime64[ns], string, float64
- **불변 조건**: high≥max(open,close), low≤min(open,close), volume≥0
- **시간축**: 오름차순 필수, 중복 timestamp → 오류 (자동제거 금지)
- **결측치**: 무조건 forward-fill 금지. 휴장일 vs 데이터누락 구분.
- **Symbol**: 항상 문자열("005930"), leading zero 보존
- **DataProvider ABC**: load(symbol, start, end) → DataFrame
- **첫 구현**: CSV → DataProvider → Validation → Backtest (API 연동 X)
- **Validator**: 10개 검사 항목 (timestamp/symbol/OHLCV컬럼/정렬/중복/NaN/Inf/high-low논리/volume음수/가격0이하)
- **ValidationResult**: valid, errors[], warnings[], rows_checked
- **필요 테스트**: 6개 (정상/잘못된High/잘못된Low/중복timestamp/NaN/음수거래량)

#### 개발 계획

| 순서 | 파일 | 내용 | 테스트 |
|------|------|------|--------|
| 1 | `data/models.py` | MarketData, ValidationResult dataclass, DataProvider ABC | - |
| 2 | `data/csv_provider.py` | CSVDataProvider(DataProvider) — CSV→DataFrame, 타입 캐스팅 | - |
| 3 | `data/validator.py` | validate(df)→ValidationResult (10개 검사) | `test_validator.py` (6 cases) |
| 4 | `data/exceptions.py` | DataValidationError, DuplicateTimestampError 등 | - |
| 5 | `data/schema.py` | OHLCV 컬럼명 상수, dtype 정의 | - |

**완료 조건 (문서 §17)**: 10개 체크리스트 — CSV Provider 작동, 표준 OHLCV 확정, Validator 구현, 잘못된 데이터 테스트 통과, 중복 검출, NaN 검출, OHLC 논리 검증, timestamp 정렬 검증, symbol 문자열 보존, Data Layer가 전략을 모름

---

### 2.2 — 02_PORTFOLIO_MANAGER.md (1,009줄)

#### 핵심 명세
- **역할**: 12개 책임(cash/positions/avg entry price/valuation/equity/realized P&L/unrealized P&L/available cash/position weight/snapshot/trade event). 신호 생성 금지.
- **핵심 원칙**: Portfolio Manager는 전략을 모름, 주문을 실행하지 않음, 단일 진실 공급원(cash는 여기만 소유)
- **Money 타입**: `Decimal` (float 금지)
- **Position**: symbol, quantity(Decimal>0), average_entry_price, current_price, realized_pnl, unrealized_pnl
- **평균 매입가**: 추가 매수 시 가중평균 재계산
- **Realized P&L**: 매도 시점 계산 (gross - cost_basis - fee - tax)
- **Equity**: `cash + Σ(position × current_price)` — 절대 `initial_cash + cumulative_profit`으로 계산하지 않음
- **Fill 기반 상태 변경**: OrderIntent가 아닌 Fill 수신 시에만 cash/position 변경
- **매도 검증**: 수량 초과 → REJECT (자동 보정 금지)
- **포지션 제거 정책**: quantity==0 → Position 제거 (권장)
- **API**: get_cash, get_equity, get_position, apply_buy, apply_sell, mark_to_market, snapshot
- **상태 불변식**: cash≥0, quantity≥0, equity=cash+market_value, equity-initial_capital=realized+unrealized
- **필요 테스트**: 8개 (최초매수/추가매수/부분매도/전량매도/현금부족/과도매도/MTM/거래비용)

#### 개발 계획

| 순서 | 파일 | 내용 | 테스트 |
|------|------|------|--------|
| 1 | `common.py` (루트) | Money=Decimal, Side Enum, Fill dataclass | - |
| 2 | `portfolio/position.py` | Position dataclass + 평균매입가 계산순수함수 | `test_position.py` |
| 3 | `portfolio/portfolio_manager.py` | PortfolioManager 클래스 (cash+positions+equity) | - |
| 4 | `portfolio/portfolio_snapshot.py` | PortfolioSnapshot dataclass | - |
| 5 | `portfolio/portfolio_errors.py` | InsufficientCashError, InvalidPositionError 등 | - |
| 6 | (통합) | apply_buy/apply_sell + mark_to_market | `test_portfolio_manager.py` (8 cases) |
| 7 | (통합) | 불변식 검증 | `test_portfolio_invariants.py` |

**완료 조건 (문서 §33)**: 14개 체크리스트 — 최초매수/추가매수/평균매입가/부분매도/전량매도/과도매도거부/현금부족거부/RealizedP&L/UnrealizedP&L/Equity/Exposure/Weight/비용반영/Snapshot/불변식테스트/V1코드와독립/Backtest+Live호환

---

### 2.3 — 03_EXECUTION_SIMULATOR.md (1,386줄)

#### 핵심 명세
- **역할**: OrderIntent → Fill 생성. Portfolio 직접 변경 금지.
- **OrderIntent** (frozen): order_id, symbol, side, quantity, order_type(MARKET only), created_at
- **Fill** (frozen): fill_id, order_id, symbol, side, quantity, price, gross_value, fee, tax, slippage, timestamp
- **체결 규칙**: Signal(Day N Close) → Fill(Day N+1 Open). Same-bar execution 절대 금지 (Look-ahead bias)
- **슬리피지**: buy=open×(1+0.0005), sell=open×(1-0.0005)
- **CostModel**: fee_rate=0.00015, tax_rate=0.0018, slippage_rate=0.0005
- **매수 tax=0**, 매도 tax>0
- **Full Fill or Rejected** (부분 체결 미지원)
- **1 symbol × 1 day = 최대 1개 OrderIntent**
- **중복 order_id → REJECT**
- **미래 데이터 접근 금지**: eligible_execution_at > created_at
- **결정론적 실행**: Same input → Same output (랜덤 슬리피지 X)
- **초기 미구현**: 랜덤슬리피지/부분체결/호가창/유동성/시장충격/VWAP/TWAP/지정가/StopOrder/TrailingStop/거래소API
- **ExecutionResult**: FILLED/REJECTED + Fill(optional) + reason
- **필요 테스트**: 10개 (매수체결/매도체결/매수수수료/매도세금/매수총비용/매도순수익/잘못된수량/중복주문/데이터누락/결정론)

#### 개발 계획

| 순서 | 파일 | 내용 | 테스트 |
|------|------|------|--------|
| 1 | `execution/execution_models.py` | OrderIntent, Fill, ExecutionBar, ExecutionResult, ExecutionStatus, CostModel, Side, OrderType | - |
| 2 | `execution/cost_model.py` | CostModel(frozen dataclass) + 계산순수함수 | `test_cost_model.py` |
| 3 | `execution/execution_simulator.py` | ExecutionSimulator.execute(order, bar)→ExecutionResult | - |
| 4 | `execution/execution_errors.py` | ExecutionRejectedError, DuplicateOrderError 등 | - |
| 5 | (통합) | 슬리피지 + 수수료 + 세금 통합 | `test_market_execution.py` |
| 6 | (통합) | 슬리피지 단독 | `test_slippage.py` |
| 7 | (통합) | 세금 단독 | `test_tax.py` |
| 8 | (통합) | 불변식 (결정론/에지케이스) | `test_execution_invariants.py` |
| 9 | (통합) | Execution→Portfolio 연동 | 통합 테스트 |

**완료 조건 (문서 §36)**: 17개 체크리스트 — OrderIntent입력/MarketBuy/MarketSell/체결가격/매수슬리피지/매도슬리피지/매수수수료/매도수수료/매도세금/Fill생성/ExecutionResult생성/중복차단/잘못된수량차단/데이터누락처리/결정론/Portfolio연동/V1코드독립

---

### 2.4 — 04_RISK_MANAGER.md (1,168줄)

#### 핵심 명세
- **역할**: "이 거래를 실행해도 되는가?" / "얼마나 투자할 수 있는가?" — 전략 신호를 생성하지 않음
- **원칙**: 전략을 모름(RSI/CCI/MACD 사용 금지), 신호생성 금지, 보수적 실패(데이터 불완전→REJECT)
- **Pipeline**: Input Validation → Market Status → Cash/Buying → Position Limit → Concentration → Daily Loss → Order Size → Final Decision
- **출력**: RiskDecision (APPROVE/REDUCE/REJECT) + reasons + metrics
- **RiskConfig 초기값**: max_position_pct=20%, max_total_invested=95%, min_cash=5%, max_positions=10, max_daily_loss=3%, max_order=10%
- **초기 미구현**: 동적 변동성 사이징, ATR, Kelly, VaR, CVaR, Monte Carlo, 상관계수
- **Hard Reject**: Invalid Input / Market Halt / Stale Price / No Equity / Daily Loss Limit
- **Order Reduction**: Cash / Position / Order Size / Total Investment
- **Daily Loss Limit**: 신규매수 거부 BUT 기존포지션 청산 허용
- **Emergency Rule**: Drawdown > 15% → 신규매수 중지
- **순수 함수**: calculate_position_limit(), calculate_cash_limit() 등 (DB/API/전역상태 X)
- **필요 테스트**: 최소 20개+ (현금부족/포지션한도/최대포지션수/일일손실/기존매도허용/StaleData/하드리젝트/오더축소)

#### 개발 계획

| 순서 | 파일 | 내용 | 테스트 |
|------|------|------|--------|
| 1 | `risk/risk_models.py` | RiskCheckRequest, RiskDecision, RiskReason, RiskMetrics, RiskConfig, ProposedOrder, MarketSnapshot | - |
| 2 | `risk/risk_calculations.py` | 순수 계산 함수 (position_limit, cash_limit, order_limit, total_investment_limit, daily_loss_check) | `test_risk_calculations.py` |
| 3 | `risk/risk_manager.py` | RiskManager.evaluate(request)→RiskDecision (9-stage pipeline) | - |
| 4 | `risk/risk_errors.py` | RiskRejectedError, RiskReducedError 등 | - |
| 5 | (통합) | Pipeline 전 구간 테스트 | `test_risk_manager.py` (20+ cases) |

**완료 조건 (문서 §26)**: 13개 체크리스트 — 전략지표의존X/전략코드importX/승인축소거부/현금한도/포지션한도/전체투자한도/최대포지션수/일일손실/StaleData/이유기록/순수함수테스트/20개단위테스트

---

## 3. 문서 간 정합성 점검

### 3.1 정합성 — 강점 (5문서 모두 일관)

| 영역 | 00_가이드 | 01_Data | 02_Portfolio | 03_Execution | 04_Risk | 판정 |
|------|-----------|---------|-------------|-------------|---------|------|
| **전략-인프라 분리** | §8 "전략은 Signal만" | §2 "Data Layer는 전략 판단 X" | §2.1 "전략을 모름" | §2.1 "매수신호 생성 X" | §2.1 "전략을 알지 못함" | ✅ 일관 |
| **Money 타입** | 묵시적 (float 금지) | N/A | §5 "Decimal 필수" | §5 "가격 Decimal" | §4 "Decimal" | ✅ 일관 |
| **Fill 기반 상태변경** | §11~12 | N/A | §24 "Fill 시에만" | §2.2 "Portfolio 직접 변경 X" | §19 "청산 결정 X" | ✅ 일관 |
| **Look-ahead bias 방지** | §6.1, §12 | §15 "slice(end=current)" | N/A | §7 "다음날 시가" | N/A | ✅ 일관 |
| **실패 시 거부** | Rule 2 "폐기" | §5.2 "중복→오류" | §9.1 "수량초과→REJECT" | §16 "거부후 자동보정 X" | §2.3 "보수적 실패" | ✅ 일관 |
| **결정론** | 묵시적 | N/A | N/A | §28 "Same input→Same output" | N/A | ✅ 일관 |

### 3.2 불일치 — 해소 필요

| # | 항목 | 00_가이드 | 01~04 명세 | 심각도 | 해소 방안 |
|---|------|-----------|-----------|--------|----------|
| **1** | **서브패키지 명칭** | §5: `features/` | 00에서만 언급, 01~04는 indicators/features 구분 없음 | 🟡 Low | `indicators/`로 통일 (새 폴더 가이드 + 이미 생성된 구조 기준). 00_가이드의 `features/` → `indicators/`로 해석 |
| **2** | **Risk Manager 디렉터리** | §5: `risk/` 디렉터리 없음 (portfolio/만 있음) | 02_§23,§30: Risk Manager는 별도 모듈. 04: 완전한 Risk Manager 명세 | 🔴 High | `trading_engine/src/trading_engine/risk/` 신규 생성. 00_가이드 §5 디렉터리 구조를 `risk/` 포함하도록 보완 필요 |
| **3** | **Root 디렉터리 경로** | §5: `project/src/` | 01~04: `src/` (프로젝트 루트 기준) | 🟡 Low | 기 생성된 `trading_engine/src/trading_engine/` 사용. 00_가이드의 `project/`는 개념적 루트 |
| **4** | **테스트 디렉터리** | §5: `tests/` (프로젝트 루트) | 02_§29: `portfolio/tests/`, 03_§29: `execution/tests/` | 🟡 Medium | 초기에는 top-level `tests/` 사용. 패키지 내부 `tests/`는 규모가 커지면 선택적 추가 |
| **5** | **Execution 파일명** | §5: `broker.py` | 03_§29: `execution_simulator.py` | 🟢 Trivial | `execution_simulator.py`로 통일 (03 문서가 더 상세) |
| **6** | **Portfolio-Execution 순서** | §4: PORTFOLIO→EXECUTION 순 | 02_§34: Execution Simulator 먼저 구현 권장 (Fill 흐름 검증 위해) | 🟡 Medium | 02_§34 권장순서 채택: Portfolio → Execution(백테스트) → Risk 순. Execution이 완성되어야 Portfolio 검증 가능 |
| **7** | **Strategy 파일명** | §5: `baseline.py`, `base.py` | 00_§9: "Baseline 전략" 개념 정의 | 🟢 Trivial | `base.py`(인터페이스) + `baseline.py`(구현) 구조 |

### 3.3 권장 구현 순서 (정합성 기반 최종)

문서 간 의존성과 02_Portfolio §34의 권장을 반영한 최종 순서:

```
Phase 0: 공통 기반
├── common.py           (Side, OrderType, Money=Decimal)
├── risk/ 디렉터리 생성  (불일치 #2 해소)
└── 디렉터리 추가 보완    (불일치 #1~#5 일괄 해소)

Phase 1: 핵심 모듈 (01→02→03→04 순)
├── Module 1: Data Layer       (01_DATA_LAYER.md)
├── Module 2: Portfolio Manager (02_PORTFOLIO_MANAGER.md)
├── Module 3: Execution Simulator (03_EXECUTION_SIMULATOR.md)
└── Module 4: Risk Manager      (04_RISK_MANAGER.md)

Phase 2: 전략 + 백테스트
├── Strategy (base.py + baseline.py)
├── Backtest Engine (engine.py + event_loop.py)
└── Integration Tests

Phase 3: 평가 + 실험
├── Evaluation (metrics.py + trade_analysis.py + walk_forward.py)
├── Experiment Protocol 적용
└── Phase 4~5: Research → Paper Trading
```

---

## 4. 기 생성된 `trading_engine/` 구조 대비 부족분

현재 생성된 구조에 **누락된 디렉터리/파일**:

| 필요 | 현재 상태 | 조치 |
|------|-----------|------|
| `risk/` + 4개 파일 | ❌ 미생성 | 생성 필요 (불일치 #2) |
| `common.py` (공통 타입) | ❌ 미생성 | 생성 필요 |
| `data/models.py` + `csv_provider.py` + `validator.py` + `exceptions.py` | 디렉터리만 존재 | 01 명세대로 구현 |
| `portfolio/position.py` + `portfolio_manager.py` + `portfolio_snapshot.py` + `portfolio_errors.py` | 디렉터리만 존재 | 02 명세대로 구현 |
| `execution/execution_models.py` + `execution_simulator.py` + `cost_model.py` + `execution_errors.py` | 디렉터리만 존재 (broker.py→시뮬레이터로) | 03 명세대로 구현 |

---

## 5. 정합성 확정 권고

### 반드시 확정해야 할 결정

1. **`risk/` 디렉터리 생성** — 04 명세의 Risk Manager가 00 가이드 디렉터리 구조에 누락됨. `trading_engine/src/trading_engine/risk/` 추가.
2. **공통 타입 모듈** — Side, OrderType, Money(=Decimal)는 01~04 모두에서 사용. `common.py`에 중앙 정의.
3. **Fill dataclass 소유권** — 02(Portfolio §20)와 03(Execution §5)에 중복 정의. `common.py`에 단일 정의.
4. **Decimal 사용 범위** — 02는 "모든 금액은 Decimal" 명시. 가격/수량/비율에 Decimal 적용 범위 통일 필요.

---

## 6. 분석 완료 선언

5개 문서(총 4,848줄)의 분석, 개발 계획 수립, 문서 간 정합성 점검을 완료했습니다.

**결론**: 문서들은 핵심 철학(전략-인프라 분리, Fill 기반 상태변경, Look-ahead bias 방지, 결정론, 보수적 실패)에서 **완전히 일관**됩니다. 7개의 사소한 불일치(디렉토리 누락, 파일명 차이 등)는 이 보고서에 해소 방안을 제시했습니다. 즉시 구현에 들어갈 수 있는 상태입니다.
