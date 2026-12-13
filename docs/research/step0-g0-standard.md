# Step0·G0 표준 (신규 가설 공용)

> `hypothesis-prereg-template.md` §7의 Step0 조항과 `run_h0NN` G0 게이트의
> 공통 구현 규격이다. 개별 가설의 수치 임계값은 각 prereg가 정한다.

## Step0 (수익률 미노출, 원장 미기록)

1. **전체 결합 카운트**: 동결 진입식의 모든 AND 조건을 동시에 적용한 신호만 센다.
   부분집합 상한으로 GO 판정 금지 (H-013 교훈).
2. **이중 카운트**: `raw_trigger_count`(순수 신호 발생)와
   `effective_entry_count`(FLAT 상태 가정 탐욕 진입)를 함께 리포트한다
   (`src/research/step0_diagnostics.py::effective_flat_entries`).
3. **진입 알파 진단**: 청산식 없이 고정 보유기간(`t+1, 3, 5, 10, 20`)
   수익률 분포를 리포트한다 (`fixed_horizon_returns`). 방향성 판단은
   참고용이며, 청산식 결합 시에만 성과가 급등하면
   `exit_overfit_flag`를 기록한다 (게이트 아님).
4. **연간 회전율 추정**: `turnover_drag_estimate`로 연간 비용 드래그를
   사전 계산한다.
5. **OOS fail-closed**: 적재 데이터의 마지막 봉이 `IS_END`(`2023-12-31`)를
   넘으면 조용히 절단하지 않고 `SystemExit`로 중단한다. OOS 포함 피클을
   넣으면 리포트도 생성되지 않아야 하며, 이를 테스트로 고정한다.
6. **예열 무결성**: `IS_START` 이전 컨텍스트 봉이 `WARMUP_BARS` 미만이면
   중단한다. 위치 기반 워밍업 게이트가 조용히 신호를 버리는 것을 막는다.

## G0 (Pre-Flight, Stage 1 본 실행 전, 실패 시 원장 미기록·즉시 중단)

1. **Prefix-Invariance**: 절단 재실행과 앞부분 비트 일치
   (`src/research/g0_checks.py::prefix_invariance_ok`). MTF·인과 피봇은
   다중 절단점(주중 수요일·금요일 휴장주 포함)에서 검증한다.
2. **상태 무결성**: `cash >= 0`, `invested <= equity`, (듀얼모드)
   `weight_a * weight_b == 0` (`state_integrity_ok`, `mutual_exclusion_ok`).
3. **비용·재진입**: 모든 왕복 거래에 편도 비용 정확히 2회
   (`cost_double_count_ok`), 손절 직후 `N`봉 이내 동일 방향 재진입 0건
   (`reentry_gap_ok`).

## 신규 기계 위치

- MTF 얼라이너: `src/research/mtf_align.py` (완성 주만 매핑, W-FRI 가짜 날짜 금지)
- 인과 피봇: `src/research/causal_pivots.py` (확인 지연 명시, 중앙 윈도우 금지)
- 재진입 락아웃: `src/research/reentry_lockout.py` (손절 시 armed, 해제 조건 명시)
- ZLR/CCI 신호: `src/research/zlr_signals.py` (CCI 정본 정의, ADR-035)
