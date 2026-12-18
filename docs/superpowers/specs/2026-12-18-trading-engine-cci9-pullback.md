# Trading Engine V2 — KOSPI `CCI9 A2` 눌림목 매수 전략 변경 명세

- 작성일: 2026-12-18
- 규칙: `AGENT_GUIDELINES.md §13` (V2 전략 엔진 개발 규칙)
- 상태: 승인 완료 · 구현·검증 진행

## 1. 변경 파일
- `trading_engine/src/trading_engine/features/engine.py`: `FeatureSnapshot.cci_9` 및 `FeatureEngine.compute()`의 `cci_9 = _cci(df, 9)` **additive** 추가
- `trading_engine/src/trading_engine/strategy/cci9_pullback.py` (신규): `Cci9PullbackCandidate`·`Cci9PullbackEntryPolicy`·`Cci9PullbackExitPolicy`·`create_cci9_pullback()`
- `trading_engine/scripts/run_cci9_kospi_backtest.py` (신규): kospi 개별주 CSV + `CoreRegime v2` `RegimeGate` 어댑터 + Baseline/CCI9 비교 러너
- `trading_engine/tests/test_cci9_pullback.py` (신규): A2 경계·레짐·ATR/MA20/CCI/시간 청산·피처 prefix·Baseline 회귀 테스트
- 본 문서.

## 2. 변경 내용
- **진입**: `cci_9[D-1] <= -100` AND `cci_9[D] > -100` (A2 상향 재돌파) AND **당일 `volume_ratio_20 >= 1.0` (거래량 ≥ 20일 평균 거래량; 결측 시 진입 차단)**; `has_sufficient_history=True`, 미보유. `MarketState.TREND_DOWN/HIGH_VOLATILITY` 차단, `CoreRegime v2` `RegimeGate` 연동 시 `allow_new_entry`/`max_gross_exposure` 차단.
- **슬롯 비교**: 백테스트 러너에서 `slot_count in {1, 5, 10}` (자본을 슬롯 수로 등분, `RiskConfig.max_positions=slot`, `max_position_pct=1/slot`) 결과를 비교한다. `slot_count=None`일 때 기존 Baseline의 10주 고정×레짐 스케일 동작은 불변이다.
- **청산**: ① `pnl <= -2.0 × atr_pct` ATR 손절, ② `close_ma20 < 0` 추세 이탈, ③ `cci_9 > 100` 평균회귀 완료, ④ `bars_since_entry >= 20` 시간손절.
- **진입 방식**: 1회 단일 `BUY` 신호(`allow_pyramiding=False`, 분할 매수 없음 — 1회 100% 정책과 정합).
- **실행 구간**: IS `2020-01-01 ~ 2023-12-31`; OOS `2024-01-01 ~ 2025-12-30`은 Stage 1 통과·승인 전 미열람(러너 `--allow-oos` 전 fail-closed).

## 3. 변경하지 않은 항목
- `strategy/baseline.py` (`create_baseline`, `RsiCciCandidate`, `RsiCciExit`, `ApproveCandidates`) 0줄 변경.
- 기존 `FeatureEngine`의 20개 피처(`rsi_14`, `cci_20`, `ma20/60`, `atr_14` 등) 계산식 0줄 변경.
- 비용 모델, 체결 규칙(ExecutionSimulator), 포트폴리오·리스크 매니저, S-003 paper_trade 스크립트 0줄 변경.
- 리밸런싱/손절 우선순위: 기존 `StrategyEngine` Exit > Entry > HOLD 구조 유지.

## 4. 가설
KOSPI 개별주에서 CCI(9)가 `-100` 이하로 과매도된 후 `-100`을 상향 재돌파하는 `A2` 시점에, `CoreRegime v2` 상승/박스권 레짐과 ATR 손절·MA20 이탈·CCI9 회복 청산을 결합하면 Baseline(RSI14+CCI20) 대비 IS 위험조정 성과가 개선된다.

## 5. 검증 방법
- In-Sample: `2020-01-01 ~ 2023-12-31` (KOSPI 대형주 5종: `000270/000660/005380/005930/035420`, `trading_engine/data/processed/*.csv`)
- Out-of-Sample: `2024-01-01 ~ 2025-12-30` (미열람, 러너 `--allow-oos` 없이는 fail-closed)
- PASS 기준 (§13.5): OOS Net Return 개선 AND OOS Expectancy 개선 AND MDD 악화 `< 20%`; 단일 종목 집중/거래 수 급감 시 FAIL.
- 회귀 검증: 기존 `trading_engine/tests` (`231 passed`) 유지 + 신규 테스트 `tests/test_cci9_pullback.py` 통과 + `ruff`/`mypy` 0 errors.

## 6. IS 검증 결과 (2020-01-01 ~ 2023-12-31, 슬롯 1/5/10, CoreRegime v2 게이트 공통 적용)

| 전략 | 슬롯 | Net Return | MDD | Sharpe | BUY / SELL | 불변식 |
|---|---:|---:|---:|---:|---:|---|
| Baseline (`RSI14+CCI20`) | 1 | +47.06% | 10.51% | 0.88 | 487 / 33 | OK |
| Baseline | 5 | +4.67% | 5.41% | 0.50 | 411 / 64 | OK |
| Baseline | 10 | +2.56% | 2.37% | 0.57 | 411 / 64 | OK |
| CCI9 A2 + 거래량 동반(`vr20>=1.0`) | 1 | -12.92% | 17.07% | -0.67 | 61 / 47 | OK |
| CCI9 A2 + 거래량 동반 | 5 | -2.69% | 3.58% | -0.68 | 61 / 59 | OK |
| CCI9 A2 + 거래량 동반 | 10 | -1.32% | 1.76% | -0.69 | 61 / 59 | OK |

- **IS 판정**: CCI9 A2 전략은 모든 슬롯(`1/5/10`)에서 Baseline 대비 Net Return·Sharpe 열위(음수), MDD도 슬롯 1에서 악화 → **IS FAIL**. 슬롯 수 증가는 동일 전략 내 리스크(변동성/MDD)를 축소하지만 절대 수익도 감소시켰다 (슬롯 1 > 5 > 10 수익, MDD 1 > 5 > 10).
- **OOS**: 미열람(Stage 1 IS 미통과). 최종 판정: **FAIL · 보존(기본 Baseline 유지, CCI9 전략은 선택적 실험 모듈로만 보존)**.
- 검증 명령: `PYTHONPATH=trading_engine/src;. python trading_engine/scripts/run_cci9_kospi_backtest.py --strategy both --slots 1,5,10`
- 결과 파일: `trading_engine/reports/cci9_slots_is_20261218.json`
