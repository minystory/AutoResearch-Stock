# H-017 사전 등록: KRX 고유동성 지수 ETF(`069500`·`229200`) Donchian 20일 종가 돌파 + `40/30/30` ATR 분할 매수 + 2단 ATR 하이브리드 청산 (`closed`)

> Step0 GO(`2026-12-17` IS 읽기전용 점검, 원장 무접촉 `0 trial`). 아키텍처 표준: [2026-12-16-h016-split-entry-exit-design.md](../superpowers/specs/2026-12-16-h016-split-entry-exit-design.md), [hybrid-atr-exit-standard.md](./hybrid-atr-exit-standard.md), [step0-g0-standard.md](./step0-g0-standard.md). OOS(`2024+`) 미열람 상태에서 작성.

## 0. 식별자
- ID: `H-017-krx-etf-donchian-split-atr`
- 제목: KRX 고유동성 지수 ETF(`069500`·`229200`) Donchian 20일 종가 돌파 + `40/30/30` ATR 분할 매수 + 2단 ATR 하이브리드 청산
- 등록일: 2026-12-17 (KST)
- 작성자: AI Agent
- 상태: `closed` (`2026-12-17` Stage 1 IS FAIL, OOS 미열람)

## 1. 가설 (반증 가능)
- 한 문장: 일평균 거래대금(`ADTV20 >= 20억 원`, 실측 전 구간 통과)을 충족하고 매도세가 `0.0%`인 KRX 대표 지수 ETF `069500`(KODEX 200)과 `229200`(KODEX 코스닥150)을 대상으로, 60일 추세 위(`close > MA60`)에서의 첫 20일 종가 돌파(`Donchian 20`) 발생 시 `D+1` 시가에 목표 비중의 `40%`를 1차 매수하고, 돌파 직후 단기 되돌림 시 고정 `ATR14[D]` 기준 `-0.75×ATR` / `-1.50×ATR`에서 `30%` / `30%` 예약 현금 분할 매수로 평단을 낮춘 뒤 2단 ATR 하이브리드 청산(비용 바닥선 잠금 + `+2.5×ATR` 50% 부분 익절 + `2.0×ATR` 트레일링) 및 `-5.0%` 지수 급락 Kill-Switch로 운용하면, KRX ETF 왕복 비용(`0.43%`) 차감 후에도 `102110` 대비 유의미한 잔여 알파(`alpha_t >= 2.0`)와 Stage 1 7게이트를 통과한다.
- 예상 방향: 양(+)의 중기 추세 돌파 지속 수익. 돌파 직후 단기 되돌림 구간은 `40/30/30` ATR 하락 매수로 평단을 낮추고, 추세가 뻗는 구간은 2단 ATR 트레일링으로 `>= 2.5×ATR` 이상 수익을 확보한다.
- 반증 조건: Stage 1 `G1~G7` 게이트 중 단 1개라도 미달하면 즉시 가설 기각(`closed`), OOS(`2024-01-01+`) 미열람.

## 2. 메커니즘·선행 근거
- 경제적/행동적 근거:
  - 60일 이동평균선 상방 추세 내 20일 신고가 돌파는 추세 재개·수급 유입 구간을 포착하지만, KRX 지수 ETF는 돌파 직후 단기 차익실현 되돌림이 빈번하다(Step0 실측: `raw` `t+20 +1.041%` 대비 첫 진입 `eff` `t+20 +0.535%` -> `t+40 +0.875%`).
  - 따라서 1차에 `40%`만 진입해 추격 리스크를 제한하고, 정상적 되돌림(`-0.75×ATR`, `-1.50×ATR`)에서만 `30%`/`30%` 추가 매수해 손익분기점을 낮춘다.
  - 반면 돌파가 곧장 추세 뻗음(`>= 2.5×ATR`, Step0 `t+40` 도달률 `069500 39.5%` / `229200 33.3%`)으로 이어질 때는 미체결 예약 현금을 즉시 해제하고, 비용 바닥선 잠금 + 50% 부분 익절 + 롤링 ATR 트레일링으로 추세 수익을 극대화한다.
