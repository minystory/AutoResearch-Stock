# Allocator 자본 가동률·국면/유니버스 한계 개선 (v4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Allocator의 낮은 자본 가동률(`capital_exposure_pct`), 90일 WFO 소표본 실패, 현재 시총 프록시 생존편향 및 2015~2020 장기 주식 데이터 부재를 해결하는 v4 배분·검증·데이터 파이프라인을 구축하고 사전 등록 기준으로 재판정한다.

**Architecture:** 기존 `FixedAllocationPolicy`와 v3 검증 결과는 그대로 보존하면서, (1) 백테스트 엔진에 다중 leg 폴백·고가주 탈락 계측·v4 정책(`PolicyV4PureEquity` / `PolicyV4CoreOverlay`)·안전 DD 복귀 옵션을 추가하고, (2) WFO 180일 창·잔여 알파 분해(`attribution.py`)·게이트 강제 실행을 연결하며, (3) Point-in-Time(PIT) 유니버스와 2015~2020 장기 캐시로 IS 선별 후 OOS 단 1회 동결 검증을 수행한다.

**Tech Stack:** Python 3.13+ (`.venv\Scripts\python.exe`), pandas, numpy, pykrx, pytest, ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-11-26-allocator-utilization-universe-design.md`

## Global Constraints

- `from __future__ import annotations` 필수. `type: ignore`, `as any`, 빈 `except` 금지 (P0-1, P0-2).
- S-003(`trading_engine/scripts/paper_trade.py`, `position_tracker.py`) 임계값·고정 10주는 0줄 변경(FROZEN).
- AVWAP Pullback은 `ADR-033` 보류 상태 유지(v4 정책·매핑에 포함 금지).
- 코드 주석·docstring은 한국어(P0-7), 식별자는 영문 유지.
- 심볼/함수 수정 전 `gitnexus_impact` 실행(P0-8), 커밋 전 `gitnexus_detect_changes()` 실행.
- OOS(`2024-01-01` 이후) 수치를 보고 v4 정책/파라미터를 사후 수정하지 않는다(Phase 2에서 IS+장기 구간만으로 1개 정책 동결 후 Phase 3에서 OOS 단 1회 실행).
- `ExecutorMode.PAPER_ONLY` 유지(`resolve_execution_mode` 변경 금지).
- `.env` 값, 인증키, 계좌번호를 코드·로그·문서에 노출하지 않는다(P0-3, P0-A).
- 테스트 실행: `.venv\Scripts\python.exe -m pytest <path> -q --no-cov -p no:cacheprovider -o addopts=""`

## Review Focus

- 모든 활성 leg 슬롯이 가득 찬 상태에서 `chosen`이 첫 leg에 묶여 과매수되거나 무한 루프에 빠지는가 → 모두 만석이면 `None` 반환 후 건너뛰기를 기대한다. Task 2 `test_multileg_stops_when_all_active_legs_full`로 고정.
- `CoreOverlay` 모드에서 `BEARISH` 전이 또는 `PORTFOLIO_STOP` 발동 시 오버레이 ETF가 청산되지 않고 남는가 → 당일 종가 전량 청산과 비용 원장 반영을 기대한다. Task 4 `test_core_overlay_liquidates_etf_on_bearish_and_portfolio_stop`로 고정.
- PIT 유니버스 리밸런스 시점에 상위 200에서 탈락한 기존 보유 종목이 강제 청산되거나 영구 고아 포지션이 되는가 → 신규 진입만 차단하고 기존 보유분은 정상 청산 규칙으로 종료되기를 기대한다. Task 7 `test_pit_universe_exits_dropped_holding_via_normal_exit_rule`로 고정.
- 2015~2020 장기 캐시 역방향 확장 시 거래정지(0원봉)·빈 응답에서 `NaN`이나 크래시가 발생하는가 → 중복 제거·실패 목록 기록·정상 종목 보존을 기대한다. Task 8 `test_backward_cache_extension_handles_zero_bars_and_empty_fetch`로 고정.
- `compare_kmomentum_s003.py` 공식 모드에서 `wfo`가 비어 있거나 `gate` 키가 누락된 JSON이 저장되는가 → 공식 모드에서 `--wfo-step <= 0` 거부 및 `gate` 자동 부착을 기대한다. Task 6 `test_runner_attaches_gate_and_rejects_empty_wfo_in_official_mode`로 고정.

---

### Task 1: Phase 0 — 현행 2026-11-26 기준선 WFO 및 게이트 완결 실행

**Files:**
- Modify: `docs/research/allocator-validation-20261126.json` (WFO·`gate` 키 채움)
- Verify: `scripts/compare_kmomentum_s003.py` (워킹 트리 변경분 정합 확인)

**Interfaces:**
- Consumes: `scripts/compare_kmomentum_s003.py`, `scripts/apply_allocator_gate.py`, `data/shared_cache/kospi_ohlcv`
- Produces: `wfo` 및 `gate`가 완비된 `docs/research/allocator-validation-20261126.json` 기준선

- [ ] **Step 1: 현행 `compare_kmomentum_s003.py` 관련 테스트 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_capital_exposure.py tests/test_allocator_validation.py tests/test_gate_replay.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS (0 failed).

- [ ] **Step 2: 2026-11-26 기준선 JSON에 WFO 및 게이트 판정 완결 실행**

Run (유니버스 프록시 JSON 경로 `<kospi200_proxy_json>` 지정; 부재 시 `data/shared_cache/kospi_ohlcv` 종목으로 재구성 후 명시):
```powershell
$env:PYTHONPATH="."
.venv\Scripts\python.exe scripts/compare_kmomentum_s003.py `
  --data data/shared_cache/kospi_ohlcv `
  --tickers <kospi200_proxy_json> `
  --market-file data/shared_cache/kospi_ohlcv/102110.pkl `
  --strategies allocator `
  --oos-end 2026-11-16 `
  --wfo-only `
  --out $env:TEMP\allocator-20261126-baseline.md `
  --json-out docs/research/allocator-validation-20261126.json
