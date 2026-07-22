# V2 전략 엔진 — 문서 분석 및 개발 계획 (05~12)

**작성일**: 2026-07-21
**분석 대상**: `docs/plans/V2/` 디렉터리 내 05~12 문서
**총 8개 문서, 9,295줄**

---

## 1. 문서 인벤토리

| # | 파일명 | 줄 수 | 유형 | 층위 |
|---|--------|-------|------|------|
| 05 | `05_STRATEGY_ENGINE.md` | 1,166 | Engine Spec | 전략 실행 엔진 |
| 06 | `06_BACKTEST_ENGINE.md` | 1,303 | Engine Spec | 백테스트 오케스트레이터 |
| 07 | `07_PERFORMANCE_ANALYZER.md` | 1,497 | Analysis Spec | 성과 분석/진단 |
| 08 | `08_DATA_PIPELINE.md` | 1,158 | Pipeline Spec | 데이터 수집/저장 |
| 09 | `09_FEATURE_ENGINE.md` | 1,184 | Engine Spec | 지표 계산 |
| 10 | `10_SIGNAL_ENGINE.md` | 949 | Engine Spec | 매매 신호 생성 |
| 11 | `11_STRATEGY_DEFINITION.md` | 1,151 | Config Spec | 전략 정의 표준 |
| 12 | `12_SYSTEM_INTEGRATION.md` | 1,638 | Meta Spec | 테스트/검증 체계 |

---

## 2. 전체 아키텍처 (05~12 통합)

이 8개 문서가 정의하는 전체 시스템 흐름:

```
┌─────────────────────────────────────────────────────────────┐
│                  08_DATA_PIPELINE                           │
│  Collector → Normalizer → Validator → Data Store           │
└──────────────────────┬──────────────────────────────────────┘
                       │ OHLCV
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                  09_FEATURE_ENGINE                          │
│  20개 Feature (Price/Trend/Momentum/Volatility/Volume)      │
└──────────────────────┬──────────────────────────────────────┘
                       │ FeatureSnapshot
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                  10_SIGNAL_ENGINE                           │
│  TrendFilter → Pullback → Trigger → ENTRY/EXIT Signal      │
└──────────────────────┬──────────────────────────────────────┘
                       │ Signal
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                  11_STRATEGY_DEFINITION                     │
│  Universe + Entry + Position + Exit + Risk + Parameters     │
└──────────────────────┬──────────────────────────────────────┘
                       │ Decision
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                  05_STRATEGY_ENGINE                         │
│  StrategyContext → CandidateDetector → EntryPolicy → ExitPolicy │
└──────────────────────┬──────────────────────────────────────┘
                       │ Signal
                       ▼
┌─────────────────────────────────────────────────────────────┐
│              [Phase 0~4 완료] Risk → Portfolio → Execution   │
└──────────────────────┬──────────────────────────────────────┘
                       │ Fill / State
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                  06_BACKTEST_ENGINE                         │
│  9-stage Event Loop: Clock → Feed → Signal → Risk →        │
│  Portfolio → Execution → MTM → Record                       │
└──────────────────────┬──────────────────────────────────────┘
                       │ BacktestResult
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                  07_PERFORMANCE_ANALYZER                     │
│  Return / Risk / Trade / Drawdown / Regime / MFE-MAE       │
└─────────────────────────────────────────────────────────────┘

           12_SYSTEM_INTEGRATION (Testing & Validation)
           ─── 전 계층을 관통하는 테스트 체계 ───
```

---

## 3. 문서별 분석 및 개발 계획

### 3.5 — 05_STRATEGY_ENGINE.md (1,166줄)

