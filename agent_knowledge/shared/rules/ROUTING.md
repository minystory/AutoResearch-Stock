# Rules Routing — Shared vs Project-Specific

> 이 문서는 규칙을 어디에 작성해야 `sync_template.py`가 자동 전파하는지 판단하는 기준을 제공합니다.

---

## 결정 트리

```
이 규칙이 ___에 관한 것인가?
│
├─ "AI 에이전트 행동/금지"      → common-ai-rules.md
├─ "코딩 표준/포맷/타입"        → coding-standards.md
├─ "문서/DEVLOG/ADR/Wiki"       → documentation.md
├─ "세션 종료 프로토콜"          → session-termination.md
├─ "프로젝트 초기화/위생/잔여물" → common-ai-rules.md §7
│
└─ 모든 프로젝트에 동일 적용 → ✅ shared/rules/ (자동 동기화)

├─ "템플릿 초기화/Phase 0"       → AGENTS.md, .opencode/rules.md §2
├─ "bootstrap.py 동작/플레이스홀더" → scripts/bootstrap.py
├─ "프로젝트 도메인/기술 스택"    → AGENTS.md, .opencode/rules.md
├─ "절대 수정 금지 파일"          → .opencode/rules.md §4
├─ "프로젝트별 참조 문서"         → .opencode/rules.md §5
│
└─ 이 프로젝트만의 특수 규칙 → ⛔ .opencode/rules.md (수동 병합)
```

---

## 파일별 책임 매트릭스

| 파일 | 포함 내용 | 동기화 | 작성 기준 |
|------|----------|--------|----------|
| `common-ai-rules.md` | 응답 언어, 시간 표기, 협업 원칙, GitNexus 규칙, 작업 기록 의무 | 자동 ✅ | 모든 프로젝트에 똑같이 적용 |
| `coding-standards.md` | 코드 품질, 금지 행동, 설정 파라미터, 커밋 메시지 | 자동 ✅ | 모든 프로젝트에 똑같이 적용 |
| `documentation.md` | DEVLOG 서식, ADR 기준, Wiki 유지보수, MCP Wiki | 자동 ✅ | 모든 프로젝트에 똑같이 적용 |
| `session-termination.md` | (통합 완료 - `rules.md §6` 참조) | 자동 ✅ | 모든 프로젝트에 똑같이 적용 |
| `.opencode/rules.md` | Phase 0, 금지 파일, 참조 문서, 프로젝트별 규칙 | 수동 ⛔ | 프로젝트별 커스터마이즈 |

---

## sync_template.py 동작 방식

`sync_template.py --apply` 실행 시:

1. **shared/rules/ 아래 모든 파일** → 자동 덮어쓰기 (프로젝트와 동일한 내용)
2. **`.opencode/rules.md`** → `FILES_WITH_PLACEHOLDERS` 에 포함되어 **SKIP** (§0만 마커 기반 병합)
3. **`AGENTS.md`** → `FILES_WITH_PLACEHOLDERS` 에 포함되어 **SKIP** (§0만 마커 기반 병합)

따라서 공통 규칙은 `shared/rules/`에 작성해야 모든 프로젝트에 일관되게 적용됩니다.