- 선행 연구·관찰:
  - `H-011` (`RSI(2)` 과매도 역추세): `069500/229200`에서 잦은 역추세 손절·비용 드래그로 Stage 1 FAIL (`Sharpe -0.45`, `closed`).
  - `H-015` (`CCI(9)` ZLR 순추세 눌림목): `G1` 스프레드(`+0.6408%`)는 양수였으나 하향 후크 청산이 평균 `2.7`일 만에 `122`건을 청산해 수수료(`11.66M`)가 엣지를 초과 잠식(`Sharpe -0.81`, `closed`).
  - `H-016` (`Track E/S` 수급+눌림): Step0에서 `20일 순매수 > 0` 조건의 고점 역선택으로 `t+20` 음의 기대수익 확인 후 `0 trial` NOGO 마감.
- 기존 가설과의 직교성:
  - `H-001~H-010`: 5대 매크로 ETF 월간 배분 또는 개별주 팩터 전략과 신호·주기·아키텍처가 모두 다름.
  - `H-011` / `H-015` / `H-016`: 역추세 과매도(`RSI2`)·단기 오실레이터 훅(`CCI9`)·수급 결합 눌림(`H-016`)과 달리 **중기 가격 돌파(Donchian 20 + MA60) 진입 + `40/30/30` ATR 평단 인하 + 2단 ATR 추세 청산**으로 평균 보유기간을 수주 단위로 늘려 비용 드래그를 낮춘 독립 구조다.

## 3. 데이터·유니버스
- 가격 원천:
  - `data/shared_cache/krx_etf/069500.pkl` (KODEX 200)
  - `data/shared_cache/krx_etf_stage0/229200.pkl` (KODEX 코스닥150)
  - 벤치마크·시장 Kill-Switch 기준: `data/shared_cache/krx_etf/102110.pkl` (TIGER 200)
  - `normalize_datetime_frame_index` 정규화 사용, IS 종료(`2023-12-31`) 초과 시 fail-closed (`SystemExit`).
- 수급/재무 원천: 미사용.
- 유니버스 정의(사전 고정): `069500` 및 `229200` 2종. 동일 거래일 동시 신규 진입 후보 발생 시 우선순위는 코드 오름차순(`069500` → `229200`) 고정.
- 제외 규칙(사전 고정):
  - 거래불가 바: `open <= 0` OR OHLC 비유한 OR `volume <= 0`.
  - 진입/청산 예정일(`t+1`) 바가 거래불가이거나 상/하한가 잠금(`kr_guard.py` 기준)이면 해당 주문을 다음 거래가능 바까지 이월한다(`t+1`이 IS 밖이면 스킵, OOS 미참조).
  - 기하 불변식 미충족 진입 제외: 1차 진입 후보일 `D` 종가 기준 또는 `D+1` 시가 `p1` 확정 시 `p1 - k_buy2 * ATR14[D] <= p1 * (1 - tail_cap_pct)`이면(변동성이 너무 커 3차 매수선이 비상 손절선 이하에 놓이면) 해당 진입을 스킵한다.
  - 상장폐지: ETF 해당 없음.
- 유동성·참여율 하한(`H-011+` 필수):
  - 진입 판정일 `D` 기준 `ADTV20[D] >= 2,000,000,000 원` (`20억 원`, Step0 IS 실측 최솟값: `069500` `823.11억 원`, `229200` `37.14억 원`, 탈락 0건).
  - 1회 트랑슈 주문 상한: `PARTICIPATION_CAP = 0.005` (`0.5% × ADTV20[t]`, `t` = 해당 매수/매도 주문 판정일 종가 기준. 다일 슬라이싱 미사용).
- 거래시간·바 구성 변경 대응: IS(`2016-04-01 ~ 2023-12-31`) 구간에 KRX 정규장 바 구성 변경 없음. Stage 2 진행 시 변경 전후 바 정의를 manifest에 분리 기록한다.