#### 핵심 명세
- **구성요소**: StrategyContext → FeatureCalculator → MarketStateDetector → CandidateDetector → EntryPolicy → ExitPolicy → SignalGenerator
- **MarketState**: TREND_UP, TREND_DOWN, RANGE, HIGH_VOLATILITY, UNKNOWN
- **Plugin 구조**: `Strategy.on_bar(context)→Signal` Protocol, 교체 가능
- **Entry/Exit 분리**: EntryPolicy.evaluate(), ExitPolicy.evaluate() — 절대 혼합 금지
- **우선순위**: Emergency Exit > Risk Exit > Normal Exit > New Entry > HOLD
- **기본 제약**: Pyramiding OFF, Cooldown 1 bar, Market Order only
- **Baseline 목적**: 엔진 검증 (수익 증명이 아님)

#### 개발 계획

| 순서 | 파일 | 내용 |
|------|------|------|
| 1 | `strategy/models.py` | MarketState, SignalAction, Signal, Candidate, EntryDecision, ExitDecision, StrategyEvent, SignalReason, StrategyConfig |
| 2 | `strategy/context.py` | StrategyContext (frozen, 읽기전용) |
| 3 | `strategy/market_state.py` | MarketStateDetector 인터페이스 |
| 4 | `strategy/candidate.py` | CandidateDetector 인터페이스 |
| 5 | `strategy/entry_policy.py` | EntryPolicy 인터페이스 → EntryDecision |
| 6 | `strategy/exit_policy.py` | ExitPolicy 인터페이스 → ExitDecision |
| 7 | `strategy/engine.py` | StrategyEngine.on_bar() + Plugin Registry |
| 8 | `strategy/baseline.py` | BaselineStrategy (최소 구현) |

**완료 조건** (문서 §31): 8개 테스트 — Feature 미래데이터X, Entry 작동, 기존Position Entry 차단, Exit 우선, Cooldown 작동, HOLD 정상, Signal이 Portfolio 직접변경X, 결정론

---

### 3.6 — 06_BACKTEST_ENGINE.md (1,303줄)

#### 핵심 명세
- **역할**: 모듈 오케스트레이터 (전략 구현 X, 주문 체결 X, 현금 계산 X)
- **9-stage 루프**: Clock → Fill 이전 주문 → Portfolio 갱신 → MTM → Strategy → Risk → Portfolio Target → 주문 예약 → Equity 기록
- **시간 규칙**: Signal(Day t Close) → Execution(Day t+1 Open). Same-bar 금지.
- **BacktestClock**: datetime.now() 금지, 결정론적
- **Batch Processing**: Phase 1~9 배치 처리 (Signal 수집 → Risk 일괄평가 → Portfolio 일괄배분)
- **Look-ahead 방지**: DataFeed는 current timestamp까지의 데이터만 노출
- **BacktestResult**: raw 결과만 반환 (Sharpe/MDD는 Analyzer 책임)

#### 개발 계획

| 순서 | 파일 | 내용 |
|------|------|------|
| 1 | `backtest/config.py` | BacktestConfig (frozen) |
| 2 | `backtest/clock.py` | BacktestClock (결정론적) |
| 3 | `backtest/data_feed.py` | HistoricalDataFeed (look-ahead 방지) |
| 4 | `backtest/state.py` | BacktestState, EquityPoint, BacktestEvent |
| 5 | `backtest/result.py` | Trade, BacktestResult |
| 6 | `backtest/engine.py` | BacktestEngine.run() — 9-stage 루프 |

**완료 조건** (문서 §41): 7개 테스트 — 빈데이터/초기자본/거래없는기간/단일매매/비용반영/Look-Ahead/결정론

---

### 3.7 — 07_PERFORMANCE_ANALYZER.md (1,497줄)

#### 핵심 명세
- **역할**: 측정+진단 (전략 변경 금지, 사후데이터를 전략에 전달 금지)
- **입력**: BacktestResult (equity_curve, trades, daily_returns)
- **주요 지표**: TotalReturn/CAGR/Sharpe/Sortino/MDD/Calmar/WinRate/ProfitFactor/Expectancy
- **분석 축**: Exit별(StopLoss/TakeProfit/TrendExhaust), Symbol별, Regime별, Time별, MFE/MAE
- **Diagnostics**: Concentration Risk (상위 거래 집중도), Loss Concentration
- **Robustness**: Cost Sensitivity, Parameter Sensitivity, Walk-Forward
- **Edge cases**: 거래0건, 변동성0, Sharpe 분모0

