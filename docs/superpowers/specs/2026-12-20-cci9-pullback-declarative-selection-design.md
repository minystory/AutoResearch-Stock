# CCI9 눌림목 종목선정 — 선언형 전략 정의 확장 설계 (v2, Superseded by ADR-040)

- 작성일: 2026-12-20 (KST)
- 상태: `superseded` (`docs/decisions/ADR-040.md` — 4계층 CCI 튜닝 엔진 교체 및 Nested IS 검증 계획으로 대체)
- 범위: `trading_engine` V2 — CCI9 A2 눌림목 전략이 고정 5종목을 벗어나 **CCI9 기준 동적 유니버스**에서 종목을 선정하고, **CCI9 기준 매수 시점**으로 진입할 수 있도록 선언형 전략 정의 계층과 선택적 엔진 콜백을 추가한다.
- 관련 규칙: `trading_engine/AGENTS.md` (`AGENT_GUIDELINES.md §13`), `docs/plans/V2/11_STRATEGY_DEFINITION.md`, `docs/superpowers/specs/2026-12-18-trading-engine-cci9-pullback.md`

## 0. 확정된 설계 원칙 (운영자 지시)

1. **종목 유니버스 선정과 매수 시점은 모두 CCI9으로 통일한다.**
   - 유니버스: 전일 `CCI9 <= -100`인 종목(CCI9 눌림목 관찰군)을 매일 동적으로 선정한다.
   - 매수 시점: 당일 `CCI9[D-1] <= -100 < CCI9[D]`인 A2 상향 재돌파 + 기존 CCI9 pullback의 거래량 확인(`volume_ratio_20 >= 1.0`).
   - RSI·CCI20·가치·수급·업종·PIT 시총 Top-N 등 **CCI9 외 알파 필터는 유니버스·진입에 추가하지 않는다.**
   - 유동성·거래가능·참여율 필터는 알파 선정이 아니라 실행 가능성(hygiene) 통제로만 둔다.
2. **이전 테스트는 동결한다.**
   - 기존 `trading_engine/tests` 및 기존 CCI9 5종목 IS 리포트(`reports/cci9_slots_is_20261218.json`, `docs/superpowers/specs/2026-12-18-trading-engine-cci9-pullback.md`)는 수정·삭제·덮어쓰기하지 않는다.
   - 새 기능 테스트는 **추가 파일**로만 작성하고, 기존 테스트는 그대로 회귀 기준으로 실행한다.
   - 새 동적 유니버스 검증 결과는 새 리포트 경로에 기록하며 기존 결과를 대체하지 않는다.

## 1. 의도와 배경

현재 `trading_engine`의 CCI9 A2 눌림목 전략은 신호 자체(`Cci9PullbackCandidate`)는 구현되어 있으나, 종목선정 계층이 없다.

- `BacktestConfig.symbols`가 고정 목록이며 `BacktestEngine`은 이 목록만 순회한다.
- `run_cci9_kospi_backtest.py`는 `trading_engine/data/processed/*.csv` 5종목만 사용한다.
- `strategy_def/schemas.py`의 `UniverseDefinition`은 `market/symbols/min_price/max_price`만 있고 로더·실행 연결이 없다.
- 따라서 CCI9 눌림목 신호가 발생해도 **고정 5종목 밖의 종목은 후보가 될 수 없고**, 같은 날 후보가 여러 개여도 신호 강도순 우선순위가 없다.

목표는 Baseline(고정 5종목, `create_baseline`)을 전혀 건드리지 않고, CCI9 눌림목 전략을 **선언형 전략 정의(JSON) + CCI9 동적 유니버스 + CCI9 후보 랭킹**으로 실행 가능하게 만드는 것이다.

## 2. 목표 / 비목표

### 목표
- `StrategyDefinition`만으로 CCI9 눌림목의 유니버스·랭킹·신호 파라미터를 정의한다.
- CCI9 기준 동적 유니버스(전일 `CCI9 <= -100`)와 CCI9 A2 매수 시점을 매일 계산한다.
- 슬롯보다 후보가 많으면 **CCI9 기반 랭킹 규칙**으로 우선순위를 정한다.
- 기존 Baseline 5종목 동작, `create_baseline()`, `Cci9PullbackCandidate` 신호식, 기존 테스트·리포트는 **0줄 변경**으로 유지한다.

