# RSI+CCI Baseline 전략 — 테스트 계획 및 결과

**작성일**: 2026-07-21
**목적**: Mock 전략(AlwaysCandidate)을 제거하고 실제 RSI+CCI Mean Reversion Baseline 연결·검증

---

## 1. 테스트 계획

### 1.1 검증 대상

| # | 항목 | 기대 동작 | 검증 방법 |
|---|------|----------|----------|
| T1 | ENTRY: RSI<35, CCI<-100 | BUY Signal | 과매도 feature 주입 → BUY 확인 |
| T2 | NO ENTRY: RSI>=35 | HOLD | RSI 40 주입 → HOLD 확인 |
| T3 | NO ENTRY: CCI>=-100 | HOLD | CCI -80 주입 → HOLD 확인 |
| T4 | NO ENTRY: position_held | HOLD | 보유 중 → 신규 진입 차단 |
| T5 | EXIT: RSI>55 | SELL | RSI 60 주입 + position_held → SELL |
| T6 | EXIT: CCI>100 | SELL | CCI 120 주입 + position_held → SELL |
| T7 | STOP: -2% 손실 | SELL | 진입가 70000, 현재가 68500 → SELL |
| T8 | NO EXIT: 조건 미충족 | HOLD | RSI 45, CCI 0, 수익 +1% → HOLD |
| T9 | Determinism | 동일 입력 → 동일 출력 | 2회 호출 비교 |

### 1.2 정합성 체크리스트

- [ ] V2 가이드 §9: "Baseline은 엔진 검증용 — 수익 증명이 아님" ↔ 고정 파라미터 사용 (RSI 35, CCI -100)
- [ ] V2 가이드 §13.1: "임의의 전략 변경 금지" ↔ 파라미터는 생성자 주입, 기본값 고정
- [ ] AGENT_GUIDELINES §13.5: "PASS/FAIL 판정 기준" ↔ OOS 검증 전에 전략 개선 주장 금지
- [ ] CCI skill 문서: "CCI < -100 → BUY 금지" ↔ Baseline은 엔진 검증용이므로 예외 허용
