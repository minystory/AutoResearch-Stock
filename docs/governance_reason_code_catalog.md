# Governance Reason Code Catalog — Orchestra-FI-Stock

이 문서는 거버넌스 관련 reason code를 모아 운영/개발/알림 파이프라인에서
동일 기준으로 해석하기 위한 카탈로그입니다.

> 프로젝트 진행에 따라 각 영역의 코드를 추가하세요.

---

## 1) 범위

- 대상 영역: (프로젝트별 서비스/스크립트)
- 기준 상수: (프로젝트별 reason_codes 모듈)

---

## 2) 운영 규칙

- 신규 reason code 추가 시:
  1. 프로젝트의 `reason_codes.py` (또는 동등 파일) 상수 우선 추가
  2. 본 카탈로그 문서 갱신
  3. 최소 1개 테스트 추가
- `reason`에 값+상세를 함께 넣는 경우(`code:detail`)는 prefix가 표준 코드여야 합니다.
- 텔레그램/주간 보고는 `action_code` 기준으로 우선순위를 잡고, `reason`은 상세 추적용으로 사용합니다.