### 비목표
- Baseline 전략·5종목 paper-fidelity 벤치마크 변경
- CCI9 외 알파 필터(RSI14, CCI20, PIT 가치/품질/수급, 업종, 시총 Top-N) 추가
- 기존 CCI9 신호 파라미터 튜닝(진입/청산 임계값 변경)
- OOS(`2024+`) 평가 또는 자동매매/브로커 연동 변경
- 기존 테스트·기존 CCI9 IS 리포트 수정/대체
- 외부 API 데이터 수집

### 안티골
- 기존 Baseline·기존 테스트 동작이 설정 유무에 따라 달라지는 것
- 유니버스/랭킹이 미래 데이터를 참조하거나 결측 feature를 조용히 통과시키는 것
- CCI9 외 알파 조건을 유니버스 선정에 슬쩍 추가하는 것
- 기존 테스트를 수정·삭제해 통과 처리하는 것

## 3. 현재 구조와 변경 범위

| 구성요소 | 현재 | 변경 |
|---|---|---|
| `strategy_def/schemas.py` | 최소 `UniverseDefinition`·`StrategyParameters`·`StrategyDefinition` | CCI9 유니버스 모드·랭킹·CCI9 파라미터·직렬화 추가 |
| `strategy_def/` | 스키마만 존재 | JSON 로더/검증기 추가 |
| `strategy/universe_selector.py` | 없음 | 신규: CCI9 눌림목 동적 유니버스 선택기 |
| `strategy/candidate_ranker.py` | 없음 | 신규: CCI9 기반 후보 랭킹 |
| `backtest/engine.py` | `config.symbols` 고정 순회 | 선택적 `get_universe(ts)` 콜백 추가(기본 `None`은 기존 동작) |
| `scripts/run_cci9_kospi_backtest.py` | 5종목 고정 러너 | `--strategy-def` 선택 옵션 추가, 미지정 시 기존 동작 유지 |
| `strategy/baseline.py` | Baseline | **변경 없음** |
| `strategy/cci9_pullback.py` | CCI9 신호/청산 | **변경 없음**(파라미터는 팩토리 주입) |
| 기존 `trading_engine/tests`, 기존 CCI9 리포트 | 회귀 기준 | **동결(수정·삭제 금지)** |

## 4. 검토한 접근

- **A. 최소 필터만 추가**: `get_signal`에서 비유니버스 종목을 `None` 처리. 엔진 코어는 안전하지만 동시 신호 시 `symbols` 정렬 순서로 슬롯이 차서 종목 우선순위 선정이 불가능하다.
- **B. 선택적 `get_universe` 콜백만 추가**: 유니버스·랭킹을 러너 코드에 두는 방식. 빠르지만 전략 정의가 코드에 분산되고 선언형 정의 계층이 없다.
- **C. 선언형 전략 정의까지 확장 (채택)**: `StrategyDefinition`에 CCI9 유니버스·랭킹·신호 파라미터를 선언하고 로더가 검증해 실행에 연결한다. 변경 범위는 넓지만, Baseline과 분리된 재사용 가능한 종목선정 계층이 생긴다.

## 5. 상세 설계

### 5.1 `strategy_def/schemas.py`

기존 생성자 호환을 위해 모든 신규 필드는 기본값을 가진다.

```python
@dataclass(frozen=True)
class UniverseDefinition:
    market: str = "KRX"
    mode: Literal["fixed", "cci9_pullback"] = "fixed"
    symbols: list[str] = field(default_factory=list)
    min_price: float | None = None
    max_price: float | None = None
    min_adtv20: float | None = None
    participation_cap: float = 0.005
    min_history_bars: int = 120
    exclude_etf: bool = True
    exclude_preferred: bool = True
    exclude_managed: bool = True

@dataclass(frozen=True)
class RankingRule:
    feature: str
    ascending: bool = False

@dataclass(frozen=True)
class RankingDefinition:
    rules: list[RankingRule] = field(default_factory=list)
    max_candidates: int | None = None

@dataclass(frozen=True)
class StrategyParameters:
    entry_threshold: float = 0.60
    exit_threshold: float = 0.40
    stop_loss_pct: float = 0.02
    take_profit_pct: float = 0.05
    max_holding_days: int = 20
    # CCI9 pullback 전용(기존 기본값 유지)
    cci_entry: float = -100.0
    volume_ratio_min: float = 1.0
    atr_stop_mult: float = 2.0
    cci_exit: float = 100.0
    time_stop_bars: int = 20

@dataclass(frozen=True)
class StrategyDefinition:
    strategy_id: str
    version: str = "1.0.0"
    strategy_kind: Literal["baseline", "cci9_pullback"] = "baseline"
    universe: UniverseDefinition = field(default_factory=UniverseDefinition)
    ranking: RankingDefinition = field(default_factory=RankingDefinition)
    parameters: StrategyParameters = field(default_factory=StrategyParameters)
```