## 4. 피처·규칙 (동결)
- 피처 정의 (모두 `D`일 또는 `t`일 확정 종가까지만 참조):
  - `MA60[D] = mean(close[D-59..D])`
  - `PREV_HIGH20[D] = max(close[D-20..D-1])`
  - `ATR14[D]` = `src.research.flow_tier_signals.compute_atr14` (14일 단순이동평균 TR, `<= 0` 또는 비유한 시 진입 스킵)
  - `ADTV20[D] = mean((close * volume)[D-19..D])`
  - `WARMUP_BARS = 65` (인덱스 위치 `>= 65`, `IS_START` 이전 예열 봉 65봉 미만 시 중단)
- 자본 배분 및 예약 현금 (`50,000,000 원` 기준, 자본금 독립 수식):
  - `w_max = 0.50`, `S_min = 1,000,000 원`
  - 신규 1차 진입 목표 총액: `target_krw = min(available_cash, max(S_min, total_equity * w_max))`
  - `40/30/30` 배분 금액: `alloc_1 = target_krw * 0.40`, `alloc_2 = target_krw * 0.30`, `alloc_3 = target_krw * 0.30`
  - 소액 폴백: `target_krw`로 `>= 1주` 매수 가능하나 `alloc_1`로 `0주`인 경우 `target_krw` 한도 내 일괄 매수 후 즉시 `scale_in_complete = True`(예약 없음); `target_krw`로도 `0주`면 진입 스킵.
  - 예약 현금 관리: 1차(`40%`) 체결 직후 `alloc_2 + alloc_3`(`target_krw * 0.60`, 유동성 캡 반영 후 `alloc_1` 미사용 단주 잔액은 즉시 `available_cash` 유지)을 `reserved_cash`로 잠근다. 2차·3차 체결 시 해당 트랑슈 예약금을 해제하고 실제 체결대금(수수료 포함)을 차감한다(단주 잔액은 즉시 `available_cash` 복귀). `scale_in_complete`·수익구간(`armed`)·기한 만료(`max_scale_in_days`)·전량 청산 시 잔여 예약금은 즉시 `available_cash`로 해제한다.
  - 미보유·대기 현금은 현금 보유(수익률 `0%`, `130730` 스윕 미사용).
- 1차 진입 조건 (ALL, `D`일 종가 판정 → `D+1` 시가 시장가 `open[D+1]` 체결):
  1. `D ∈ [2016-04-01, 2023-12-31]` 및 `position >= 65`
  2. `compute_tradable(D)` 및 `ADTV20[D] >= 2,000,000,000`
  3. `close[D] > MA60[D]`
  4. 첫 20일 종가 돌파: `close[D] > PREV_HIGH20[D]` **AND** `close[D-1] <= PREV_HIGH20[D-1]`
  5. 현재 미보유(`FLAT`) 및 재진입 락아웃 비활성
  6. `ATR14[D]` 유한·`> 0` 및 `k_buy2 * ATR14[D] < tail_cap_pct * close[D]` (및 `D+1` 시가 `p1`에서 `k_buy2 * ATR14[D] < tail_cap_pct * p1`)
- `40 / 30 / 30` ATR 분할 매수 (`D+1`부터 `max_scale_in_days = 20` 영업일 이내, `not armed` 상태):
  - 동결 배수: `k_buy1 = 0.75`, `k_buy2 = 1.50`
  - `filled_tranches == 1` & `close[t] <= p1 - k_buy1 * atr_entry` → `t+1` 시가 `30%` 매수 예약
  - `filled_tranches < 3` & `close[t] <= p1 - k_buy2 * atr_entry` → `t+1` 시가 `30%`(미체결 시 `60%` 일괄) 매수 예약 후 `scale_in_complete = True`
  - 시초가 갭하락 가드: `t+1` `open[t+1] <= emergency_stop`이면 추가 매수 취소 및 보유분 전량 즉시 청산.
  - 체결 시 가중평균 원가 `avg_raw_entry` 갱신 및 `arm_px`, `tp1_px`, `floor_px` 즉시 재산출.
