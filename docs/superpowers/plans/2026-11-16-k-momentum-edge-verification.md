# K-Momentum Edge Verification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** K-Momentum 4전략의 엣지를 입증하는 스트레스 검증 루프(베이스라인·비용 스윕·파라미터 지터·게이트 리포트) 추가.

**Architecture:** 기존 `run_backtest`+`build_wf_windows`+`compare_kmomentum_s003.py`를 건드리지 않고, `src/backtest/edge_baselines.py`에 순수 함수로 베이스라인·스윕·지터를 구현한 뒤 `scripts/edge_gate.py`가 실행·판정·리포트를 일괄 수행. 엔진 수정 없음.

**Tech Stack:** Python>=3.13, pandas>=2.2, pytest/pytest-cov, ruff(line-length 100), mypy strict.

**Spec:** `docs/superpowers/plans/2026-11-12-k-momentum-validation.md` (Task 1~4·6 인터페이스) + `AGENT_GUIDELINES.md` §13.5 (V2 §15 PASS/FAIL 판정 기준) + 승인된 엣지 검증 제안 Stage 0~4 (채팅 제안 원문: 엣지 정의 3조건, 게이트 표, 핵심 방법 5가지)

## Global Constraints

- Python requires-python >=3.13, pandas>=2.2.0 유지.
- ruff line-length 100, target py313, mypy strict 통과.
- pytest 단일 파일 실행은 반드시 `--no-cov -p no:cacheprovider -o addopts=""` (전체 스위트 실행 시 제외).
- 지표·신호 함수는 pure, side-effect-free. 진입판정 D종가, 체결 D+1시가 원칙 유지.
- 비용 연도표 적용: 2024 매도세 0.18%, 2025 0.15%, 2026 0.20%. 증권사 수수료 0.015% 별도.
- 가격제한폭 ±30% 상한가 당일 매수체결 불가, VI 의심봉 슬리피지 가산 (`kr_guard` 재사용).
- V2 §15 판정: PASS는 OOS Net Return 개선 + OOS Expectancy 개선 + MDD 악화 < 20% 모두 충족. FAIL은 IS만 개선·OOS 악화, 거래 수 급감, 단일 종목 수익 집중 중 하나라도 해당.
- 코드 주석 한국어 (P0-7). 기존 테스트 삭제·skip 금지. 버그수정·리팩터 동시 금지.

## Review Focus

- 플라시보 회전율: 무작위 진입의 거래 횟수가 전략과 크게 다르면 비교가 무의미. Task 1 테스트가 회전율 근접성을 핀.
- 비용 스윕 범위: 법정 세율은 고정하고 수수료·슬리피지만 배율 적용. 세율까지 배율하면 가정이 비현실적. Task 2 테스트가 핀.
- 지터 단일 변수: 한 번에 하나의 파라미터만 변경. 복수 변경은 과적합 판독을 오염. Task 3 테스트가 핀.
- 베이스라인 룩어헤드: 매수보유·플라시보 계산에 당일 종가 이후 정보 사용 금지. Task 1 테스트가 핀.
- 리포트 숫자 인용: LLM 점수계산 금지, 실행 숫자 그대로 인용. Task 4 테스트가 Markdown 내 숫자-원천 일치를 핀.

---

### Task 1: Edge Baselines (Buy&Hold + Placebo)

**Files:**
- Create: `src/backtest/edge_baselines.py`
- Test: `tests/test_edge_baselines.py`

**Interfaces:**
- Consumes: `prices: dict[str, pd.DataFrame]`, `universe: dict[date, list[str]]`, `CostModel`, `kr_guard.is_limit_up/is_vi_suspect/adjust_buy_price`
- Produces: `buy_hold_metrics(prices, universe, cost) -> dict{net_return, mdd, trades}`, `placebo_metrics(prices, universe, cost, seed: int, entry_prob: float) -> dict{same + seed}`, `turnover(trades) -> float`

- [ ] **Step 1: Write the failing test**

```python
def test_buy_hold_single_trade_per_stock(prices_1stock):
    out = buy_hold_metrics(prices_1stock, universe_1d, CostModel())
    assert out["trades"] == 1 and out["net_return"] != 0.0

def test_placebo_is_deterministic(prices_2stocks, universe_2d):
    a = placebo_metrics(prices_2stocks, universe_2d, CostModel(), seed=7, entry_prob=0.1)
    b = placebo_metrics(prices_2stocks, universe_2d, CostModel(), seed=7, entry_prob=0.1)
    assert a == b and a["trades"] > 0

def test_placebo_turnover_near_strategy():
    assert abs(turnover(placebo_trades) - turnover(strategy_trades)) / turnover(strategy_trades) < 0.5
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_edge_baselines.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Implement `buy_hold_metrics/placebo_metrics/turnover` in `src/backtest/edge_baselines.py`**

진입 D종가 신호 → D+1시가 체결, 상한가 이연·VI 가산은 `kr_guard` 재사용. 매수보유는 유니버스 편입일 D+1시가 매수·말일 종가 청산. 플라시보는 `random.Random(seed)`로 일별 진입 판정(`entry_prob` 기본 0.1, Task 4에서 전략 회전율에 맞춰 조정). 세율은 연도표(`get_sell_tax_rate`) 고정.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_edge_baselines.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/backtest/edge_baselines.py tests/test_edge_baselines.py
git commit -m "feat: add buy-hold and placebo edge baselines"
```

