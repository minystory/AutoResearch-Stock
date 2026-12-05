# Stage 2 FAIL 수용 결정 (2026-12-05)

## 결정
- Hybrid v3 **Stage 2 FAIL을 수용**한다.
- **paper-only** 원칙을 유지하고 S-003 임계값은 동결한다.
- 추가 튜닝·게이트 조정·OOS 재분할은 하지 않는다.

## 근거
| arm | Sharpe | DSR | Stage1 | Stage2 |
|---|---:|---:|---|---|
| static_core | 0.970 | 0.8894 | PASS | FAIL |
| **defended_core** | **1.080** | **0.9418** | PASS | FAIL |
| hybrid_unified | 0.880 | 0.8206 | PASS | FAIL |

- Stage2 조건: DSR ≥ 0.95, WFO ≥ 기준, long history, fresh holdout, `not_tested` 없음
- 수급 포함 재평가로 `not_tested=[]` 달성
- defended_core DSR **0.9418 < 0.95** → 구조적 FAIL
- n_trials 21. 추가 trial은 DSR을 더 낮춘다.

## 해석
- OOS에서 defended_core가 가장 우수(Sharpe 1.080, MDD -7.45%)하지만,
  다중검정 보정(DSR)을 통과하지 못했다.
- 수급 팩터는 `low_vol_60` 전략에 사용되지 않아 성과 변화가 없었다.
- Kiwoom 샤딩·전 종목 수급 확대는 Stage2 통과에 기여하지 않으므로 중단한다.

## 금지
- DSR 기준·기간·비용·유니버스·전략 파라미터 조정
- OOS 구간 재분할·부분 선택
- Stage2를 통과시키기 위한 추가 trial

## 후속
- S-003 paper trading 모니터링 유지
- 새 가설은 **별도 사전 등록·별도 OOS**로만 진행 (기존 결과에 맞춘 수정 금지)
