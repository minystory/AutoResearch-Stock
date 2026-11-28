# Regime Allocator 자본 가동률·국면/유니버스 한계 개선 제안서 (v4 설계안)

- **작성일**: 2026-11-26 (KST)
- **상태**: 제안(Draft) — 사용자 검토 및 승인 대기
- **선행 문서**:
  - `docs/superpowers/specs/2026-11-15-ensemble-allocator-design.md`
  - `docs/superpowers/specs/2026-11-16-allocator-gate-sizing-fix.md`
  - `docs/superpowers/specs/2026-11-17-allocator-capacity-oos-design.md`
  - `docs/research/allocator-validation-20261117.md`
  - `docs/audit/2026-11-24-REDTEAM-REV2-CONSISTENCY-REVIEW.md`
- **최우선 제약**:
  - S-003(`trading_engine/scripts/paper_trade.py`, `position_tracker.py`) 임계값·규칙은 0줄 변경(FROZEN).
  - 실거래 주문 전환은 본 제안 범위 밖이며, 게이트 통과 전까지 `ExecutorMode.PAPER_ONLY`를 유지한다.
  - OOS 결과를 보고 파라미터를 사후 조정하지 않는다(사전 등록 원칙 준수).

---

## 1. 목적 및 비목표

### 1.1 목적
`Regime Allocator`가 검증 게이트에서 반복적으로 `FAIL` 판정을 받은 핵심 원인인 **(1) 극단적으로 낮은 자본 가동률**, **(2) WFO 창·용량 설계의 구조적 미스매치**, **(3) 현재 시총 상위 200종목 프록시의 생존편향 및 2015~2020 장기 주식 데이터 부재**를 해소하기 위한 단계적 개선안을 정의합니다.

### 1.2 비목표 (Non-goals)
- KIS 실거래 주문 경로 활성화 및 `src/main.py` 등 `DO NOT TOUCH` 파일 수정
- S-003 페이퍼 트레이더 수정
- AVWAP Pullback의 무검증 재활성화 ([ADR-033](../../decisions/ADR-033.md) 유지)
- OOS 수익률을 높이기 위한 임계값 사후 튜닝

---

## 2. 현황 및 근본 원인 진단 (코드·실측 근거)

### 2.1 자본 가동률 저하 (`capital_exposure_pct`: OOS 13.37%, IS 6.14%)

2026-11-26 단일 실행(`docs/research/allocator-validation-20261126.json`)에서 OOS 순수익 `+50.96%` (Sharpe `0.95`, MDD `-11.86%`)가 관측되었으나, 일별 총자산 대비 실제 투자 비중(`capital_exposure_pct`)은 **OOS 평균 13.37%**, **IS 평균 6.14%**에 불과하며, 동일 기간 200종목 등가중 벤치마크(IS `+67.0%`, OOS `+131.4%`) 대비 자본 효율이 현저히 낮습니다. 코드상 확인된 구조적 원인은 다음 4가지입니다.

| 원인 | 코드 위치 | 메커니즘 |
|---|---|---|
| **① 레그·슬롯 구조적 유휴** | `src/portfolio/allocation.py` (`FixedAllocationPolicy._TABLE`) | `BULLISH_WEAK`(0.40)과 `RANGE`(0.40)가 모두 `vcp` 단일 leg(`slots_per_leg=2`)에만 의존합니다. `vcp`는 3회 이상 수축+거래량 고갈+20일 피벗 돌파+RVOL 1.5 조건으로 신호 빈도가 낮아(200종목 3년 OOS 단독 72거래), 자본의 60~100%가 상시 유휴 현금으로 남습니다. |
| **② 다중 leg 폴백 부재** | `src/backtest/engine.py` (L610-630) | `ordered` 순서대로 첫 번째 `BUY`를 고른 뒤 `leg_open_count >= slots_per_leg`이면 **다른 활성 leg(`vcp` 등)의 `BUY` 여부를 검사하지 않고 `continue`로 건너뜁니다.** (`BULLISH_STRONG`에서 `growth` 2슬롯이 찬 상태면 `growth`+`vcp` 동시 신호 종목의 `vcp` 진입이 차단됨) |
| **③ 고가주 정수주 절사 탈락** | `src/backtest/engine.py` (L130-132, L730-739) | `allocator_quantity`가 `(leg_weight * equity / slots_per_leg) // buy_price`를 계산합니다. 초기 자본 1,000만원 기준 슬롯당 배정액은 150만~200만원 수준이므로, 주가가 슬롯 배정액을 넘는 대형 고가주는 `qty = 0`이 되어 매수 자체가 탈락합니다. |
| **④ DD 래치 해제 경직성** | `src/portfolio/risk.py` (L73-82) | 고점 대비 `-12%` 드로다운 도달 시 `REDUCE` 래치가 걸리며, 해제는 **"비-BULLISH → BULLISH 전이"** 시점에만 발생합니다. 강세장 중 일시 조정으로 래치가 걸리면 지수가 다시 상승해도 국면이 바뀌기 전까지 장기간 0% 노출 상태에 묶입니다. |

