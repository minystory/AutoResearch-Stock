# Cross-Project Knowledge Base

> **SSOT 위치**: Template 프로젝트 (`agent_knowledge/CROSS_PROJECT_KB.md`)
> **전파**: `sync_template.py`가 모든 프로젝트로 동기화
> **갱신 규칙**: 신규 지식 발견 시 Project → Template 승격 후 `sync_template.py --apply`로 전체 전파
> **마지막 업데이트**: 2026-06-06

---

## §1. 프로젝트 도메인 레지스트리

AI 에이전트가 현재 프로젝트의 지식으로 해결되지 않는 문제를 만났을 때,
아래 테이블에서 전문 도메인을 가진 프로젝트를 찾아 해당 프로젝트의 wiki를 참조하십시오.

| 프로젝트 | 도메인 | 전문 지식 영역 | 검색 키워드 |
|---------|--------|--------------|-----------|
| {PROJECT_NAME_A} | {DOMAIN_A} | {EXPERTISE_A} | `{KEYWORDS_A}` |
| {PROJECT_NAME_B} | {DOMAIN_B} | {EXPERTISE_B} | `{KEYWORDS_B}` |
| Orchestra-FI-Stock | 템플릿 | 공유 규칙 SSOT, sync_template.py, bootstrap.py | `템플릿`, `규칙`, `sync_template`, `bootstrap` |

---

## §2. 글로벌 트러블슈팅 매핑

> **AI 에이전트 검색 순서**: 에러 발생 시 `shared/troubleshooting/INDEX.md` → 이 테이블 순서로 검색하십시오.
> 매칭되면 참조 문서를 즉시 로드하고, 분석을 생략하십시오.

| 키워드 | ID | 증상 요약 | 해결 문서 | 최초 발견 프로젝트 |
|--------|-----|---------|---------|-----------------|
| `4 of 5 requests failed`, `ConfigInvalidError`, `unrecognized_key`, `name` | opencode-001 | `opencode.json`의 `"name"` 필드가 OpenCode v1.16.2 스키마 오류 유발 | `shared/troubleshooting/opencode/opencode-001.md` | {PROJECT_NAME_A} |
| `ConfigInvalidError`, `type: "stdio"` | opencode-002 | MCP 설정에 `type: "stdio"` 사용 시 OpenCode v1.15+ 스키마 검증 실패 (`type: "local"`로 변경 필요) | (GitHub Issue #28625) | - |
| `JSON Parse error`, `auth.json`, `Unrecognized token` | auth-001 | `auth.json` 파일 손상(whitespace-only) → OpenCode 서버 부트스트랩 실패 | (GitHub Issue #27530) | - |

---

## §3. 크로스 프로젝트 컨셉트 맵

특정 개념/용어에 대한 정의나 구현을 찾을 때 이 테이블을 참조하십시오.

| 컨셉트/용어 | 정의/구현 위치 | 설명 | 관련 프로젝트 |
|------------|-------------|------|------------|
| ADR (Architecture Decision Record) | `shared/templates/adr_template.md` | 아키텍처 결정 문서 템플릿 | 모든 프로젝트 |
| GitNexus | `shared/rules/common-ai-rules.md` §4 | 코드 인텔리전스 그래프 | 모든 프로젝트 |
| Scope Mode | `shared/meta/loading_strategy.md` | 지식 로딩 범위 제어 전략 | 모든 프로젝트 |
| Troubleshooting Protocol | `WIKI_INDEX.md` §5 | 에러 발생 시 AI 에이전트 행동 규칙 | 모든 프로젝트 |

---

## §4. 갱신 로그

| 날짜 | 작업 | 항목 | 기여 프로젝트 |
|------|------|------|-------------|
| 2026-06-06 | 최초 생성 | CROSS_PROJECT_KB.md 초안 | {PROJECT_NAME_A} (opencode-001) |
