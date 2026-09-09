---
name: strategy-backtesting
description: >-
  Guides strategy backtesting and walk-forward validation: hypothesis framing,
  train/test separation, lookahead and survivorship controls, fees and
  slippage, turnover, metrics interpretation, and overfitting discipline. Use
  when the user mentions backtesting, walk-forward, in-sample vs out-of-sample,
  curve fitting, execution realism, or Korean terms 전략 백테스팅, 백테스트,
  검증, 워크포워드, 과최적화, 룩어헤드, 생존편향.
---

# 전략 백테스팅

## 스킬 분류

- **대분류**: 연구·프레이밍 (`research-process`)
- **분류표**: [SKILL_TAXONOMY.md](../SKILL_TAXONOMY.md)

## When to use this skill

Use when the user asks about **backtesting**, **walk-forward**, **IS/OOS split**, **execution assumptions**, **avoiding lookahead**, **survivorship bias**, **fees/slippage**, **turnover**, **robustness checks**, or **Korean**: 전략 백테스팅, 백테스트, 전략 검증, 워크포워드, 과최적화, 룩어헤드, 생존편향, 비용 반영.

## Framing (before code)

1. **가설을 문장으로 고정**: 어떤 국면·타임프레임·진입/청산에서 기대하는 우위인지.
2. **결정 주기 명시**: 일봉/분봉, 리밸런스 시각(장 마감 기준 등).
3. **성공 기준**: 단일 지표(예: 누적 수익률)만이 아니라 **최대 낙폭**, **변동성 대비 수익**, **거래 수·회전율**, **비용 민감도**를 함께 정의.

## 데이터·시간축 규칙

- **Point-in-time**: 각 시점에는 그 시점에 **실제로 알 수 있었던** 정보만 사용한다.
- **봉 정렬**: OHLCV가 시간순인지, “최신 먼저” 저장인지 확인하고 엔진과 동일한 순서로 스냅샷을 만든다.
- **기업행사·상폐·유니버스**: 테스트 기간 동안 거래 가능했던 심볼·수량 단위만 포함; 상폐 누락은 상향 편향.
- **워밍업**: 이동평균·표준편차 등은 **최소 히스토리 길이**를 버리고 나서만 시그널을 평가한다.

## 검증 설계

| 방식 | 요지 |
|------|------|
| **단순 히스토리컬** | 전 구간에 동일 규칙; 빠른 sanity check. 과최적화 위험 높음. |
| **Train / Test 분할** | 파라미터는 train에서만 고정, test는 **한 번** 평가. test를 반복 튜닝하면 누수. |
| **Walk-forward** | 앞 창으로 학습·고정 → 다음 창 검증 → 창을 미루며 반복. 실전 의사결정 순서에 가깝다. |
| **강건성** | 비용·슬리피지·룩백 ±20% 등 **민감도 스윕**으로 성과가 붕괴하지 않는지 확인. |

## 비용·체결 현실

- **수수료·세금·펀딩(선물)**: 보수적으로 잡을수록 실전 근접.
- **슬리피지**: 변동성·유동성·주문 크기에 따라 구간별로 단순 모델이라도 넣는다.
- **체결 가정**: 시가/종가 체결 vs limit fill; 전략이 가정하는 체결과 일치시킨다.

## 지표 해석 (짧게)

- **누적 수익률**: 레버리지·기간 길이에 민감; 단독 판단 금지.
- **최대 낙폭(MDD)**·**칼마**: 체감 리스크; 고빈도 전략은 **시간당/일별** MDD도 참고.
- **샤프/소티노**: 연율화 시 sqrt 규칙 가정이 맞는지(독립 근사) 확인.
- **승률**: 손익비와 결합해야 의미 있다(`risk-reward` 스킬 참고).

## 과최적화 자기 점검

- 파라미터 개수 대비 **표본 내 거래 수**가 충분한가.
- **논리적 설명** 없이 그리드 최적값만 있는가.
- **다른 기간·다른 자산**에서 방향이 유지되는가(완전 일치는 기대하지 않음).

## 프로젝트 연계

- **일봉 JSONL 워크포워드**: `scripts/backtest_daily_signals.py` — 심볼별 `{SYMBOL}.jsonl`, `--lookback` ≥ 60.
- **체결·비용**: `--execution`(`same_close`|`next_close`|`next_open`), `--fee-bps`, `--slippage-bps`; `next_open` 시 `--strict-next-open`으로 시가 누락 시 실패.
- **구간·WF**: `--start-index-asc` / `--end-index-asc`, `--walk-forward-json` + `--wf-*`, 구간별 CSV는 `--wf-csv-dir`.
- **산출물**: `--summary-json`, `--evaluator-input-json`, `--backtest-artifact-json`(스키마: `docs/backtest_artifact_schema.md`).
- **승격 게이트**: `services/promotion_gate/main.py` — `--backtest-artifact-json` + `--backtest-max-mdd`; Compose에서는 `.env`의 `PROMOTION_GATE_BACKTEST_CLI`로 전달(`docker-compose.yml` `svc-promotion-gate`).
- **라이브러리**: `src/bot/backtest/daily_signal_backtest.py`(`run_daily_signal_backtest`, `walk_forward_oos_summaries`, …), `evaluator_bridge.risk_input_json_from_backtest`.
- 시그널 생성 경로: `market_snapshot_from_candles` → `generate_daily_signal`; 스냅샷 구성과 실전 봇이 동일한지 유지할 것.

## 관련 스킬

- 실험·근거 프레이밍: `karpathy-auto-researcher`
- 전략 규칙 자체: `strategy-style` 계열(추세·역추세 등)
- 사이즈·스탑: `risk-execution` 계열