### 2.2 WFO 게이트 실패 및 검증 규율 틈새

- **소표본 WFO 창 vs 보유 기간**: `scripts/compare_kmomentum_s003.py` 기본 WFO 설정은 `wfo_oos_days=90`(달력일 기준 실제 거래일 `57~64`일)입니다. 전략 평균 보유기간이 `12~18`일이고 `slots_per_leg=2` 제약이 있으므로, 한 폴드에서 현실적으로 소화 가능한 거래 수가 극히 적습니다.
  - 그 결과 v3 공식 검증(`docs/research/allocator-validation-20261117.md`)에서 활성 폴드 14개 중 10개가 용량 기준(`max(2, ceil(활성일 / 7.3))`)에 미달(`active_fold_trades_short`)했고, 폴드별 Sharpe가 `-3.49` ~ `+2.08`까지 극단적으로 흔들렸습니다(활성 평균 `-0.46`, 양수 `4/14`).
- **게이트 누락 실행 혼선**: `docs/research/allocator-validation-20261126.json`은 Rev.2 패치 이후 단일 IS/OOS만 수행되고 `"wfo": []`, `gate` 키가 비어 있어 공식 판정 근거로 사용할 수 없습니다.

### 2.3 유니버스 생존편향 및 장기 데이터 부재

- **생존편향**: 현재 `proxy-*.json`은 실행 시점 시총 상위 200종목(보통주)으로 고정 구성되어 상장폐지·시총 하락 이탈 종목이 배제됩니다. DB 계층에는 `src/collector/universe_history.py`(`UniverseHistoryCollector`, `HistoricalUniverse`)가 이미 존재하지만, `build_snapshot()`이 실행 당일 스냅샷만 적재하도록 구현되어 있어 백테스트의 시점별(Point-in-Time) 유니버스 공급에 연결되지 않았습니다.
- **장기 주식 데이터 부재**: 현재 캐시는 `2021-01` 이후 일봉만 보유하여 `long_history_missing`이 해소되지 못했습니다(`102110.pkl` ETF 프록시만 2015~2020 분포 참고용으로 존재).

---

## 3. 개선 제안 설계 (3개 트랙)

> 원칙: 기존 `FixedAllocationPolicy` 및 v3 결과의 재현성을 훼손하지 않도록, 신규 정책·모드는 별도 클래스/플래그(`AllocationPolicyV4`, `overlay_etf` 등)로 분리하여 A/B 비교가 가능하게 구현합니다.

### Track 1. 자본 가동률 및 배분 구조 개선

#### 1-A. 다중 leg 폴백 매칭 수정 (`src/backtest/engine.py`)
- **변경**: `strategy == "allocator"` 진입 평가 시, `leg_open_count < allocator.slots_per_leg` 조건을 **후보 leg 필터링 단계 내부로 이동**합니다.
- **기대 효과**: `growth` 2슬롯이 이미 가득 찬 상태에서 `growth`와 `vcp` 조건을 동시에 만족하는 종목이 등장했을 때 `vcp` 슬롯이 비어 있으면 정상 진입이 가능해집니다.

#### 1-B. 유휴 현금 활용 및 국면 배분 구조 개선 (사전 등록 후보 2안)

OOS 결과를 보지 않고 아키텍처 관점에서 아래 두 정책 옵션을 사전 등록하여 **IS(2021~2023) 및 신규 2015~2020 구간에서 먼저 검증**한 뒤 단일 최종안을 선택합니다.

- **Option 1 (순수 주식 다변화형 — `PolicyV4PureEquity`)**:
  - `BULLISH_WEAK`(0.50): `growth 0.25 + vcp 0.25` (VCP 단독 의존 해소, 상승 추세 지속 구간에서 Growth 참여 허용)
  - `RANGE`(0.40): `vcp 0.40` 유지 (단, `slots_per_leg = 3`으로 확장하여 단일 종목 쏠림 완화 및 진입 기회 분산)
  - `TRANSITION`(0.30): `volume_momentum 0.30` 유지
  - `BULLISH_STRONG`(0.80): `growth 0.45 + vcp 0.35` (`slots_per_leg = 3`)
