# Ensemble Capital Allocator Design (A안)

- 작성일: 2026-11-15
- 근거: `docs/audit/2026-11-15-REDTEAM-STRATEGY-ENSEMBLE.md` F1~F10
- 승인: 사용자 A안 선택 (단계적 구현)
- 목적: 레짐 신호 ON/OFF 앙상블을 자본배분·리스크·검증·생산 게이트 체계로 교체

---

# 1. 문제 정의와 제약

현 구성의 근본 결함은 개별 신호보다 **자본배분·국면 전환·실거래 경로 부재**이다.
알파 신호를 새로 설계하는 것이 아니라, 기존 신호 모듈은 유지하고 그 위의 운용 계층을
재작성한다.

## 목표

- 레짐에 따라 목표 익스포저를 결정하고, 현재 포지션 리스크도 조정한다.
- 레짐 전환은 2일 확인·최소 체류로 휩쏘를 줄인다.
- 실거래 주문 경로는 **검증 게이트 통과 전 사용하지 않는다**(paper only).
- OOS 성과가 아니라 사전 등록·시간축 검증으로만 판정한다.

## 비목표 (Non-goals)

- AVWAP 활성화/복귀 (ADR-033 유지)
- 새 신호 알파·신규 지표 패키지
- OOS 결과로부터의 파라미터 선택
- KIS/Kiwoom 실주문 전송/생산 운영

---

# 2. 아키텍처

```
prices ----> RegimeStateMachine ----> AllocationPolicy ----> PortfolioManager -> PaperBroker
     |                ^                       |                    |
     |                |                       |                    +----- trade log
     |                +-- KOSPI200 ETF        +-- daily loss stop
 indicators        confirm/debounce            +-- drawdown stop
                                          +-- regime flip de-risk
CostModel + tax table + fees ledger + PIT industry/ETF
```

핵심: **Allocator는 신호 대신 자본을 배분한다.** K-모멘텀 신호 함수
(`growth`, `vcp`, `volume_momentum`)와 S-003 프록시 신호는 그대로 재사용하되,
앙상블 플로우에는 사용하지 않는다.

---

# 3. 구성요소

## 3.1 RegimeStateMachine

- 입력: TIGER 200(102110) 일봉(ETF 경로만 사용, 업종분류 룩어헤드 없음)
- 상태: BULLISH_STRONG / BULLISH_WEAK / TRANSITION / RANGE / BEARISH
- 판정:
  - `close > MA200 * 1.02` 가 2일 연속이면 상향 상태, `close < MA200 * 0.98` 가
    2일 연속이면 하향 상태
  - BULLISH_STRONG은 추가로 `trend_strength >= 0.5`(기존 `compute_metrics`)
- 전이: 최소 체류 5거래일, 신규 상태가 확인되기 전까지는 이전 상태 유지
- 산출: `state, since, strength` (no look-ahead, 당일 D+1 시가 결정에만 사용)

## 3.2 AllocationPolicy

| 레짐 | 목표 전체 익스포저 | 활성 전략 | 비고 |
|---|---|---|---|
| BULLISH_STRONG | 0.70 | Growth 40% + VCP 30% | 추세 돌파 |
| BULLISH_WEAK | 0.40 | VCP | 범위 상승 눌림 |
| TRANSITION | 0.30 | Volume Momentum | 단기 수급 |
| RANGE | 0.40 | VCP | 횡보 돌파 |
| BEARISH | 0.00 | - | 신규 진입 없음 |

- 국면별 목표치는 **설계 고정값**이며 OOS 튜닝 금지.
- 익스포저는 목표치 이내에서만 신규 진입.
- 상태 전환 시 목표치 초과분을 다음 리밸런스 주기까지 단계 감축.

## 3.3 Portfolio Risk Manager

- `max_daily_loss_pct: 0.03` — 전일 종가 대비 당일 평가손실이 -3% 이하면 그날 신규 진입 중단
  (기존 포지션은 하위 전략 청산 규칙으로만 정리)
