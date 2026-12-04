# KIS 수급(`flow_persistence_20`) 판정: not_tested 유지 (2026-12-04)

## 결론
- `flow_persistence_20`은 **`not_tested`로 유지**한다.
- 이에 따라 Stage 2 게이트는 **FAIL 확정**이다.
- S-003 동결·paper-only 원칙은 그대로 유지한다.

## 근거 1 — KIS 자격증명 무효
- `.env`의 `KIS_APP_KEY`/`KIS_APP_SECRET`으로 토큰 발급 시도.
- 모의투자(`openapivts.koreainvestment.com:29443`)와
  실전(`openapi.koreainvestment.com:9443`) 모두 **HTTP 403**:
  `EGW00103 유효하지 않은 AppKey입니다.`
- 키 재발급·유효화 전에는 KIS API를 호출할 수 없다.

## 근거 2 — API 구조상 전 기간 수집 비용
- 후보 API: `investor-trade-by-stock-daily` (종목별 투자자매매동향 일별)
- 파라미터가 **단일 날짜**이고 `tr_cont` 페이지네이션으로 과거를 이어받는다.
- 2016~2026 전체·3,415종목을 채우려면 종목당 수십 회, 전체 **수만~수십만 호출**이
  필요해 일일 한도·시간 내 현실적이지 않다.
- 시장별 집계 API(`foreign_institution_total`)는 종목별 수급이 아니다.

## 근거 3 — Stage 2 잔여 조건
- OOS(2016~2026)에서 defended_core DSR **0.9492**로 기준 0.95에 0.0008 미달.
- 수급을 채워도 DSR·WFO 조건을 함께 통과해야 하므로, 수급만으로 Stage 2 통과가
  보장되지 않는다.

## 재검토 조건
1. 유효한 KIS AppKey/Secret 확보(모의·실전 도메인 확인)
2. 종목별 장기 수급을 제공하는 대체 원천 확보
3. 위 조건 충족 시, **설정 동결·1회 평가** 원칙으로 별도 승인 후 재개

## 2026-12-04 재확인 (추가)
- AutoResearchStock `.env` 키: 모의/실전 모두 **403 EGW00103**(유효하지 않은 AppKey).
  구조(36자 key, 180자 secret, paper/vts)는 정상이나 키 자체가 무효.
- 같은 PC의 `OHLCV/.env` 키: **모의투자 도메인에서 유효**(토큰 발급 OK).
  - `investor-trade-by-stock-daily` 조회 성공(005930, 2026-12-01, 30행).
  - 과거 조회도 가능: 2016-12-01, 2020-01-02 각각 30행 반환.
  - 토큰은 **1분당 1회** 제한(`EGW00133`) → 캐시 필수.
- 따라서 차단 원인은 KIS 전체가 아니라 **이 프로젝트의 키**다. 키를 교체하면
  flow 수집 재검토가 가능하다. 다만 전 종목·전 기간은 30일/호출 기준
  약 30만 호출 규모로, 유니버스 축소나 페이지네이션 확인이 필요하다.

## 금지
- Stage 2를 통과시키기 위해 게이트·기간·파라미터를 조정하는 행위
- `not_tested`를 측정값으로 바꾸는 행위