#### 개발 계획

| 순서 | 파일 | 내용 |
|------|------|------|
| 1 | `evaluation/models.py` | PerformanceReport, SummaryMetrics, RiskMetrics, TradeMetrics, DrawdownMetrics 등 |
| 2 | `evaluation/return_analyzer.py` | TotalReturn, CAGR |
| 3 | `evaluation/risk_analyzer.py` | Volatility, Sharpe, Sortino, Calmar, MDD |
| 4 | `evaluation/trade_analyzer.py` | WinRate, ProfitFactor, Expectancy, AvgWin/Loss |
| 5 | `evaluation/drawdown_analyzer.py` | MDD, 모든 DD 구간 기록 |
| 6 | `evaluation/breakdown.py` | Exit/Symbol/Regime/Time 분석 |
| 7 | `evaluation/diagnostics.py` | Concentration, LossConc, MFE/MAE |
| 8 | `evaluation/analyzer.py` | PerformanceAnalyzer 통합 |

**완료 조건** (문서 §22): Return/Drawdown/Trade/EdgeCase 테스트 + 0건 거래/변동성0 처리

---

### 3.8 — 08_DATA_PIPELINE.md (1,158줄)

#### 핵심 명세
- **계층**: Raw → Normalized → Validated
- **Collector**: API 호출, 재시도(exponential backoff), RateLimit, Raw 저장
- **Normalizer**: 소스별 어댑터, Symbol 정규화(zfill(6)), 타입 변환
- **Validator**: OHLC 검증, 중복 검출, Gap 검출, 기업공시 영향
- **Data Store**: Raw/Clean/Validated 3계층 + 캐싱
- **API**: load_until() (look-ahead 방지), load_recent(count)
- **버전 관리**: dataset_version, source, data_hash
- **분리 원칙**: 지표 계산/전략 판단은 절대 Data Pipeline에서 수행 금지

> ⚠️ **01_DATA_LAYER와의 관계**: 01은 **로우레벨 데이터 접근 계층**(DataProvider ABC, CSV, Validator). 08은 **하이레벨 파이프라인**(Collector, Storage, Versioning). 01 구현 위에 08을 구축하는 구조.

#### 개발 계획

| 순서 | 파일 | 내용 |
|------|------|------|
| 1 | `data_pipeline/models.py` | Bar, DataQuality, DataGap |
| 2 | `data_pipeline/collectors/base.py` | DataCollector Protocol + RetryPolicy |
| 3 | `data_pipeline/normalizers/ohlcv.py` | Symbol 정규화, 타입 변환 |
| 4 | `data_pipeline/validators/ohlcv.py` | OHLC 검증, 중복/Gap 검출 |
| 5 | `data_pipeline/storage/bar_store.py` | InMemoryBarStore (초기: DB 없이) |
| 6 | `data_pipeline/pipeline.py` | DataPipeline 통합 + load_until()/load_recent() |

> 🟡 **참고**: 08_DATA_PIPELINE은 01_DATA_LAYER(이미 구현됨)보다 상위 계층. 01의 DataProvider/CSVProvider/Validator를 재사용하고 Collector/Storage/Versioning만 추가.

---

### 3.9 — 09_FEATURE_ENGINE.md (1,184줄)

#### 핵심 명세
- **6개 Feature 그룹**: PriceStructure, Trend, Momentum, Volatility, Volume, MarketContext
- **V1 Feature Set (20개)**:

| 그룹 | Features |
|------|----------|
| Price | return_1d, return_3d, return_5d, return_20d, body_pct, range_pct, close_position |
| Trend | ma20, ma60, close_ma20, close_ma60, ma20_slope_5d |
| Momentum | rsi_14, cci_20 |
| Volatility | atr_14, atr_pct, volatility_20d |
| Volume | volume_ratio_20, volume_change_1d |