- `portfolio_dd_stop: 0.12` — 고점 대비 종가 순자산 -12% 이하면 전 포지션을 당일 종가에 청산하고,
  국면이 비-BULLISH에서 BULLISH로 **새로 전이할 때만** 재진입을 허용한다.
  `portfolio_dd_stop`는 **전략 손절과 별개**의 레벨이며, 전략별 손절·시간청산 규칙을 대체하지 않는다.

- 개별 종목 청산은 기존 하위 전략 `exit_*`/S-003 D20/-7% 유지
- RegimeStateMachine이 BEARISH로 전이한 경우에도 D+1 종가 기준으로
  포지션 평가를 계속하고, 목표 익스포저 0%를 단계적으로 달성한다.

## 3.4 S003LiveComparator

실전 S-003 유사도를 확인하는 별도 계산기.
- 벤치마크: 실전 고정 5종목(005930, 000660, 005380, 000270, 035420)
- 사이징: 고정 10주, `QUANTITY = 10`
- 비용: KRX 합산 수수료율(`FEE_RATE = 0.000176923`) + `SLIPPAGE_RATE = 0.0005`
- 출력: 기존 프록시 OOS/IS와 **live-fidelity OOS/IS** 비교 표
- 목적: F3 "S-003 프록시≠실전" 괴리 정량화, 실전 대체 신호로 해석하지 않음

## 3.5 Validation & Production Gate

| 게이트 | 조건 |
|---|---|
| WFO OOS Sharpe | ≥ 0.5 |
| OOS 양수 폴드 | ≥ 5/8 |
| 최대 MDD | ≤ 25% |
| 폴드당 거래 | ≥ 20 |
| 두 번째 사이클 | 2015~2020 포함 검증 |
| 최종 OOS | 2026-11-01 이후 동일 규칙 무수정 |
| 배포 | 위 조건 모두 통과 후에만 paper 유지, 실거래는 별도 승인 |

## 3.6 구현 확정 사항 (플랜 단계에서 해석 고정)

- **TRANSITION**: 새 구간이 1일 확인됐지만 아직 2일 확인·최소 체류를 통과하지 못한 대기 상태.
  대기 중에는 이전 확정 상태 대신 `TRANSITION`을 반환해 신규 위험을 30%로 낮춘다.
- **RANGE**: MA200 ±2% 대역 안에서 2일 확인된 상태.
- **BULLISH_STRONG/WEAK**: 상향 대역 2일 확인 시점의 `trend_strength`로 한 번만 분류하고,
  다음 구간 전이까지 그 분류를 유지한다(일별 재분류 금지).
- **AllocationPolicy `legs`**: 전체 자본 대비 절대 비중이다. 합은 `exposure`와 같다.
- **RiskDecision `REDUCE`**: `reduction_pct=1.0`은 전 포지션 전량 청산을 뜻한다.
  국면 전환에 따른 초과 익스포저는 강제 매도가 아니라 **신규 진입 차단**으로만 줄인다.
- **S-003 live-fidelity 벤치마크**: 실전과 동일하게 5종목 **종가 단순평균 지수**의
  20일 수익률을 쓴다(종목별 수익률 평균이 아니다). 비용은 실전 `position_tracker.py`의
  `FEE_RATE=0.000176923`, `TAX_RATE=0.0018`, `SLIPPAGE_RATE=0.0005`, 수량 10주를 쓴다.
- **레짐 기준 자산**: TIGER 200(102110). 데이터가 없으면 합성 지수로 대체하지 않고 실패한다.
- **일간 손실 판정 시점**: `max_daily_loss_pct`는 진입 시점에 확인 가능한 **직전 종가까지의 일간 변화**로
  판정한다(당일 종가는 주문 시점에 미확인). DD 스톱도 직전 종가 순자산으로 판정하고,
  청산은 규칙대로 당일 종가에 실행한다.

---

# 4. 데이터·비용 계층

- `src/collector`에 정지 봉(`open/high/low==0`) 필터 추가(리서치 러너와 동일 규칙)
- `engine.total_fees` 실제 매수·매도 비용 누적(기존 0 버그 수정)
- 2021-2023 실제 매도 세율: 2021 0.23%, 2022 0.23%, 2023 0.20%,
  2024 0.18%, 2025 0.15%, 2026 0.20%
  (기존 리서치의 IS 0.30% 일괄 적용은 보수적 근사였으며, 이번 계층에서 실제 연도표로 교체한다)