.venv\Scripts\python.exe scripts/apply_allocator_gate.py `
  --json-path docs/research/allocator-validation-20261126.json
```
Expected: `docs/research/allocator-validation-20261126.json`에 `"wfo"` (19폴드)와 `"gate"` 키가 생성되고 기준선 판정 출력.

- [ ] **Step 3: 기준선 변경분 커밋 여부 정리**

```bash
git status -s
```
Expected: `scripts/compare_kmomentum_s003.py`와 `docs/research/allocator-validation-20261126.json` 정합 확인 후 사용자 승인 시 기준선 커밋.

---

### Task 2: Track 1-A & 1-C — 엔진 다중 leg 폴백 매칭 및 고가주 탈락 계측

**Files:**
- Modify: `src/backtest/summary.py:61-69` (`BacktestOutput.diagnostics`)
- Modify: `src/backtest/engine.py:606-632,730-740,896`
- Test: `tests/test_allocator_engine.py`

**Interfaces:**
- Consumes: `AllocatorConfig`, `positions`, `allocator_quantity`
- Produces:
  - `BacktestOutput.diagnostics: dict[str, int]` (`price_exceeds_slot_skips`, `all_legs_full_skips`)
  - `engine.py` 내 leg 슬롯 여유 기반 폴백 매칭

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_allocator_engine.py`에 아래 3개 테스트를 추가한다:
```python
def test_multileg_falls_back_to_second_active_leg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    # growth는 모든 종목에 BUY지만 1슬롯 제한이 먼저 참.
    # 000660은 vcp도 BUY이므로 vcp 슬롯으로 폴백 진입해야 한다.
    calls: dict[str, set[str]] = {"growth": {"005930", "000660"}, "vcp": {"000660"}}
    monkeypatch.setattr(
        engine,
        "kmomentum_dispatch",
        lambda df, strat: "BUY" if str(df.attrs.get("code", "")) in calls.get(strat, set()) else "HOLD",
    )
    prices = _prices(("005930", "000660"))
    for code, frame in prices.items():
        frame.attrs["code"] = code
    universe = {d.date(): ["005930", "000660"] for d in prices["005930"].index}
    config = AllocatorConfig(
        market=_market([100.0] * 90),
        policy=_Policy(AllocationTarget(0.80, {"growth": 0.40, "vcp": 0.40})),
        machine=RegimeStateMachine(ma_window=5, buffer=0.02, confirm=2, min_stay=1, strong_threshold=0.0),
        risk_factory=_EnterAlways,
        slots_per_leg=1,
    )
    out = run_backtest(prices, universe, strategy="allocator", use_kmomentum=True, allocator=config)
    assert {t.code for t in out.trades} == {"005930", "000660"}


def test_multileg_stops_when_all_active_legs_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.80, {"growth": 0.40, "vcp": 0.40})),
        _EnterAlways,
        [100.0] * 90,
        codes=("005930", "000660", "035420"),
        slots_per_leg=1,
    )
    assert out.summary.total_trades == TWO_TRADES
    assert out.diagnostics.get("all_legs_full_skips", 0) > 0


