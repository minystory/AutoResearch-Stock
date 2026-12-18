# H-018 사전 등록 명세: KRX `PIT_MCap Top-100` Donchian 60일 돌파 + `CoreRegimeEngine v2` + `40/30/30` ATR 분할 매수 + 2단 ATR 청산

- **가설 ID**: `H-018` (`h018_krx_top100_don60_regime_split_atr`)
- **작성일**: 2026-12-18 (KST)
- **상태**: 사전 등록 완료 (IS 1-Run 검증 대기, OOS `2024+` 미열람)
- **기반 표준**: [hybrid-atr-exit-standard.md](hybrid-atr-exit-standard.md), [2026-12-16-h016-split-entry-exit-design.md](../superpowers/specs/2026-12-16-h016-split-entry-exit-design.md)

---

## 1. 경제적 가설 및 `H-017` 대비 차별점

1. **유니버스 전환 (`069500/229200` → `PIT_MCap Top-100` + `DART QMJ`)**: 지수 ETF 2종은 벤치마크(`102110`)와의 고상관으로 잔여 알파(`G6 alpha_t >= 2.0`)를 넘기 구조적으로 불가능하므로, 시점정합 시가총액 상위 100종목 중 재무 건전성(`QMJ`: 신선도 `<= 150일`, 영업이익 `> 0`, 부채비율 `0~200%`) 및 유동성(`ADTV20 >= 20억 원`)을 충족하는 보통주로 이동한다.
2. **공용 레짐 게이트 (`CoreRegimeEngine v2`) 결합**: `102110` 기준 `1+2축`(`MA200 ± 2%`, `MOM120 > 0`, `HV20/HV60 >= 1.30 & HV20 >= 18%`, `-5% CRISIS`)의 `allow_new_entry == True` 구간에서만 신규 진입을 허용한다.
3. **중기 돌파 + 눌림 평단 인하**: `Close[D] > MA60[D]` AND `Close[D] > Max(Close[D-60..D-1])` 신호 발생 시 `40/30/30` ATR 분할 매수 + 2단 ATR 하이브리드 분할 매도로 추세 연장을 수확한다.

---

## 2. 동결 파라미터 (사전 고정, 튜닝 금지)

| 항목 | 동결 값 | 비고 |
|---|---|---|
| 검증 구간 (IS) | `2016-04-01 ~ 2023-12-31` | OOS `2024-01-01+` 봉인 |
| 초기 자본 / 최대 슬롯 비중 | `50,000,000원` / `w_max = 0.25` | 최대 4종목 동시 보유 (`S_min = 1,000,000원`) |
| 거래 비용 (개별주) | 매수 `0.015% + 0.2%`, 매도 `0.015% + 0.2% + 0.25%(세금)` | 왕복 `0.68%`, `cost_2x = 1.36%` |
| 유동성 · 참여율 | `ADTV20 >= 20억 원`, `PARTICIPATION_CAP = 0.5%` | 체결 가드 (`kr_guard.py`) |
| 진입 지표 | `donchian_window = 60`, `ma_long = 60`, `atr_period = 14` | `D`일 종가 판정 → `D+1` 시가 |
| 분할 매수 (`40/30/30`) | `k_buy1 = 0.75`, `k_buy2 = 1.50`, `max_scale_in_days = 20`, `tail_cap_pct = 0.10` | `H-017` 기본값 동결 |
| 2단 ATR 청산 | `k_sl = 2.00`, `k_arm = 1.00`, `k_tp1 = 2.50`, `k_trail = 2.00`, `max_hold = 40`, `hard_max_hold = 80` | `H-017` 기본값 동결 |
| 지수 급락 킬스위치 | `market_crash_pct = 0.05` (`102110` 일간 `-5%`) | `CoreRegime v2` `CRISIS` 일치 |

---

## 3. 통과 기준 (`Stage 1` & `Stage 2`)

- **G0**: `prefix_invariance_ok`, `state_integrity_ok`, `cost_double_count_ok`, `reentry_gap_ok` 전건 `True`
- **G1~G7**: `G1` 20일 추세 스프레드 `> 0`, `G2` `IS Sharpe >= 0.5` & `|MDD| <= 20%`, `G3` `cost_2x > 0`, `G4` 지터 4종 전건 `> 0`, `G5` 플라시보 5회 상회, `G6` `102110` 대비 `alpha_t >= 2.0`, `G7` Block WFO `>= 0.5`
- **Stage 2**: `DSR >= 0.95` (`n_trials = 39`) & `Block WFO >= 5/8`
