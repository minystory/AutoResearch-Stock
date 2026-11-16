# Allocator 게이트·사이징 정정 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 레드팀 RT-01/RT-05(게이트)와 RT-02(사이징)를 고치고 allocator를 재판정한다.

**Architecture:** 게이트는 활성/적격 폴드 기준의 비례 거래량 조건과 `measured_failures`/`not_tested` 분리를 갖는다. 엔진 allocator 경로는 `slots_per_leg` 기반 고정 슬롯 사이징과 일자 시작 현금 가드를 쓴다. 러너가 폴드별 활성일·OOS일을 기록하고, 재실행 리포트가 v1/v2를 비교한다.

**Tech Stack:** Python 3.13+, pandas, pytest.

**Spec:** `docs/superpowers/specs/2026-11-16-allocator-gate-sizing-fix.md`

## Global Constraints

- `from __future__ import annotations` 사용. `type: ignore`, `as any`, 빈 `except` 금지.
- S-003 v1.0 임계값(r20>0, r5<=-5, D20, -7%)과 고정 10주는 변경하지 않는다.
- AVWAP은 ADR-033 상태 유지(활성 후보·정책에 넣지 않는다).
- 신규 외부 의존성 금지. 표준 라이브러리와 기존 pandas/pytest만 쓴다.
- `.env` 값, 키, 계좌번호를 코드·로그·테스트·문서에 출력하지 않는다.
- 새 코드의 주석·docstring은 한국어(P0-7). 식별자는 영어.
- 커밋은 사용자 승인 후에만, Task 단위 1건.
- 게이트 임계값·슬롯 수는 결과 확인 전에 고정한다(사후 튜닝 금지).
- `allocator is None`인 레거시 경로의 동작을 바꾸지 않는다.

## Review Focus

1. **목표 노출 도달**: 0.40 목표·2슬롯에서 실제로 2포지션(각 ~0.20)이 들어가는가.
2. **현금 시간순**: 같은 날 두·세 번째 매수가 일자 시작 현금과 누적 지출로 제한되는가.
3. **비활성 폴드**: 0노출(BEARISH) 폴드가 거래량·양수 비율·평균 샤프에서 제외되는가.
4. **절단 폴드**: OOS 45거래일 미만 폴드가 게이트 지표에서 빠지고 적격 폴드 수가 8 미만이면 실패하는가.
5. **활성일 산정**: 워밍업 스캔을 써서 창 시작 콜드 스타트 RANGE가 활성일로 오집계되지 않는가.

---

### Task 1: 게이트 계약(활성/적격 폴드·분리된 실패)

**Files:**
- Modify: `src/research/allocator_validation.py`
- Test: `tests/test_allocator_validation.py`

**Interfaces:**
- Produces:
  - `GateInput(active_oos_sharpe, all_oos_sharpe, eligible_folds, active_folds, positive_active_folds, trades_shortfall_folds, max_mdd, long_history_ok, new_oos_ok)`
  - `GateReport(passed, failures, measured_failures, not_tested)`
  - `build_gate_input(fold_sharpes, fold_trades, fold_mdd_pcts, fold_active_days, fold_oos_days, long_history_ok, new_oos_ok) -> GateInput`
  - `evaluate_gate(inp: GateInput) -> GateReport`
  - `MIN_ELIGIBLE_OOS_DAYS = 45`, `MIN_ACTIVE_DAYS = 5`, `MIN_ACTIVE_FOLDS = 4`, `TRADES_PER_ACTIVE_DAY = 6`, `MIN_FOLDS = 8`, `MIN_OOS_SHARPE = 0.5`, `MAX_MDD = 0.25`
- Consumes: 없음.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_allocator_validation.py`에 추가:

```python
def _passing() -> GateInput:
    return GateInput(
        active_oos_sharpe=0.6,
        all_oos_sharpe=0.5,
        eligible_folds=10,
        active_folds=8,
        positive_active_folds=5,
        trades_shortfall_folds=0,
        max_mdd=0.20,
        long_history_ok=True,
        new_oos_ok=True,
    )


