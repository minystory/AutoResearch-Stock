# Documentation Standards (Shared)

> 모든 템플릿 기반 프로젝트에 동일하게 적용되는 문서 규칙입니다.

---

## 1. DEVLOG.md 기록 서식

모든 코드 변경은 `DEVLOG.md` 맨 위에 다음 서식으로 추가한다:

```markdown
---
## [YYYY-MM-DD] 작업자: {AI 모델명}

### 변경 파일
- `경로/파일명` — 변경 내용 한 줄 요약

### 작업 내용 (What)
무엇을 변경했는지 서술.

### 작업 이유 (Why)
왜 이 변경이 필요했는지. 어떤 문제를 해결하는지.
관련 ADR: ADR-NNN

### 사이드 이펙트 검토
- [ ] 영향 확인
- [ ] Feature flag 적용
- [ ] 테스트 추가

### 미완료 / 다음 작업
- 후속 작업 목록

---
```

## 2. ADR 작성 기준

아래 변경 시 `docs/decisions/ADR-NNN.md` 생성 필수:

- 핵심 비즈니스 로직 변경
- 설정 파라미터 기본값 변경
- 새 기능/모듈 추가
- DB 스키마 변경
- 새 마이크로서비스 추가
- API 계약/인터페이스 변경

## 3. LLM Wiki 유지보수 (Karpathy Pattern)

LLM Wiki(`agent_knowledge/`)는 Karpathy LLM Wiki 패턴을 따른다.

### 규칙

1. 코드 변경 후 관련 wiki 문서를 갱신한다 (변경 유형별 매핑은 `wiki/meta/update_protocol.md` 참조)
2. wiki 갱신 시 `raw/`의 원본 문서를 cross-check한다
3. 모든 wiki 작업은 `log.md`에 append-only로 기록한다
4. 새 디렉토리 추가 시 해당 디렉토리의 `index.md`도 함께 생성한다
5. `WIKI_INDEX.md`의 링크는 항상 상대 경로를 사용하고, 모든 참조 문서의 존재를 확인한다

## 4. MCP Wiki 유지보수

`agent_knowledge/wiki/mcp/MCP_INDEX.md`는 `scripts/sync_mcp_wiki.py`가 자동 관리한다.

### 규칙

1. 새 MCP 서버를 `.opencode/opencode.json`에 추가한 후 반드시 `python scripts/sync_mcp_wiki.py --apply`를 실행하여 Wiki에 반영한다
2. MCP 제거 시에도 `sync_mcp_wiki.py --apply`로 Wiki 자동 섹션에서 제거한다
3. 각 MCP의 제공 도구와 사용 상황은 LLM이 추론하여 채우거나 수동으로 입력한다
4. Built-in 도구(Context7, GitHub Code Search, Web Search, AST, LSP)는 `opencode.json`에 등록되지 않으므로 `MCP-AUTO-DISCOVERED` 섹션 밖에 수동으로 관리한다
5. `sync_mcp_wiki.py --init`은 `bootstrap.py`에서 자동 호출되며, 새 프로젝트 초기화 시 최초 `MCP_INDEX.md`를 생성한다
6. AI 에이전트는 MCP 관련 작업 시 Wiki를 먼저 참조하고, 각 MCP의 제공 도구와 사용 상황을 Wiki에서 확인 후 사용한다

## 5. Wiki Memory Embedding 최적화 (MCP Wiki)

MCP Wiki(`knowledge_remember` / `knowledge_recall`)는 BGE-small-en-v1.5 모델로 내용을 벡터화하여 의미 검색한다.
검색 정확도를 높이기 위해 저장할 내용을 다음 구조로 작성한다.

### 5.1 3단계 구조

```
## [키워드 포함 제목] — 행위/대상/결과

**요약**: 1-2문장. 이 문서가 "무엇"인지 정의.
→ recall preview(500자)에 가장 먼저 노출되므로 핵심을 앞에 압축

### 배경
### 수행 내용
### 결과
```

### 5.2 검색 쿼리 사전 대응 (중요)

사용자가 나중에 검색할 질문 형태를 예측하여 그 구문을 content에 포함한다.

| 예상 검색어 | content에 포함 |
|:------------|:---------------|
| "wiki 깃헙에 푸시하는 방법" | "Wiki를 GitHub에 푸시하는 방법" 문장을 본문에 포함 |
| "NAS에 뭐가 올라가있지?" | "NAS 서버 구성:" 섹션에 호스트명과 포트 명시 |
| "MCP 설정이 어떻게 되더라?" | "MCP Config:" 섹션에 URL과 경로 명시 |

### 5.3 프론트로드 (Front-loading)

recall은 최대 500자의 내용 미리보기만 반환한다.
문서 앞 300-400자 안에 다음을 포함:

```
**핵심**: 요약 한 줄
**결과**: 완료/미완료 상태
**건너뜀/블락**: 처리하지 않은 항목
```

### 5.4 질문-응답(QA) 쌍 권장

의미 검색에서 QA 형태가 가장 높은 정확도를 보인다.

```
## Q: [질문]
## A: [답변]

## Q: [다른 질문]
## A: [다른 답변]
```

### 5.5 금지 사항

- 불필요하게 깊은 중첩 구조 (3단계 이상 절대 금지)
- 태그에만 의존한 분류 (태그로 필터링 기능 없음)
- 512 token 초과长篇 (BGE-small 컨텍스트 한계)
- 첫 100자 이내에 핵심 정보 없이 서론만 작성

> 상세 템플릿은 `shared/templates/wiki_template.md` 참조
