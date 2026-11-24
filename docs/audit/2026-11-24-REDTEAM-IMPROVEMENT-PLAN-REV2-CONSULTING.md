# AutoResearch-Stock AI 에이전트 실행용 레드팀 개선 계획서 (Rev.2)

* **기준일:** 2026-11-24

* **분석 대상:** `AutoResearch-Stock-main.zip` + `analysis-files-20261124.zip` (총 177개 신규/갱신 엔트리 교차 검증 완료)

* **목적:** 추가 파일(`src/backtest/engine.py`, `src/regime/detector.py`, `scripts/extend_cache.py`, `trading_engine/scripts/paper_trade.py`, `scripts/compare_kmomentum_s003.py` 및 최신 ADR/감사 문서) 분석 및 레드팀 교차 리뷰에서 확정된 5건의 코드·데이터 무결성 결함과 엣지 케이스를 AI 코딩 에이전트가 불변 제약을 준수하며 안전하게 수정·검증하도록 명세한다.

---

## 1. AI 에이전트 불변 제약 및 거버넌스 규칙 (MANDATORY)

수정 작업을 수행하는 모든 AI 코딩 에이전트는 아래 규칙을 최우선으로 준수해야 한다. 위반 시 해당 변경은 즉시 폐기(Revert)한다.

1. **DO NOT TOUCH 보호 파일 (`AGENT_GUIDELINES.md`, `AGENTS.md`):**
   * `src/main.py`, `src/core/settings.py`, `docker-compose.yml`, `Dockerfile`, `.env.example`, `pyproject.toml`, `.opencode/opencode.json`, `.github/workflows/ci.yml`은 운영자 명시적 승인 없이 수정 금지.
2. **S-003 실전/페이퍼 전략 동결 (`ADR-032`, `AGENT_GUIDELINES.md §13`):**
   * `trading_engine/scripts/paper_trade.py` 및 `position_tracker.py`의 S-003 v1.0 임계값(`r20 > 0`, `r5 <= -5`, `D20` 만기, `-7%` 손절, 고정 `10주`, KRX 합산 수수료율 `0.000176923`)은 **0줄 변경**한다.
   * `trading_engine/scripts/` 하위에 실거래 브로커(`KISBroker`) 호출을 추가하지 않는다.
3. **전략 보류 및 사전 등록 상수 고정 (`ADR-033`, `2026-11-17-allocator-capacity-oos.md`):**
   * `src/rule_engine/ensemble.py` 및 `src/portfolio/allocation.py`에 `avwap_pullback`을 활성 후보로 재투입하지 않는다.
   * `src/research/allocator_validation.py`의 `CAPACITY_DAYS = 7.3`, `FixedAllocationPolicy._TABLE`, `ExecutorMode.PAPER_ONLY` 강제 반환 잠금은 변경하지 않는다.
4. **코드 품질 및 워크플로우 표준 (`AGENTS.md`, `AGENT_GUIDELINES.md §P0`):**
   * 모든 수정 파일 상단에 `from __future__ import annotations` 유지.
   * `# type: ignore` 및 빈 `except:` 블록 사용 금지.
   * 코드 주석과 docstring은 한국어로 작성(`P0-7`), 기존 테스트 삭제·`skip` 처리 금지(`P0-4`).
   * 결함 단위별 단일 가설·최소 변경 커밋 분리(`P0-5`) 및 심볼 수정 전 GitNexus `impact` 분석 선행(`P0-8`).

---

## 2. 확정된 수정 대상 결함 및 레드팀 보완 명세 (5건)

선행 감사(`2026-11-15`, `2026-11-16`)에서 제기된 누적 수수료 0원 결함(`_fees`), 2021~2023년 증권거래세율(`kr_guard.py`), 게이트 실패 사유 분리(`measured_failures` vs `not_tested`)는 이미 코드에 반영되어 있으므로 **중복 수정하지 않는다**.