- 손절 · 2단 ATR 하이브리드 청산 (`t` 종가 판정 → `t+1` 시가 시장가 체결):
  - 동결 상수: `BASE_ROUNDTRIP_COST = 0.0043`, `safety_margin = 0.0010`, `tail_cap_pct = 0.10`, `k_sl = 2.00`, `k_arm = 1.00`, `k_tp1 = 2.50`, `k_trail = 2.00`, `max_hold = 40`, `hard_max_hold = 80`, `market_crash_pct = 0.05` (`102110` 일간 수익률 `<= -5.0%`).
  - 기준선:
    - `emergency_stop = p1 * (1 - tail_cap_pct)`
    - `atr_stop = max(avg_raw_entry - k_sl * atr_entry, avg_raw_entry * (1 - tail_cap_pct))`
    - `arm_px = avg_raw_entry + max(2 * BASE_ROUNDTRIP_COST * avg_raw_entry, k_arm * atr_entry)`
    - `tp1_px = avg_raw_entry + max(3 * BASE_ROUNDTRIP_COST * avg_raw_entry, k_tp1 * atr_entry)`
    - `floor_px = math.ceil(avg_raw_entry * (1 + BASE_ROUNDTRIP_COST + safety_margin))`
  - 상태 전이 및 단조 상향 `stop_px`:
    - `h_max_close = max(h_max_close, close[t])`
    - `close[t] >= arm_px` → `armed = True` (미체결 매수 예약 해지)
    - `close[t] >= tp1_px` → `armed = True; tp1_taken = True` (미체결 매수 예약 해지)
    - `candidate = emergency_stop`; `scale_in_complete` 시 `max(candidate, atr_stop)`; `armed` 시 `max(candidate, floor_px)`; `tp1_taken` 시 `max(candidate, h_max_close - k_trail * ATR14[t])`; `stop_px = max(stop_px, candidate)`.
  - 청산 우선순위:
    1) `102110` 일간 수익률 `<= -0.05` (Kill-Switch) 또는 `close[t] <= stop_px` (또는 `open[t+1] <= emergency_stop`) → 예약 해지 + 잔량 전량 `t+1` 시가 매도.
    2) `not tp1_taken`이고 보유일(`entry_day=1`) `>= 40` (`max_hold`), 또는 `tp1_taken` 포함 보유일 `>= 80` (`hard_max_hold`) → 전량 `t+1` 시가 매도.
    3) `tp1_taken and not tp1_executed` → `qty // 2`주 `t+1` 시가 부분 익절 (`qty // 2 == 0`이면 `100%` 트레일링 폴백).
    4) IS 말일(`2023-12-28`) 종가 강제청산(비용 반영).
- 재진입 락아웃 (`FLAT` 완전 청산 체결 봉을 `0`으로 기산):
  - 손절(`EMERGENCY_STOP`, `ATR_STOP`, `TIME_STOP`, `MARKET_CRASH`) 후 `1~5`봉째 신규 신호 거절(`N=5`), 이익/트레일링 청산 후 `1`봉째 거절(`N=1`, 당일 재진입 금지).
- 비용 가정: 편도 수수료 `0.015%` + 편도 슬리피지 `0.20%` (`0.002`), ETF 매도세 `0.0%`, 왕복 `0.43%`. `cost_2x`는 체결 수수료·슬리피지만 `2배` 적용하며 임계선 계산용 `BASE_ROUNDTRIP_COST`는 `0.0043` 고정.

## 5. 검증 구간 (3단계 프로토콜)
- 데이터셋: `069500.pkl`, `229200.pkl`, 벤치 `102110.pkl`.
- Stage 1 IS 스크리닝 구간: **2016-04-01 ~ 2023-12-31** (약 7.75년, `IS_START` 이전 `069500` 270봉·`229200` 123봉 예열 확보).
- Stage 2 전 구간 / 홀드아웃 구간 (Stage 1 통과 및 사용자 동결 승인 시 1회): 전 구간(`2016-04-01 ~ 2026-12-02`) + 홀드아웃(`2024-01-01 ~ 2026-12-02`), `--allow-oos` 1회, 코드·설정 fingerprint 동결 후.
- Stage 1 통과 전 홀드아웃 봉인 방법: `end <= 2023-12-31` 강제, `--allow-oos` 미사용, OOS 데이터 적재 시 `SystemExit`.
- 결과 열람 후 동일 가설 사후 튜닝 금지 동의: **예** (필수)