- **Warmup**: 120 bars (max feature requirement)
- **NaN**: 절대 fillna(0) 금지 → NaN이면 거래하지 않음
- **Batch/Live 일관성**: Backtest 계산 = Live 계산
- **Feature Stability Test**: 미래 데이터 추가되어도 과거 Feature 불변
- **금지**: Feature Engine에서 매매 판단, 미래 데이터 사용, 임의 Feature 추가

#### 개발 계획

| 순서 | 파일 | 내용 |
|------|------|------|
| 1 | `features/schema.py` | FeatureSet dataclass (20개 필드) |
| 2 | `features/engine.py` | FeatureEngine.compute(df)→DataFrame, compute_latest(df)→FeatureSet |
| 3 | `features/price_features.py` | return, body_pct, range_pct, close_position |
| 4 | `features/trend_features.py` | ma20/ma60, close_ma20/ma60, ma20_slope_5d |
| 5 | `features/momentum_features.py` | rsi_14, cci_20 |
| 6 | `features/volatility_features.py` | atr_14, atr_pct, volatility_20d |
| 7 | `features/volume_features.py` | volume_ratio_20, volume_change_1d |
| 8 | `features/validators.py` | 범위 검증 (RSI 0~100, ClosePosition 0~1 등) |

---

### 3.10 — 10_SIGNAL_ENGINE.md (949줄)

#### 핵심 명세
- **신호 종류**: ENTRY / EXIT / HOLD
- **Signal 구조**: SignalType + SignalReason + code + strength + confidence + metadata
- **Entry**: TrendFilter(MA200/MA50) → PullbackDetection(-3%~-15%) → EntryTrigger(이전 고점 돌파)
- **Exit**: Trend Failure (MA200 아래), Time Exit (60일), Signal Reversal
- **Exit ≠ Stop**: Stop은 Risk Manager 책임, Exit은 Signal Engine 책임
- **Signal Resolver**: STOP_LOSS(100) > RISK_EXIT(90) > STRATEGY_EXIT(80) > ENTRY(50) > HOLD(0)
- **초기 제약**: ML/AI/복합점수/자동최적화/다중전략/Regime분류기 금지
- **Look-ahead**: Signal(t)는 t시점까지만 데이터 사용

#### 개발 계획

| 순서 | 파일 | 내용 |
|------|------|------|
| 1 | `signal/models.py` | SignalType, SignalReason, Signal (frozen dataclass) |
| 2 | `signal/entry_signal.py` | EntrySignalDetector (Trend→Pullback→Trigger) |
| 3 | `signal/exit_signal.py` | ExitSignalDetector (TrendFailure, TimeExit) |
| 4 | `signal/resolver.py` | SignalResolver (priority-based) |
| 5 | `signal/engine.py` | SignalEngine 통합 |

---

### 3.11 — 11_STRATEGY_DEFINITION.md (1,151줄)

#### 핵심 명세
- **전략 구성**: UniverseDefinition + EntryDefinition + PositionDefinition + ExitDefinition + RiskDefinition + Parameters
- **Versioning**: MAJOR.MINOR.PATCH (Semantic)
- **StrategyContext**: timestamp, symbol, features, signals, position, portfolio, market_state (DB/API 접근 X)
- **Decision**: EntryDecision(ENTER/SKIP/WAIT), ExitDecision(HOLD/EXIT/REDUCE)
- **Exit 우선순위**: HARD_RISK_EXIT > STOP_LOSS > LIQUIDATION > STRATEGY_EXIT > TAKE_PROFIT > TRAILING
- **파라미터 분리**: 로직과 파라미터 별도 관리 (StrategyParameters dataclass)
- **실험 규칙**: 1개 가설만 변경, Baseline 비교, OOS 검증
- **순수 함수**: 동일 Context → 동일 Decision (랜덤/시간/API/DB 사용 금지)

#### 개발 계획