def test_inactive_folds_are_excluded_from_sharpe_and_positive_ratio() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.0, 0.0, 0.6, 0.2],
        fold_trades=[0, 0, 12, 12],
        fold_mdd_pcts=[0.0, 0.0, 5.0, 4.0],
        fold_active_days=[0, 2, 60, 60],
        fold_oos_days=[60, 60, 60, 60],
        long_history_ok=True,
        new_oos_ok=True,
    )
    assert inp.active_folds == 2
    assert inp.active_oos_sharpe == pytest.approx(0.4)
    assert inp.all_oos_sharpe == pytest.approx(0.2)
    assert inp.positive_active_folds == 2


def test_short_active_fold_uses_proportional_trade_requirement() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.1],
        fold_trades=[2],
        fold_mdd_pcts=[1.0],
        fold_active_days=[11],
        fold_oos_days=[60],
        long_history_ok=True,
        new_oos_ok=True,
    )
    assert inp.trades_shortfall_folds == 0  # max(2, ceil(11/6)) == 2


def test_truncated_fold_is_ineligible() -> None:
    inp = build_gate_input(
        fold_sharpes=[0.1, 9.9],
        fold_trades=[12, 12],
        fold_mdd_pcts=[1.0, 1.0],
        fold_active_days=[60, 29],
        fold_oos_days=[60, 29],
        long_history_ok=True,
        new_oos_ok=True,
    )
    assert inp.eligible_folds == 1
    assert inp.all_oos_sharpe == pytest.approx(0.1)


def test_gate_separates_not_tested_from_measured_failures() -> None:
    inp = replace(_passing(), long_history_ok=False, new_oos_ok=False)
    report = evaluate_gate(inp)
    assert report.passed is False
    assert report.measured_failures == ()
    assert report.not_tested == ("long_history_missing", "new_oos_missing")
    assert report.failures == ("long_history_missing", "new_oos_missing")
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_allocator_validation.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL. `GateInput` 필드·`build_gate_input` 인자 불일치.

- [ ] **Step 3: 구현**

`src/research/allocator_validation.py`:

```python
@dataclass(frozen=True, slots=True)
class GateInput:
    active_oos_sharpe: float
    all_oos_sharpe: float
    eligible_folds: int
    active_folds: int
    positive_active_folds: int
    trades_shortfall_folds: int
    max_mdd: float
    long_history_ok: bool
    new_oos_ok: bool


@dataclass(frozen=True, slots=True)
class GateReport:
    passed: bool
    failures: tuple[str, ...]
    measured_failures: tuple[str, ...]
    not_tested: tuple[str, ...]
```

`build_gate_input`:
- 5개 시퀀스 길이 일치·비어 있지 않음 검증.
- 각 폴드 `eligible = oos_days >= 45`, `active = eligible and active_days >= 5`.
- `required = max(2, ceil(active_days / 6))`, `trades < required`면 shortfall.
- `active_oos_sharpe = mean(sharpes[active])` (없으면 0.0), `all_oos_sharpe = mean(sharpes[eligible])` (없으면 0.0).
- `max_mdd = max(abs(mdd) for all folds) / 100`.
- 검증: 음수/비정수/비유한/`active_days > oos_days`는 `ValueError`.

`evaluate_gate` 판정 순서(라벨 고정):
`eligible_folds<8`, `active_folds<4`, `active_oos_sharpe<0.5`,
`positive_active_folds<5/8`, `active_fold_trades_short`, `max_mdd>0.25`.
미검증: `long_history_missing`, `new_oos_missing`.
`failures = measured + not_tested`.