- `mode="fixed"`이면 기존 `symbols` 목록을 그대로 사용한다(기본값).
- `mode="cci9_pullback"`이면 `symbols`는 무시하고 `Cci9PullbackUniverseSelector`가 일별 CCI9 눌림목 유니버스를 산출한다.
- CCI9 모드에서는 `min_market_cap`, `max_market_cap`, `pit_top_n` 같은 비-CCI9 알파 필터를 두지 않는다.
- 검증 규칙: `strategy_id` 비공백, `version` semver 형식, `mode` 허용값, `cci9_pullback`에서 `min_adtv20 > 0` 권장(미설정 시 검증 오류), `participation_cap`은 `(0, 1]`, `min_history_bars >= 20`, `ranking.feature`는 CCI9 모드에서 `cci_9_prev`/`cci_9`/`symbol`만 허용, `max_candidates`는 양수.

### 5.2 선언형 로더 (`strategy_def/loader.py`)

- `load_strategy_definition(path: Path) -> StrategyDefinition`
- `strategy_definition_from_dict(payload: Mapping[str, Any]) -> StrategyDefinition`
- JSON만 사용(PyYAML 의존성 추가 없음).
- 알 수 없는 키는 fail-closed 오류로 거부해 오타/설정 누락을 조용히 무시하지 않는다.
- `to_dict()`로 직렬화 가능하며, 로드 결과는 fingerprint(JSON 정렬 SHA-256)로 기록 가능하다.

예시 설정: `trading_engine/configs/strategies/cci9_pullback_cci9_dynamic.json`

```json
{
  "strategy_id": "cci9_pullback_cci9_dynamic",
  "version": "1.0.0",
  "strategy_kind": "cci9_pullback",
  "universe": {
    "market": "KRX",
    "mode": "cci9_pullback",
    "symbols": [],
    "min_price": 1000.0,
    "min_adtv20": 2000000000.0,
    "participation_cap": 0.005,
    "min_history_bars": 120,
    "exclude_etf": true,
    "exclude_preferred": true,
    "exclude_managed": true
  },
  "ranking": {
    "rules": [
      {"feature": "cci_9_prev", "ascending": true},
      {"feature": "symbol", "ascending": true}
    ],
    "max_candidates": null
  },
  "parameters": {
    "cci_entry": -100.0,
    "volume_ratio_min": 1.0,
    "atr_stop_mult": 2.0,
    "cci_exit": 100.0,
    "time_stop_bars": 20
  }
}
```

### 5.3 `Cci9PullbackUniverseSelector` (`strategy/universe_selector.py`)

프로토콜/클래스:

```python
class UniverseSelector(Protocol):
    def select(self, ts: datetime) -> list[str]: ...

class Cci9PullbackUniverseSelector:
    def __init__(
        self,
        definition: UniverseDefinition,
        *,
        prices: Mapping[str, pd.DataFrame],
        metadata: Mapping[str, InstrumentMetadata],
    ) -> None: ...
```

선정 기준(모두 `ts` 이하 데이터만 사용):

1. **CCI9 눌림목 유니버스**: `CCI9[prev_bar] <= -100.0`인 종목만 통과한다. 여기서 `prev_bar`는 `ts` 직전 거래일이며, `CCI9`는 기존 `FeatureEngine`의 Lambert CCI(9)와 동일 정의(`_cci(df, 9)`)를 사용한다. 결측/NaN은 제외(fail-closed).
2. **매수 시점과의 관계**: 당일 `ts`에 `Cci9PullbackCandidate`가 `CCI9[ts] > -100` A2 상향 재돌파 + `volume_ratio_20 >= 1.0`을 확인하면 매수 후보가 된다. 즉 유니버스는 전일 CCI9 과매도 종목, 매수 시점은 당일 CCI9 A2로 **둘 다 CCI9만 사용**한다.
3. **실행 hygiene(알파 필터 아님)**: KRX 보통주만(`exclude_etf`/`exclude_preferred`/`exclude_managed`), 거래정지·당일 봉 없음·OHLC `<=0` 제외, `min_history_bars` 이상, `min_price <= close <= max_price`(설정 시), `ADTV20 >= min_adtv20`(설정 시, 결측 제외).
4. `participation_cap`은 주문 수량 계산 단계에서 `ADTV20[ts] * participation_cap` 상한으로 전달한다.
5. `select(ts)`는 랭킹 전 eligible symbols를 반환하고, 정렬은 `CandidateRanker`가 담당한다. 미래 봉을 참조하지 않는다.

