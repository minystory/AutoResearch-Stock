# Allocator 용량·장기·신규 OOS 검증 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 실현 용량 기반 거래 기준을 사전 등록하고 ETF 장기 프록시와 연장 캐시 신규 OOS로 allocator를 재검증한다.

**Architecture:** 게이트 계산에만 용량 공식을 추가하고 엔진 슬롯 로직은 그대로 둔다. ETF 장기는 별도 스크립트로 국면 분포만 산출하고, 캐시 연장은 기존 수집 경로를 재사용한다. 재실행 리포트가 v3 판정을 기록한다.

**Tech Stack:** Python 3.13+, pandas, pytest.

**Spec:** `docs/superpowers/specs/2026-11-17-allocator-capacity-oos-design.md`

## Global Constraints

- `from __future__ import annotations` 사용. `type: ignore`, `as any`, 빈 `except` 금지.
- S-003 v1.0 임계값(r20>0, r5<=-5, D20, -7%)과 고정 10주는 변경하지 않는다.
- AVWAP은 ADR-033 상태 유지(활성 후보·정책에 넣지 않는다).
- 신규 외부 의존성 금지. 표준 라이브러리와 기존 pandas/pytest만 쓴다.
- `.env` 값, 키, 계좌번호를 코드·로그·테스트·문서에 출력하지 않는다.
- 새 코드의 주석·docstring은 한국어(P0-7). 식별자는 영어.
- 용량일수 7.3(평균보유 14.7일 / 슬롯 2)은 결과 확인 후 변경하지 않는다(사후 튜닝 금지).
- 커밋은 사용자 승인 후에만, Task 단위 1건.

## Review Focus

- 용량일수가 0 이하가 되면 게이트가 조용히 통과하는가 → 비유한·비양수 용량일수는 fail-closed를 기대한다. Task 1 테스트 `test_capacity_days_non_positive_fails_closed`로 고정.
- 활성일이 OOS일을 초과하는 폴드가 들어오면 요구치가 음수로 왜곡되는가 → `active_days > oos_days`는 `ValueError`를 기대한다. Task 1 테스트 `test_active_days_exceeding_oos_days_rejected`로 고정.
- ETF 장기 구간에 2015년 초반 봉이 없으면 국면 분포가 RANGE로 편향되는가 → 커버리지 부족 시 중단(exit 1)을 기대한다. Task 2 테스트 `test_etf_long_coverage_guard`로 고정.
- 연장 캐시에 거래일 공백이 있으면 WFO 폴드가 잘리는가 → 공백検出 시 수집 중단을 기대한다. Task 3 테스트 `test_cache_gap_aborts_extension`로 고정.
- 게이트 JSON 스키마가 바뀌어 기존 리포트 판독이 깨지는가 → v2 JSON 동일 입력에 동일 판정을 기대한다. Task 4 테스트 `test_gate_replay_matches_v2`로 고정.

---

### Task 1: 용량 공식 게이트

**Files:**
- Modify: `src/research/allocator_validation.py`
- Test: `tests/test_allocator_validation.py`

**Interfaces:**
- Consumes: 기존 `GateInput`, `build_gate_input`, `evaluate_gate`, `build_manifest`.
- Produces:
  - `CAPACITY_DAYS = 7.3`
  - `build_gate_input(..., avg_hold_days: float, slots_per_leg: int) -> GateInput`
  - `required_trades(active_days: int) -> int` (`max(2, ceil(active_days / 7.3))`)

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_capacity_requirement_uses_preregistered_days() -> None:
    assert required_trades(60) == 9
    assert required_trades(11) == 2


def test_capacity_days_non_positive_fails_closed() -> None:
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [5], [1.0], [60], [60],
            long_history_ok=True, new_oos_ok=True,
            avg_hold_days=0.0, slots_per_leg=2,
        )


def test_active_days_exceeding_oos_days_rejected() -> None:
    with pytest.raises(ValueError):
        build_gate_input(
            [0.1], [5], [1.0], [61], [60],
            long_history_ok=True, new_oos_ok=True,
            avg_hold_days=14.7, slots_per_leg=2,
        )
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_allocator_validation.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL. `required_trades` 미정의, `build_gate_input` 인자 불일치.

- [ ] **Step 3: `required_trades`와 용량일수 고정 구현**

`src/research/allocator_validation.py`에 `CAPACITY_DAYS = 7.3` 상수와 `required_trades`를 추가한다. `build_gate_input`은 `avg_hold_days`/`slots_per_leg`를 받아 용량일수를 검증하고(0 이하면 `ValueError`), 폴드 요구치를 `required_trades`로 계산한다. 기존 5개 시퀀스 검증은 유지한다.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/test_allocator_validation.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add src/research/allocator_validation.py tests/test_allocator_validation.py
git commit -m "feat: gate allocator trades on preregistered capacity days"
```

---

### Task 2: ETF 장기 프록시

**Files:**
- Create: `scripts/etf_long_proxy.py`
- Test: `tests/test_etf_long_proxy.py`
- Out: `docs/research/allocator-long-history-20261117.json`

**Interfaces:**
- Consumes: `data/etf/102110.pkl`, `scan_regimes`, `FixedAllocationPolicy`.
- Produces: JSON(국면 분포, 최대 MDD, 커버리지 시작·종료일).

- [ ] **Step 1: 스모크 테스트 작성**

```python
def test_etf_long_coverage_guard() -> None:
    assert etf_coverage_ok("data/etf/102110.pkl", "2015-01-01", "2020-12-31") is True
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_etf_long_proxy.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL. `etf_coverage_ok` 미정의.

