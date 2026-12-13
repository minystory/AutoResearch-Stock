# H-015 Step0 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ZLR 순추세 눌림목 진입식의 Step0 전체 결합 카운트와 진단 리포트를 산출한다.

**Architecture:** 순수 판정 함수(`src/research/zlr_signals.py`)와 읽기전용 Step0 러너(`scripts/step0_h015.py`)를 분리한다. 러너는 ETF 일봉 2종을 읽어 전체 결합 필터를 적용하고 `step0_diagnostics` 공용 함수로 이중 카운트·고정호라이즌·회전율 추정을 리포트한다. 원장 기록·주문·OOS 접근이 없다.

**Tech Stack:** Python 3.13, pandas (`.venv`의 pandas 3.x로 실행), structlog, pytest.

**Spec:** `docs/superpowers/specs/2026-12-12-zlr-etf-design.md`

## Global Constraints

- IS 상한 `end <= 2023-12-31` 강제, `--allow-oos` 없음, OOS 캐시 미열람.
- `experiment_ledger.jsonl`에 기록하지 않는다 (Step0는 trial을 소모하지 않음).
- 소스코드 주석·docstring은 한국어, 식별자·경로·명령어는 영문 유지 (P0-7).
- `ruff check`·`ruff format --check` 0건, 신규 코드 `mypy` 0건.
- 실행은 `.venv\Scripts\python.exe`로 한다 (pandas 3.x 피클 정합).

## Review Focus

- `229200` 상장 직후 저유동성 바에서 ADTV 필터가 신호를 제거하는지, 제거 전후 건수가 리포트에 모두 찍히는지.
- 상한가·거래정지·결측 바의 신호가 카운트에 섞여 들어가지 않는지.
- 양 ETF 같은 날 신호가 `effective`에서 종목별로 분리 집계되는지 (합산 캘린더 혼용 금지).
- warmup 30봉 이전의 NaN CCI 바가 신호로 오판되지 않는지.
- 고정호라이즌 진단이 진입가(신호 다음날 시가) 기준임이 리포트에 명시되는지.

---
### Task 1: ZLR 판정 순수 함수

**Files:**
- Create: `src/research/zlr_signals.py`
- Test: `tests/test_zlr_step0.py`

**Interfaces:**
- Consumes: 없음 (신규).
- Produces (Task 2가 사용): `classic_cci(tp: pd.Series, period: int) -> pd.Series` (SMA·평균절대편차, 0.015 스케일, 과거 봉만 사용), `zlr_entry_bars(cci: pd.Series) -> pd.Series[bool]` (동결값: 탐색창 20봉, +100 도달, 직전 6봉 > 0, `cci[D-1]`은 (0, 100), 후크 `cci[D] > cci[D-1]` AND `cci[D] < 150`). NaN 입력 바는 항상 False.

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/test_zlr_step0.py`에 추가)
```python
def test_zlr_entry_fires_on_hook_after_pullback():
    cci = pd.Series([...])  # +100 터치 후 (0,100) 눌림 + 후크 상승
    assert bool(zlr_entry_bars(cci).iloc[-1]) is True

def test_zlr_entry_rejects_lookahead():
    # 미래 봉을 추가해도 과거 신호가 변하지 않음
    ...
    assert past_signals_equal

def test_zlr_entry_warmup_nan_is_false():
    cci = pd.Series([float("nan")] * 30 + [...])
    assert not bool(zlr_entry_bars(cci).iloc[:30].any())