- **Option 2 (Core-Satellite 유휴현금 ETF 오버레이 — `PolicyV4CoreOverlay`)**:
  - 주식 알파 leg의 목표 비중과 별개로, **주식 신호 부재로 인해 미투자된 목표 익스포저 잔여분**(`max(0, target.exposure - equity_invested_pct)`)의 일정 비율(예: `50%` 또는 `100%`)을 레짐 기준 지수 ETF(`102110` TIGER 200) 패시브 포지션으로 보유합니다.
  - 신규 주식 `BUY` 신호가 발생하면 익일 시가에 ETF를 필요분만큼 매도(유동성 확보)하고 주식을 매수하며, `BEARISH` 전이 또는 `PORTFOLIO_STOP` 시에는 ETF도 동일 규칙으로 전량 청산합니다.
  - **비용 규칙**: 국내 주식형 ETF 매도세 면세 여부를 실제 세제 또는 보수적 주식 동일 세율 중 하나로 사전 명시해 비교합니다.
  - **기대 효과**: K-Momentum 개별 주식 신호가 드문 구간에서 상승장 베타(`+131.4%`)와의 과도한 괴리를 줄이고 자본 가동률을 구조적으로 `40~70%` 목표치에 근접시킵니다. 단, `attribution.py`(`decompose_returns`)를 통해 **순수 잔여 알파(`residual_edge_ratio`, `alpha_t_stat`)가 훼손되지 않는지** 반드시 분리 검증합니다.

#### 1-C. 고가주 `qty=0` 탈락 가드
- **문제**: 자본 1,000만원 기준 `slot_notional`(약 150~200만원)을 초과하는 고가주는 `qty = 0`이 됩니다.
- **제안**: 백테스트 기준 자본 규모를 실제 운용 목표 자본(예: 5,000만원 또는 1억원)으로 명시적 파라미터화하거나, 1,000만원 소액 테스트 시에는 `prev_close > slot_notional` 종목을 후보 스캔 단계에서 명시적으로 로깅·제외(`PRICE_EXCEEDS_SLOT`)하여 "기회 부족"과 "단가 제약"을 분리 계측합니다.

#### 1-D. `PortfolioRiskManager` DD 래치 안전 복귀 경로
- **현행**: 비-BULLISH → BULLISH 전이 시에만 래치 해제.
- **제안**: 기존 해제 조건을 유지하되, **동일 BULLISH 국면 내에서도** `래치 발동 후 최소 쿨다운 20거래일 경과 AND 시장 지수 > 20일 이동평균 AND 직전 5일 변동성 정상화`를 만족하면 1단계(목표 노출의 50% 상한)로 부분 복귀하는 2차 해제 옵션(`dd_recovery_cooldown_days`)을 사전 등록 실험군으로 비교합니다.

---

### Track 2. WFO 창 및 검증 게이트 정비

| 항목 | 현행 (v3) | 개선안 (v4) | 사유 |
|---|---|---|---|
| **WFO OOS 창** | `90` 달력일 (`57~64` 거래일) | **`180` 달력일 (`~120` 거래일), `step=90`일** (또는 비중첩 `180`일) | 평균 보유 `12~18`일 전략에서 폴드당 최소 `15~25`건 이상의 거래 표본을 확보해 Sharpe 분산을 안정화합니다. |
| **용량 게이트 공식** | `max(2, ceil(active_days / 7.3))` | `slots_per_leg` 변경 시 `CAPACITY_DAYS = avg_hold_days / slots_per_leg` 재등록 (단, 2021~2023 IS 실측치만 사용) | OOS 결과를 보고 게이트 기준을 맞추는 사후 튜닝을 원천 차단합니다. |
| **잔여 알파 검증** | 미연결 | `src/research/attribution.py` (`decompose_returns`) 필수 실행 | ETF 오버레이/노출 확대 시 단순 시장 베타 추종인지, 통계적으로 유의한 잔여 알파(`alpha_t_stat >= 2.0`, `residual_edge_ratio`)가 존재하는지 판별합니다. |
| **실행 규율 강제** | `wfo` 생략 가능 | 리포트 생성 스크립트가 `wfo` + `apply_allocator_gate.py`를 단일 파이프라인으로 실행 | `2026-11-26` JSON처럼 `wfo: []`, `gate` 누락 JSON이 공식 성과로 오인되는 것을 방지합니다. |

---

### Track 3. Point-in-Time 유니버스 & 2015~2020 장기 캐시 구축

#### 3-A. Point-in-Time (PIT) 유니버스 공급 파이프라인
1. **과거 시점 시총 상위 200 재구성 스크립트 신설 (`scripts/build_pit_universe.py`)**:
   - KRX/pykrx 일자별 시가총액 데이터(월말 또는 분기말 리밸런스 기준일 `2015-01` ~ `2026-11`)를 수집해 상장폐지 종목을 포함한 당시 기준 KOSPI 시총 상위 200 보통주 스냅샷(`data/universe_pit/kospi200_pit.json`)을 생성합니다.
   - DB 운영 환경에서는 `src/collector/universe_history.py`의 `UniverseHistoryCollector`가 특정 기준일(`asof`)을 인자로 받아 `listed_date`/`delisted_date` 및 시총 스냅샷을 누적 적재할 수 있도록 인터페이스를 확장합니다.
