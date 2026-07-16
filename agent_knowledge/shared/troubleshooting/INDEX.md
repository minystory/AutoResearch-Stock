# Troubleshooting Knowledge Base

> **목적**: AI 에이전트가 처음 보는 에러를 만났을 때, 중복 분석 없이 기존 해결 절차를 즉시 재사용하기 위한 인덱스.
> **최초 발견 시 의무**: 해결 후 반드시 이 인덱스에 등록 (common-ai-rules.md §Troubleshooting Protocol 참조)
> **마지막 업데이트**: 2026-06-06

---

## 등록된 문제

| ID | 카테고리 | 제목 | 증상 키워드 | 발견일 | 해결 | 참조 문서 |
|----|---------|------|-----------|-------|------|---------|
| opencode-001 | OpenCode | `opencode.json`의 `"name"` 필드 스키마 오류 | `4 of 5 requests failed`, `ConfigInvalidError`, `unrecognized_key` | 2026-06-06 | ✅ | [wiki/runbooks/opencode_troubleshooting.md](../../wiki/runbooks/opencode_troubleshooting.md) |

---

## 신규 문제 등록 템플릿

문제 해결 후 아래 형식으로 INDEX.md에 등록하고, 상세 문서는 `shared/troubleshooting/{category}/{id}.md`에 작성하십시오.

```markdown
| {id} | {category} | {title} | `{keyword1}`, `{keyword2}` | {date} | ✅ | [{filename}](./{category}/{id}.md) |
```

### 문서 템플릿

모든 문제 해결 문서는 다음 템플릿을 따릅니다:

```
# {CATEGORY-NNN} 문제 제목

> 최초 발견: YYYY-MM-DD | 마지막 갱신: YYYY-MM-DD
> 카테고리: {category} | 난이도: 상/중/하

## 증상 (Symptom)
에러 메시지와 재현 조건

## 원인 (Root Cause)
근본 원인 설명

## 진단 절차 (Diagnosis)
1. 로그 위치
2. 확인 항목
3. 판별 기준

## 해결 절차 (Resolution)
1. ...
2. ...
3. 검증

## 검증 (Verification)
정상 동작 확인 방법

## 참고 (References)
관련 이슈/문서 링크
```

---

## Load Trigger Keywords (WIKI_INDEX.md §4 자동 생성용)

| 키워드 | 연결 문서 |
|--------|---------|
| `4 of 5 requests failed` | opencode-001 |
| `ConfigInvalidError` | opencode-001 |
| `unrecognized_key` | opencode-001 |