---

### Task 2: Cost Sensitivity Sweep

**Files:**
- Create: `src/backtest/edge_cost_sweep.py`
- Test: `tests/test_edge_cost_sweep.py`

**Interfaces:**
- Consumes: `run_backtest` (strategy, use_kmomentum=True), `CostModel`, Task 1 metrics dict 형태
- Produces: `sweep_costs(strategy, prices, universe, mults=(1.0, 1.5, 2.0)) -> dict[float, dict]` (키=배율, 값=net_return·expectancy·mdd)

- [ ] **Step 1: Write the failing test**

```python
def test_sweep_monotonic_nonincreasing(prices_2stocks, universe_2d):
    out = sweep_costs("volume_momentum", prices_2stocks, universe_2d)
    assert out[1.0]["net_return"] >= out[1.5]["net_return"] >= out[2.0]["net_return"]

def test_tax_rate_fixed_across_mults():
    assert tax_used_in_sweep(2026) == pytest.approx(0.0020)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_edge_cost_sweep.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Implement `sweep_costs` in `src/backtest/edge_cost_sweep.py`**

배율은 commission·slippage에만 적용, 매도세율은 연도표 고정. 각 배율마다 `run_backtest(strategy=..., use_kmomentum=True)` 호출 후 `BacktestOutput`에서 net_return·expectancy(거래 단위)·mdd 추출. 엔진 수정 금지.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_edge_cost_sweep.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/backtest/edge_cost_sweep.py tests/test_edge_cost_sweep.py
git commit -m "feat: add transaction-cost sensitivity sweep"
```

---

### Task 3: Parameter Jitter Stability

**Files:**
- Create: `src/backtest/edge_jitter.py`
- Test: `tests/test_edge_jitter.py`

**Interfaces:**
- Consumes: `run_backtest`, Task 1 metrics dict 형태
- Produces: `jitter_grid(strategy) -> list[dict]` (단일 변수 이웃값 목록), `run_jitter(strategy, prices, universe) -> list[dict]`, `is_stable(results) -> bool` (전 이웃 기대값 동부호)

- [ ] **Step 1: Write the failing test**

```python
def test_jitter_varies_single_param():
    for g in jitter_grid("volume_momentum"):
        assert len(g) == 2  # {"param": name, "value": v}

def test_stable_requires_same_sign():
    assert is_stable([{"expectancy": 1.0}, {"expectancy": 0.5}] ) is True
    assert is_stable([{"expectancy": 1.0}, {"expectancy": -0.5}]) is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_edge_jitter.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Implement `jitter_grid/run_jitter/is_stable` in `src/backtest/edge_jitter.py`**

그리드는 전략별 1개 변수 이웃값만: Volume `RVOL_SURGE ∈ {2.5, 3.0, 3.5}`, VCP `VCP_MIN_CONTRACTIONS ∈ {2, 3, 4}`, Growth `RVOL_BREAKOUT ∈ {1.25, 1.5, 1.75}`, AVWAP `PULLBACK_TOUCH_FACTOR ∈ {1.02, 1.03, 1.04}`. 엔진 상수 변경 없이 `run_backtest` 호출부에 파라미터 주입이 불가능하면 해당 전략은 그리드에서 제외하고 사유를 리포트에 명시 (엔진 수정 금지).

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_edge_jitter.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/backtest/edge_jitter.py tests/test_edge_jitter.py
git commit -m "feat: add single-param jitter stability check"
```

---

### Task 4: Edge Gate Report

**Files:**
- Create: `scripts/edge_gate.py`
- Test: `tests/test_edge_gate.py`

**Interfaces:**
- Consumes: Task 1~3 함수 + `build_wf_windows` + `compare_kmomentum_s003.py`의 캐시 로더 관례
- Produces: `scripts/edge_gate.py --data DIR --out docs/research/k-momentum-edge-<YYYYMMDD>.md` (+ JSON sidecar), `gate_verdict(all_results) -> dict{stage: PASS/FAIL}`

- [ ] **Step 1: Write the failing test**

```python
def test_gate_verdict_v2_criteria():
    good = {"oos_net": 0.05, "oos_exp": 1200.0, "mdd_worsen": 0.1, "beats_bh": True, "beats_placebo": True, "cost2x_exp": 300.0, "jitter_stable": True}
    assert gate_verdict(good)["overall"] == "PASS"

def test_gate_fails_on_single_dominance():
    bad = dict(good, single_stock_share=0.8)
    assert gate_verdict(bad)["overall"] == "FAIL"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_edge_gate.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL with "function not defined"

- [ ] **Step 3: Implement `scripts/edge_gate.py` + `gate_verdict`**

판정식 (V2 §15 + 제안 Stage): OOS net>0 AND OOS expectancy>0 AND MDD악화<20% AND OOS>매수보유 AND OOS>플라시보 중앙값 AND 비용2배 기대값>0 AND 지터 동부호 AND 단일종목 수익점유율<50%. 리포트는 숫자 그대로 인용 (LLM 점수계산 금지), 미통과 시 paper-only 권고 명시. IS 숫자는 참고용 병기.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_edge_gate.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add scripts/edge_gate.py tests/test_edge_gate.py
git commit -m "feat: add edge gate report script"
```
