# OOS 평가 프로토콜 사전 등록 (2026-12-04)

## 1. 목적
DART PIT Phase 1·1.5와 Hybrid v3 설정을 **동결한 상태**에서 2024-01-01 이후
홀드아웃 구간을 1회 평가한다. 결과를 보고 설정을 수정하지 않는다.

## 2. 평가 구간
| 구간 | 기간 | 용도 |
|---|---|---|
| IS | 2016-01-01 ~ 2023-12-31 | 기존 결과(참조) |
| OOS | 2024-01-01 ~ 2026-12-02 | 홀드아웃 |
| 전체 | 2016-01-01 ~ 2026-12-02 | Stage 1/2 게이트(공식 1회) |

- `fresh_holdout_ok` 기준(2026-12-01 이후) 충족.
- ETF 일봉은 OHLCV_DB가 2026-11-25에서 끊겨, 11-26~12-02 구간만 네이버 일봉으로 보충했다(주식은 12-03까지 DB).
- OOS 전용 수치는 보조 리포트로만 산출하며, 설정 변경 근거로 사용하지 않는다.

## 3. 데이터
- OHLCV: `data/shared_cache/krx_stocks_oos`, `krx_etf_oos` (2015-01-01~2026-12-02)
  - 주식·시장: OHLCV_DB export
  - ETF 꼬리(11-26~12-02): 네이버 일봉 보충
- DART: FY2024·FY2025 연간 재무를 1회 수집, `restated_only`
- PIT export: `--as-of 2026-12-02`
- 수집·export 후 데이터 체크섬을 기록한다.

## 4. 설정 동결
- `run_hybrid_v3.py` 기본값 그대로:
  - capital 50,000,000 KRW
  - satellite max weight 0.30
  - satellite factor `low_vol_60`
  - cost: commission 0.015%, sell tax 0.3%, slippage 0.2%
- arm: `static_core`, `defended_core`, `hybrid_unified`
- PIT `max_debt_ratio` 기본값(300%)
- 코드 변경 금지: 평가 중 전략·비용·유니버스 파라미터를 수정하지 않는다.

## 5. 실행 규칙
1. 공식 실행은 **1회**:
   `--allow-oos --start 2016-01-01 --end 2026-12-02`
2. OOS 전용 보조 실행(선택):
   `--allow-oos --start 2024-01-01 --end 2026-12-02`
   - 같은 설정, 결과는 리포트에만 사용
3. `experiment_ledger.jsonl`에 기록하고 SHA-256·설정 fingerprint를 남긴다.

## 6. 판정
- 기존 Stage 1/2 게이트를 그대로 사용한다.
- `flow_persistence_20`은 KIS 수급 미구현으로 `not_tested` → **Stage 2는 FAIL 예상**.
- Stage 2 통과 여부와 무관하게 S-003 동결·paper-only 원칙을 유지한다.

## 7. 금지
- OOS 결과를 본 뒤 파라미터·유니버스·비용·PIT 설정을 바꾸는 행위
- OOS 구간을 여러 번 나눠 보며 선택하는 행위
- OOS 데이터를 IS 재튜닝에 사용하는 행위

## 8. 산출물
- `docs/research/hybrid-v3-oos-2026.md` / `.json`
- `docs/research/experiment_ledger.jsonl` 추가 항목
- 데이터 manifest(SHA-256)