### [RT-NEW-01] High — 백테스트 종료일 잔여 포지션 강제 청산 시 `equity[-1]` 비용 미반영
* **대상 파일:** `src/backtest/engine.py` (`583-626`행), `tests/test_backtest_engine.py`
* **결함 및 레드팀 보완 상세:**
  * 루프 종료 후 마지막 거래일 잔여 포지션을 강제 청산하는 블록(`:598-624`)에서 `_cash`, `_fees`, `trades`에는 매도 비용을 차감하지만, 루프 말미(`:583`)에 기록된 `equity[-1]`을 갱신하지 않아 수익률·샤프·MDD와 거래 원장 손익 합계가 어긋난다.
  * **레드팀 보완:** 만약 거래정지·최소수량 미달 등의 예외 경로로 강제 청산 루프 이후에도 일부 포지션이 `positions`에 잔존한다면 `equity[-1] = float(_cash)` 단순 대입 시 미청산 평가액이 누락된다. 따라서 **청산 후 현금 + 잔여 미청산 포지션 종가 평가액 합계**로 동기화해야 한다.

### [RT-NEW-02] High — `allocator` 전략의 `slots_per_leg` 동시 보유 슬롯 상한 미검증
* **대상 파일:** `src/backtest/engine.py` (`543-549`행), `tests/test_allocator_engine.py`
* **결함 및 레드팀 보완 상세:**
  * `allocator` 진입 검사(`:543-549`)에서 leg 누적 평가액(`leg_value + buy_price * qty > leg_weight * equity[-1]`)만 확인하고 실제 오픈 포지션 개수(`slots_per_leg`)를 확인하지 않아, 기존 종목 주가 하락 시 2슬롯을 초과한 소액 파편화 포지션이 진입한다.
  * **레드팀 보완:** 동일 거래일 내에 동일 leg 후보 종목이 3개 이상 동시에 진입 신호를 발생시킬 때, 루프 내부에서 `positions` 리스트가 즉시 갱신되어 3번째 종목부터 정확히 차단되는지 엣지 케이스를 검증해야 한다.

### [RT-NEW-03] Medium — `scripts/extend_cache.py` 거래일 공백(Gap) Fail-closed 검증 누락
* **대상 파일:** `scripts/extend_cache.py` (`76-127`행), `tests/test_cache_extension.py`
* **결함 및 레드팀 보완 상세:**
  * `find_trading_gap()` 함수가 정의되어 있으나 `extend_cache()` 내부에서 호출되지 않아 중간 거래일 누락 시에도 정상 종료(`exit 0`)된다.
  * **레드팀 보완:** 공백 검출이 **로컬 캐시 파일 디스크 저장(`to_parquet`/`to_csv`) 이후**에 실행되면, 스크립트가 `exit 1`로 중단되더라도 디스크에는 이미 결측 거래일이 포함된 오염된 파일이 덮어써진다. 반드시 **디스크 저장 직전**에 거래일 공백을 검증하여 오염을 원천 차단해야 한다.

### [RT-NEW-04] Medium — `trading_engine/scripts/paper_trade.py` 비정상(0원 OHLC) 봉 무결성 가드 부재
* **대상 파일:** `trading_engine/scripts/paper_trade.py` (`55-94`행), `trading_engine/tests/test_paper_trade.py`
* **결함 상세:**
  * S-003 임계값·공식은 동결한 상태에서, `compute_signals()` 초입에 `open <= 0` 또는 `close <= 0` 봉 유입 시 예외를 발생시키는 무결성 가드가 없어 비정상 데이터 기반 신호 발행을 차단하지 못한다.

### [RT-NEW-05] Low — `src/regime/detector.py` 도달 불가능 분기(Dead Code) 및 `compare_kmomentum_s003.py` 자본 노출률 지표 보완
* **대상 파일:** `src/regime/detector.py` (`113-122`행), `scripts/compare_kmomentum_s003.py` (`102-112`행)
* **결함 상세:**
  1. `detector.py:113-122` 내부의 도달 불가능한 중첩 `if 0.45 <= trend_dir <= 0.55:` 분기를 제거한다.
  2. `compare_kmomentum_s003.py`에서 기존 `exposure_pct` 키를 유지하되 실제 일별 자본 투자 비중 평균인 `capital_exposure_pct` 필드를 추가한다.

