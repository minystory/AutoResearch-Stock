# DART PIT export·로더 스모크 (2026-12-01)

## 목적
financial 수집이 약 37% 진행된 상태에서, 최종 수집 전에 export → 로더 →
`pit_quality` 패널 경로가 끊김 없이 동작하는지 확인한다. **이 스냅샷은
provisional이며 성과 결론에 사용하지 않는다.**

## 산출물
- `data/exports/dart_pit_20261201_provisional.json` (2,559,735 bytes)
- `data/exports/dart_pit_20261201_provisional.manifest.json`

| manifest 항목 | 값 |
|---|---|
| `as_of` | 2023-12-31 |
| `revision_mode` | restated_only |
| `schema_version` | 1 |
| `record_count` | 9,315 |
| `code_count` | 1,266 |
| `sha256` | `b4b2ff792e0fb56140cf700ec5fd65301c58bb81717ec5b9e1a908214fc30782` |

## 검증 결과
`python -m scripts.check_pit_export --in <export> --panel-codes 3`

| 항목 | 값 |
|---|---:|
| 레코드 | 9,315 |
| 종목 | 1,266 |
| `(code, available_date)` 중복 | 0 |
| `debt_ratio` NULL | 71 |
| `operating_income` NULL | 8 |
| 종목당 레코드 min / median / max | 1 / 8 / 9 |
| `available_date` 범위 | 2015-06-26 ~ 2023-12-29 |
| 사업연도별 | 2015: 1,164, 2016: 1,146, 2017: 1,164, 2018: 1,158, 2019: 1,157, 2020: 1,180, 2021: 1,176, 2022: 1,152, 2023: 18 |

- 12월 결산이 아닌 기업(6월 결산 등) 178건은 `available_date`가 해당
  사업연도 12-31보다 이르다. 오류가 아니라 결산월 차이다.
- `as_of 2023-12-31`이므로 FY2023 사업보고서(2024년 접수)는 대부분 제외됐다.
  FY2023 18건은 12월이 아닌 결산월 기업이다.

## 패널 스모크
실제 가격 캐시 3종(`000020`, `000040`, `000050`)으로 `panel_pit_quality` 실행.

| 항목 | 값 |
|---|---:|
| 패널 shape | 2,176 x 3 |
| non-null 셀 | 459 |
| 음수(-1.0) 셀 | 77 |

`max_debt_ratio` 기본값 300% 기준이며, -1.0은 부채비율 초과·결측
fail-closed 처리다.

## 환경 주의
가격 캐시 pkl은 pandas 3.x로 작성됐다. 전역 Python(pandas 2.3.3)에서는
`pd.read_pickle`이 `NotImplementedError`로 실패하므로, 백테스트·패널
실행은 프로젝트 `.venv`(Python 3.14.5, pandas 3.1.1)를 사용한다.

## 재현
```bash
.venv/Scripts/python.exe -m scripts.export_dart_pit --as-of 2023-12-31 \
  --out data/exports/dart_pit_20261201_provisional.json
.venv/Scripts/python.exe -m scripts.check_pit_export \
  --in data/exports/dart_pit_20261201_provisional.json --panel-codes 3
```

## 다음
- 2026-12-02 00:05 KST financial 재개(남은 14,726 과제) 완료 후 동일 명령으로
  최종 export를 고정하고, `run_hybrid_v3.py --pit-file` 전체 검증을 1회 수행한다.
