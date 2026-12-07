# 가설 사전 등록 명세서: H-007

> 작성일: 2026-12-07 (KST)  
> 정책 기준: `docs/research/oos-policy-20261205.md` v2.0

## 0. 식별자
- ID: `H-007` (`H-20261207-etf-canary-riskparity`)
- 제목: KRX 5대 매크로 ETF `13612W` 가중 초과모멘텀 + 카나리아 브레드스 리스크 예산 + 활성 추세 재정규화 저회전 리스크패리티 (`target_vol = 8%`, `no_trade_band = 0.08`)
- 등록일: 2026-12-07
- 작성자: AI Agent + Human Operator
- 상태: `closed`

## 1. 가설 (반증 가능)
- 한 문장: 매도세가 `0.0%`인 KRX 상장 5대 직교 매크로 ETF(`069500`, `143850`, `152380`, `132030`, `138230`)와 단기자금 ETF(`130730`) 위에서, `13612W` 가중 초과모멘텀과 성장/금리 3종 카나리아 브레드스 리스크 예산 $B(D)$, 그리고 비활성 자산을 분모에서 제거한 활성 추세 집합 $A(D)$ 내부 역변동성 재정규화·반복 워터필링(`max_single_weight = 0.50`)·60일 공분산 변동성 타게팅(`target_vol = 8%`)·저회전 무매매 밴드(`no_trade_band = 0.08`)를 결합해 월간(20거래일) 리밸런싱으로 운용하면, 거래비용 차감 후 `102110` 대비 유의한 잔여 알파(`alpha_t_stat >= 2.0`), 비용 2배 내성, 플라시보 우위 및 Stage 1 7개 게이트를 모두 통과한다.
- 예상 방향: `H-003`의 3대 구조적 누수(비활성 자산 분모 잔류 캐시 드래그, 느린 비가중 룩백, 10.45% 거래비용 드래그)를 제거함으로써 낮은 MDD(`|MDD| <= 20%`)를 유지하면서 `Sharpe`를 `H-003(0.74)` 대비 크게 끌어올려 `alpha_t_stat >= 2.0`과 Stage 2 `DSR >= 0.95` 허들(`Sharpe >= 1.15`) 진입 가능성을 확보한다.
- 반증 조건:
  1. Stage 1 IS(`2016-04-01 ~ 2023-12-31`)에서 7개 게이트 중 하나라도 미달하면 `2024-01-01+` 홀드아웃을 열람하지 않고 즉시 `closed`로 기각한다.
  2. Stage 1 7개 게이트 전부 통과 시 `evaluating` 상태로 중단하고 사용자 승인 후 Stage 2 전 구간(`--allow-oos`)을 단 1회 동결 평가한다.

## 2. 메커니즘·선행 근거
- 선행 실증 진단 (`H-001`~`H-006`, `n_trials = 26`):
  - 개별주 롱온리 전략(`H-002`, `H-004`, `H-005`, `H-006`)은 KRX 매도세·공매도 제약·팩터 소멸로 전원 Stage 1 탈락했다.
  - 반면 KRX 5대 ETF 크로스-에셋 전략(`H-003`)은 Stage 1 6/7 통과(`Sharpe 0.74`, `MDD -8.10%`, `cost_2x +20.14%`, `WFO 10/14`)를 기록했으나 `alpha_t = 1.61 (< 2.0)` 단독 사유로 탈락했다.
