# 가설 사전 등록 명세서: H-010

> 작성일: 2026-12-07 (KST)  
> 정책 기준: `docs/research/oos-policy-20261205.md` v2.0

## 0. 식별자
- ID: `H-010` (`H-20261207-etf-erc-shrinkage`)
- 제목: KRX 5대 매크로 ETF 장기 추세 필터(`252d > 130730` & `MA200`) + Ledoit–Wolf 수축 공분산 기반 동일위험기여도(ERC) · 변동성 타게팅(`8%`) · `130730` 스윕
- 등록일: 2026-12-07
- 작성자: AI Agent + Human Operator
- 상태: `closed`

## 1. 가설 (반증 가능)
- 한 문장: 매도세가 `0.0%`인 KRX 상장 5대 직교 매크로 ETF(`069500`, `143850`, `152380`, `132030`, `138230`)와 단기자금(`130730`) 위에서, 252일 초과수익률 & 200일 이동평균을 동시 통과한 활성 추세 자산 집합 $A(D)$에 대해 120거래일 Ledoit–Wolf(2004) 해석적 수축 공분산 행렬 기반의 **동일위험기여도(ERC, 박스 상한 `0.45`)** 비중과 Ex-Ante 변동성 타게팅(`8%`, 무레버리지, 잔여 `130730` 스윕)을 저회전(`no_trade_band = 0.08`, `rebalance_days = 20`)으로 운용하면, **추세 신호 치환(Track A)과 ERC 리스크 비중 치환(Track B) 이중 플라시보·실현 변동성 감소·비용 2배·`102110` 대비 잔여 알파(`t >= 2.0`)** 등 Stage 1 7개 게이트를 모두 통과한다.
- 예상 방향: `1/sigma^2` HRP의 채권 편중과 표본 공분산 추정 오차를 Ledoit–Wolf 수축 ERC로 제거하고 21일 단기 whipsaw(`H-007`)를 배제한 장기 추세(`252d & MA200`)를 결합해, 활성 동일비중 대비 낮은 실현 변동성과 높은 Sharpe·안정적 `alpha_t >= 2.0`을 달성한다.
- 반증 조건:
  1. Stage 1 IS(`2016-04-01 ~ 2023-12-31`, `n_trials: 29 -> 30`)에서 7개 게이트 중 하나라도 미달하면 `2024-01-01+` 홀드아웃을 열람하지 않고 즉시 `closed`로 기각한다.
  2. Stage 1 7개 게이트 전부 통과 시 `evaluating` 상태로 중단하고 사용자 승인 후 Stage 2 전 구간(`--allow-oos`)을 단 1회 동결 평가한다.

## 2. 메커니즘·선행 근거 (기존 `H-001`·`H-003`·`H-007`과의 직교성)
- 선행 실증 교훈 (`n_trials = 29`):
  - `H-003`은 비활성 자산이 역변동성 분모에 잔류하고 상관관계를 배분 단계에 반영하지 못해 `alpha_t = 1.61 (< 2.0)`에서 탈락했다.
  - `H-007`은 21일 수익률에 `63.2%` 가중치를 둔 `13612W`가 KRX 매크로 ETF의 단기 평균회귀 whipsaw를 맞아 신호 스프레드가 음전(`-0.0262%`)하며 탈락했다.
