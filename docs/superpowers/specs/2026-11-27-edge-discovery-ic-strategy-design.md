# 엣지 전략 발굴(Rank IC · 단기 평균회귀 · 수급/단면 팩터) 설계서

- **작성일**: 2026-11-27 (KST)
- **상태**: 승인 기반 설계(Draft) — 구현 계획 연계
- **선행 근거**:
  - `docs/research/k-momentum-vs-s003-20261113.md` (OHLCV 단독 전략 한계, S-003 WFO 부호 안정성 1위)
  - `docs/research/sector-rotation-stocks-20261114.md` (동일 바스켓 `hold` > `AVWAP` 타이밍)
  - `docs/research/sector-rotation-long-history-20261115.md` (단순 가격 모멘텀의 장기 WFO 손익분기)
  - `docs/superpowers/plans/2026-11-16-k-momentum-edge-verification.md` (플라시보·비용 스윕·지터 개념)
  - `src/research/attribution.py` (`decompose_returns` 잔여 알파 검증기)

---

## 1. 목적 및 비목표

### 1.1 목적
가격·거래량(OHLCV) 차트 패턴만 조합하던 기존 방식에서 벗어나, **(1) 신호의 순수 예측력(Rank IC) 선검증**, **(2) KRX 수급·DART 공시(PIT)·단기 평균회귀·단면 멀티팩터 등 이질적 알파 후보 탐색**, **(3) 플라시보·비용 2배·지터·잔여 알파 스트레스 게이트**로 이어지는 3계층 엣지 발굴 파이프라인을 구축합니다.

### 1.2 비목표 (Non-goals)
- S-003(`trading_engine/scripts/paper_trade.py`, `position_tracker.py`) 임계값/규칙 변경 (FROZEN)
- KIS 실거래 주문 경로 활성화 (`ExecutorMode.PAPER_ONLY` 유지)
- OOS(`2024-01-01` 이후) 수치를 참고한 전략/파라미터 탐색 및 사후 튜닝 (탐색은 IS 구간에서만 수행)
- AVWAP Pullback의 무검증 재활성화 (`ADR-033` 유지)

---

## 2. 아키텍처 (3계층 Fast-Fail 파이프라인)

```text
[데이터 계층] OHLCV + KRX 외국인/기관 수급(pykrx) + DART 공시(PIT)
      │
      ▼
[Layer 1: Rank IC 하네스] (src/research/factor_ic.py)
  - D일 종가 스코어 → D+1 시가 진입 → D+1+H 종가 수익률 (룩어헤드 0)
  - Fast-Fail Gate: |mean_ic| >= 0.02 AND |ic_t_stat| >= 2.0 미달 시 즉시 폐기
      │ (통과 후보만 승격)
      ▼
[Layer 2: 이질적 전략 후보군]
  - (A) short_reversion: 추세/유동성 필터 + 단기 과매도(3~5일 반등 회수)
  - (B) risk_adj_momentum: 위험조정 모멘텀 단면 Top-K + 턴오버 버퍼
  - (C) flow_drift: 외국인+기관 순매수 강도 + DART PIT 부정적 스크리닝
      │
      ▼
[Layer 3: 엣지 스트레스 게이트] (src/research/edge_stress.py)
  1) 동일 회전율 플라시보(다중 시드) 우위
  2) 거래비용 2배(수수료·슬리피지 2x, 매도세 고정) 양의 기대값
  3) 단일 변수 지터(±15~20%) 기대값 동부호
  4) attribution.py 기준 시장(102110) 베타 차감 잔여 알파 alpha_t_stat >= 2.0
      │
      ▼ (4개 전건 통과 전략만)
  Allocator 신규 leg 후보 등록 및 OOS 단 1회 동결 검증 자격 부여
```

---

## 3. 세부 설계

### 3.1 Layer 1: Rank IC & 5분위 스프레드 하네스 (`src/research/factor_ic.py`)
- **수익률 정렬 규칙 (No Look-Ahead)**:
  - 시그널 기준일 `D` 종가까지 관측 가능한 정보로 팩터 스코어를 산출합니다.
  - 미래 수익률은 `D+1` 거래일 **시가(`open`)** 대비 `D+1+H` 거래일 **종가(`close`)** 수익률로 계산합니다(`H ∈ (1, 5, 10, 20)`).
  - `D+1`이 거래정지(0원봉)이거나 상한가(`is_limit_up`)인 표본은 실제 매수 불가능하므로 수익률 표본에서 `NaN` 처리해 과대평가를 막습니다.
- **횡단면 지표**:
  - 유효 종목 수 `min_cross_section = 10` (단위 테스트 오버라이드 가능) 미만 또는 상수 스코어 일자는 제외합니다.
  - 일별 Spearman Rank IC 시계열에서 `mean_ic`, `ic_std`, `ic_ir`, `ic_t_stat` 및 5분위(`Q5 - Q1`) 일평균 초과수익률(bps)을 계산합니다.
- **Fast-Fail 판정**: 사전 등록 기준 `any(abs(mean_ic) >= 0.02 and abs(ic_t_stat) >= 2.0)`을 만족하지 못하면 전략 백테스트 단계로 넘기지 않습니다.

