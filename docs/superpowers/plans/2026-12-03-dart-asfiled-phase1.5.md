# DART as-filed Phase 1.5 구현 계획 (2026-12-03)

## 1. 배경

- Phase 1은 **restated-only**다. `fnlttSinglAcntAll`은 `rcept_no`를 받지 않으므로
  정정된 기업-연도는 “현재 시점의 최신(정정 반영) 값”만 저장했다.
- 2026-12-03 PIT 포함 IS 검증에서 `pit_quality`가 Stage 1을 통과했고
  (`hybrid_unified` Sharpe 0.490 → 0.530), 정정 그룹 비중이 작지 않아
  as-filed 원문 복원(Phase 1.5)을 착수한다.
- 대상은 **실질 정정(`[기재정정]`)이 발생한 연간 공시(11011) 그룹의 원공시**로
  한정한다. 정정이 없는 그룹은 현재 값이 곧 as-filed다.

## 2. 범위

| 항목 | 값 |
|---|---:|
| 대상 그룹(기업-연도, 11011) | 4,869 (2026-12-03 스냅샷, 재Census 후 재산정) |
| 연도 분포 | 2015: 682 ~ 2021: 719 |
| 원문 다운로드 | `document.xml` 1회/원공시, 약 4,900 calls |
| 비범위 | 분기·반기 보고서, 정정 없는 그룹, 2024+ OOS |

재Census(`--end-year 2025`)가 2025~2026년 정정 이벤트를 추가하므로 대상 수는
소폭 늘어날 수 있다. 최종 목록은 재Census 완료 후 다시 만든다.

## 3. 아키텍처

```text
filing_event (Census, 2015~2023, 11011)
  └─ build_asfiled_targets: 실질 정정 그룹 → 원공시 rcept_no
        └─ fnlttXbrl.xml (ZIP) → data/dart_docs/<rcept_no>.zip
              └─ xbrl parser (Stage B)
                    ├─ 컨텍스트 기간(CFY) + 연결/별도 차원
                    ├─ 영업이익·부채총계·자본총계 fact 추출
                    └─ dart.asfiled_metric (CFS/OFS)
                          └─ restated 값과 대사 → materiality 리포트
                                └─ export revision_mode=as_filed → hybrid 재검증
```

- Phase 1 테이블(`filing`, `pit_metric`)은 그대로 두고, 별도 테이블에 저장해
  두 모드를 섞지 않는다.
- 원문 ZIP은 기본 `data/dart_docs/`에 보관하고(gitignore), DB에는 SHA-256과
  바이트 수만 남긴다.

## 4. 스키마 (0003, 적용 완료)

- `dart.asfiled_document`: `rcept_no` PK, 기업·연도·보고서, 정정 횟수,
  `status(success|no_data|error)`, `zip_sha256`, `zip_bytes`, `source_url`,
  `fetched_at`
- `dart.asfiled_metric`: `(rcept_no, fs_div)` PK, 영업이익·부채·자본·부채비율,
  `parse_method`, `parsed_at`

## 5. 작업

### Stage A — 대상·원문 수집 (완료)
- [x] 0003 마이그레이션 + `schema.py` 테이블
- [x] `build_asfiled_targets`(실질 정정 그룹의 최초 이벤트)
- [x] `OpenDartClient.fetch_document_zip` (`013` no_data, `020` quota 구분)
- [x] `collect_asfiled_documents` (쿼터·429·상태·SHA-256·원문 저장)
- [x] `scripts/collect_dart_asfiled.py --stage targets|documents`
- [x] 테스트: 대상 산정, ZIP 다운로드, 013, 상태·원문 저장
- [x] 스모크 2건 다운로드 성공(376 KB), ZIP 내부 XML 확인

### Stage B — 파서·대사
- [x] 1차 소스를 `fnlttXbrl.xml` XBRL ZIP으로 전환 (문서 XML은 CP949·비정형 엔티티로 보류)
- [x] 컨텍스트 기간(`CFY`)·연결/별도 차원으로 CFS/OFS 분리
- [x] `영업이익`(OperatingIncomeLoss), `부채총계`(Liabilities),
      `자본총계`(Equity) 추출
- [x] 실측 검증: 2015 CFS 값이 요약재무정보 표와 일치, 2023 비12월 결산 파싱
- [x] 4,941건 전체 수집·파싱: success 4,661(분석 사용 4,309 XBRL + 문서 폴백 352 제외) / no_data 279 / error 1, XBRL 지표 7,799
- [x] 결측·파싱 실패는 `last_error`에 사유 기록(014→no_data, 의견거절 1건 error)
- [x] restated(`pit_metric`) 대사 리포트: material 영업이익 10.7%·자본 13.6%
- [x] XBRL 파서 독립 표본 20건 검증: **20/20 일치**(정정 없는 공시 vs API 값)
- [x] (폴백) `document.xml` 파서 구현·시도: 351건 복원했으나 표본 검증 2/20 일치,
      단위 보정 후에도 319건 참조 없음/병합 셀 → **분석에서 제외**, XBRL 파싱분만 사용
- [ ] (선택) 병합 셀 구조를 서브셀 단위로 해석하는 2세대 폴백 파서

### Stage C — 평가
- [x] `export_dart_pit.py`에 `--revision-mode as_filed` 추가(정정 그룹 원공시 + 나머지 restated 병합)
- [x] as-filed export: 16,692 레코드 / 2,529 종목, SHA-256 `02ec3aed…`
- [x] as-filed export로 `run_hybrid_v3.py --pit-file` 1회
- [x] restated-only 대비: hybrid_unified 24.39% → 24.35%, Sharpe 0.530 동일 → **결론 불변**
- [x] `experiment_ledger.jsonl` 기록(n_trials 15), S-003·OOS 동결 유지

## 6. 리스크

| 리스크 | 대응 |
|---|---|
| DART XML이 비정형(엔티티·제어문자) | 정리 파이프라인 + 실패 시 no_data/error 기록 |
| CP949/UTF-8 혼재 | 순차 디코드 + 표본 검증 |
| XBRL 전환(2016+) 문서 형식 차이 | 표본을 연도별로 확보, HTML/XBRL 분기 |
| 원문 ZIP 용량(수 GB) | 기본 보관, 필요 시 `--no-keep-raw` |
| 파싱 오류가 성과를 오염 | 대사 리포트·표본 검증 전에는 백테스트 미적용 |
| API 쿼터 | 4,900 calls, 일일 18,000 한도 내 |

## 7. 검증

- 단위: 대상 산정·ZIP 다운로드·013·상태 저장·파서 계정 매핑
- 통합: `--limit 20` 다운로드+파싱, 원문 표 대조
- 전체: 4,900건 수집 후 대사 리포트, as-filed export 재현성(SHA-256)
- 게이트: as-filed 결과가 restated-only 대비 결론을 바꾸는지 확인하기 전까지
  S-003·OOS 동결 유지