| 순서 | 파일 | 내용 |
|------|------|------|
| 1 | `strategy_def/registry.py` | StrategyRegistry (등록/조회) |
| 2 | `strategy_def/base.py` | StrategyDefinition ABC |
| 3 | `strategy_def/schemas.py` | UniverseDefinition, EntryDefinition, ExitDefinition, PositionDefinition, RiskDefinition, StrategyParameters |
| 4 | `strategy_def/decisions.py` | EntryDecision, ExitDecision, PositionDecision |
| 5 | `strategy_def/experiment.py` | StrategyExperiment (가설/변경/결과 기록) |
| 6 | `strategy_def/configs/` | baseline.yaml (YAML 기반 전략 설정) |

---

### 3.12 — 12_SYSTEM_INTEGRATION.md (1,638줄)

#### 핵심 명세
- **테스트 계층 (5-tier)**: Unit → Integration → Backtest Validation → Walk-Forward → Live Readiness
- **핵심 검증**: Accounting (equity=cash+MV), Look-ahead, Determinism, Cost Model, Overfitting
- **Accounting 불변식**: equity = cash + Σ(position×price), Total P&L = Σ(Realized), cash ≠ equity - MV
- **Look-ahead 테스트**: 미래 가격 변경 시 과거 결과 불변 확인
- **Parameter Sensitivity**: 단일 파라미터 미세 조정으로 급격한 성능 변화 → 과최적화 의심
- **최종 품질 게이트**: 12개 체크포인트 (Unit/Integration/Accounting/Cost/Look-ahead/DataLeak/Determinism/OOS/Walk-Forward/CostSensitivity/RegimeStability/MonteCarlo)
- **전략 변경 프로토콜**: 가설 → 구현 → Unit Test → Integration → Backtest → OOS → Walk-Forward → 승인/폐기
- **금지**: Train만 개선/OOS악화, 특정종목 의존, 파라미터 과민감, Look-ahead Bias

> **12는 메타 문서** — 모든 모듈의 테스트 표준을 정의. 자체 구현 대상이 아니라 기존/신규 모듈의 테스트 품질 기준.

#### 개발 계획

| 순서 | 파일 | 내용 |
|------|------|------|
| 1 | `tests/validation/test_no_lookahead.py` | Look-ahead bias 검증 |
| 2 | `tests/validation/test_accounting.py` | 회계 불변식 검증 |
| 3 | `tests/validation/test_determinism.py` | 결정론 검증 |
| 4 | `tests/validation/test_cost_model.py` | 비용 모델 검증 |
| 5 | `tests/integration/test_strategy_flow.py` | Data→Signal→Fill 통합 테스트 |
| 6 | `tests/integration/test_full_backtest.py` | 전체 백테스트 흐름 |

---

## 4. 문서 간 정합성 점검

### 4.1 기존 00~04와의 정합성

| 영역 | 00~04 | 05~12 | 판정 |
|------|-------|-------|------|
| **데이터 계층** | 01: DataProvider, Validator, CSV | 08: Collector, Normalizer, Storage | ✅ 08은 01 위에 구축되는 상위 파이프라인 |
| **Feature** | 00_§7: Feature 원칙 | 09: V1 Feature Set 20개 | ✅ 09가 00을 구체화 |
| **Strategy** | 00_§8~§9: Baseline | 05: 전체 Engine, 10: Signal, 11: Definition | ✅ 05/10/11이 00의 전략 계층을 3개 문서로 분해 |
| **Backtest** | 00_§12: 9-step | 06: 9-stage + Batch + Clock | ✅ 06이 00을 상세화 |
| **Execution** | 03: Simulator | 06_§14: "Engine은 직접 주문 체결 X" | ✅ 책임 경계 일관 |
| **Portfolio** | 02: Cash/Position/Equity | 07: Accounting 검증, 12: 불변식 테스트 | ✅ 검증 기준 일관 |

### 4.2 05~12 내부 정합성