## 6. 성공·실패 기준
- `G0` Pre-Flight (실패 시 원장 미기록 중단):
  1) `prefix_invariance_ok` (다중 절단점), 2) `state_integrity_ok` (`available_cash >= 0`, `reserved_cash >= 0`, `invested <= equity`), 3) `cost_double_count_ok` (FIFO 로트 `entry_cost_n=1, exit_cost_n=1`), 4) `reentry_gap_ok` (완전 `FLAT` 기준 손절 `N=5`, 전체 `N=1` 분리 검증).
- Stage 1 (7게이트 전부 통과 필요):
  - `G1`: `D+1 시가 → D+21 종가` 20일 고정호라이즌 active 평균 초과수익 − 비중첩 inactive 평균 초과수익 `> 0`
  - `G2`: `Sharpe >= 0.50` AND `|MDD| <= 20.0%` AND `total_trades >= 30` (`TradeRecord` 1원포지션 1행 기준)
  - `G3`: `cost_2x_net_return_pct > 0.0`
  - `G4`: 이웃 4종 파라미터 지터 전건 `net_return_pct > 0.0` AND `Sharpe > 0.0`:
    1) `(k_buy1, k_buy2) = (0.50, 1.00)`, 2) `k_sl = 2.50`, 3) `k_tp1 = 2.00`, 4) `k_trail = 2.50`
  - `G5`: 5-시드(`7, 17, 29, 43, 59`) 플라시보. 각 종목 IS 거래일 캘린더(`position >= 65`)에서 동일 건수 비복원 순열 재배치 후 동일 분할매수·청산·락아웃·킬스위치 적용, `strategy_sharpe_raw > max(placebo_5_seeds_raw)`
  - `G6`: `vs 102110` 잔여 알파 `alpha_annualized > 0.0` AND `alpha_t_stat >= 2.0`
  - `G7`: 블록 WFO(`126d + 5d purge`) 양수 비율 `>= 0.50`
- Stage 2: `DSR >= 0.95` (실측 `n_trials` 기준; 현재 `37+1=38` 기준 가우시안 최소 연환산 Sharpe IS `1.3887` / Full `1.1770`), Full WFO `>= 5/8 (0.625)`, `not_tested == []`, 홀드아웃(`2024+`) 순수익 `> 0%` AND `Sharpe >= 0.50`, `ExecutorMode.PAPER_ONLY`.
- 최소 표본/기간: `TradeRecord >= 30`.

## 7. 다중검정·trial 계획
- 예상 trial 수: Stage 1 `1회` (`n_trials = 38`) + (통과 시) Stage 2 `1회`. Step0·G0·단위테스트는 원장 미기록.
- ledger 기록 방법: 공식 평가만 `append_experiment_ledger`로 정확히 1행씩 기록.
- 중간 peek 금지: Stage 1 통과 전 OOS(`2024+`) 열람 금지.
- **Step0 진입식 전수 점검 실측 (IS `2016-04-01 ~ 2023-12-28`, 원장 무접촉)**:
  - **고지**: 아래 수치는 사전 등록 전 IS Step0 읽기전용 점검에서 관측된 값이다.
  - 이중 카운트: `069500` raw `121` / effective(`gap=20`) `45` (`gap=40` `32`), `229200` raw `116` / effective(`gap=20`) `44` (`gap=40` `30`). 통합 `raw = 237`, `eff20 = 89` (`>= 60` GO), `eff40 = 62` (`>= 60` GO), `zero_trade_years = []`.
  - 연도별 분포 (`eff20`):
    - `069500`: `{2016: 5, 2017: 6, 2018: 4, 2019: 7, 2020: 6, 2021: 7, 2022: 3, 2023: 7}`
    - `229200`: `{2016: 4, 2017: 9, 2018: 3, 2019: 4, 2020: 7, 2021: 6, 2022: 4, 2023: 7}`
  - 고정호라이즌 진단 (`D+1 시가 → D+1+h 종가`, 비용 미반영):
    - 통합 `raw`: `t+5 +0.518%`, `t+10 +0.908%`, `t+20 +1.041%`, `t+40 +2.123%` (`vs_inact` 전 구간 `+0.40% ~ +1.00%p`)
    - 통합 `eff20`: `t+10 +0.530%`, `t+20 +0.535%`, `t+40 +0.875%` (`>= 2.5×ATR`: `t+20 30.9%`, `t+40 41.3%`)
  - 회전율·비용 드래그 (`eff20` 기준): `89 / 7.7481yr = 11.49회/yr × 0.43% = 4.94%/yr` (실제 `max_hold=40` 기준 `~8.0회/yr`, `~3.44%/yr`).
  - 기하·킬스위치 분포: `ATR14[D]/open[D+1]` 최댓값 `069500 2.853%`, `229200 5.764%` (`1.50 × 5.764% = 8.65% < 10.0%`); `102110` IS 일간 수익률 `<= -5.0%` `3`일(`min -6.9435%`).

