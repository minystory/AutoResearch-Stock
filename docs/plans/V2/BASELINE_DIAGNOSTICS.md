# BASELINE_DIAGNOSTICS.md

# Baseline Diagnostics

## 1. 문서 목적

본 문서는 `BASELINE v1` 전략의 성과를 개선하기 전에, 현재 전략이 실제로 어떤 방식으로 수익과 손실을 발생시키는지 정량적으로 분석하기 위한 진단 모듈의 개발 가이드다.

본 단계의 목적은 전략을 개선하는 것이 아니다.

```text
BASELINE v1
    ↓
모든 거래 기록
    ↓
MFE / MAE 분석
    ↓
Gross P&L / Trading Cost 분해
    ↓
Exit Reason 분해
    ↓
Entry Quality 분석
    ↓
전략의 실제 문제점 규명
```

진단 결과가 나오기 전에는 RSI, CCI, 진입 조건, 청산 조건, 포지션 사이징을 변경하지 않는다.

---

# 2. Baseline v1 기준

## 2.1 대상 전략

```text
Strategy:
    RSI(35) + CCI(-100) Mean Reversion
```

진입 조건:

```text
RSI < 35
AND
CCI < -100
```

나머지 진입 및 청산 규칙은 Baseline v1 구현을 그대로 사용한다.

---

## 2.2 검증된 Baseline 결과

```text
Symbol:        005930
Name:          삼성전자
Period:        2020-01-02 ~ 2024-12-30

Initial Cash:  ₩10,000,000
Final Equity:  ₩9,886,569

Net Return:    -1.13%
Profit:        -₩113,431

Trades:        51 round-trip
Tests:         113/113 PASS
```

이 수치는 모든 진단 결과의 기준선이다.

---

# 3. 절대 원칙

## 3.1 진단 모듈은 전략을 변경하지 않는다

진단 모듈은 다음을 변경하면 안 된다.

```text
❌ Entry condition
❌ Exit condition
❌ Stop loss
❌ Take profit
❌ Position sizing
❌ Portfolio allocation
❌ Execution model
❌ Cost model
```

진단은 기존 Backtest 결과를 분석해야 한다.

---

## 3.2 동일한 거래 결과를 사용한다

진단용 백테스트는 Baseline 백테스트와 다음 조건이 동일해야 한다.

```text
동일한 데이터
동일한 기간
동일한 초기 자본
동일한 전략
동일한 비용 모델
동일한 실행 규칙
동일한 포트폴리오 설정
```

진단 결과를 위해 별도의 거래 로직을 재구현하지 않는다.

---

## 3.3 데이터 누수 금지

진단에서 사용하는 데이터는 거래 시점 이후의 정보를 진입 판단에 사용해서는 안 된다.

다음은 분석용으로만 허용된다.

```text
Entry 이후의 MFE
Entry 이후의 MAE
Entry 이후의 최대 수익
Entry 이후의 최대 손실
```

단, 이것들은 과거 거래의 사후 분석 결과이며 실제 전략의 진입 판단에 사용하지 않는다.

---

# 4. 진단 파이프라인

```text
BacktestResult
      ↓
Trade Records
      ↓
Market Data Lookup
      ↓
Trade Diagnostics
      ↓
┌──────────────────────┐
│ MFE / MAE Analysis   │
├──────────────────────┤
│ Cost Decomposition   │
├──────────────────────┤
│ Exit Analysis        │
├──────────────────────┤
│ Entry Analysis       │
├──────────────────────┤
│ Holding Analysis     │
└──────────────────────┘
      ↓
Diagnostic Report
```

---

# 5. TradeDiagnostic 데이터 모델

각 거래는 다음 정보를 보유해야 한다.

## 5.1 기본 거래 정보

```python
@dataclass
class TradeDiagnostic:
    trade_id: str
    symbol: str

    entry_date: date
    exit_date: date

    entry_price: Decimal
    exit_price: Decimal

    quantity: int
    holding_days: int
```

---

## 5.2 전략 정보

```python
    entry_reason: str
    exit_reason: str

    entry_rsi: float | None
    entry_cci: float | None
```

