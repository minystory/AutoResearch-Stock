---
name: backtest-results-analysis
description: >-
  Guides interpretation of backtest outputs: equity and drawdown paths,
  return and trade PnL distributions, turnover and cost attribution,
  sample-size and multiple-testing cautions, and comparing runs or folds.
  Use when the user asks to analyze backtest results, interpret performance
  metrics, review a backtest log or report, or mentions Korean terms 백테스팅
  결과, 백테스트 분석, 성과 해석, 지표 해석, 누적곡선, MDD, 샤프.
---

# 백테스팅 결과 분석

## 스킬 분류

- **대분류**: 연구·프레이밍 (`research-process`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)
- **짝 스킬**: 설계·누수·워크포워드는 `strategy-backtesting` — 본 스킬은 **이미 산출된 결과를 읽고 판단**할 때 사용한다.

## 언제 쓰는가

백테스트 **로그·JSON·CSV·리포트**를 받아 **의미 있는지·재현 가능한지·과장되지 않았는지** 판단할 때. 사용자가 누적 수익·MDD·샤프·승률·거래 수만 던져도, **맥락(기간·유니버스·비용 가정·표본 수)**을 먼저 복원한 뒤 해석한다.

## 분석 순서 (고정 체크리스트)

1. **실험 정의**: 기간, 리샘플링/워크포워드 여부, train·test 경계, 비용·슬리피지·체결 가정.
2. **표본**: 거래 수·월(주) 수; 지표가 **몇 개 자유도**에 대해 보정되었는지(그리드 스윕 횟수).
3. **수준(level)**: 누적 수익·에쿼티 곡선; **낙폭 구간 길이·회복 시간**이 운용 가능한지.
4. **분포**: 일·거래 단위 수익의 **꼬리·왜도**; 소수 거래가 전체를 지배하는지.
5. **운용**: 회전율, 평균 보유, 비용 대 기대 이익 비율.
6. **강건성 힌트**: 비용·룩백을 ±로 바꿨을 때 방향이 유지되는지(별도 스윕 결과가 있으면 우선 참고).

## 지표별 함정 (짧게)

| 지표 | 함정 |
|------|------|
| 누적 수익률 | 기간·레버리지·초기 자본에 민감; 벤치마크·무위험 대비 없으면 단독 판단 금지. |
| MDD | **절대값**만이 아니라 **지속 기간**, 낙폭 중 거래 가능성(유동성)과 결합. |
| 샤프/소티노 | 연율화 시 **독립 근사** 가정이 맞는지; 고빈도는 버킷별로도 본다. |
| 승률 | 손익비·평균 이익/손실과 분리하면 오해; `risk-reward` 스킬과 함께 읽는다. |
| 칼마·스털링 등 | 정의(분모 분자)가 구현마다 다를 수 있음 — 동일 정의로만 비교. |

## 거래·분포 관점

- **기대값**: 평균보다 **중앙값·하위 분위**가 실전 체감에 가깝다.
- **집중도**: 상위 N% 거래가 총손익의 몇 %인지; 한두 건 제거 시 붕괴하면 불안정.
- **연속 손실**: 최대 연패·연속 손실 기간이 리스크 한도와 맞는지.

## 비용·회전

- 총 비용을 **총손익 대비 %**로 환산; 비용을 2배로 가정했을 때도 플러스인지(민감도).
- 턴오버가 높으면 **슬리피지 모델이 낙관**일 가능성이 큼.

## 레드 플래그 (즉시 의심)

- test 구간을 반복 튜닝한 흔적(여러 버전 중 “최고만” 제시).
- 거래 수가 매우 적은데 파라미터는 많음.
- 서바이버십·상폐 누락, **미래 데이터** 누수 가능 서술.
- 벤치마크·무작위·단순 buy-hold 대비 **우연을 배제하지 않음**.

## 실행(run) 비교 시

- 동일 **시드·데이터 스냅샷·코드 리비전** 명시 없으면 수치 차이 원인을 남긴다.
- 개선 주장은 **OOS 또는 워크포워드 폴드**에서만 인정하고, IS 개선만으로 승격하지 않는다.

## 보고서 스켈레톤 (에이전트 출력용)

```markdown
## 요약
- 기간 / 유니버스 / 비용·체결 가정 / 거래 수(또는 리밸런스 수)

## 수준
- 누적·MDD·회복 시간 한 줄

## 분포·집중
- 일/거래 수익 요약, 상위 거래 기여도

## 운용·비용
- 회전, 비용 대 손익

## 한계·다음 실험
- 표본 부족·민감도 미검증·누수 의심 항목
```

## 프로젝트 연계

- 일봉 시그널 백테스트 산출: `scripts/backtest_daily_signals.py` — CSV·`--summary-json`·선택 `--walk-forward-json` / `--wf-csv-dir`; **가정 열**(lookback, `--execution`, fee/slip)을 먼저 확인한다.
- 백테스트 아티팩트(`--backtest-artifact-json`): 스키마 `docs/backtest_artifact_schema.md`; `svc-promotion-gate`는 `PROMOTION_GATE_BACKTEST_CLI`로 동일 파일을 선택 검사할 수 있다.
- 자동 리서처 런타임·요약 JSON: `logs/backtests/` — `*_runtime.json`, `*_latest.json` 등은 **버전·모델·예산** 메타와 함께 읽는다.

## 관련 스킬

- 검증 설계·누수: `strategy-backtesting`
- 승률·손익비: `risk-reward`
- 가설·반박·다음 실험: `karpathy-auto-researcher`