def test_price_exceeds_slot_recorded_in_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_exits(monkeypatch)
    high_prices = _prices(("005930",))
    for col in ("open", "high", "low", "close"):
        high_prices["005930"][col] = 5_000_000.0
    out = _run(
        monkeypatch,
        _Policy(AllocationTarget(0.40, {"vcp": 0.40})),
        _EnterAlways,
        [100.0] * 90,
        codes=("005930",),
        capital=10_000_000,
        slots_per_leg=2,
        prices=high_prices,
    )
    assert out.summary.total_trades == 0
    assert out.diagnostics.get("price_exceeds_slot_skips", 0) > 0
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_allocator_engine.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`000660` 폴백 미진입 및 `BacktestOutput.diagnostics` 미정의).

- [ ] **Step 3: 영향도 분석 후 다중 leg 폴백 및 진단 카운터 구현**

1. `gitnexus_impact`로 `run_backtest`, `BacktestOutput` 호출부 확인.
2. `src/backtest/summary.py`의 `BacktestOutput`에 `diagnostics: dict[str, int] = field(default_factory=dict)` 추가.
3. `src/backtest/engine.py`의 `strategy == "allocator"` 분기에서 각 `sub` 평가 전 `leg_open_count < allocator.slots_per_leg`를 먼저 확인해 만석 leg를 건너뛰고, 모든 활성 leg가 만석이면 `all_legs_full_skips += 1` 기록 후 `continue`. `qty <= 0` 발생 시 `price_exceeds_slot_skips += 1` 기록.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_allocator_engine.py tests/test_backtest_engine.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/backtest/summary.py src/backtest/engine.py tests/test_allocator_engine.py
git commit -m "feat(backtest): add multi-leg fallback and slot diagnostics for allocator"
```

---

### Task 3: Track 1-B (Option 1) & 1-D — `PolicyV4PureEquity` 및 안전 DD 복귀 경로

**Files:**
- Modify: `src/portfolio/allocation.py`
- Modify: `src/portfolio/risk.py`
- Test: `tests/test_allocation_policy.py`
- Test: `tests/test_portfolio_risk_manager.py`

**Interfaces:**
- Consumes: `RegimePhase`, `AllocationTarget`, `AllocationPolicy`, `RegimeState`, `RiskDecision`, `RiskAction`
- Produces:
  - `PolicyV4PureEquity` (`AllocationPolicy` 구현체: `BULLISH_STRONG` `0.80` `{"growth": 0.45, "vcp": 0.35}`, `BULLISH_WEAK` `0.50` `{"growth": 0.25, "vcp": 0.25}`, `TRANSITION` `0.30` `{"volume_momentum": 0.30}`, `RANGE` `0.40` `{"vcp": 0.40}`, `BEARISH` `0.00` `{}`)
  - `AllocatorConfig`: `overlay_ratio: float = 0.0`, `overlay_tax_exempt: bool = True` (유효성: `0.0 <= overlay_ratio <= 1.0`)
  - `PortfolioRiskManager(max_daily_loss_pct: float = 0.03, portfolio_dd_stop: float = 0.12, dd_recovery_cooldown_days: int | None = None)`
  - `PortfolioRiskManager.evaluate(self, state: RegimeState, equity: Sequence[float], *, recovery_ready: bool = False) -> RiskDecision`

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_allocation_policy.py`에 추가:
```python
def test_policy_v4_pure_equity_diversifies_bullish_weak_without_avwap() -> None:
    policy = PolicyV4PureEquity()
    weak = policy.target(RegimePhase.BULLISH_WEAK)
    strong = policy.target(RegimePhase.BULLISH_STRONG)
    assert strong.exposure == pytest.approx(0.80)
    assert strong.legs == {"growth": 0.45, "vcp": 0.35}
    assert weak.exposure == pytest.approx(0.50)
    assert weak.legs == {"growth": 0.25, "vcp": 0.25}
    for phase in RegimePhase:
        t = policy.target(phase)
        assert "avwap_pullback" not in t.legs
        assert sum(t.legs.values()) == pytest.approx(t.exposure)


def test_allocator_config_validates_overlay_ratio() -> None:
    with pytest.raises(ValueError):
        AllocatorConfig(
            market=_market(),
            policy=FixedAllocationPolicy(),
            machine=RegimeStateMachine(),
            risk_factory=PortfolioRiskManager,
            overlay_ratio=1.5,
        )
```