`entry_rsi`, `entry_cci`는 진입 시점에 실제로 계산된 FeatureSnapshot에서 가져온다.

진단 모듈이 다시 계산하지 않는다.

---

## 5.3 수익률 정보

```python
    gross_return_pct: float
    net_return_pct: float

    gross_pnl: Decimal
    net_pnl: Decimal

    total_cost: Decimal
```

정의:

```text
Gross P&L
    = 비용 차감 전 거래 손익

Total Cost
    = Commission
    + Tax
    + Slippage

Net P&L
    = Gross P&L - Total Cost
```

검증:

```text
Net P&L == Gross P&L - Total Cost
```

허용 오차:

```text
Decimal quantization 기준
```

---

# 6. MFE / MAE 분석

## 6.1 정의

### MFE

Maximum Favorable Excursion.

진입 후 거래가 기록한 최대 유리한 가격 움직임.

Long position 기준:

```text
MFE%
    = (highest_high_after_entry - entry_price)
      / entry_price
      × 100
```

---

### MAE

Maximum Adverse Excursion.

진입 후 거래가 기록한 최대 불리한 가격 움직임.

Long position 기준:

```text
MAE%
    = (lowest_low_after_entry - entry_price)
      / entry_price
      × 100
```

MAE는 음수로 저장한다.

예:

```text
entry = 100
low   = 96

MAE = -4%
```

---

## 6.2 기간별 MFE / MAE

다음 기간을 기록한다.

```text
MFE:
    mfe_1d
    mfe_3d
    mfe_5d
    mfe_10d
    mfe_total

MAE:
    mae_1d
    mae_3d
    mae_5d
    mae_10d
    mae_total
```

데이터가 충분하지 않은 경우:

```text
None
```

을 사용한다.

미래 데이터를 앞당겨 채우지 않는다.

---

# 7. Gross P&L / Cost Decomposition

현재 Baseline의 손실 원인을 분리한다.

## 7.1 필수 집계

```text
Gross P&L
Total Commission
Total Tax
Total Slippage
Total Cost
Net P&L
```

출력 예:

```text
Gross P&L:       +₩XXX,XXX
Commission:      -₩XX,XXX
Tax:             -₩XX,XXX
Slippage:        -₩XX,XXX
Total Cost:      -₩XX,XXX
Net P&L:         -₩113,431
```

---

## 7.2 비용 기여도

다음 비율을 계산한다.

```text
Cost / Gross Trading Volume
Cost / Initial Capital
Cost / Absolute Gross P&L
```

주의:

`Cost / Gross P&L`은 Gross P&L이 음수일 수 있으므로 보조 지표로만 사용한다.

---

## 7.3 진단 목적

다음 두 경우를 구분한다.

### Case A — Strategy Edge 존재

```text
Gross P&L > 0
Net P&L < 0
```

해석:

```text
전략의 방향성은 존재하지만
거래비용이 Edge를 소진
```

---

### Case B — Strategy Edge 부재

```text
Gross P&L < 0
Net P&L < Gross P&L
```

해석:

```text
비용 문제가 아니라
전략 자체의 수익 구조를 검토해야 함
```

---

# 8. Exit Reason 분석

모든 거래를 Exit Reason별로 분류한다.

```text
Exit Reason
    ├── STOP_LOSS
    ├── TAKE_PROFIT
    ├── SIGNAL_EXIT
    ├── TIME_EXIT
    └── OTHER
```

실제 구현에서 사용하는 Enum을 우선한다.

진단 모듈이 새로운 Exit Reason을 임의로 생성하지 않는다.

---

## 8.1 Exit별 필수 지표

```text
Exit Reason
Trades
Win Rate
Avg Net Return
Median Net Return
Total Net P&L
Avg MFE
Avg MAE
Avg Holding Days
```

예:

```text
Exit Reason       N     Avg Ret     MFE      MAE
-------------------------------------------------
STOP_LOSS         XX    -X.XX%      X.XX%   -X.XX%
TAKE_PROFIT       XX    +X.XX%      X.XX%   -X.XX%
SIGNAL_EXIT       XX    +X.XX%      X.XX%   -X.XX%
```

---

# 9. Entry Quality 분석