- `H-010`의 독립 메커니즘 및 검증 보완:
  1. **비모수 Ledoit–Wolf(2004) 수축 공분산 + Spinu(2013) 볼록 최적화 ERC**: 단순 `1/sigma` (`H-003`)나 `1/sigma^2` HRP가 아니라, 해석적 최적 수축 계수 $\hat{\delta}^*$ 로 정제된 공분산 $\hat{\Sigma}_{\text{LW}}$ 위에서 모든 활성 자산의 한계 리스크 기여도 $RC_i = w_i (\hat{\Sigma}_{\text{LW}} w)_i / \sigma_p$ 를 균등화(`0 <= w_i <= 0.45`)해 `069500`·`143850` 주식 클러스터 과집중과 채권 편중을 동시에 방지한다.
  2. **장기 1년 초과추세 & 200일선 동시 확인 (`252d > 130730` & `close >= MA200`)**: 단기 노이즈를 완전히 배제하고 `138230` 무조건 매수(`H-001`) 없이 유일한 현금 대피처 `130730`으로 단일화한다.
  3. **이중 반증 게이트(Dual G1 & Dual G5)**: 신호가 없는 할당기의 플라시보 불능 문제를 원천 차단하기 위해 ① G1은 **방향성 추세 스프레드 > 0 AND ERC 실현 변동성 < 활성 동일비중 변동성**을 동시 요구하고, ② G5는 **Track A(추세 자산군 치환 5시드) + Track B(ERC 비중 치환 5시드) 총 10개 플라시보**를 모두 상회할 것을 요구한다.

## 3. 데이터·유니버스 (기존 7종 ETF 캐시만 사용, 추가 외부 API 0건)
- 원천: Stage 1 IS `data/shared_cache/krx_etf` (`2015-03-02 ~ 2023-12-28`, 7종 각 `2,176`거래일, 결측 `0`건). Stage 2 `data/shared_cache/krx_etf_oos`는 Stage 1 통과 및 사용자 승인 전까지 미접근.
- 유니버스:
  - 배분 대상 5종 (`asset_etfs`): `069500`, `143850`, `152380`, `132030`, `138230`
  - 현금 스윕 (`cash_etf`): `130730`
  - 벤치마크 (`benchmark_etf`): `102110`

## 4. 피처·규칙 (동결)
1. **장기 추세 필터 (`trend_lookback = 252`, `ma_days = 200`, `<= D` 엄격 인과)**:
   - 자산 $i \in \text{asset\_etfs}$ 는 $r_{i,252}(D) > r_{130730,252}(D)$ **AND** $C_i(D) \ge \frac{1}{200}\sum_{t=0}^{199} C_i(D-t)$ 를 모두 만족할 때 활성 집합 $A(D)$ 에 포함된다.
2. **Ledoit–Wolf (2004) scaled-identity 수축 공분산 (`cov_lookback = 120`, `vol_floor = 0.03`)**:
   - $A(D)$ 자산의 최근 `120`거래일 일간 수익률 행렬 $R \in \mathbb{R}^{120 \times m}$ 에 대해 중심화 표본 공분산 $S$, 목표 $\mu I$ ($\mu = \text{tr}(S)/m$), 4차 모멘트 추정 기반 최적 수축강도 $\hat{\delta}^* \in [0, 1]$ 를 산출해 연환산 수축 공분산 $\hat{\Sigma}_{\text{LW}} = 252 \cdot (\hat{\delta}^* \mu I + (1-\hat{\delta}^*) S)$ 를 구한다(대각 하한 $\text{vol\_floor}^2$).
3. **박스 제약 ERC(Equal Risk Contribution) 최적화 (`max_single_weight = 0.45`)**:
   - $|A(D)| = 0$: 위험자산 비중 `0.0`, `130730` `100%`.
   - $|A(D)| = 1$: 단일 활성 자산 `0.45` 상한 적용(잔여 현금 스윕).
   - $|A(D)| \ge 2$: $\hat{\Sigma}_{\text{LW}, A}$ 에 대해 Spinu 좌표하강 반복 + 단일 상한 `0.45` 반복 클리핑-재최적화로 미상한 자산 간 $w_i (\hat{\Sigma}_{\text{LW}} w)_i$ 를 균등화한다(모든 자산이 상한에 걸리면 예: $|A|=2$ 에서 `0.45, 0.45` → 합 `0.90`).
4. **Ex-Ante 변동성 타게팅 (`target_vol = 0.08`, 무레버리지) + 현금 스윕**:
   - $\sigma_p = \sqrt{\mathbf{w}_{\text{erc}}^\top \hat{\Sigma}_{\text{LW}, A} \mathbf{w}_{\text{erc}}}$
   - $\lambda = \min\!\left(1.0,\; \frac{0.08}{\max(\sigma_p, 0.03)}\right)$
   - $w_i(D) = \lambda \cdot w_{\text{erc}, i}$ ($i \in A(D)$), $w_{130730}(D) = 1.0 - \sum_{i \in A(D)} w_i(D)$.