`build_manifest`도 함께 수정한다: `gate_failures`는 유지하고
`measured_failures`, `not_tested`, `active_oos_sharpe`, `all_oos_sharpe`를 추가한다.
`thresholds`에는 `min_eligible_oos_days`, `min_active_days`, `min_active_folds`,
`trades_per_active_day`를 추가한다.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/test_allocator_validation.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/research/allocator_validation.py tests/test_allocator_validation.py
git commit -m "feat: gate allocator on active folds with measured/not-tested split"
```

---

### Task 2: 활성일 계산 헬퍼

**Files:**
- Modify: `src/research/allocator_validation.py`
- Test: `tests/test_allocator_validation.py`

**Interfaces:**
- Produces: `count_active_days(market: pd.DataFrame, policy: AllocationPolicy, dates: Sequence[date], machine: RegimeStateMachine | None = None) -> int`
- Consumes: `src.regime.state_machine.scan_regimes`, `AllocationPolicy.target`.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_count_active_days_uses_warmup_and_policy() -> None:
    closes = [100.0] * 70 + [100.0 * (1.02**i) for i in range(1, 31)]
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    market = pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1000},
        index=idx,
    )
    window = list(idx.date)[-10:]
    machine = RegimeStateMachine(
        ma_window=5, buffer=0.02, confirm=2, min_stay=1, strong_threshold=0.0
    )
    assert count_active_days(market, FixedAllocationPolicy(), window, machine) == 10
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_allocator_validation.py::test_count_active_days_uses_warmup_and_policy -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL, `NameError`/`ImportError`.

- [ ] **Step 3: 구현**

`scan_regimes(market, dates, machine)`로 상태를 얻고,
`policy.target(state.phase).exposure > 0`인 날짜 수를 반환한다.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/test_allocator_validation.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/research/allocator_validation.py tests/test_allocator_validation.py
git commit -m "feat: count allocator-active days with regime warm-up"
```

---

### Task 3: 슬롯 사이징·현금 가드

**Files:**
- Modify: `src/portfolio/allocation.py`
- Modify: `src/backtest/engine.py`
- Test: `tests/test_allocation_policy.py`, `tests/test_allocator_engine.py`

**Interfaces:**
- Produces:
  - `AllocatorConfig.slots_per_leg: int = 2` (1 미만이면 `ValueError`)
  - `allocator_quantity(leg_weight: float, equity: float, price: int, slots_per_leg: int) -> int`
- Consumes: 기존 `AllocatorConfig`, `alloc_target`, `equity[-1]`, `cash_at_open`, `intraday_buy_value`.

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_allocation_policy.py`:

```python
def test_slots_per_leg_must_be_positive() -> None:
    with pytest.raises(ValueError):
        AllocatorConfig(
            market=_market(), policy=FixedAllocationPolicy(),
            machine=RegimeStateMachine(), risk_factory=PortfolioRiskManager,
            slots_per_leg=0,
        )
```

`tests/test_allocator_engine.py`:

```python
def _hold_exits(monkeypatch) -> None:
    """km 청산을 HOLD로 고정해 보유 포지션이 유지되게 한다."""
    holding = {name: (lambda *_: "HOLD") for name in engine._KM_EXIT}  # noqa: SLF001
    monkeypatch.setattr(engine, "_KM_EXIT", holding)


def test_allocator_quantity_splits_leg_into_slots() -> None:
    assert allocator_quantity(0.40, 10_000_000.0, 10_000, 2) == 200
    assert allocator_quantity(0.40, 10_000_000.0, 10_000, 1) == 400


def test_slot_sizing_fits_two_positions_per_leg(monkeypatch) -> None:
    _hold_exits(monkeypatch)
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.40, {"growth": 0.40})),
        _ReduceLate,
        closes,
        codes=("005930", "000660"),
        slots_per_leg=2,
    )
    # 2슬롯 × 0.20 = 0.40 목표를 2포지션으로 채운다(1슬롯이면 1포지션).
    assert out.summary.total_trades == 2


def test_slot_sizing_one_slot_keeps_single_position(monkeypatch) -> None:
    _hold_exits(monkeypatch)
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.40, {"growth": 0.40})),
        _ReduceLate,
        closes,
        codes=("005930", "000660"),
        slots_per_leg=1,
    )
    assert out.summary.total_trades == 1