- `H-003`과 구별되는 3가지 독립 메커니즘 교정 (단순 파라미터 튜닝 아님):
  1. **활성 추세 집합 $A(D)$ 내부 역변동성 재정규화 + 반복 워터필링**: `H-003`은 하락 추세 자산도 `sum(1/sigma_j)` 분모에 남겨 영구적인 유휴 현금 드래그를 유발했다. `H-007`은 $S_i(D) > 0$인 활성 집합 $A(D)$ 내부에서만 역변동성을 정규화하고 단일 자산 상한 `0.50` 초과분을 미상한 활성 자산에 반복 워터필링으로 재배분한다.
  2. **`13612W` 가중 초과모멘텀 + 3종 카나리아 브레드스 리스크 예산 $B(D)$**: 비가중 `(21, 63, 126, 252)` 대신 Keller의 `13612W` 가중치 `(12, 4, 2, 1)`로 추세 전환 반응속도를 높이고, 주식·국채 카나리아(`069500`, `143850`, `152380`) 중 음수 개수 $k(D)$에 따라 총 위험 예산을 $B(D) = 1.0 - 0.25 k(D)$로 단계적 축소하여 2022년형 주식·채권 동반 하락기 손실을 방어한다.
  3. **저회전 무매매 밴드(`no_trade_band = 0.08`)**: `H-003`에서 발생한 188회 거래(`-10.45%` 수수료·슬리피지 드래그)를 구조적으로 절감하되, `target_w == 0.0` 완전 청산은 밴드 예외로 즉시 집행한다.

## 3. 데이터·유니버스
- 가격 원천:
  - Stage 1 IS ETF 캐시: `data/shared_cache/krx_etf` (`2015-03-02 ~ 2023-12-28`, 7종 각 `2,176`거래일, 추가 외부 API 0건)
  - Stage 2 전 구간 ETF 캐시(Stage 1 통과 및 사용자 승인 전까지 미접근): `data/shared_cache/krx_etf_oos`
- 유니버스 (사전 고정):
  - 추세 배분 5종 (`trend_etfs`): `069500`(KODEX 200), `143850`(TIGER 미국S&P500선물(H)), `152380`(KODEX 국고채10년), `132030`(KODEX 골드선물(H)), `138230`(KOSEF 미국달러선물)
  - 카나리아 3종 (`canary_etfs`): `069500`, `143850`, `152380` (주식 2종 + 국채 10년물; 금·달러는 방어적 추세 자산)
  - 현금 스윕 ETF (`cash_etf`): `130730`(KOSEF 단기자금)
  - 벤치마크 (`benchmark_etf`): `102110`(TIGER 200)
- 인과성 규칙: 모든 시계열 로더는 `<= end` 엄격 인과 절단을 적용하며, 기준일 `D` 종가 이하만 사용해 `D+1`일 시가에 체결한다.

## 4. 피처·규칙 (동결)
1. **`13612W` 초과모멘텀 점수** (`lookbacks = (21, 63, 126, 252)`, `weights = (12, 4, 2, 1)`):
   $$e_{i,L}(D) = \frac{C_i(D)}{C_i(D-L)} - \frac{C_{130730}(D)}{C_{130730}(D-L)}, \quad S_i(D) = \frac{12 e_{i,21} + 4 e_{i,63} + 2 e_{i,126} + 1 e_{i,252}}{19}$$
   - 활성 추세 집합: $A(D) = \{i \in \text{trend\_etfs} \mid S_i(D) > 0\}$.
2. **카나리아 브레드스 리스크 예산 $B(D)$**:
   - $k(D) = |\{c \in \text{canary\_etfs} \mid S_c(D) \le 0\}| \in \{0, 1, 2, 3\}$
   - $B(D) = 1.0 - 0.25 \cdot k(D) \in \{1.00, 0.75, 0.50, 0.25\}$ (단, $A(D) = \emptyset$이면 위험 비중 `0.0`, `130730` `100%`).
3. **활성 집합 역변동성 + 반복 워터필링 (`vol_lookback = 60`, `vol_floor = 0.03`, `max_single_weight = 0.50`)**:
   - $\sigma_i(D) = \max(\text{std}_{60}(r_i) \cdot \sqrt{252},\; 0.03)$
   - $w^{\text{rel}}_i = (1/\sigma_i) / \sum_{j \in A(D)} (1/\sigma_j)$ ($i \in A(D)$)
   - `max_single_weight = 0.50` 상한 적용 후 초과분을 미상한 활성 자산에 비례 재배분하는 반복 워터필링 수행 (활성 자산이 1종뿐이면 `0.50` 상한 적용, 잔여분은 현금 스윕).
