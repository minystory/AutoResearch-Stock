# OHLCV 캐시 구축 보고서 (KOSPI 상위 200)

- 일시: 2026-11-16 (KST 야간 실행)
- 캐시 위치: `D:\Agent Project\AutoResearchStock\data\ohlcv_cache\` (git 추적 제외, 미커밋)
- 기간: 2021-01-01 ~ 2026-10-31 (실측 범위: 2021-01-04 ~ 2026-10-30, 거래일 기준)

## 결과

- 성공 200 / 실패 0 (목표 190+ 달성)
- `tickers.json` (200 코드), `failures.json` (빈 객체 `{}`) 저장됨
- pkl 200개 전부 `compare_kmomentum_s003.load_cache` 규격 통과:
  컬럼 정확히 `open/high/low/close/volume`, 날짜 인덱스, 정지일(0가) 필터 후 60행 이상 → 200/200 로드 가능
- 행수: 최소 162 / 중앙값 1427 / 최대 1427
- 소요 시간: 약 4분 (universe 수집 + 200종목 다운로드, 종목당 1초 대기 포함)

## Universe 선정 방식 (편차 1건 — 사유 포함)

- 지시: `pykrx.get_market_ticker_list("KOSPI")` + `get_market_cap` 기준 상위 200.
- 실행 결과: 해당 벌크 조회 경로가 전부 빈 응답으로 실패했음을 증거와 함께 확인
  (`get_market_ticker_list` → `IndexError`, 명시적 날짜 지정 시 빈 리스트,
  `get_market_cap` 단면/전종목/`get_market_ohlcv(일자, 시장)` → `JSONDecodeError` 또는 `KeyError`,
  KRX OTP 엔드포인트 직접 호출 시 차단페이지 HTML 반환).
  설치된 pykrx 1.0.51의 KRX(MDC) 계열은 현재 동작하지 않음.
- 대체: Naver 모바일 시총 순위 API
  (`m.stock.naver.com/api/stocks/marketValue/KOSPI`, 시총 내림차순)를 페이지 순회로 전건 수집 후
  `stockEndType == "stock"` + 우선주 제외(종목명 '우' 종결 / '스팩' 포함) 상위 200을 `tickers.json`에 고정.
  수집 시점: 2026-11-16, 2026-11-13 리포트 프록시와 동일 기준(현재 시총 상위 200 보통주).
  참고: API totalCount=2492 (KOSPI 주식+ETF/ETN/ELW 혼합) → 필터로 주식만 추출.
- OHLCV 자체는 100% pykrx (`stock.get_market_ohlcv`, 내부적으로 Naver 백엔드 사용, 정상 동작 확인).
  1회 호출 실패 시 연도 분할 폴백 + 3회 재시도 로직 포함 (이번 실행에서 폴백 사용 0건).

## 검증 특이사항

- 일부 단축 종목(상장 후 기간 짧음): 279570(162행), 0126Z0(228행), 439260(303행),
  483650(352행), 031210(398행) — 모두 60행 기준 충족, 게이트 실행 가능.
- 0126Z0 등 영문 포함 코드는 Naver 순위 API의 실제 표기 그대로 사용 (pykrx 조회 정상).
- `setuptools==80.9.0` 설치로 `pkg_resources` import 오류 해결 (일회성, venv 내).
- 캐시 디렉터리는 `.gitignore`의 `data/` 규칙으로 추적 제외 확인됨 (`git check-ignore` 통과).
- 본 작업에서 커밋 없음. 작업 디렉터리 내 기존 변경분(감사 문서 등)은 타 세션 소유로 손대지 않음.

## 재현 / Resume

- 빌더: `C:\Users\jismm\AppData\Local\Temp\opencode\build_ohlcv_cache.py`
  (`uv run python <파일>`, cwd=`D:\Agent Project\AutoResearchStock`).
- 유효 pkl은 건너뛰므로 추가 종목 보충·기간 연장 시 그대로 재실행 가능.