### 5.4 `CandidateRanker` (`strategy/candidate_ranker.py`)

- 입력: `RankingDefinition`, 후보별 feature dict(`cci_9_prev`, `cci_9`, `symbol` 등).
- 규칙을 순서대로 적용하는 **lexicographic 정렬**:
  1. `cci_9_prev` 오름차순(더 깊은 과매도 우선)
  2. `symbol` 오름차순(결정적 tie-break)
- CCI9 모드에서 허용되는 랭킹 feature는 `cci_9_prev`, `cci_9`, `symbol`로 제한한다(거래량·가치·수급 등 비-CCI9 랭킹 금지).
- feature가 `None`/NaN이면 해당 후보는 fail-closed로 제외한다(임의 0 대체 금지).
- `max_candidates`가 있으면 상위 N개만 반환한다.
- CCI9 신호 자체(`Cci9PullbackCandidate`)는 변경하지 않고, 후보 필터 이후 **슬롯 경쟁 시 우선순위**에만 사용한다.

### 5.5 `BacktestEngine` 선택적 유니버스 콜백

`BacktestEngine.run`에 선택적 인자를 추가한다.

```python
def run(
    self,
    timeline: list[datetime],
    get_bar: Callable[[str, datetime], ExecutionBar],
    get_signal: Callable[[str, datetime], Any] | None = None,
    get_regime: Callable[[datetime], RegimeGate | None] | None = None,
    get_universe: Callable[[datetime], Sequence[str]] | None = None,
) -> BacktestResult:
```

- `get_universe is None`이면 기존처럼 `self._config.symbols`를 순회한다(기존 Baseline·기존 테스트 100% 동일).
- `get_universe`가 있으면 `for symbol in get_universe(ts):` 순서로 평가한다. 반환 순서가 곧 슬롯 우선순위다.
- `slot_mode`의 `max_positions`·`pending_buy_symbols`·`RiskManager` 검사는 그대로 유지한다.
- `get_universe`가 빈 목록을 반환하면 신규 진입 없음. 보유 포지션의 청산(`SELL`)은 기존처럼 `get_signal`을 통해 평가되어야 하므로, 러너는 **보유 종목을 유니버스 목록에 항상 포함**해야 한다.

### 5.6 러너 연결

- `scripts/run_cci9_kospi_backtest.py`에 `--strategy-def PATH` 옵션 추가.
  - 미지정: 기존 5종목·`create_cci9_pullback()` 동작 그대로.
  - 지정: `load_strategy_definition` → `strategy_kind`에 따라 전략 생성(`cci9_pullback`은 파라미터 주입, `baseline`은 `create_baseline()`).
  - `mode="cci9_pullback"`이면 `Cci9PullbackUniverseSelector`로 일별 eligible set을 만들고, 후보 feature를 `CandidateRanker`로 정렬해 `get_universe(ts)`로 전달한다.
  - 보유 포지션 종목은 유니버스 필터와 무관하게 목록에 포함해 청산 기회를 보장한다.
- 데이터 소스:
  - 기존 `trading_engine/data/processed/*.csv` 5종목은 Baseline/회귀용으로 보존.
  - CCI9 동적 유니버스 검증은 루트 IS 캐시(`data/shared_cache/krx_stocks_v3`)를 읽는 어댑터를 사용하고 OOS(`2024+`)는 fail-closed로 차단한다.
  - 보통주/ETF/우선주/관리종목 구분은 `InstrumentMetadata`로 주입하며, IS 캐시에서는 `is_krx_common_stock_code` 규칙(6자리 숫자·끝자리 `0`·ETF 블록리스트 제외)을 사용한다.
  - 실전/페이퍼 데이터 공급자는 후속 단계에서 KIS/DB 어댑터로 교체 가능하도록 `UniverseDataProvider` 프로토콜을 둔다.

### 5.7 리스크·사이징