현재 전략은:

```text
RSI < 35
AND
CCI < -100
```

조건을 만족하는 시점에 진입한다.

진단에서는 해당 조건이 실제로 어떤 결과를 냈는지 분석한다.

---

## 9.1 Entry Feature Distribution

진입 시점의 다음 값을 기록한다.

```text
RSI
CCI
Close
Volume
Volume Ratio
ATR
ATR%
MA20
Close / MA20
```

Feature가 실제 Baseline에 존재하지 않는 경우 추가 계산하지 않는다.

기존 FeatureSnapshot에 존재하는 값만 사용한다.

---

## 9.2 RSI 구간별 성과

```text
RSI < 25
25 ≤ RSI < 30
30 ≤ RSI < 35
```

각 구간:

```text
Trades
Win Rate
Avg Return
Median Return
Avg MFE
Avg MAE
```

목적:

```text
더 깊은 과매도가
실제로 더 좋은 진입을 의미하는가?
```

를 확인한다.

---

## 9.3 CCI 구간별 성과

```text
CCI < -200
-200 ≤ CCI < -150
-150 ≤ CCI < -100
```

동일한 지표를 집계한다.

---

## 9.4 RSI × CCI 2차원 분석

```text
             CCI
       Deep          Mild
RSI
Deep   Group A       Group B

Mild   Group C       Group D
```

예:

```text
RSI < 30   AND CCI < -150
RSI < 30   AND CCI ≥ -150
RSI ≥ 30   AND CCI < -150
RSI ≥ 30   AND CCI ≥ -150
```

목적:

```text
RSI와 CCI의 단순 조합이
실제 결과 차이를 만드는가?
```

확인한다.

---

# 10. Holding Period Analysis

거래 보유 기간별 결과를 분석한다.

```text
0~2 days
3~5 days
6~10 days
11~20 days
20+ days
```

각 구간:

```text
Trades
Avg Return
Median Return
Win Rate
Avg MFE
Avg MAE
```

핵심 질문:

```text
수익 거래는 짧게 끝나는가?
손실 거래는 오래 끌리는가?
```

---

# 11. MFE Capture Analysis

실현 수익이 MFE의 어느 정도를 포착했는지 계산한다.

```text
MFE Capture
    = Net Return / MFE
```

단:

```text
MFE <= 0
```

인 거래는:

```text
N/A
```

로 처리한다.

예:

```text
MFE = +10%
Net Return = +5%

Capture = 50%
```

---

## 11.1 Capture 구간

```text
< 0%
0~25%
25~50%
50~75%
75~100%
> 100%
```

`>100%`는 가격 기준과 실현 가격 계산 기준이 다를 수 있으므로 별도 검토한다.

---

# 12. 손실 유형 분류

손실 거래를 다음과 같이 분류한다.

## Type 1 — Immediate Failure

```text
MFE가 매우 낮고
초기부터 손실
```

목적:

```text
진입 실패 여부
```

확인.

---

## Type 2 — Delayed Recovery

```text
초기 손실
→ 회복
→ 최종 손실 또는 작은 수익
```

목적:

```text
보유 기간 문제
```

확인.

---

## Type 3 — Winner → Reversal

```text
MFE가 충분히 높음
→ 최종 수익 감소 또는 손실
```

목적:

```text
이익 보호 실패 여부
```

확인.

---

## Type 4 — Winner Captured

```text
MFE가 높음
실현 수익도 양수
```

목적:

```text
현재 청산 구조가 정상 작동하는 거래
```

확인.

---

## Type 5 — Other

위 분류에 해당하지 않는 거래.

분류 기준은 코드에 명시적으로 정의한다.

임의로 거래 결과를 특정 유형에 배정하지 않는다.

---

# 13. 진단 보고서 출력

스크립트:

```text
scripts/diagnose_baseline.py
```

권장 실행:

```bash
python scripts/diagnose_baseline.py \
    --symbol 005930 \
    --start 2020-01-02 \
    --end 2024-12-30
```

---

## 13.1 출력 구조