5. **체결·비용 모델** (`src/portfolio/cross_asset_voltarget.py` `run_etf_portfolio_backtest` 읽기 전용 재사용):
   - `capital = 50_000_000`, `rebalance_days = 20`, `no_trade_band = 0.08`
   - `commission_rate = 0.00015`, `tax_rate_sell = 0.0`, `slippage_rate = 0.002`
   - `D`일 종가 신호 → `D+1`일 시가 체결

## 5. Stage 1 IS 검증 게이트 (7개, 듀얼 G1 & 듀얼 G5 적용)
- 평가 구간: `2016-04-01 ~ 2023-12-31` (`--allow-oos` 금지, 원장 `n_trials: 29 -> 30`)
1. `G1` (`stage1:dual_fast_fail`): (a) 20거래일 선행 초과수익률 스프레드 `E[r_20d | active] - E[r_20d | inactive] > 0.0` **AND** (b) `|A| >= 2` 리밸런싱 구간의 ERC 실현 연변동성 평균 < 활성 동일비중(`1/|A|`) 실현 연변동성 평균
2. `G2` (`stage1:risk_adjusted`): `Sharpe >= 0.50` AND `|MDD| <= 20.0%`
3. `G3` (`stage1:cost_2x`): `cost_2x_net_return_pct > 0.0`
4. `G4` (`stage1:param_jitters`): 4종 지터 `(target_vol, rebalance_days) in {(0.06, 20), (0.10, 20), (0.08, 15), (0.08, 30)}` 전부 `net_return_pct > 0` AND `Sharpe > 0`
5. `G5` (`stage1:dual_placebo`): `Sharpe > max(all 10 placebo seeds)` — Track A 추세 활성 치환 `(7, 17, 29, 43, 59)` 5시드 **AND** Track B ERC 비중 치환 `(107, 117, 129, 143, 159)` 5시드
6. `G6` (`stage1:residual_alpha`): `102110` 대비 `alpha_annualized > 0` AND `alpha_t_stat >= 2.0`
7. `G7` (`stage1:block_wfo`): `block_wfo.positive_ratio >= 0.50` (`block_days = 126`, `purge_days = 5`)
- 보조 진단(비게이트): `static_ew`(5종 20% 동일비중), `ew_trend`(동일 추세 필터 + 활성 동일비중 + 8% 볼타겟), `102110` Buy & Hold.

## 6. Stage 2 전 구간·홀드아웃 합격 기준 (Stage 1 7/7 통과 및 사용자 승인 후에만 실행)
- 전 구간(`2016-04-01 ~ 2026-12-02`) 동결 평가 (`--allow-oos`, 코드·설정 `0줄` 수정):
  1. `stage2:stage1_passed`: Stage 1 7개 게이트 전부 통과
  2. `stage2:dsr`: `DSR >= 0.95`
  3. `stage2:block_wfo`: `block_wfo.positive_ratio >= 0.625` AND `blocks_evaluated >= 8`
  4. `stage2:not_tested`: `not_tested == []`
  5. `stage2:holdout_net`: 홀드아웃 단독(`2024-01-01+`) `net_return_pct > 0.0`
  6. `stage2:holdout_sharpe`: 홀드아웃 단독(`2024-01-01+`) `Sharpe >= 0.50`
- **결과 열람 후 동일 가설 사후 튜닝 금지 동의: 예**

## 7. 다중검정·홀드아웃 비열람(No-Peek) 계획
- `docs/research/experiment_ledger.jsonl` 현재 누적 `n_trials = 29`; 본 가설 Stage 1 공식 실행으로 정확히 1행 추가(`n_trials = 30`).
- Stage 1 IS(`end = 2023-12-31 < 2024-01-01`) 실행 시 `--allow-oos`를 전달하지 않으며, 미달 시 `2024+` 홀드아웃을 열람하지 않고 즉시 `closed` 종결한다.

