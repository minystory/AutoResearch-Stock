# 컨설팅 레드팀 개선 계획서 (Rev.2) 정합성 리뷰

- **원본**: `docs/audit/2026-11-24-REDTEAM-IMPROVEMENT-PLAN-REV2-CONSULTING.md`
  (SHA256 `5CC7114E75EE74324BDBE842516BF0EE7015697F8650E4B8F61611216D1CE0F0`, 다운로드본과 일치)
- **검증 기준일**: 2026-11-24, 검증 환경: `main` 최신
- **결론**: 현상 5건 중 4건의 문제의식은 유효하나, **참조 패치 5건 중 그대로 적용 가능한 것은 0건**이다.
  전건 어댑테이션이 필요하며, 1건(RT-NEW-03 패치)은 그대로 적용 시 오히려 버그를 만든다.

## 1. 항목별 정합성 판정

| ID | 현상 일치 여부 | 패치 그대로 적용 가능 여부 | 판정 |
|---|---|---|---|
| RT-NEW-01 (equity[-1] 미동기화) | 예. 최종 청산 루프가 `_cash`·`_fees`·`trades`만 갱신하고 `equity[-1]`은 루프 말미 값을 유지한다. 종료 사유는 `TIME_STOP`이며 `END_OF_BACKTEST`는 코드에 없다 | 아니오. `alloc_weights`·`p.shares`·`last_prices`·`END_OF_BACKTEST` 식별자가 코드에 존재하지 않는다 | **조건부 채택 (어댑테이션)** |
| RT-NEW-02 (슬롯 개수 미검증) | 부분. leg 가치 상한·노출 상한·현금 가드·슬롯 사이징은 있으나, 보유 **개수** 대 `slots_per_leg` 검사가 없다. 주가 하락 시 3번째 진입이 가치 상한을 통과할 수 있는 것은 맞다 | 아니오. 동일하게 식별자 불일치 | **조건부 채택 (어댑테이션)** |
| RT-NEW-03 (Gap 미연결) | 예. `find_trading_gap`은 정의만 되고 저장 경로에서 호출되지 않는다 | **아니오. 거부.** 패치가 참조하는 `merged`·`save_cached_frame`·`etf_index`·`logger`가 코드에 없으며, 더 중요하게 달력일 기준 gap 검사를 저장 직전에 그대로 두면 **매주 월요일마다 exit 1 오거부**가 발생한다 | **패치 거부, 대안으로 대체** |
| RT-NEW-04 (0원봉 가드) | 예. `compute_signals`에 결측 심볼용 `DataGapError`는 있으나 0원 OHLC 가드는 없다 | 대체로 예. 행번호만 어긋남(문서 75행 vs 실제 ~90행대). 임계값 무변경 원칙과 충돌 없음 | **채택 (행번호 어댑테이션)** |
| RT-NEW-05 (죽은 분기·중복 노출률) | 예. `detector.py` 중첩 `if 0.45 <= trend_dir <= 0.55` 2건이 도달 불가능함을逐行 확인. `exposure_pct(out, days, start, end)` 시그니처 확인 | 부분. Patch 4의 enum명(`RegimeState.BULL` 등)이 실제(`Regime.BULLISH_TREND` 등)와 다르고, Patch 5의 `(equity_curve, invested_curve)` 시그니처가 실제와 다르다 | **채택 (어댑테이션)** |

## 2. 치명적 불일치 3건 (그대로 적용 시 파손)

1. **존재하지 않는 식별자 (Patch 1·2).** `alloc_weights`, `p.shares`(실제 `p.quantity`),
   `last_prices`(실제 `_position_value(pos, prices, day)` 헬퍼),
   `END_OF_BACKTEST`(실제 `ExitReason.TIME_STOP`)를 그대로 붙이면 수집 시점
   `NameError`/`AttributeError`로 전 테스트가 깨진다.
2. **주말 오거부 (Patch 2, RT-NEW-03).** 제안된 `find_trading_gap(merged.index, ...)` 호출을
   저장 직전에 그대로 두면 정상 주말 공백(금→월 3일)도 gap으로 판정해 매주 월요일
   수집이 `exit 1`로 중단된다. 이미 확인된 사항으로, 현행 코드는 대신 ETF 7일 미갱신
   가드(`is_fresh_enough`)로 막는다. 달력 gap 검사를 fail-closed 경로에 쓰는 것은 금지한다.
3. **enum명 불일치 (Patch 4).** `RegimeState.BULL` / `HIGH_VOL_BULL`은 코드에 없고 실제는
   `Regime.BULLISH_TREND` / `Regime.BEARISH_TREND`이다. 그대로 적용 시 `AttributeError`.

## 3. 거버넌스 검증

- 일치: ADR-032·ADR-033 존재, P0-4/5/7/8 존재, S-003 상수 일치
  (`HOLD_DAYS=20`, `r20>0`, `r5<=-5`, `QUANTITY=10`, `FEE_RATE=0.000176923`,
  `TAX_RATE=0.0018`, `SLIPPAGE_RATE=0.0005`), `CAPACITY_DAYS=7.3`,
  `ExecutorMode.PAPER_ONLY`, `FixedAllocationPolicy._TABLE` 고정값 일치.