---

## 3. 결함별 참조 패치 코드 (Reference Patch Diffs)

AI 에이전트는 아래 패치 구조를 기준으로 실제 파일의 변수명·타입 힌트에 맞춰 적용하고 단위 테스트로 검증한다.

### Patch 1: `src/backtest/engine.py` (`[RT-NEW-01]` & `[RT-NEW-02]`)

```diff
--- a/src/backtest/engine.py
+++ b/src/backtest/engine.py
@@ -541,6 +541,13 @@ def run_backtest(
             if allocator is not None:
                 leg_weight = alloc_weights.get(km_strategy, 0.0)
                 if leg_weight <= 0.0:
                     continue
+                # 동일 leg 내 동시 보유 슬롯 상한(slots_per_leg) 엄격 강제
+                leg_open_count = sum(
+                    1 for p in positions if p.km_strategy == km_strategy
+                )
+                if leg_open_count >= allocator.slots_per_leg:
+                    continue
                 leg_value = sum(
                     p.shares * last_prices.get(p.code, p.entry_price)
                     for p in positions
                     if p.km_strategy == km_strategy
                 )
@@ -621,6 +628,15 @@ def run_backtest(
                 exit_reason="END_OF_BACKTEST",
             )
         )
+    # 마지막 거래일 강제 청산 후 매도 비용 및 잔여 미청산 평가액을 equity[-1]에 동기화
+    if equity:
+        remaining_value = sum(
+            p.shares * last_prices.get(p.code, p.entry_price)
+            for p in positions
+        )
+        equity[-1] = float(_cash + remaining_value)
 
     return compute_summary(
         equity=equity,
```

### Patch 2: `scripts/extend_cache.py` (`[RT-NEW-03]` — 디스크 저장 전 Fail-closed 검증)

```diff
--- a/scripts/extend_cache.py
+++ b/scripts/extend_cache.py
@@ -95,6 +95,16 @@ def extend_cache(
             merged = merged[~merged.index.duplicated(keep="last")].sort_index()
 
+            # 디스크 덮어쓰기 직전 거래일 공백(Gap) 검증 수행 (Fail-closed)
+            gap = find_trading_gap(merged.index, reference_index=etf_index)
+            if gap is not None:
+                logger.error(
+                    "거래일 공백 감지로 캐시 저장 중단: code=%s, gap=%s",
+                    code,
+                    gap,
+                )
+                failed.append(code)
+                continue
+
             # 검증 통과 시에만 로컬 캐시 파일 갱신
             save_cached_frame(cache_path, merged)
```

### Patch 3: `trading_engine/scripts/paper_trade.py` (`[RT-NEW-04]` — S-003 로직 무변경 데이터 무결성 가드)

```diff
--- a/trading_engine/scripts/paper_trade.py
+++ b/trading_engine/scripts/paper_trade.py
@@ -75,6 +75,14 @@ def compute_signals(
     """S-003 v1.0 진입/청산 신호 계산 (임계값 및 규칙 동결)."""
     signals: list[dict] = []
     for code, df in price_map.items():
         if df.empty or len(df) < 21:
             continue
+        # 거래정지·액면분할 등 0원 이하 비정상 OHLC 봉 유입 시 신호 생성 차단
+        recent = df.tail(21)
+        if (recent["open"] <= 0).any() or (recent["close"] <= 0).any():
+            raise ValueError(
+                f"비정상 가격 데이터(0원 이하 OHLC) 감지: code={code}"
+            )
```

### Patch 4: `src/regime/detector.py` (`[RT-NEW-05]` — 도달 불가능 중첩 분기 제거)

```diff
--- a/src/regime/detector.py
+++ b/src/regime/detector.py
@@ -110,16 +110,10 @@ def detect_regime(
     if trend_dir > 0.55:
-        if 0.45 <= trend_dir <= 0.55:
-            return RegimeState.TRANSITION
         return RegimeState.BULL if vol_ratio < 1.2 else RegimeState.HIGH_VOL_BULL
     if trend_dir < 0.45:
-        if 0.45 <= trend_dir <= 0.55:
-            return RegimeState.TRANSITION
         return RegimeState.BEAR if vol_ratio < 1.2 else RegimeState.HIGH_VOL_BEAR
     return RegimeState.TRANSITION
```