`tests/test_portfolio_risk_manager.py`에 추가:
```python
def test_dd_recovery_cooldown_unlatches_inside_bullish_when_ready() -> None:
    manager = PortfolioRiskManager(dd_recovery_cooldown_days=3)
    assert manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [1_000_000.0]).action is RiskAction.ENTER
    assert manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [1_000_000.0, 870_000.0]).action is RiskAction.REDUCE
    # 1, 2일차: 쿨다운 미달 → REDUCE 유지
    assert manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [870_000.0, 875_000.0], recovery_ready=True).action is RiskAction.REDUCE
    assert manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [875_000.0, 880_000.0], recovery_ready=True).action is RiskAction.REDUCE
    # 3일차 + recovery_ready=True → 래치 해제
    assert manager.evaluate(_state(RegimePhase.BULLISH_STRONG), [880_000.0, 885_000.0], recovery_ready=True).action is RiskAction.ENTER
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_allocation_policy.py tests/test_portfolio_risk_manager.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`PolicyV4PureEquity`, `overlay_ratio`, `dd_recovery_cooldown_days` 미정의).

- [ ] **Step 3: 영향도 분석 후 `PolicyV4PureEquity`, `AllocatorConfig`, `PortfolioRiskManager` 구현**

1. `gitnexus_impact`로 `AllocatorConfig`, `PortfolioRiskManager.evaluate` 호출부 확인.
2. `src/portfolio/allocation.py`: `PolicyV4PureEquity` 추가 및 `AllocatorConfig`에 `overlay_ratio: float = 0.0`, `overlay_tax_exempt: bool = True` 추가(`__post_init__` 범위 검증 포함). `FixedAllocationPolicy`는 1줄도 수정하지 않는다.
3. `src/portfolio/risk.py`: `dd_recovery_cooldown_days: int | None = None` 및 `_latch_bars` 카운터 추가. `dd_recovery_cooldown_days is not None`이고 `_dd_latched` 상태일 때 `state.phase in BULLISH` & `recovery_ready` & `_latch_bars >= dd_recovery_cooldown_days`이면 래치 해제.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_allocation_policy.py tests/test_portfolio_risk_manager.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/portfolio/allocation.py src/portfolio/risk.py tests/test_allocation_policy.py tests/test_portfolio_risk_manager.py
git commit -m "feat(portfolio): add PolicyV4PureEquity, overlay config, and DD cooldown recovery"
```

---

### Task 4: Track 1-B (Option 2) — 유휴 현금 지수 ETF 오버레이(`CoreOverlay`) 엔진 경로

**Files:**
- Modify: `src/backtest/engine.py`
- Create: `tests/test_allocator_overlay.py`

**Interfaces:**
- Consumes: `AllocatorConfig.overlay_ratio`, `AllocatorConfig.overlay_tax_exempt`, `AllocatorConfig.market`, `PortfolioRiskManager.evaluate(..., recovery_ready=...)`
- Produces: 유휴 익스포저 ETF(`allocator.market`) 매수/부분 환매/전량 청산 루프 (`overlay_ratio == 0.0`일 때 기존 동작 100% 불변)

- [ ] **Step 1: 실패 테스트 작성 (`tests/test_allocator_overlay.py`)**