4. **공분산 변동성 타게팅 (`target_vol = 0.08`, 무레버리지)**:
   - $\sigma_p = \sqrt{\mathbf{w}_{\text{cap}}^\top \Sigma_A(D) \mathbf{w}_{\text{cap}}}$ (60일 연환산 표본 공분산 `ddof=1`)
   - $\lambda = \min\!\left(B(D),\; \frac{0.08}{\max(\sigma_p, 0.03)},\; 1.0\right)$
   - $w_i(D) = \lambda \cdot w^{\text{cap}}_i$ ($i \in A(D)$), $w_{130730}(D) = 1.0 - \sum_{i \in A(D)} w_i(D)$.
5. **체결·비용 모델**:
   - `capital = 50_000_000`, `rebalance_days = 20`, `no_trade_band = 0.08`
   - `commission_rate = 0.00015`, `tax_rate_sell = 0.0`, `slippage_rate = 0.002`
   - `src/portfolio/cross_asset_voltarget.py`의 `run_etf_portfolio_backtest` 읽기 전용 재사용.

## 5. Stage 1 IS 검증 게이트 (7개)
- 평가 구간: `2016-04-01 ~ 2023-12-31` (`--allow-oos` 금지, 원장 `n_trials: 26 -> 27`)
1. `G1` 신호 스프레드: `trend_signal_spread > 0` (`E[r_20d | S_i > 0] - E[r_20d | S_i <= 0] > 0`)
2. `G2` 위험조정 성과: `Sharpe >= 0.50` AND `|MDD| <= 20.0%`
3. `G3` 비용 2배 스트레스: `cost_2x_net_return_pct > 0.0`
4. `G4` 파라미터 지터 4종: `(tv, band) in {(0.06, 0.08), (0.10, 0.08), (0.08, 0.05), (0.08, 0.10)}` 전부 `net_return_pct > 0` AND `Sharpe > 0`
5. `G5` 5-시드 플라시보: `Sharpe > max(placebo_5_seeds)` (`seeds = (7, 17, 29, 43, 59)`, 리밸런싱일별 5개 ETF 점수 횡단면 치환)
6. `G6` 벤치마크 잔여 알파: `102110` 대비 `alpha_annualized > 0` AND `alpha_t_stat >= 2.0`
7. `G7` 블록 WFO: `block_wfo.positive_ratio >= 0.50` (`block_days = 126`, `purge_days = 5`)

## 6. Stage 2 전 구간·홀드아웃 합격 기준 (Stage 1 7/7 통과 및 사용자 승인 후에만 실행)
- 전 구간(`2016-04-01 ~ 2026-12-02`) 동결 평가 (`--allow-oos`, 코드·설정 `0줄` 수정):
  1. `stage2:stage1_passed`: Stage 1 7개 게이트 전부 통과
  2. `stage2:dsr`: `DSR >= 0.95` (전역 누적 `n_trials` 기준)
  3. `stage2:block_wfo`: `block_wfo.positive_ratio >= 0.625` (`>= 5/8`) AND `blocks_evaluated >= 8`
  4. `stage2:not_tested`: `not_tested == []`
  5. `stage2:holdout_net`: 홀드아웃 단독 구간(`2024-01-01 ~ 2026-12-02`) `net_return_pct > 0.0`
  6. `stage2:holdout_sharpe`: 홀드아웃 단독 구간(`2024-01-01 ~ 2026-12-02`) `Sharpe >= 0.50`
- **결과 열람 후 동일 가설 사후 튜닝 금지 동의: 예** (`docs/research/oos-policy-20261205.md` v2.0)

## 7. 다중검정·홀드아웃 비열람(No-Peek) 계획
- `docs/research/experiment_ledger.jsonl` 현재 누적 `n_trials = 26`; 본 가설 Stage 1 공식 실행으로 정확히 1행 추가(`n_trials = 27`).
- Stage 1 IS(`end = 2023-12-31 < 2024-01-01`) 실행 시 `--allow-oos`를 전달하지 않으며, 7개 게이트 중 1개라도 미달 시 `2024-01-01+` 홀드아웃을 열람하지 않고 즉시 `closed`로 종결한다.