- 1차에서는 기존 `RiskManager`의 슬롯 설정을 그대로 사용한다: `slot_count=5`(각 20%), `max_positions=5`, `max_total_invested_pct=1.0`, `min_cash_pct=0.0`.
- `participation_cap`은 `UniverseDefinition`에서 읽어 주문 수량 상한에 적용한다(1차에서는 슬롯 예산과 `ADTV20 * participation_cap` 중 작은 값).
- ATR/변동성 기반 사이징은 이번 변경 범위에서 제외하고 후속 가설로 분리한다.

## 6. 검증 계획

### 기존 테스트·리포트 동결
- `trading_engine/tests`의 기존 테스트 파일은 **수정·삭제하지 않는다.**
- `trading_engine/reports/cci9_slots_is_20261218.json` 및 기존 CCI9 5종목 IS 리포트/문서는 **덮어쓰지 않는다.**
- 새 테스트는 예: `trading_engine/tests/test_cci9_declarative_selection.py`처럼 **추가 파일**로만 작성한다.
- 새 동적 유니버스 검증 리포트는 새 경로(예: `trading_engine/reports/cci9_cci9_dynamic_is_YYYYMMDD.json`)에 기록한다.

### 단위 테스트(신규 추가만)
- 스키마 기본값 호환: 기존 `UniverseDefinition(market="KRX", symbols=[...])`, `StrategyDefinition(strategy_id=...)` 생성 결과 동일.
- JSON 로더: 정상 로드, 알 수 없는 키 거부, 잘못된 `mode`/feature/수치 검증 오류.
- `Cci9PullbackUniverseSelector`: 전일 `CCI9 <= -100`만 통과, ETF/우선주/관리종목/거래정지/예열 부족/가격·ADTV 필터, 결측 fail-closed, 미래 데이터 비참조.
- `CandidateRanker`: `cci_9_prev` asc → `symbol` asc, 결측 제외, `max_candidates`, 결정성.
- `BacktestEngine`: `get_universe=None` 기존 동작 회귀, 콜백 순서대로 슬롯 배정, 보유 종목 청산 유지.
- Baseline 회귀: 기존 `trading_engine/tests` 전체를 수정 없이 통과, `create_baseline()`·`Cci9PullbackCandidate` 0줄 변경 확인.

### 통합 검증
- IS: 기존 CCI9 스펙과 동일하게 `2020-01-01 ~ 2023-12-31`에서 Baseline(5종목)과 CCI9 CCI9 동적 유니버스(전략 정의 JSON)를 비교한다.
- OOS `2024+`는 Stage 1 통과·운영자 승인 전까지 `--allow-oos` 없이 fail-closed로 차단한다.
- 판정 기준은 `2026-12-18-trading-engine-cci9-pullback.md` §13.5를 따른다: OOS Net Return·Expectancy 개선, MDD 악화 `<20%`, 단일 종목 집중·거래 수 급감 시 FAIL.
- **중요**: 기존 CCI9 pullback은 5종목 IS에서 FAIL(`Net -12.92%`, `Sharpe -0.67`, 슬롯 1)이므로, 동적 유니버스 변경은 단순 기능 추가가 아니라 **새 가설 재검증**이다. 통과 전에는 Baseline을 교체하지 않는다.

## 7. 작업 순서(승인 후)

1. 설계 문서 승인 및 `writing-plans`로 구현 계획 작성
2. `strategy_def/schemas.py` 확장 + JSON 로더 + 단위 테스트(신규 파일)
3. `Cci9PullbackUniverseSelector`·`CandidateRanker` 구현 + 단위 테스트(신규 파일)
4. `BacktestEngine` 선택적 `get_universe` 콜백 + 회귀 테스트(신규 파일; 기존 테스트 무수정)
5. CCI9 러너 `--strategy-def` 연결 + 예시 설정 + 새 IS 비교 리포트
6. `DEVLOG.md`·관련 문서 갱신, `ruff`·`mypy`·`pytest` 전체 검증

## 8. 미해결/후속 결정

- 동적 유니버스의 `min_adtv20`(20억)과 `min_price`(1,000원)는 초기값이며, IS 결과를 보고 사후 튜닝하지 않는다.
- 실전/페이퍼 데이터 어댑터(KIS/DB)는 이번 범위 밖이며, IS 캐시 검증 후 별도 승인으로 진행한다.
- `max_candidates`·ATR 사이징·업종 중립 랭킹은 후속 가설로 분리한다.