## 8. 중단 규칙
- 데이터 결함 시: 조용한 절단·소급 보정 금지. OOS 행 발견·예열 부족 시 `SystemExit`.
- 차단/쿼터 실패 시: 로컬 캐시 완비, 외부 API 호출 `0건`.
- 가설 기각 시: `closed` 기록 후 동일 메커니즘 재시도·사후 튜닝 금지.

## 9. 코드·설정 fingerprint
- git commit: `69347cd` (러너 코드 동결 커밋; §9 사전 지문 동결 후 Stage 1 IS 실행)
- config hash: `config_fingerprint = a1cac63693d39f14789fc308f28ba1e2deade9114b9c0daa253f64f7cd8e54e3` / `strategy_fingerprint = 6655af1896b887e48a490686b94446f310095b7354a08639dc6d7c0744f6b994` / `core_strategy_fingerprint = 6290f73e91976d35cdd580d5c2f80f213d035a1b37286c99b8ad2d1dc499cdce`
- 데이터 manifest SHA-256:
  - `data/shared_cache/krx_etf/069500.pkl`: `20378a92b0a316a5ed18bff9652bc5918cf4b161b59ba92df3842d0d597c226e` (`105,511` bytes)
  - `data/shared_cache/krx_etf_stage0/229200.pkl`: `e7d5b10668d75b8d7fc4c9a71b8d86850d063360ce29f654d84cc1876de32e29` (`98,434` bytes)
  - `data/shared_cache/krx_etf/102110.pkl` (벤치): `1a3252fee2e98d851660b2b09b5d83194862dffa9a9d287ce034c9f83d94dcbc` (`105,511` bytes)

## 10. 결과 (평가 후 append)
- 실행일: 2026-12-17 (git `9aa9ea8`, 러너 코드 `69347cd`, config `a1cac63693d3…`, strategy `6655af1896b8…`)
- 결과: G0 4종 통과, 순수익 `-23.24%`, CAGR `-3.36%`, Sharpe `-0.59` (raw `-0.5851`), MDD `-29.76%`, 체결 `77`건(2차 추가 `36`, 3차 추가 `30`, 50% 익절 `31`, 트레일링 `28`, 바닥 `20`, 손절 `25`, 시간손절 `2`, 말일 강제 `2`, 승률 `45.5%`, 평균 보유 `28.5`일, 손익비 `0.61`), 수수료·슬리피지 `4,981,260`원, 20일 추세 스프레드 `+2.9880%` (`n=230`, G1 PASS), `cost_2x` `-31.39%`, 지터 4종 `-25.88%~-17.86%` (`Sharpe -0.64~-0.47`), 플라시보 `-0.5851 vs max 0.1433`, 잔여알파 `-4.62%/yr` (`t=-2.28`), 블록 WFO `6/14 (0.4286)`. 원장 `38`행 (`n_trials=38`, `DSR=0.0001`).
- 판정: **`closed`** (`G1`만 통과, `G2~G7` FAIL, OOS 미열람, `not_tested=['oos_not_evaluated']`).
- 후속 조치: 동일 메커니즘 재시도·사후 튜닝 금지(§8). 리포트 [h017-is-20261217.md](./h017-is-20261217.md), [h017-is-20261217.json](./h017-is-20261217.json).