```
- [ ] **Step 2: 테스트 실행해 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_zlr_step0.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`zlr_signals` 미정의).

- [ ] **Step 3: `src/research/zlr_signals.py`에 `classic_cci`, `zlr_entry_bars` 구현** (시그니처·동결값 그대로, 본문은 구현자가 작성).
- [ ] **Step 4: 테스트 통과 확인**

Run: 위와 동일.
Expected: PASS.

- [ ] **Step 5: 린트·타입 확인**

Run: `.venv\Scripts\python.exe -m ruff check src/research/zlr_signals.py tests/test_zlr_step0.py && .venv\Scripts\python.exe -m ruff format --check src/research/zlr_signals.py tests/test_zlr_step0.py && .venv\Scripts\python.exe -m mypy src/research/zlr_signals.py`
Expected: 0건.

- [ ] **Step 6: 커밋**

```bash
git add src/research/zlr_signals.py tests/test_zlr_step0.py
git commit -m "feat: H-015 ZLR 진입 판정 순수 함수"
```

### Task 2: Step0 러너 (읽기전용)

**Files:**
- Create: `scripts/step0_h015.py`
- Test: `tests/test_zlr_step0.py` (합성 피클 E2E 1건 추가)
- Report: `docs/research/h015-step0-20261214.md` (러너 출력으로 생성·커밋)

**Interfaces:**
- Consumes: Task 1의 `classic_cci`, `zlr_entry_bars`; `src/research/step0_diagnostics.py`의 `yearly_distribution`, `zero_trade_years`, `effective_flat_entries(signal_days, calendar, max_hold_days=20)`, `fixed_horizon_returns(prices, entries, horizons=(1,3,5,10,20))`, `turnover_drag_estimate`.
- Produces (Task 3이 사용): stdout 요약 + `docs/research/h015-step0-20261214.md` (raw/effective, 연도 분포, zero 연도, 고정호라이즌 평균/중앙값, 연간 회전율·드래그 추정, 파라미터·데이터 지문).

- [ ] **Step 1: 실패하는 E2E 테스트 작성**
```python
def test_step0_runner_counts_full_combined_only(tmp_path):
    # ADTV 미달 바의 신호가 제외됨을 검증 (합성 피클 2종 + main(argv) 호출)
    ...
    assert raw_excluded_aduv == 0
    # 양 종목 동시 신호일이 종목별 effective에 각각 1건씩 집계됨
    assert per_code_effective == {"069500": 1, "229200": 1}
```
- [ ] **Step 2: 테스트 실행해 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_zlr_step0.py::test_step0_runner_counts_full_combined_only -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL (`step0_h015` 미정의).

- [ ] **Step 3: `scripts/step0_h015.py` 구현** (`main(argv) -> int`).
  - 읽을 파일 고정: `data/shared_cache/krx_etf/069500.pkl`, `data/shared_cache/krx_etf_stage0/229200.pkl`. `end <= 2023-12-31`를 초과하면 `SystemExit`.
  - 지표: `TP=(H+L+C)/3` → `classic_cci(tp, 9)`, `ADTV20 = (close*volume).rolling(20).mean()`, warmup 30봉 절단.
  - 전체 결합 필터 ALL: `zlr_entry_bars(cci9)` AND `ADTV20 >= 2_000_000_000` AND (상한가·거래정지·`open <= 0`·결측 바 제외). 부분집합 카운트 출력 금지.
  - 종목별 `raw_trigger_count`, 종목별 캘린더로 `effective_flat_entries` → `effective_entry_count`, `yearly_distribution` + `zero_trade_years(2016, 2023)`, `fixed_horizon_returns` (진입 = 신호 다음날 시가), `turnover_drag_estimate(연간 effective/연수, 0.0043)`.
- [ ] **Step 4: E2E + 전체 테스트 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/test_zlr_step0.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 실데이터 Step0 실행 (원장 미기록, IS만)**

Run: `$env:PYTHONPATH='.'; .venv\Scripts\python.exe scripts/step0_h015.py`
Expected: 종료코드 0, `docs/research/h015-step0-20261214.md` 생성. OOS 미열람.

- [ ] **Step 6: 린트·타입 확인** (Task 1 Step 5와 동일, 대상에 `scripts/step0_h015.py` 추가).
- [ ] **Step 7: 커밋** (리포트 포함, 원장·prereg·registry 손대지 않음)

```bash
git add scripts/step0_h015.py tests/test_zlr_step0.py docs/research/h015-step0-20261214.md
git commit -m "feat: H-015 Step0 전체 결합 카운트"
```

### Task 3: 사람 리뷰 게이트 (GO/NOGO 판정)

**Files:**
- 수정 없음 (판정만 기록, NOGO면 리포트에 1줄 추기 후 별도 커밋).

**Interfaces:**
- Consumes: Task 2의 `docs/research/h015-step0-20261214.md`.
- Produces: GO면 prereg 작성 승인, NOGO면 종료.

- [ ] **Step 1: GO 기준 대조** — `effective_entry_count ≥ 60` AND 무신호 연도 0개인지 확인하고, 고정호라이즌 t+5 평균이 왕복비용(0.43%)을 넘는지 함께 기록한다 (F1 후속, 자동 탈락 조건 아님).
- [ ] **Step 2: 사용자에게 GO/NOGO 보고** — GO면 H-015 prereg 작성으로 진행 (새 계획), NOGO면 `h015-step0` 리포트에 판정 1줄 추기 후 커밋하고 종료한다.