```python
def test_core_overlay_deploys_idle_exposure_to_etf(monkeypatch: pytest.MonkeyPatch) -> None:
    # 주식 신호는 모두 HOLD, 국면은 BULLISH(0.70), overlay_ratio=1.0
    # → 주식 0주, 시장 ETF로 목표 70% 근사 비중이 투자되어야 함
    ...
    assert out.summary.total_trades == 0
    assert any(v > 0 for v in out.invested)


def test_core_overlay_redeems_etf_for_stock_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    # 초기에 ETF로 70% 채운 뒤, 주식 BUY 신호 발생 시 ETF를 부분 환매하고 주식을 매수해야 함
    ...
    assert out.summary.total_trades >= 1
    assert out.equity_curve["equity"].iloc[-1] > 0


def test_core_overlay_liquidates_etf_on_bearish_and_portfolio_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    # BEARISH 전환(target.exposure == 0) 또는 RiskAction.REDUCE 발생 시 ETF 보유 수량이 0이 되고
    # 매도 비용이 총수수료(total_fees_krw)에 반영되어야 함
    ...
    assert out.invested[-1] == 0.0
    assert out.summary.total_fees_krw > 0
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_allocator_overlay.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`overlay_ratio > 0`일 때 `out.invested`가 전부 `0.0`).

- [ ] **Step 3: 영향도 분석 후 `engine.py`에 `CoreOverlay` ETF 루프 구현**

1. `gitnexus_impact`로 `run_backtest` 내 `_cash`, `positions_value`, `invested_track` 사용처 확인.
2. `overlay_qty: int = 0` 상태로 일자별 `allocator.market`의 당일 시가(`open` 체결)·당일 종가(`close` 평가/청산)를 사용하며, 주식 `max_positions`를 점유하지 않도록 분리 추적.
3. 주식 진입 전 `target_overlay_value = max(0.0, alloc_target.exposure * equity[-1] - (positions_value_prev + intraday_buy_value)) * allocator.overlay_ratio`:
   - `BEARISH`(목표 0) 또는 `RiskAction.REDUCE` 시 `overlay_qty` 전량 매도.
   - 주식 매수 시 가용 현금 부족분만큼 `overlay_qty`를 당일 시가로 부분 환매해 `_cash` 확보.
   - 일자 말에 목표 대비 잔여 여유가 1주 가격 이상이면 당일 시가로 ETF 매수(실제 `overlay_tax_exempt=True`면 매도세 0, `False`면 연도별 세율 적용).
   - `invested_track`과 `equity`에 `overlay_qty * etf_close` 합산 및 종료일 강제 청산 동기화.
4. `recovery_ready` 계산(`market_close > ma20`)을 `allocator_risk.evaluate(regime_state, equity, recovery_ready=recovery_ready)`에 전달.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_allocator_overlay.py tests/test_allocator_engine.py tests/test_capital_exposure.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/backtest/engine.py tests/test_allocator_overlay.py
git commit -m "feat(backtest): add passive index ETF overlay for idle allocator exposure"
```

---

### Task 5: Track 2-A & 2-B — 동적 용량 게이트 정합 및 잔여 알파 분해(`attribution.py`) 어댑터

**Files:**
- Modify: `src/research/allocator_validation.py`
- Test: `tests/test_allocator_validation.py`

**Interfaces:**
- Consumes: `src.research.attribution.decompose_returns`, `build_gate_input`, `evaluate_gate`
- Produces:
  - `compute_residual_attribution(equity_curve: pd.DataFrame, market: pd.DataFrame, *, start: date, end: date) -> dict[str, float | str | None]`
  - `build_manifest(..., attribution: Mapping[str, object] | None = None) -> dict[str, object]`

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_allocator_validation.py`에 추가:
```python
def test_residual_attribution_from_equity_and_market() -> None:
    idx = pd.date_range("2024-01-01", periods=80, freq="B")
    # 시장 +0.1%/일, 전략은 시장 0.5x + 알파 +0.05%/일 (+ 약간의 노이즈)
    ...
    result = compute_residual_attribution(equity_df, market_df, start=idx[0].date(), end=idx[-1].date())
    assert "alpha_annualized" in result
    assert "alpha_t_stat" in result
    assert "residual_edge_ratio" in result
    assert "verdict" in result


def test_gate_input_respects_slots_per_leg_capacity() -> None:
    # slots_per_leg=3, avg_hold_days=14.6 → capacity_days = 4.866... → 60일 기준 요구 거래수 13
    g = build_gate_input(
        [0.8] * 8, [12] * 8, [-5.0] * 8, [60] * 8, [60] * 8,
        long_history_ok=True, new_oos_ok=True,
        avg_hold_days=14.6, slots_per_leg=3,
    )
    assert g.trades_shortfall_folds == 8
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_allocator_validation.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`compute_residual_attribution` 미정의).

- [ ] **Step 3: `compute_residual_attribution` 및 `build_manifest` 확장 구현**