## 8. 무결성 중단 규칙 (Abort Rules)
- 필수 ETF 6종(`069500`, `143850`, `152380`, `132030`, `138230`, `130730`) 또는 벤치마크(`102110`) 피클 누락, 예열 바 `< 253`거래일, 평가 구간 내 `open <= 0` / `close <= 0` / `NaN` 발견 시 백테스트 및 원장 기록 전 즉시 중단한다.

## 9. 동결 설정 및 재현성 핑거프린트 (실행 전 기록)
- 기준 Git 커밋: `d7677c3`
- `config_fingerprint`: `403ad1d5a543a3196f6852bb21f4e637a353ae0914464917d469f0e6d7fe7099`
- 동결 `H007Config` JSON:
```json
{
  "hypothesis_id": "H-007",
  "capital": 50000000,
  "trend_etfs": ["069500", "143850", "152380", "132030", "138230"],
  "canary_etfs": ["069500", "143850", "152380"],
  "cash_etf": "130730",
  "benchmark_etf": "102110",
  "momentum_lookbacks": [21, 63, 126, 252],
  "momentum_weights": [12.0, 4.0, 2.0, 1.0],
  "vol_lookback": 60,
  "vol_floor": 0.03,
  "target_vol": 0.08,
  "max_single_weight": 0.50,
  "rebalance_days": 20,
  "no_trade_band": 0.08,
  "commission_rate": 0.00015,
  "slippage_rate": 0.002,
  "etf_sell_tax_rate": 0.0,
  "jitters": [[0.06, 0.08], [0.10, 0.08], [0.08, 0.05], [0.08, 0.10]],
  "placebo_seeds": [7, 17, 29, 43, 59],
  "holdout_start": "2024-01-01"
}
```

## 10. 실행 결과 (사후 기록)
- **Stage 1 IS 공식 1회 평가 결과 (`2016-04-01 ~ 2023-12-31`, `allow_oos=False`, `n_trials=27`)**: **기각 (`closed`, `2/7` PASS, `2024+` OOS 미열람)**
  - 리포트: `docs/research/h007-is-20261207.md` / `docs/research/h007-is-20261207.json`
  - 성과: Net `+14.60%` (`CAGR +1.78%`), `Sharpe 0.42`, `MDD -9.58%`, `Trades 169`, `Fees 7,729,508 KRW`, `cost_2x -0.52%`, `DSR 0.1917`
  - 통과(2/7): `stage1:param_jitters` (`+12.21% ~ +19.09%`, Sharpe `0.40 ~ 0.48`), `stage1:block_wfo` (`10/14 = 0.7143`)
  - 탈락(5/7): `stage1:signal_spread` (`-0.0262%`, active `0.4682%` < inactive `0.4945%`), `stage1:risk_adjusted` (`Sharpe 0.42 < 0.50`), `stage1:cost_2x` (`-0.52%`), `stage1:placebo` (`max Sharpe 0.49 > 0.42`), `stage1:residual_alpha` (`ann +0.97%, t=0.65 < 2.0`)
  - 대조군: `static_ew` (`+51.04%`, `Sharpe 0.80`, `MDD -16.37%`, `6` trades, `270,436 KRW`), `102110` (`+75.39%`, `Sharpe 0.52`, `MDD -37.86%`)
  - 사후 진단(튜닝 금지): `13612W`가 21일(1개월) 수익률에 `12/19 (63.2%)` 비중을 집중해 KRX 매크로 ETF의 1개월 단기 평균회귀/whipsaw에 노출되었고, 이로 인해 신호 스프레드가 음전(`-0.0262%`)하고 거래비용(`7.73M KRW`)이 오히려 `H-003(5.22M KRW)`보다 증가했다. 사후 튜닝 없이 즉시 종결한다.
