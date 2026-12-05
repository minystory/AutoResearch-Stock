# Kiwoom REST 수급 API 확인 (2026-12-05)

## 엔드포인트
- 실전: `https://api.kiwoom.com`
- 모의: `https://mockapi.kiwoom.com`
- 토큰: `POST /oauth2/token`
  - body: `grant_type=client_credentials`, `appkey`, `secretkey`
  - 응답: `token`, `token_type`, `expires_dt`
- 종목별 투자자매매동향(일별): `POST /api/dostk/stkinfo`
  - query/body: `dt=YYYYMMDD`, `stk_cd=005930`, `amt_qty_tp=1`,
    `trde_tp=0`, `unit_tp=1000`
  - headers: `api-id: ka10059`, `authorization: Bearer <token>`,
    `cont-yn`, `next-key` (연속조회)
- 참고 API: `ka10058`(투자자별 일별 매매종목), `ka10060`(차트),
  `ka10061`(기간합계)

## 제한
- 초당 20회, 일 40,000회 (외부 레퍼런스 기준, 공식 재확인 필요)
- 호출 게이트 필요: KIS/KRX와 동일한 방식으로 간격·일일 상한·쿨다운 적용

## 현재 상태
- 2026-12-05 08:30~21:00 **키움 전체 서비스 점검**으로 API 불가
- 토큰 요청이 `302 /start.html`로 리다이렉트됨
- `KIWOOM_BASE_URL`은 `.env`에서 비어 있음 → 모의/실전 host를 코드에서 선택해야 함

## 재시도 계획
1. 21:10 KST 토큰 발급 확인 (모의 키면 `mockapi`)
2. 20종목 × 1일 `ka10059` 조회
3. KIS 수급 캐시와 값 비교 (단위·부호·외국인/기관 정의)
4. 일치 시 티커 해시로 KIS/Kiwoom 분배, 각 티커 전 기간은 한 곳에서만 수집