### Patch 5: `scripts/compare_kmomentum_s003.py` (`[RT-NEW-05]` — 실제 일별 자본 노출률 추가)

```diff
--- a/scripts/compare_kmomentum_s003.py
+++ b/scripts/compare_kmomentum_s003.py
@@ -100,10 +100,18 @@ def exposure_pct(equity_curve: list[float], invested_curve: list[float]) -> floa
     active_days = sum(1 for inv in invested_curve if inv > 0)
     return round((active_days / len(invested_curve)) * 100.0, 2)
 
+
+def capital_exposure_pct(
+    equity_curve: list[float], invested_curve: list[float]
+) -> float:
+    """일별 총자산 대비 실제 투자 평가액 비중(%) 평균을 산출한다."""
+    if not equity_curve or not invested_curve:
+        return 0.0
+    ratios = [
+        (inv / eq) * 100.0 for eq, inv in zip(equity_curve, invested_curve) if eq > 0
+    ]
+    return round(sum(ratios) / len(ratios), 2) if ratios else 0.0
```

---

## 4. AI 에이전트 단계별 실행 프로토콜 (TDD & Commit Isolation)

에이전트는 아래 6단계를 순차적으로 실행하며, 각 구현 단계는 **실패 테스트 선행 작성(Red) -> 최소 코드 수정(Green) -> 단위 테스트 통과 확인 -> 개별 커밋** 순서를 따른다.

### Phase 0: 사전 컨텍스트 로드 및 영향 분석
1. `sessions/session_latest.json`, `DEVLOG.md`, `AGENT_GUIDELINES.md`를 확인해 작업 브랜치와 보호 파일 목록을 재확인한다.
2. 수정 대상 심볼(`run_backtest`, `extend_cache`, `compute_signals`, `detect_regime`)에 대해 `gitnexus_impact`를 호출해 호출자 및 영향 범위를 기록한다.
3. 베이스라인 테스트 실행으로 초기 상태를 확인한다:
   ```bash
   python -m pytest tests/ -x -q
   PYTHONPATH=trading_engine/src python -m pytest trading_engine/tests -q --no-cov -p no:cacheprovider -o addopts=""
   ```

### Phase 1: `[RT-NEW-01]` 백테스트 종료 청산 `equity[-1]` 동기화
1. `tests/test_backtest_engine.py`에 마지막 거래일에 오픈 포지션이 남아 강제 청산될 때(및 잔여 포지션이 일부 남는 예외 케이스 포함) `result.equity[-1]`이 `initial_capital + sum(t.profit_krw for t in result.trades) + remaining_value`와 일치하는지 검증하는 실패 테스트를 추가한다.
2. Patch 1의 `equity[-1]` 동기화 로직을 적용한다.
3. `python -m pytest tests/test_backtest_engine.py tests/test_allocator_engine.py -q` 실행 후 통과 시 단일 커밋으로 기록한다.

### Phase 2: `[RT-NEW-02]` Allocator `slots_per_leg` 슬롯 상한 엄격 강제
1. `tests/test_allocator_engine.py`에 다음 두 가지 실패 테스트를 추가한다:
   * 이미 `slots_per_leg`(2개) 포지션이 열린 상태에서 주가 하락으로 leg 평가액 여유가 생겨도 3번째 진입이 차단되는지 검증.
   * **동일 거래일 내** 동일 leg 후보 종목 3개가 동시에 진입 신호를 발생시킬 때 최대 2개만 체결되고 3번째 종목은 차단되는지 검증.
2. Patch 1의 `leg_open_count >= allocator.slots_per_leg` 가드를 적용한다.
3. `python -m pytest tests/test_allocator_engine.py tests/test_backtest_engine.py -q` 실행 후 통과 시 단일 커밋으로 기록한다.

