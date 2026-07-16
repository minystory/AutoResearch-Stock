# Wiki 작업 로그 (append-only)

> Wiki 변경 시마다 아래 서식으로 추가합니다.

## 2026-06-06 — OpenCode 문제 해결 가이드 추가
- 신규 문서: `wiki/runbooks/opencode_troubleshooting.md`
- WIKI_INDEX.md에 Load Trigger Keyword 추가 (`OpenCode`, `opencode`, `4 of 5 requests failed`, `ConfigInvalidError`)
- 내용: `.opencode/opencode.json`의 `"name"` 필드가 OpenCode v1.16.2 스키마 오류를 유발하는 문제 진단 및 해결 방법

## 2026-06-06 — Wiki 구조 개선 (Troubleshooting Protocol 도입)
- 신규 디렉토리: `shared/troubleshooting/`
- 신규 문서: `shared/troubleshooting/INDEX.md` — 문제 해결 지식 중앙 인덱스 (opencode-001 등록)
- WIKI_INDEX.md §2: Rules 섹션 신설 (shared/rules/ 5개 파일 직접 링크)
- WIKI_INDEX.md §5: Troubleshooting Protocol 추가 (에러 발생 시 AI 행동 규칙)
- common-ai-rules.md §6: Troubleshooting Protocol 상세 규칙 추가 (INDEX 검색 의무 + 문서화 의무)
- WIKI_INDEX.md §4: Load Trigger Keyword 전면 보강 (rules 전 파일 커버)

<!--
## YYYY-MM-DD - {Agent Name}

### Changes
- file/path: change description
-->

### UPDATE: 템플릿 일반화
- 모든 EPG/도메인 특화 데이터 및 참조 제거
- (2026-07-16)