1. `gitnexus_impact`로 `build_manifest` 호출부 확인.
2. `src/research/allocator_validation.py`에 `compute_residual_attribution` 추가: `equity_curve["equity"]`와 `market["close"]`를 일자 교집합으로 정렬한 뒤 일별 수익률 시계열을 만들고 `src.research.attribution.decompose_returns(strategy_rets, {"market": market_rets})`를 호출(관측치 부족·상수열로 `AttributionError` 발생 시 `{"verdict": "INSUFFICIENT_DATA", "error": str(exc)}` 반환).
3. `build_manifest`에 선택 인자 `attribution: Mapping[str, object] | None = None` 추가(기존 호출 호환성 100% 유지).

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_allocator_validation.py tests/test_attribution.py tests/test_gate_replay.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/research/allocator_validation.py tests/test_allocator_validation.py
git commit -m "feat(research): wire residual attribution diagnostics into allocator validation"
```

---

### Task 6: Track 2-C — `compare_kmomentum_s003.py` v4 정책·180일 WFO·자동 게이트 통합

**Files:**
- Modify: `scripts/compare_kmomentum_s003.py`
- Modify: `scripts/apply_allocator_gate.py`
- Create: `tests/test_compare_runner_gate.py`

**Interfaces:**
- Consumes: `PolicyV4PureEquity`, `AllocatorConfig`, `PortfolioRiskManager`, `compute_residual_attribution`, `gate_input_from_fold_rows`, `evaluate_gate`, `build_manifest`
- Produces:
  - `scripts/compare_kmomentum_s003.py` CLI 플래그: `--policy {fixed,v4_pure,v4_overlay}`, `--slots-per-leg`, `--overlay-ratio`, `--dd-recovery-days`, `--official` (공식 모드: `wfo_step <= 0` 거부, OOS/IS 잔여 알파 산출, `gate` 매니페스트 자동 부착)

- [ ] **Step 1: 실패 테스트 작성 (`tests/test_compare_runner_gate.py`)**

```python
def test_runner_attaches_gate_and_rejects_empty_wfo_in_official_mode(tmp_path: Path) -> None:
    # --official 과 --wfo-step 0 동시 전달 시 SystemExit 발생 검증
    ...


def test_runner_outputs_attribution_and_gate_manifest(tmp_path: Path) -> None:
    # 합성 2종목 + 시장 데이터로 --official --wfo-is-days 90 --wfo-oos-days 60 --wfo-step 60 실행
    # 결과 JSON에 "wfo"(비어있지 않음), "attribution"({"oos": ..., "is": ...}), "gate"({"config_fingerprint": ...}) 존재 검증
    ...
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_compare_runner_gate.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`--official`, `--policy` 미정의).

- [ ] **Step 3: `compare_kmomentum_s003.py` 및 `apply_allocator_gate.py` 구현**

1. `scripts/compare_kmomentum_s003.py`에 `--policy`, `--slots-per-leg`, `--overlay-ratio`, `--dd-recovery-days`, `--official` 추가.
2. `--policy v4_pure` 또는 `v4_overlay`일 때 `PolicyV4PureEquity`와 `max_positions = max(5, slots_per_leg * 2)` 적용, `config` dict에 정책/오버레이/복귀 파라미터를 모두 기록해 핑거프린트·재개 일치 검사에 포함.
3. `--official` 모드에서는 `args.wfo_step <= 0`이면 즉시 `SystemExit`, 실행 완료 시 `compute_residual_attribution`과 `gate` 매니페스트를 `existing` JSON에 자동 기록.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_compare_runner_gate.py tests/test_capital_exposure.py tests/test_gate_replay.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add scripts/compare_kmomentum_s003.py scripts/apply_allocator_gate.py tests/test_compare_runner_gate.py
git commit -m "feat(scripts): add v4 policy options, attribution, and mandatory gate mode to runner"
```

---

### Task 7: Track 3-A — Point-in-Time (PIT) 유니버스 구축 및 백테스트 연동

**Files:**
- Modify: `src/collector/universe_history.py`
- Create: `scripts/build_pit_universe.py`
- Modify: `scripts/compare_kmomentum_s003.py` (`make_universe_pit`, `--pit-universe`)
- Create: `tests/test_pit_universe.py`

**Interfaces:**
- Consumes: `UniverseHistoryCollector`, `pykrx.stock.get_market_cap`, `make_universe`
- Produces:
  - `build_pit_snapshots(start: date, end: date, top_n: int = 200, freq: str = "ME") -> dict[str, list[str]]` (YYYY-MM-DD → 상위 N개 보통주 코드 리스트)
  - `make_universe_pit(prices: dict[str, pd.DataFrame], snapshots: Mapping[date, list[str]], days: list[date], start: date, end: date) -> dict[date, list[str]]`

- [ ] **Step 1: 실패 테스트 작성 (`tests/test_pit_universe.py`)**

```python
def test_pit_universe_excludes_future_constituents_and_prevents_survivorship_bias() -> None:
    # 스냅샷 2024-01-02: ["005930"], 스냅샷 2024-02-01: ["000660"]
    # 1월 거래일에는 "005930"만, 2월 거래일에는 "000660"만 universe[day]에 포함되어야 함
    ...