2. **백테스트 엔진 연동 (`make_universe`)**:
   - `scripts/compare_kmomentum_s003.py`가 단일 `tickers` 리스트 대신 PIT 스냅샷 매핑(`date -> list[str]`)을 선택적으로 받을 수 있게 확장합니다.
   - 기존 보유 포지션이 리밸런스 시점에 상위 200에서 탈락하더라도, 해당 종목의 일봉이 존재하는 한 **기존 청산 규칙에 따라 정상 청산**하고 **신규 진입 후보에서만 제외**합니다(강제 청산 왜곡 방지).

#### 3-B. 2015~2020 장기 일봉 캐시 확장
- `scripts/extend_cache.py`에 `--start-date 2015-01-01` 역방향 수집 옵션을 추가하고, PIT 유니버스에 포함된 종목(상장폐지 포함) 및 `102110.pkl`의 OHLCV를 확보합니다.
- `run_backtest`의 정지 봉 필터(`open/high/low <= 0` 제외) 및 상장폐지 최종 거래일 청산 처리(잔존가치 0 또는 최종 거래가 청산)를 단위 테스트로 검증합니다.
- 이를 통해 `allocator_validation.py`의 `long_history_ok`를 ETF 프록시가 아닌 **실제 주식 백테스트(2015~2020)** 로 판정합니다.

---

## 4. 단계별 실행 로드맵 및 통과 기준

```text
Phase 0 (기준선 확정) ──▶ Phase 1 (데이터/PIT 구축) ──▶ Phase 2 (Allocator v4 구현·IS 비교) ──▶ Phase 3 (1회성 OOS·WFO·게이트 판정)
```

| 단계 | 작업 내용 | 산출물 및 완료 조건 |
|---|---|---|
| **Phase 0** | 현재 워킹 트리의 `compare_kmomentum_s003.py` 기준(`2026-11-26`)으로 WFO + `apply_allocator_gate.py`를 완결 실행 | `docs/research/allocator-validation-20261126.json`의 `wfo`·`gate` 채움 및 v3 대비 변동 원인 확정 |
| **Phase 1** | 2015~2020 장기 OHLCV 캐시 확장 + PIT 코스피200 유니버스(`kospi200_pit.json`) 구축 | `2015~2026` 전 구간 정지봉·상장폐지 테스트 통과, 생존편향 제거 전/후 벤치마크 비교표 확보 |
| **Phase 2** | ① 다중 leg 폴백 버그 수정, ② 고가주 탈락 계측, ③ `PolicyV4PureEquity` vs `PolicyV4CoreOverlay` 구현 (IS 2021~2023 + 2015~2020 구간에서만 평가) | `tests/` 신규 단위/통합 테스트 추가, OOS 2024~2026 데이터 미참조 상태에서 최종 v4 정책 1개 확정 및 동결 |
| **Phase 3** | 확정된 v4 정책으로 **OOS(2024~2026) 단 1회 실행**, WFO(180일 OOS 창), `attribution.py` 잔여 알파 분해, `apply_allocator_gate.py` 최종 게이트 판정 | `gate_passed == True` 및 `alpha_t_stat`, `capital_exposure_pct` 개선 여부 확인. 실패 시 사후 튜닝 없이 `paper_only` 유지 |

---

## 5. 거버넌스 및 리스크 체크리스트

- [ ] **GitNexus 영향도 분석**: Phase 2에서 `src/backtest/engine.py`, `src/portfolio/allocation.py`, `src/portfolio/risk.py` 수정 전 반드시 `gitnexus_impact` 실행
- [ ] **OOS 데이터 격리**: Phase 2 설계·선택 과정에서는 2024-01-01 이후 데이터를 절대 참조하지 않음
- [ ] **S-003 격리 유지**: `trading_engine/scripts/paper_trade.py` 및 `position_tracker.py` 수정 0줄
- [ ] **실거래 보호**: 게이트 통과 여부와 무관하게 `ExecutorMode.PAPER_ONLY`를 코드에서 제거하지 않음 (실거래 브리지 연결은 별도 ADR 및 사용자 승인 필요)
- [ ] **소스 트리 경계**: 모든 변경은 `src/`(백테스트·리서치·수집·포트폴리오) 및 `scripts/` 범위 내에서 수행하며, `trading_engine/src/`와 API 혼용 금지