- 불일치(경미): `AGENT_GUIDELINES.md`는 `§7-0/7-1/7-2` 번호 체계를 쓰므로 문서의
  `§7.1`, `§7.5` 인용은字面으로 해소되지 않는다(§7 본문은 존재).
- 환경 제약: 이 실행 환경에는 `gitnexus_impact`·`gitnexus_detect_changes` 도구가 없다.
  Phase 0 Step 2는 수동 호출부 추적 + `git diff --stat`으로 대체하고 기록에 명시한다.

## 4. 의견

1. 다섯 결함의 문제의식은 유효하나, 계획서는 **다른 코드베이스 스냅샷 기준으로 작성**된 것으로
   보인다(식별자·시그니처·행번호가 현행과系统性으로 어긋남). 불변 제약·거버넌스 장은 정확하므로
   계획서의 판단 부분은 신뢰하고, 패치 부분은 전건 폐기 후 아래 계획으로 재작성한다.
2. RT-NEW-03은 패치 자체가 버그이므로 대안(ETF 미갱신 가드 유지 + 진단용 gap 출력)으로 대체한다.
3. §5.1 실거래 전환 선행 조건(CircuitBreaker 주입·asyncio 락)은 아키텍처 변경이므로
   이번 수정 계획 범위 밖으로 두고 별도 승인 대상으로 기록한다.

## 5. 수정 계획 (어댑테이션, TDD·결함별 단일 커밋)

### Phase 0: 베이스라인
- `python -m pytest tests/ -x -q`,
  `PYTHONPATH=trading_engine/src python -m pytest trading_engine/tests -q --no-cov -p no:cacheprovider -o addopts=""`,
  `python -m ruff check src/ scripts/`, `python -m mypy src/ --ignore-missing-imports`.
- 호출부 수동 추적(`run_backtest`·`extend_cache`·`compute_signals`·`detect_regime`) 기록으로
  `gitnexus_impact` 대체.

### Phase 1: RT-NEW-01 — 최종 청산 `equity[-1]` 동기화
- 실패 테스트(`tests/test_backtest_engine.py`): 최종일 잔여 포지션 강제 청산 후
  `equity[-1] == _cash + 미청산분 종가평가액` 검증. 정지봉 스킵 케이스 포함.
- 구현: 최종 루프에서 청산된 종목 집합을 추적하고, 루프 후
  `equity[-1] = float(_cash + sum(_position_value(p, prices, last_date) for 미청산분))`.
  식별자는 현행 코드(`quantity`, `_position_value`, `TIME_STOP`)를 사용한다.
- 통과 후 단일 커밋.

### Phase 2: RT-NEW-02 — leg 슬롯 개수 상한
- 실패 테스트(`tests/test_allocator_engine.py`): (a) 2슬롯 보유 + 주가 하락 여유 시
  3번째 차단, (b) 동일 거래일 3후보 → 최대 2체결.
- 구현: 전략 분기 확정 직후
  `leg_open_count = sum(1 for p in positions if (p.km_strategy or strategy) == km_strategy)`,
  `>= allocator.slots_per_leg`이면 `continue`.
- 통과 후 단일 커밋.

### Phase 3: RT-NEW-03 — ETF 미갱신 abort 유지 + 진단 분리
- 실패 테스트(`tests/test_cache_extension.py`): ETF stale(>7일) 시 `failed` 기록 +
  `SystemExit(1)` 검증(네트워크 없이 `_fetch_window` 모킹).
- 구현: 현행 `is_fresh_enough` 가드 유지(신규 코드 없음이면 테스트만 추가).
  `find_trading_gap`은 진단 출력용으로 유지하고 fail-closed 경로에 두지 않는다.
  계획서 문구("저장 직전 gap 검사")는 이 결정으로 정정한다.
- 통과 후 단일 커밋.

### Phase 4: RT-NEW-04 — 0원봉 가드
- 실패 테스트(`trading_engine/tests/test_paper_trade.py`): `open <= 0` 또는
  `close <= 0` 포함 시 예외로 신호 차단 + main `[DATA_GAP]` exit 1 검증.
- 구현: `compute_signals` 초입에 최근 21봉 검사 추가. 예외는 계획서 문구의
  `ValueError`가 아니라 기존 loud-fail 채널인 `DataGapError`를 사용한다 —
  `main()`이 이를 포착해 정상 종료하므로 크론 트레이스백보다 운용 일관성이 높다.
  임계값·공식 무변경은 `git diff` 로 확인한다.
- 통과 후 단일 커밋.

### Phase 5: RT-NEW-05 — 죽은 분기 제거 + 자본 노출률
- `detector.py` 중첩 분기 2건 제거(실제 enum명 사용). 경계값 테스트로 동작 불변 검증.
- `capital_exposure_pct(out, days, start, end)` 추가: trades의
  `entry_price × quantity` 보유 구간에서 일별 투자액을 복원하고
  `equity_curve` 대비 평균 비중(%) 계산. 기존 `exposure_pct` 키·출력 유지.
- 통과 후 단일 커밋.

### Phase 6: 최종 게이트
- 전체 테스트·ruff·mypy, `git diff trading_engine/scripts/position_tracker.py` 0줄 확인,
  S-003 임계값 무변경 확인, `git diff --stat` 점검, DEVLOG 기록.