def test_pit_universe_exits_dropped_holding_via_normal_exit_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Day 1~15까지 "005930"만 universe에 존재 → "005930" 매수
    # Day 16부터 "005930"이 universe에서 탈락하고 "000660"만 남음
    # "005930"은 탈락 직후 강제 매도되지 않고, 보유 종료 신호(또는 최종일 청산)로 정상 종료되어야 하며
    # 탈락 이후 재진입은 차단되어야 함
    ...
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_pit_universe.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`make_universe_pit`, `build_pit_snapshots` 미정의).

- [ ] **Step 3: PIT 스냅샷 빌더 및 `make_universe_pit` 구현**

1. `scripts/build_pit_universe.py` 구현: 리밸런스 날짜별 `pykrx.stock.get_market_cap(ymd, market="KOSPI")`에서 보통주(`code.endswith("0")` 또는 우선주 제외 규칙 일치) 시가총액 상위 `top_n`종목을 추출해 `{ "YYYY-MM-DD": [...] }` JSON 저장(오프라인 테스트용 `_fetch_market_cap` 주입 가능).
2. `src/collector/universe_history.py`: `build_snapshot_for_date(target: date)` 헬퍼를 추가해 특정 과거 기준일 스냅샷 적재 지원.
3. `scripts/compare_kmomentum_s003.py`: `make_universe_pit` 및 `--pit-universe` 인자 추가. 각 거래일 `day`에 대해 `max(s_date for s_date in snapshots if s_date <= day)` 스냅샷과 `prices` 존재 여부를 교차해 `universe[day]` 구성. (`engine.py`는 이미 `positions` 청산 루프를 `universe[today]`가 아닌 `prices` 기준으로 돌리므로 기존 보유분은 정상 청산 규칙을 탄다.)

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_pit_universe.py tests/test_collector_universe.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/collector/universe_history.py scripts/build_pit_universe.py scripts/compare_kmomentum_s003.py tests/test_pit_universe.py
git commit -m "feat(universe): add point-in-time KOSPI200 snapshot builder and backtest loader"
```

---

### Task 8: Track 3-B — 2015~2020 장기 일봉 캐시 역방향 확장

**Files:**
- Modify: `scripts/extend_cache.py`
- Modify: `tests/test_cache_extension.py`

**Interfaces:**
- Consumes: `normalize_frame`, `drop_bad_append`, `_fetch_window`, `is_fresh_enough`
- Produces: `extend_cache(cache_dir: str, etf_file: str, today: str, *, start_date: str | None = None, extra_tickers: Sequence[str] = ()) -> dict[str, object]` 및 `--start-date` / `--tickers` CLI 옵션

- [ ] **Step 1: 실패 테스트 작성 (`tests/test_cache_extension.py`)**

```python
def test_backward_cache_extension_prepends_older_bars_without_duplicates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 기존 2021-01-04~2021-01-08 캐시 + start_date="2015-01-01" 요청
    # 모킹된 _fetch_window가 2015-01-02~2021-01-04 반환 시 인덱스 정렬, 중복 제거, 2015 시작 확인
    ...


def test_backward_cache_extension_handles_zero_bars_and_empty_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 신규 상장 등으로 2015~2020 구간 _fetch_window가 빈 DataFrame(None)을 돌려줘도
    # 기존 2021+ 캐시를 훼손하지 않고 skipped_backward로 분류(치명 실패 아님),
    # 반면 ETF(102110)가 2015-01-15 이전 데이터를 확보하지 못하면 failed에 기록
    ...
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_cache_extension.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`extend_cache`에 `start_date`/`extra_tickers` 인자 없음).

- [ ] **Step 3: `scripts/extend_cache.py` 역방향 수집 및 신규 상장 분리 처리 구현**