```text
==================================================
BASELINE v1 DIAGNOSTICS
==================================================

[1] BASELINE SUMMARY
[2] TRADE COUNT
[3] GROSS / COST / NET DECOMPOSITION
[4] MFE / MAE ANALYSIS
[5] EXIT REASON ANALYSIS
[6] ENTRY FEATURE ANALYSIS
[7] HOLDING PERIOD ANALYSIS
[8] MFE CAPTURE ANALYSIS
[9] LOSS TYPE CLASSIFICATION
[10] DIAGNOSTIC CONCLUSION
```

---

# 14. Diagnostic Conclusion 규칙

진단 모듈은 자동으로 전략 변경을 제안하지 않는다.

대신 다음 사실을 출력한다.

```text
FINDING:
    Gross P&L is positive/negative

FINDING:
    Costs account for X% of the gross result

FINDING:
    The highest/lowest performing entry bucket is ...

FINDING:
    The largest loss contribution comes from ...

FINDING:
    The majority of trades are classified as ...

FINDING:
    MFE capture is ...
```

최종 전략 변경은 별도의 실험 설계 단계에서 결정한다.

---

# 15. 필수 검증

## 15.1 거래 수 일치

```text
Diagnostic Trade Count
==
Backtest Trade Count
```

예:

```text
51 == 51
```

---

## 15.2 P&L 합계 일치

```text
Σ Trade Net P&L
==
Backtest Realized P&L
```

허용 오차:

```text
Decimal rounding tolerance
```

---

## 15.3 Cost 합계 일치

```text
Σ Trade Cost
==
Backtest Total Cost
```

---

## 15.4 MFE / MAE 범위 검증

Long position:

```text
MFE >= 0
MAE <= 0
```

이어야 한다.

---

## 15.5 Entry / Exit 날짜 검증

```text
exit_date >= entry_date
```

보유 기간:

```text
holding_days >= 0
```

이어야 한다.

---

# 16. 금지 사항

다음은 이 단계에서 금지한다.

```text
❌ RSI 파라미터 최적화
❌ CCI 파라미터 최적화
❌ 신규 필터 추가
❌ MFE 기반 Exit 추가
❌ ML 모델 추가
❌ Feature 수 증가
❌ 결과가 좋은 구간만 선택
❌ 특정 거래를 임의로 제외
```

현재 단계는 **관찰 단계**다.

---

# 17. 완료 조건

이 문서의 구현은 다음 조건을 모두 만족해야 한다.

```text
[ ] 51개 거래 전수 분석
[ ] TradeDiagnostic 생성
[ ] Gross P&L 계산
[ ] Commission 분리
[ ] Tax 분리
[ ] Slippage 분리
[ ] Net P&L 검증
[ ] MFE 계산
[ ] MAE 계산
[ ] MFE 1/3/5/10일 계산
[ ] MAE 1/3/5/10일 계산
[ ] Exit Reason 분류
[ ] Entry RSI 분석
[ ] Entry CCI 분석
[ ] Holding Period 분석
[ ] MFE Capture 분석
[ ] Loss Type 분류
[ ] Backtest P&L과 합계 일치
[ ] 기존 113개 테스트 통과
```

---

# 18. 최종 산출물

구현 완료 후 다음 산출물을 생성한다.

```text
reports/
└── baseline/
    ├── baseline_summary.json
    ├── trade_diagnostics.csv
    ├── entry_analysis.csv
    ├── exit_analysis.csv
    ├── mfe_mae_analysis.csv
    └── baseline_diagnostic_report.md
```

---

# 19. 다음 단계

진단 결과를 바탕으로 다음 중 하나를 선택한다.

```text
Case A:
Gross P&L > 0
→ Cost / Execution 개선 실험

Case B:
MFE가 높지만 실현 수익이 낮음
→ Exit 실험

Case C:
특정 Entry 조건 구간에서 성과 차이
→ 단일 Entry 실험

Case D:
모든 구간에서 Edge 부재
→ Baseline 전략 자체 재설계
```

중요한 원칙:

```text
진단 결과
    ↓
하나의 가설
    ↓
하나의 변경
    ↓
동일 조건 백테스트
    ↓
Baseline과 비교
```

한 번에 여러 전략 요소를 변경하지 않는다.