def test_cash_guard_blocks_second_buy_with_day_start_cash(monkeypatch) -> None:
    _hold_exits(monkeypatch)
    closes = [100.0] * 70 + [105.0] * 20
    out = _run(
        monkeypatch,
        # leg 2.0은 의도적으로 목표(1.0)보다 크게 두어 leg 상한이 아니라
        # 현금 가드만이 두 번째 매수를 막게 한다.
        _Policy(AllocationTarget(1.0, {"growth": 2.0})),
        _ReduceLate,
        closes,
        codes=("005930", "000660"),
        capital=1_000_000,
        slots_per_leg=2,
    )
    assert out.summary.total_trades == 1
```

`_run` 시그니처를 다음으로 확장한다:
`_run(monkeypatch, policy, risk_factory, closes, codes=("005930",), capital=10_000_000, slots_per_leg=2)`
— `run_backtest(..., capital=capital)`와 `AllocatorConfig(..., slots_per_leg=slots_per_leg)`에 전달한다.
`_ReduceLate`는 함수 내부 클래스가 아니라 **모듈 수준**으로 옮겨 위 세 테스트가 공유한다.

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_allocation_policy.py tests/test_allocator_engine.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL. `slots_per_leg` 미지원.

- [ ] **Step 3: 구현**

`src/portfolio/allocation.py`:

```python
@dataclass(frozen=True, slots=True)
class AllocatorConfig:
    market: pd.DataFrame
    policy: AllocationPolicy
    machine: RegimeStateMachine
    risk_factory: Callable[[], "PortfolioRiskManager"]
    slots_per_leg: int = 2

    def __post_init__(self) -> None:
        if self.slots_per_leg < 1:
            raise ValueError("slots_per_leg must be >= 1")