| 영역 | 충돌 여부 | 비고 |
|------|----------|------|
| **시스템 흐름** | ✅ 일관 | 05→06→07→08→09→10→11: 모든 문서가 Data→Feature→Signal→Strategy→Risk→Portfolio→Execution 순서 준수 |
| **Look-ahead** | ✅ 일관 | 05_§24, 06_§32, 08_§2.3, 09_§3, 10_§13, 12_§16: 모든 문서가 "Signal(t)는 data[:t+1]만 사용" 명시 |
| **전략-실행 분리** | ✅ 일관 | 05_§2, 08_§25, 10_§2, 11_§2: 전략은 Signal만, 실행은 별도 |
| **결정론** | ✅ 일관 | 05_§32, 06_§37, 08_§22.3, 10_§2.1, 11_§26, 12_§18: 동일입력→동일결과 |

### 4.3 불일치 — 해소 필요

| # | 항목 | 상세 | 심각도 | 해소 방안 |
|---|------|------|--------|----------|
| **1** | **FeatureSet vs MarketState 위치** | 05_§5~§9: FeatureSnapshot이 Strategy 내부. 09: FeatureSet은 FeatureEngine 산출물 | 🟡 Low | FeatureEngine의 출력을 Strategy가 소비하는 표준 인터페이스 정의 |
| **2** | **Signal Engine vs Strategy Engine 범위** | 05: EntryPolicy/ExitPolicy가 StrategyEngine 내부. 10: 별도 Signal Engine에 Entry/Exit Detector | 🟡 Medium | 10_Signal은 신호 생성기, 05_Strategy는 신호 평가·우선순위·컨텍스트 관리. SignalEngine→StrategyEngine 순서로 연결 |
| **3** | **08_DATA_PIPELINE vs 01_DATA_LAYER 중복** | 01: DataProvider CSV, Validator 10검사. 08: Collector, Normalizer, Validator, Storage | 🟡 Medium | 01을 로우레벨, 08을 하이레벨로 계층화. 08의 Collector/Storage만 신규 구현, Normalizer/Validator는 01 재사용 |
| **4** | **12_SYSTEM_INTEGRATION 파일명** | 파일 내용은 "Testing & Validation"인데 파일명은 `12_SYSTEM_INTEGRATION.md` | 🟢 Trivial | 실제 역할(Testing & Validation)에 맞춰 참조 |

---

## 5. 구현 우선순위 (00~12 통합 최종)

```
[완료] Phase 0~4: common + DataLayer + Portfolio + Execution + Risk
[Phase 5] 05_STRATEGY_ENGINE     → 전략 실행 엔진
[Phase 6] 10_SIGNAL_ENGINE       → 신호 생성 로직
[Phase 7] 09_FEATURE_ENGINE      → 20개 지표 계산
[Phase 8] 11_STRATEGY_DEFINITION → 전략 정의/버전/실험 체계
[Phase 9] 06_BACKTEST_ENGINE     → 백테스트 오케스트레이터
[Phase 10] 07_PERFORMANCE_ANALYZER → 성과 분석
[Phase 11] 08_DATA_PIPELINE      → 데이터 수집 파이프라인 (01 위에 구축)
[Phase 12] 12_SYSTEM_INTEGRATION → 테스트/검증 체계 적용
```

> Phase 5~8은 전략 계층(상위), Phase 9~10은 실행·분석 계층, Phase 11~12는 인프라·품질 계층. Phase 5~8 먼저 구현하면 01~04와 연결하여 첫 End-to-End 백테스트 가능.

---

## 6. 분석 완료 선언

8개 문서(05~12, 총 9,295줄)의 분석, 개발 계획 수립, 00~04와의 정합성 점검을 완료했습니다.

**결론**: 05~12 문서는 00~04의 철학(전략-실행 분리, Look-ahead 방지, 결정론, Fill 기반 상태변경)을 **일관되게 계승**하며, 전략·백테스트·분석·테스트 계층을 상세화합니다. 4건의 경미한 불일치는 이 보고서에 해소 방안을 제시했습니다.