- PIT 업종분류를 못 얻으면 **ETF 전용 검증**으로 범위 제한.
- 모든 민감도 설정은 IS에서만 변경 금지, 변경 이력은 리포트에 표.

---

# 5. 인터페이스 제안

```python
@dataclass(frozen=True)
class RegimeState:
    regime: str
    since: date
    trend_strength: float

class RegimeStateMachine(Protocol):
    def evaluate(self, history: pd.DataFrame) -> RegimeState: ...

@dataclass(frozen=True)
class AllocationTarget:
    exposure: float
    legs: dict[str, float]  # strategy -> weight within exposure

class AllocationPolicy(Protocol):
    def target(self, state: RegimeState) -> AllocationTarget: ...

@dataclass(frozen=True)
class RiskDecision:
    action: str          # ENTER / HOLD / REDUCE / STOP_NEW_ENTRIES
    reduction_pct: float  # target exposure reduction to apply

class PortfolioRiskManager(Protocol):
    def evaluate(
        self, state: RegimeState, equity_curve: pd.Series, positions: dict
    ) -> RiskDecision: ...
```

`engine.run_backtest`는 `AllocationPolicy`/`RiskDecision`을 받아 실행한다.
프로덕션은 **paper 브로커와 동일 결정 함수**를 공유한다.

---

# 6. 검증·테스트 전략

- TDD: 실패 테스트 → 최소 구현 → 전체 회귀
- RegimeStateMachine 전이·hysteresis·최소 체류 단위 테스트
- AllocationPolicy 레짐별 weight/exposure 단위 테스트
- RiskManager 일일 손실/드로우다운/국면 감축 시나리오 테스트
- 비용 누적·2021~2023 세율 단위 테스트
- S-003 프록시 vs live-fidelity 결과 차이 문서화
- 실행 재현성: 결과 JSON에 설정 핑거프린트 포함

---

# 7. 단계적 구현 (A안 순서)

1. **D1 데이터·비용**: collector 필터, total_fees, 세율표
2. **D2 RegimeStateMachine + AllocationPolicy**: 상태기계·목표 익스포저
3. **D3 Portfolio Risk Manager**: 국면 감축·DD stop·일간 손실
4. **D4 S-003 live-fidelity**: 실전 5종목·고정 10주 비교
5. **D5 검증·생산 게이트**: WFO·장기·MDD·재현성, paper 경로만 연결
6. (조건 통과 후) **D6 paper-bridge 검증**: 생산 주문 경로 검토, 실거래는 별도 승인

D1~D5가 완료되어도 실거래 전환은 하지 않는다.

---

# 8. 위험·롤백

| 위험 | 완화 |
|---|---|
| 히스테리시스 과도 최적화 | 파라미터는 이 문서 값으로 고정, 성과 개선 이유로 수정 금지 |
| PIT 분류 부재 | ETF 전용 검증 유지, KRX 로그인 실패를 무시하지 않고 기록 |
| allocator와 개별 전략 규칙 충돌 | 개별 `exit_*`는 유지하고 allocator는 익스포저만 관리 |
| paper에서도 리스크 과대 | paper 전환 후에도 실거래 승인 별도 요구 |
| 코드 폭발 | D1~D5 각 작업을 독립 커밋으로 분리, 범위 밖 변경 반려 |

롤백: D3 리스크 계층 비활성화 시 D2까지는 영향 없음. D2 비활성 시 기존
레거시 경로와 단독 전략 백테스트가 그대로 실행 가능해야 한다.

---

# 9. 관련 문서

- `docs/audit/2026-11-15-REDTEAM-STRATEGY-ENSEMBLE.md` (문제 정의 F1~F10)
- `docs/decisions/ADR-033.md` (AVWAP 고도화 대상 보류)
- `docs/research/sector-rotation-long-history-20261115.md` (장기 실패)