- [ ] **Step 3: 스크립트 구현**

2015~2020 ETF 봉으로 워밍업 스캔을 돌려 국면 분포와 최대 MDD를 JSON으로 기록한다. 커버리지 시작이 2015-01-15 이후면 `SystemExit(1)`로 중단한다. 주식 수익과 혼합하지 않는다.

- [ ] **Step 4: 스모크 실행**

Run: `PYTHONPATH=. python scripts/etf_long_proxy.py --out docs/research/allocator-long-history-20261117.json`
Expected: exit 0, JSON에 국면 분포·커버리지 기록.

- [ ] **Step 5: 커밋**

```bash
git add scripts/etf_long_proxy.py docs/research/allocator-long-history-20261117.json
git commit -m "feat: record ETF long-history regime proxy"
```

---

### Task 3: 캐시 연장 수집

**Files:**
- Modify: `scripts/compare_kmomentum_s003.py` (없음, 수집 스크립트 재사용)
- Create: `scripts/extend_cache.py`
- Test: `tests/test_cache_extension.py`

**Interfaces:**
- Consumes: 기존 `PriceCollector`, `data/kospi_ohlcv`, `data/etf/102110.pkl`.
- Produces: 연장된 캐시 + 연속성 검증 결과.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_cache_gap_aborts_extension() -> None:
    assert find_trading_gap(["2026-10-29", "2026-11-03"]) == ("2026-10-30", "2026-11-02")
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_cache_extension.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL. `find_trading_gap` 미정의.

- [ ] **Step 3: 연장 스크립트 구현**

기존 만료일 다음날부터 오늘까지 일봉만 추가 수집한다. 수집 실패 또는 ETF 7일 이상 미갱신 시 중단하고(`is_fresh_enough`), 수집 후 시작·종료일과 심볼 수를 JSON으로 기록한다. 거래일 공백 검출(`find_trading_gap`)은 진단용으로 유지한다.

- [ ] **Step 4: 통과·정합 확인**

Run: `python -m pytest tests/test_cache_extension.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add scripts/extend_cache.py tests/test_cache_extension.py
git commit -m "feat: extend price cache with gap guard"
```

---

### Task 4: 재실행·게이트 판정·리포트 v3

**Files:**
- Out: `docs/research/allocator-validation-20261117.md`
- Out: `docs/research/allocator-validation-20261117.json`
- Test: `tests/test_gate_replay.py`
- Modify: `DEVLOG.md`
- Modify: `scripts/apply_allocator_gate.py`

**Interfaces:**
- Consumes: Task 1~3 산출물, `scripts/apply_allocator_gate.py`.
- Produces: v3 판정(`paper_only` 유지 여부), v2/v3 비교표.

- [ ] **Step 1: 게이트 재현 테스트 작성**

```python
def test_gate_replay_matches_v2() -> None:
    payload = json.loads(Path("docs/research/allocator-validation-20261116.json").read_text(encoding="utf-8"))
    assert payload["gate"]["config_fingerprint"] == "2814d3736371fab637ac87927ad20c449e7786e84689f26c42ce73be2e9f7103"
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/test_gate_replay.py -q --no-cov -p no:cacheprovider -o addopts=""`
Expected: FAIL. 테스트 파일 미존재.

- [ ] **Step 3: 200종목 재실행**

`scripts/apply_allocator_gate.py`에 `--avg-hold-days`/`--slots-per-leg`를 추가해 `build_gate_input`에 전달한다(기본값은 Task 1 상수와 일치).

Run:
```bash
PYTHONPATH=. python scripts/compare_kmomentum_s003.py \
  --data <kospi_ohlcv> --tickers <kospi200_proxy.json> \
  --market-file <etf/102110.pkl> --strategies allocator \
  --out <temp>/allocator-v3-auto.md \
  --json-out docs/research/allocator-validation-20261117.json
PYTHONPATH=. python scripts/apply_allocator_gate.py \
  --json-path docs/research/allocator-validation-20261117.json
```
Expected: exit 0, JSON에 `gate` 기록.

- [ ] **Step 4: 리포트 작성**

`docs/research/allocator-validation-20261117.md`에 v2/v3 비교, 게이트 `measured_failures`/`not_tested` 분리, RT 처리 상태를 기록한다. `--out` 자동 생성물은 임시 경로에 두고 수기 큐레이션 문서와 분리한다.

- [ ] **Step 5: 커밋**

```bash
git add docs/research/allocator-validation-20261117.md \
  docs/research/allocator-validation-20261117.json DEVLOG.md
git commit -m "docs: revalidate the allocator with capacity gate and extended OOS"
```