### Phase 3: `[RT-NEW-03]` `scripts/extend_cache.py` 거래일 공백 Fail-closed 연결
1. `tests/test_cache_extension.py`에 연장 데이터 병합 시 중간 거래일 공백이 발생하면 **로컬 캐시 파일이 수정되지 않은 상태**에서 `failed`에 기록되고 `SystemExit(1)`로 중단되는지 검증하는 실패 테스트를 추가한다.
2. Patch 2를 적용하여 디스크 저장 직전에 거래일 공백 검사를 실행한다.
3. `python -m pytest tests/test_cache_extension.py -q` 실행 후 통과 시 단일 커밋으로 기록한다.

### Phase 4: `[RT-NEW-04]` `paper_trade.py` 0원 OHLC 봉 차단 가드 추가
1. `trading_engine/tests/test_paper_trade.py`에 `open <= 0` 또는 `close <= 0` 봉이 포함된 데이터프레임 전달 시 예외를 발생시켜 신호 생성을 차단하는 테스트를 추가한다.
2. Patch 3을 적용한다(S-003 신호 계산식 및 임계값 무변경).
3. `PYTHONPATH=trading_engine/src python -m pytest trading_engine/tests/test_paper_trade.py -q --no-cov -p no:cacheprovider -o addopts=""` 실행 후 통과 시 단일 커밋으로 기록한다.

### Phase 5: `[RT-NEW-05]` `detector.py` 죽은 분기 정리 및 `capital_exposure_pct` 추가
1. `src/regime/detector.py`에 Patch 4를 적용하고 `tests/test_regime_state.py`, `tests/test_regime_state_machine.py`로 경계값(`0.45`, `0.55`) 동작 불변을 검증한다.
2. `scripts/compare_kmomentum_s003.py`에 Patch 5를 적용해 `capital_exposure_pct` 산출을 추가하고 기존 `exposure_pct` 출력 키 호환성을 검증한다.
3. 관련 테스트 통과 후 단일 커밋으로 기록한다.

---

## 5. 실거래(`LIVE`) 전환 차단 게이트 및 최종 품질 검증

### 5.1 실거래(`LIVE`) 전환 차단 게이트 (Release Blocker)
현재 시스템은 `ADR-032`에 따라 `ExecutorMode.PAPER_ONLY`로 잠겨 있으므로 운영 리스크가 통제되고 있다. 향후 `PAPER_ONLY` 잠금을 해제하여 실거래(`LIVE`)로 전환하기 전에는 반드시 아래 2가지 선행 아키텍처 결함 해결이 완료되어야 한다:
1. `src/portfolio/manager.py`에 `CircuitBreaker` 인스턴스를 주입하고 `enter()` 호출 시 일일/누적 손실 한도 및 잔고 동기화 실패 차단을 강제할 것.
2. `PortfolioManager.enter()` 및 `IdempotencyGuard`에 종목별 비동기 락(`asyncio.Lock`) 및 SQLite 장애 시 Fail-closed 정책을 적용해 동시성 중복 주문(TOCTOU)을 차단할 것.

### 5.2 최종 품질 게이트 (`AGENT_GUIDELINES.md §7.1, §7.5`)
1. 전체 테스트 스위트·린트·타입 검사를 실행한다:
   ```bash
   python -m pytest tests/ -x -q
   PYTHONPATH=trading_engine/src python -m pytest trading_engine/tests -q --no-cov -p no:cacheprovider -o addopts=""
   python -m ruff check src/ scripts/
   python -m mypy src/ --ignore-missing-imports
   ```
2. `git diff trading_engine/scripts/position_tracker.py`가 **0줄**인지, `trading_engine/scripts/paper_trade.py`의 S-003 임계값이 변경되지 않았는지 확인한다.
3. `gitnexus_detect_changes()`를 호출해 의도치 않은 심볼 영향이 없는지 점검하고, 읽기 전용 독립 리뷰(`review work` 또는 `oracle-reviewer`)로 CRITICAL / HIGH 0건을 확인한 뒤 `DEVLOG.md`에 작업 이력을 기록한다.