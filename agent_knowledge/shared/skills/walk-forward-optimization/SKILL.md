---
name: walk-forward-optimization
description: >-
  Guides Walk-Forward Optimization (WFO) and anchored/rolling validation:
  window design, anchored vs rolling IS, parameter stability across folds,
  combinatorial purged cross-validation (CPCV), WFO efficiency ratio
  interpretation. Directly references project's --walk-forward-json
  CLI options. Use when the user mentions WFO, walk-forward, CPCV, rolling
  optimization, out-of-sample folds, efficiency ratio, or Korean terms
  WFO, 워크포워드 최적화, 앵커드 워크포워드, 과최적화 방지, 교차검증.
---

# Walk-Forward Optimization (WFO · 워크포워드 최적화)

## 스킬 분류

- **대분류**: 연구·프레이밍 (`research-process`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks about **WFO**, **walk-forward**, **rolling IS/OOS**, **CPCV**, **parameter stability**, or wants to **validate** strategy robustness beyond simple historical backtest. Complements `strategy-backtesting` (which covers broader concepts).

## WFO vs 단순 백테스트

| 구분 | 단순 백테스트 | Walk-Forward |
|------|---------------|--------------|
| 파라미터 선택 | 전체 구간 최적화 | 각 폴드 IS에서만 최적화 |
| 과적합 위험 | 높음 | 낮음 |
| 실전 시뮬레이션 | 낮음 | 높음 (매 폴드 OOS가 미래 역할) |
| 계산 비용 | 낮음 | 높음 |

## Anchored vs Rolling WFO

```
Anchored WFO (앵커드):           Rolling WFO (롤링):
│◄── IS ──►│◄OOS►│               │◄IS►│◄OOS►│
│◄───── IS ─────►│◄OOS►│          │    │◄IS►│◄OOS►│
│◄──────── IS ──────────►│◄OOS►│  │    │    │◄IS►│◄OOS►│
```

- **Anchored**: IS 시작점 고정, OOS만 이동 → 장기 패턴 안정성 테스트에 유리
- **Rolling**: IS 창 크기 고정, 전체 이동 → 최근 데이터 반영, 체제 변화 감지에 유리

## CPCV (Combinatorial Purged Cross-Validation)

Marcos Lopez de Prado가 제안한 금융 시계열 전용 교차 검증:
- **Purging**: 훈련-테스트 경계 주변 데이터 제거 (정보 누수 방지)
- **Embargo**: 훈련 직후 일정 기간 테스트 제외
- **조합**: 여러 경로의 OOS를 조합해 백테스트 경로 수 증가

단순 WFO보다 강건하나 구현 복잡도 높음.

## WFO Efficiency Ratio

```
WFO Efficiency = OOS 평균 Sharpe / IS 평균 Sharpe
```

- `> 0.7`: 양호 (OOS가 IS의 70% 이상 성과)
- `0.4 ~ 0.7`: 주의 (과적합 가능성)
- `< 0.4`: 위험 (IS 곡선 맞추기에 가까움)

## 프로젝트 직접 연계

### CLI 옵션 사용법

```bash
# Walk-Forward 기본 실행
python scripts/backtest_daily_signals.py \
  --symbol KRW-BTC \
  --walk-forward-json ./logs/backtests/wf_result.json \
  --wf-window-train 180 \      # IS 창: 180일
  --wf-window-test 60 \        # OOS 창: 60일
  --wf-step 30 \               # 이동 간격: 30일
  --wf-csv-dir ./logs/backtests/wf_folds/ \  # 폴드별 CSV 저장
  --fee-bps 5 \                # 수수료 0.05%
  --slippage-bps 5             # 슬리피지 0.05%

# 앵커드 WFO (--wf-anchored 옵션 확인 필요)
python scripts/backtest_daily_signals.py \
  --symbol KRW-ETH \
  --walk-forward-json ./logs/backtests/wf_eth.json \
  --wf-anchored \
  --wf-window-test 90
```

### 결과 해석

```json
// logs/backtests/wf_result.json 예시
{
  "folds": [
    {"is_sharpe": 1.8, "oos_sharpe": 1.2, "oos_mdd": 0.12},
    {"is_sharpe": 2.1, "oos_sharpe": 0.9, "oos_mdd": 0.18}
  ],
  "wfo_efficiency": 0.55,   // OOS/IS 평균 Sharpe
  "oos_aggregate_sharpe": 1.05,
  "oos_aggregate_mdd": 0.15
}
```

### evaluator 연계

```bash
# WFO 결과를 evaluator에 통과시키기
python services/evaluator/main.py \
  --input ./logs/backtests/wf_result.json \
  --min-sharpe 1.2 \
  --max-mdd 0.15
```

## 파라미터 안정성 분석

각 폴드의 최적 파라미터가 얼마나 일관되는지 확인:

```python
# 폴드별 최적 TRAIL_ATR_MULTIPLIER 분포
fold_params = [1.5, 2.0, 1.8, 2.2, 1.7]
# 표준편차 작을수록 = 파라미터 안정적 = 과적합 낮음
```

파라미터가 폴드마다 크게 달라지면 → 해당 파라미터는 데이터에 과적합된 것.

## 관련 스킬

- `strategy-backtesting`: WFO 포함한 전체 백테스트 원칙
- `backtest-results-analysis`: WFO 결과 해석