## 8. 무결성 중단 규칙 (Abort Rules)
- 필수 ETF 6종(`069500`, `143850`, `152380`, `132030`, `138230`, `130730`) 또는 `102110` 피클 누락, 예열 바 `< 253`거래일, 평가 구간 결측·비양수 `open`/`close` 발견 시 백테스트 및 원장 기록 전 즉시 중단한다.

## 9. 동결 설정 (실행 전 기록)
```json
{
  "hypothesis_id": "H-010",
  "capital": 50000000,
  "asset_etfs": ["069500", "143850", "152380", "132030", "138230"],
  "cash_etf": "130730",
  "benchmark_etf": "102110",
  "trend_lookback": 252,
  "ma_days": 200,
  "cov_lookback": 120,
  "vol_floor": 0.03,
  "max_single_weight": 0.45,
  "target_vol": 0.08,
  "rebalance_days": 20,
  "no_trade_band": 0.08,
  "commission_rate": 0.00015,
  "slippage_rate": 0.002,
  "etf_sell_tax_rate": 0.0,
  "jitters": [[0.06, 20], [0.10, 20], [0.08, 15], [0.08, 30]],
  "placebo_trend_seeds": [7, 17, 29, 43, 59],
  "placebo_erc_seeds": [107, 117, 129, 143, 159],
  "holdout_start": "2024-01-01"
}
```

## 10. 실행 결과 (사후 기록)
- **Stage 1 IS 공식 1회 평가 결과 (`2016-04-01 ~ 2023-12-31`, `allow_oos=False`, `n_trials=30`)**: **기각 (`closed`, `4/7` PASS, `2024+` OOS 미열람)**
  - 리포트: `docs/research/h010-is-20261207.md` / `docs/research/h010-is-20261207.json`
  - `config_fingerprint`: `55429e94d8d0e2f9b9f91e2adcdf01a99157bafc3bd8c65c3860430ac4d5895e`
  - 성과: Net `+19.67%` (`CAGR +2.35%`), `Sharpe 0.42`, `MDD -13.42%`, `Trades 85`, `Fees 5,150,302 KRW`, `DSR 0.1809`
  - 통과(4/7): `stage1:dual_fast_fail` (스프레드 `+0.2475%`, ERC 실현변동성 `7.3704%` < EW `7.9785%`), `stage1:cost_2x` (`+9.63%`), `stage1:param_jitters` (`+18.45% ~ +27.46%`, `Sharpe 0.39 ~ 0.54`), `stage1:block_wfo` (`8/14 = 0.5714`)
  - 탈락(3/7): `stage1:risk_adjusted` (`Sharpe 0.42 < 0.50`), `stage1:dual_placebo` (Track A max `0.54` / med `0.21`, Track B ERC치환 max `0.80` / med `0.43`), `stage1:residual_alpha` (`ann +1.74%`, `t = 0.84 < 2.0`, `beta = 0.0918`)
  - 대조군: `ew_trend` (`+27.20%`, `Sharpe 0.54`, `MDD -12.50%`), `static_ew` (`+51.04%`, `Sharpe 0.80`, `MDD -16.37%`), `102110` (`+75.39%`, `Sharpe 0.52`, `MDD -37.86%`)
  - 사후 진단(튜닝 금지): Dual G1이 입증하듯 Ledoit–Wolf ERC는 실제로 활성 동일비중(`ew_trend`) 대비 변동성을 낮췄으나(`7.37%` vs `7.98%`), KRX 5대 ETF 풀에서는 저변동 채권(`152380`)·달러(`138230`) 비중 편중으로 수익이 잠식되어 `ew_trend`(`Sharpe 0.54`), 무작위 비중 치환 Track B 중앙값(`0.43`, 최대 `0.80`), `static_ew`(`0.80`) 모두에 밀렸다. 사후 튜닝 없이 즉시 종결한다.