```

`src/backtest/engine.py`:

```python
def allocator_quantity(leg_weight: float, equity: float, price: int, slots_per_leg: int) -> int:
    """목표 leg 비중을 슬롯 수로 나눈 주문 수량."""
    return int((leg_weight * equity / slots_per_leg) // price)
```

- 일자 루프 시작, 청산 처리 이전에 `cash_at_open = _cash` 저장.
- allocator 수량: `qty = allocator_quantity(alloc_target.legs[km_strategy], equity[-1], buy_price, allocator.slots_per_leg)`.
- `qty <= 0`이면 `continue`.
- 현금 가드: `if allocator is not None and buy_price * qty > cash_at_open - intraday_buy_value: continue`.
- 기존 후보 포함 노출 검사·leg 상한·누적은 그대로.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/test_allocation_policy.py tests/test_allocator_engine.py tests/test_backtest_engine.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/portfolio/allocation.py src/backtest/engine.py tests/test_allocation_policy.py tests/test_allocator_engine.py
git commit -m "feat: size allocator orders in fixed exposure slots"
```

---

### Task 4: 러너 폴드 메타데이터·게이트 CLI

**Files:**
- Modify: `scripts/compare_kmomentum_s003.py`
- Create: `scripts/apply_allocator_gate.py`
- Test: `tests/test_allocator_validation.py` (헬퍼 단위)

**Interfaces:**
- Consumes: `count_active_days`, `build_gate_input`, `evaluate_gate`, `build_manifest`.
- Produces: fold row `active_days`, `oos_days`; JSON `gate` 키.

- [ ] **Step 1: 러너 수정**

`main`의 WFO 폴드 루프에서:

```python
fold_days = sorted(fold_uni_oos)
active_days = count_active_days(
    allocator_cfg.market, allocator_cfg.policy, fold_days, allocator_cfg.machine
)
```

fold row에 `"active_days": active_days`, `"oos_days": len(fold_days)` 추가.
config에 `"slots_per_leg": allocator_cfg.slots_per_leg if allocator_cfg else 0` 추가.

- [ ] **Step 2: 게이트 CLI 작성**

`scripts/apply_allocator_gate.py`:

```python
"""검증 JSON의 WFO 폴드에서 게이트를 계산해 기록한다."""
# argparse: --json-path, --slots-per-leg, --long-history-ok, --new-oos-ok
payload = json.loads(Path(args.json_path).read_text(encoding="utf-8"))
folds = next(r for r in payload["wfo"] if r["strategy"] == "allocator")["fold_detail"]
gate_input = build_gate_input(
    fold_sharpes=[f["oos_sharpe"] for f in folds],
    fold_trades=[f["oos_trades"] for f in folds],
    fold_mdd_pcts=[f["oos_mdd_pct"] for f in folds],
    fold_active_days=[f["active_days"] for f in folds],
    fold_oos_days=[f["oos_days"] for f in folds],
    long_history_ok=args.long_history_ok,
    new_oos_ok=args.new_oos_ok,
)
report = evaluate_gate(gate_input)
manifest = build_manifest(report, {...})
payload["gate"] = manifest
Path(args.json_path).write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
```

- [ ] **Step 3: 문법·도움말 확인**

Run: `python scripts/compare_kmomentum_s003.py --help` 및 `python scripts/apply_allocator_gate.py --help`
Expected: exit 0, 신규 옵션 표시.

- [ ] **Step 4: 커밋**

```bash
git add scripts/compare_kmomentum_s003.py scripts/apply_allocator_gate.py
git commit -m "feat: record fold activity and add allocator gate CLI"
```

---

### Task 5: 재실행·리포트 v2

**Files:**
- Out: `docs/research/allocator-validation-20261116.md`
- Out: `docs/research/allocator-validation-20261116.json`
- Modify: `DEVLOG.md`

**Interfaces:**
- Consumes: Task 1~4.

- [ ] **Step 1: 200종목 재실행**

```bash
PYTHONPATH=. python scripts/compare_kmomentum_s003.py \
  --data <kospi_ohlcv> --tickers <kospi200_proxy.json> \
  --market-file <etf/102110.pkl> --strategies allocator \
  --out docs/research/allocator-validation-20261116.md \
  --json-out docs/research/allocator-validation-20261116.json
```

- [ ] **Step 2: 게이트 판정**

```bash
PYTHONPATH=. python scripts/apply_allocator_gate.py \
  --json-path docs/research/allocator-validation-20261116.json \
  --long-history-ok false --new-oos-ok false
```

- [ ] **Step 3: 리포트 작성**

다음을 포함한다:
- v1(`781632a`) vs v2 비교: OOS 순수익·Sharpe·거래, WFO 활성/전체 평균, 양수 폴드, 게이트.
- `measured_failures` / `not_tested` 분리 표기.
- RT-01~RT-06 처리 상태.
- 한계: 생존편향, 신규 OOS·장기 부재, 고정 비중(변동성 파리티 아님), 90일 창 노이즈.

- [ ] **Step 4: DEVLOG 기록**

`DEVLOG.md` 상단에 2026-11-16 항목을 추가한다(게이트·사이징 정정, v2 수치, 판정).

- [ ] **Step 5: 커밋**

```bash
git add docs/research/allocator-validation-20261116.md \
  docs/research/allocator-validation-20261116.json DEVLOG.md
git commit -m "docs: revalidate the allocator with active-fold gate and slot sizing"
```

---

## Self-Review

- 스펙 §3(게이트) → Task 1·2·4. §4(사이징) → Task 3. §5(러너·리포트) → Task 4·5.
  §6(테스트) → 각 Task. §7(재실행) → Task 5. §8(스펙 개정) → 문서만, 코드 없음.
- 타입 일관성: `GateInput` 필드명이 Task 1·4·5에서 동일. `slots_per_leg`가 Task 3·4·5에서 동일.
- Review Focus 5개 각각에 테스트가 배정됨(비활성·절단·활성일·슬롯·현금).
- 커밋은 Task별 1건, 사용자 승인 후.
