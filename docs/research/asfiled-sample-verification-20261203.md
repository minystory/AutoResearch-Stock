# as-filed 표본 검증 (XBRL vs 원문 XML)

- 표본: 20건
- 결과: {"match": 2, "mismatch": 7, "fs_missing": 7, "parse_failed": 4}

| 접수번호 | 연도 | FS | 결과 | 비고 |
|---|---:|---|---|---|
| 20150629000211 | 2015 | CFS | match |  |
| 20160330001910 | 2015 | OFS | mismatch | operating_income |
| 20160330003861 | 2015 | CFS | mismatch | operating_income, liabilities, equity |
| 20170331001419 | 2016 | CFS | fs_missing |  |
| 20170331005452 | 2016 | CFS | parse_failed | ValueError |
| 20180330003869 | 2017 | CFS | mismatch | operating_income, liabilities, equity |
| 20180402004924 | 2017 | OFS | mismatch | liabilities, equity |
| 20190401002146 | 2018 | OFS | mismatch | operating_income, liabilities, equity |
| 20190401005113 | 2018 | CFS | parse_failed | ValueError |
| 20200330003407 | 2019 | CFS | fs_missing |  |
| 20210317000421 | 2020 | CFS | fs_missing |  |
| 20210319001106 | 2020 | CFS | fs_missing |  |
| 20210329001169 | 2020 | CFS | fs_missing |  |
| 20220317001293 | 2021 | CFS | fs_missing |  |
| 20220322000312 | 2021 | OFS | mismatch | liabilities, equity |
| 20230302000630 | 2022 | CFS | match |  |
| 20230321001233 | 2022 | CFS | fs_missing |  |
| 20230615000156 | 2023 | OFS | parse_failed | ValueError |
| 20240320000957 | 2023 | CFS | mismatch | operating_income, liabilities, equity, debt_ratio |
| 20240401004557 | 2023 | CFS | parse_failed | ValueError |

> 값 차이는 천원 단위 반올림을 허용(0.1%)했다. `parse_failed`는 원문
> 표가 병합 셀/비정형 구조라 폴백 파서가 읽지 못한 경우다.

