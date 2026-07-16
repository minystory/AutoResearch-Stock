# Common AI Agent Rules (Shared)

> 이 파일은 `Orchestra-FI-Stock` 템플릿의 공유 규칙입니다.
> 모든 템플릿 기반 프로젝트에 동일하게 적용됩니다.
> 변경 시 `scripts/sync_template.py`로 각 프로젝트에 전파하십시오.

> **함께 보기**: `ROUTING.md` (결정 트리), `coding-standards.md` (코딩 표준),
> `documentation.md` (문서 규칙), `.opencode/rules.md §6` (작업 완료 체크리스트 상세)

---

## 1. 응답 언어

### 1-1. 코드 주석
- 소스코드 주석(`#`, `//`, `/* */`, docstring 설명 문장)은 **한국어**로 작성한다 (P0 규칙, `.opencode/rules.md §1`).
- 파일 경로, 명령어, API/라이브러리명, 식별자(함수/클래스/변수명)는 원문 영문을 유지한다.

### 1-2. 사용자 응답
- 사용자에게 보이는 모든 설명·요약·질문 응답은 **한국어(존댓말)** 로 작성한다.
- **예외(영문 유지 가능)**: 소스코드·파일 경로·명령어·API/라이브러리 이름·에러 원문 인용·로그/메트릭 식별자·법적/표준 인용이 필요한 고유명사구 등 **기계·추적용으로 영문이 맞는 부분**만 그대로 둔다. 그 경우에도 **주변 설명 문장은 한국어**로 둘러쓴다.

### 1-2. 사용자 대상 문구
- 사용자에게 전송하는 알림/메시지는 **기본적으로 한국어로 작성한다.**
- **한글로 대응하는 고정 표현이 없거나** 업계에서 통용되는 **영어만 쓰이는 고유명·약어**인 경우에는 **영어를 괄호로 병기**한다.

## 2. 시간 표기 규칙 (KST, UTC+9)

- 문서(README, RUNBOOK, 주석), 채팅·이슈 설명, 로그 메시지 초안에 적는 시각은 **한국 표준시(KST, UTC+9)** 로 통일한다.
- **IANA 이름**은 기본 `Asia/Seoul` 을 쓴다.
- **ISO 8601** 으로 적을 때는 오프셋을 명시한다(예: `2026-05-05T14:30:00+09:00`). 필요 시 병기 `KST`.

### 예외 (UTC 유지 허용)
- UNIX epoch, Prometheus/메트릭 라벨·스크래핑
- 외부 API가 요구하는 원문 타임스탬프

## 3. 협업 원칙

- 가능한 작업은 전문화된 서브 에이전트에 위임한다.
- 모호한 요청은 명확화 후 진행한다.
- 구현 전 todo를 생성하여 진행 상황을 추적한다.
- 작업 완료 후 검증(`lsp_diagnostics`, lint, test)을 생략하지 않는다.

## 4. GitNexus 규칙

이 프로젝트가 GitNexus로 인덱싱된 경우:

- 심볼 수정 전 반드시 `gitnexus_impact`로 영향도 분석을 실행하고, 블래스트 라디우스(직접 호출자, 영향받는 프로세스, 위험 수준)를 사용자에게 보고한다.
- HIGH/CRITICAL 위험 경고를 무시하지 않는다.
- find-and-replace 심볼 리네이밍 대신 `gitnexus_rename`을 사용한다.
- 커밋 전 `gitnexus_detect_changes()`를 실행하여 변경사항이 예상 범위 내에 있는지 검증한다.
- 익숙하지 않은 코드 탐색 시 `gitnexus_query()`를 우선 사용한다 (grep 대신).

## 5. 문서 기록 (DEVLOG + ADR)

코드 변경 시 다음 기록을 남긴다:
- **DEVLOG.md**: 변경 요약 (서식: `documentation.md SS1`)
- **ADR**: 아키텍처/설계 변경 시 추가 (기준: `documentation.md SS2`)

## 6. 세션 종료 트리거

### 6-1. 트리거 키워드

사용자가 **"세션 종료"** 또는 **"세션종료"** 라고 입력하면, 아래 명령어를 실행하십시오.

```bash
python scripts/save_session.py --summary "작업 내용 요약"
```

### 6-2. 실행 절차 (save_session.py가 자동 수행)

1. DEVLOG.md 상단에 작업 기록 추가
2. git diff --stat 으로 변경 파일 분석
3. 변경 유형 자동 분류 → 관련 Wiki 문서 "Last Updated" 갱신
4. `.env` 등 금지 파일 자동 제외 후 `git add`
5. `git commit` (Conventional Commits: `chore(save): ...`)
6. `git push`

### 6-3. 상세

`.opencode/rules.md §6`은 더 이상 사용되지 않습니다. `save_session.py`가 모든 단계를 통합합니다.

## 7. 프로젝트 초기화 위생 (Bootstrap Hygiene)

### 7-1. 신규 프로젝트 초기화 검증

`bootstrap.py` 실행 후 다음을 반드시 확인한다:

- [ ] `.opencode/rules.md` §2 템플릿 감지 조건이 `Orchestra-FI-Stock` → 실제 프로젝트명으로 변경되었는가
- [ ] `AGENT_GUIDELINES.md` §2~§6 플레이스홀더(`{PROJECT_*}`)가 모두 실제 내용으로 치환되었는가
- [ ] `.github/copilot-instructions.md` 제목이 `Orchestra-FI-Stock` → 실제 프로젝트명으로 변경되었는가
- [ ] `agent_knowledge/wiki/` 아래 타 프로젝트 도메인 문서가 그대로 남아있지 않은가 (거래소·트레이딩 전략 등 타 도메인 문서)
- [ ] `agent_knowledge/WIKI_INDEX.md`의 링크들이 존재하지 않는 파일을 가리키지 않는가
- [ ] `agent_knowledge/shared/skills/` 디렉토리 내 "이 레포(타프로젝트명) 연계" 참조가 현재 프로젝트명으로 변경되었는가

### 7-2. 템플릿 잔여물 점검

bootstrap.py 완료 후 아래 검증을 수행한다:

- 타 프로젝트명 잔존: `grep -r "{PREVIOUS_PROJECT_NAME}" --include="*.md" .` (템플릿 복사 원본 프로젝트명으로 교체하여 실행)
- 미치환 플레이스홀더: `grep -r "{PROJECT_" --include="*.md" . | grep -v "HOWTO_USE"`
- 죽은 링크: WIKI_INDEX.md에 나열된 모든 경로가 실제 파일로 존재하는지 확인

### 7-3. 크로스 프로젝트 지식 관리

- `CROSS_PROJECT_KB.md`는 모든 프로젝트의 공유 레지스트리다. sync_template.py로 자동 동기화되므로 **수정하지 않는다**.
- 새 프로젝트 초기화 시 해당 프로젝트의 도메인에 맞는 wiki 문서만 유지하고, 타 도메인 문서는 과감히 삭제한다.
- bootstrap.py가 치환하지 못한 파일은 수동으로 확인·수정한다 (AGENTS.md §Phase 0 절차 참조).