### 3.2 Layer 2: 알파 후보 3종 (`src/rule_engine/alpha_candidates.py`, `src/backtest/cross_sectional.py`, `src/collector/investor_flow.py`)

#### (A) `short_reversion` — 일반화 단기 평균회귀
- **대상**: 유동성·장기추세 필터(`close > MA120`, 20일 평균 거래대금 `>= 50억원`, 0원봉 제외) 통과 종목.
- **진입 조건 (D일 종가)**: `RSI(2) < 15` AND 5일 수익률 `r5 <= -5.0%` (추세 내 단기 급락 과매도).
- **청산 조건 (우선순위 순)**:
  1. 종가 기준 `-5%` 손절 (`STOP_LOSS`)
  2. `close > MA(5)` 회복 시 당일 종가 청산 (`TAKE_PROFIT` / 평균회귀 완료)
  3. 보유 거래일 `>= 5`일 도달 시 당일 종가 청산 (`TIME_STOP`)
- **특징**: S-003(`r20>0, r5<=-5`, D20 보유)의 원리를 다종목·단기 회전(3~5일)으로 일반화해 추세추종(`Growth`/`VCP`)과 낮은 상관관계를 확보합니다.

#### (B) `risk_adj_momentum` — 위험조정 단면 모멘텀 + 턴오버 버퍼
- **스코어**: `60일 수익률 / max(20일 일간수익률 표준편차 * sqrt(252), 1e-6)` (고베타 급락주 페널티).
- **리밸런싱 (`src/backtest/cross_sectional.py`)**:
  - 리밸런스 주기 `rebalance_days = 10` (또는 `20`) 거래일, 목표 보유 수 `top_k = 10`, 버퍼 순위 `buffer_rank = 25`.
  - 기존 보유 종목은 순위가 `buffer_rank` 이내면 매도하지 않고 유지해 매도세(`0.15~0.23%`) 및 슬리피지(`0.2%/side`) 누수를 억제합니다.
  - 한국 거래비용 모델(`CostModel` + 연도별 매도세)과 0원봉/상한가 매수 차단(`kr_guard`)을 동일 적용합니다.

#### (C) `flow_drift` — KRX 외국인·기관 수급 + DART PIT 부정적 필터
- **수급 데이터 (`src/collector/investor_flow.py`)**:
  - `pykrx.stock.get_market_trading_value_by_date`로 일별 외국인·기관 합산 순매수 대금(`foreign_net`, `inst_net`)을 수집·캐싱(`.pkl` 또는 Parquet).
  - 스코어: `flow_score = (최근 5일 외국인+기관 합산 순매수) / max(20일 평균 거래대금, 1.0)`.
- **DART PIT 부정적 스크리닝 (`pit_negative_filter`)**:
  - 재무/공시 레코드는 반드시 `available_date <= decision_date` 인 항목만 참조합니다(미래정보 누출 차단).
  - 최근 결산/분기 영업이익 적자 또는 부채비율 과다(예: `> 300%`)·자본잠식 등 tail-risk 종목을 후보군에서 배제합니다.
- **진입/청산**: `flow_score` 상위 + `close > MA(20)` + `RSI(14) < 70`, 청산은 `EMA(20)` 이탈 또는 `2 * ATR` 손절 / 15일 시간 청산.

### 3.3 Layer 3: 엣지 스트레스 게이트 (`src/research/edge_stress.py`)
- **플라시보 비교**: 대상 전략의 실제 거래 횟수/평균 보유기간에 맞춘 진입 확률로 무작위 진입 백테스트를 다중 시드(`seeds=(7, 17, 29, 43, 59)`) 실행해 중앙값 Sharpe·순수익을 비교합니다.
- **비용 2배 스윕**: `mults=(1.0, 1.5, 2.0)`을 수수료(`commission_rate`)와 슬리피지(`slippage_rate`)에 적용(법정 매도세율은 연도표 고정)해 `2.0x`에서도 순수익 > 0 및 기대값 > 0 여부를 판정합니다.
- **단일 변수 지터**: 전략별 핵심 임계치 1개만 이웃 값으로 변경(예: `short_reversion`의 `RSI2 ∈ {10, 15, 20}`, `risk_adj_momentum`의 `top_k ∈ {8, 10, 12}`)하여 전 이웃 기대값이 양(+)으로 유지되는지 확인합니다.
- **잔여 알파 (`attribution.py`)**: `decompose_returns()`로 시장(`102110`) 베타를 제거한 `alpha_annualized > 0` 및 `alpha_t_stat >= 2.0`을 검증합니다.

---

## 4. 검증 및 승격 규칙

1. 모든 탐색 및 파라미터 선택은 **IS 구간(`2021-01-01~2023-12-31`, 필요 시 `2015~2020`)** 에서만 수행합니다.
2. Layer 1(Rank IC) 탈락 팩터는 Layer 2로 넘기지 않고 리포트에 탈락 사유만 기록합니다.
3. Layer 3(4대 스트레스 게이트)을 모두 통과한 전략만 `OOS(2024-01-01~)` 단 1회 검증 및 `Allocator` 신규 leg 편입 후보로 상정합니다.