1. `extend_cache`에 `start_date: str | None = None`, `extra_tickers: Sequence[str] = ()` 추가(기본값은 기존 동작과 100% 동일).
2. `extra_tickers` 중 `.pkl`이 없는 종목(과거 상장폐지 종목)은 `start_date..today` 전체 수집, 기존 종목은 `frame.index.min().date() > date.fromisoformat(start_date)`일 때 `start_date..(first-1일)` 구간만 추가 수집해 `concat` 후 `sort_index()`, 중복 제거.
3. 개별 종목의 역방향 빈 응답은 미상장 종목이므로 `skipped_backward`로 분리하고, ETF(`102110`)가 `start_date + 14일` 커버리지 미달 시 `failed.append("ETF:backward_coverage")`로 중단.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_cache_extension.py tests/test_etf_long_proxy.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add scripts/extend_cache.py tests/test_cache_extension.py
git commit -m "feat(scripts): support backward 2015-2020 cache extension and PIT delisted tickers"
```

---

### Task 9: Phase 2/3 — IS+장기 정책 동결 → 단 1회 OOS·WFO·게이트 최종 판정 및 문서화

**Files:**
- Out: `data/universe_pit/kospi200_pit.json` (또는 로컬 데이터 경로)
- Out: `docs/research/allocator-validation-v4.md`
- Out: `docs/research/allocator-validation-v4.json`
- Modify: `DEVLOG.md`

**Interfaces:**
- Consumes: Tasks 2~8의 모든 스크립트·모듈
- Produces: 사전 등록 A/B 비교 결과, 동결된 단일 v4 정책의 OOS/WFO/Attribution/Gate 공식 판정 리포트

- [ ] **Step 1: 장기 데이터 및 PIT 유니버스 실제 수집**

Run (`BypassSandbox=True` 필요 — KRX/pykrx 네트워크 수집):
```powershell
$env:PYTHONPATH="."
.venv\Scripts\python.exe scripts/build_pit_universe.py --start 2015-01-01 --end 2026-11-26 --out data/universe_pit/kospi200_pit.json
.venv\Scripts\python.exe scripts/extend_cache.py --cache-dir data/shared_cache/kospi_ohlcv --etf-file data/shared_cache/kospi_ohlcv/102110.pkl --start-date 2015-01-01 --tickers data/universe_pit/kospi200_pit.json --out $env:TEMP\cache-extend-v4.json
```

- [ ] **Step 2: Phase 2 — OOS 격리 구간(`2015-01-01~2023-12-31`)에서 Option 1 vs Option 2 비교 및 단일안 동결**

Run (`--oos-start`/`--oos-end`가 아닌 IS/장기 구간 `2015-01-01..2020-12-31` 및 `2021-01-01..2023-12-31`만 실행):
- `v4_pure` vs `v4_overlay` (`overlay_ratio=1.0`, `slots_per_leg=3`) 비교 후 `attribution`·MDD·IS Sharpe 기준으로 1개 정책만 동결. (2024-01-01 이후 데이터는 이 단계에서 절대 실행하지 않는다.)

- [ ] **Step 3: Phase 3 — 동결된 단일 v4 정책으로 OOS(`2024-01-01~`) + 180일 WFO + 게이트 단 1회 실행**

Run:
```powershell
$env:PYTHONPATH="."
.venv\Scripts\python.exe scripts/compare_kmomentum_s003.py `
  --data data/shared_cache/kospi_ohlcv `
  --pit-universe data/universe_pit/kospi200_pit.json `
  --market-file data/shared_cache/kospi_ohlcv/102110.pkl `
  --strategies allocator `
  --policy <frozen_policy> `
  --slots-per-leg 3 `
  --wfo-is-days 365 --wfo-oos-days 180 --wfo-step 90 `
  --official `
  --out docs/research/allocator-validation-v4.md `
  --json-out docs/research/allocator-validation-v4.json
```
Expected: `allocator-validation-v4.json`에 `oos`, `is`, `wfo`, `attribution`, `gate`가 모두 생성. 실패 시 사후 튜닝 없이 `paper_only` 유지로 기록.

- [ ] **Step 4: 전체 품질 게이트 검증 및 변경 범위 점검**

Run:
```powershell
.venv\Scripts\python.exe -m pytest tests/ -x -q
$env:PYTHONPATH="trading_engine/src"; .venv\Scripts\python.exe -m pytest trading_engine/tests -q --no-cov -p no:cacheprovider -o addopts=""
.venv\Scripts\python.exe -m ruff check src/ scripts/
.venv\Scripts\python.exe -m mypy src/ --ignore-missing-imports
```
Expected: 전 테스트 통과, `ruff` 0 errors, `mypy` 0 errors, `trading_engine/scripts/paper_trade.py`·`position_tracker.py` `git diff` 0줄.

- [ ] **Step 5: `DEVLOG.md` 기록 및 `gitnexus_detect_changes()` 후 최종 커밋**

`DEVLOG.md` 상단에 v4 구현·검증 결과(게이트 통과 여부 포함)를 기록하고, `gitnexus_detect_changes()` 확인 후 커밋.
