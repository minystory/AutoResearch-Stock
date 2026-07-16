# Orchestra-FI-Stock — 템플릿 사용법

> 이 템플릿은 실전 프로젝트의 AI 에이전트 설정 구조를 일반화한 것입니다.
> 새 프로젝트를 시작할 때 이 템플릿을 복사하여 즉시 AI 에이전트 파이프라인을 활성화하세요.

---

## 1. 새 프로젝트 설정 방법

### 방법 A: 수동 복사 (권장)

```bash
# 1. 새 프로젝트 디렉토리 생성
mkdir my-new-project
cd my-new-project
git init

# 2. 템플릿 복사 (PowerShell, 소스 경로는 실제 템플릿 위치로 변경)
Copy-Item -Path "..\템플릿-경로\*" -Destination ".\" -Recurse -Force
Copy-Item -Path "..\템플릿-경로\.gitignore" -Destination ".\" -Force
Copy-Item -Path "..\템플릿-경로\.opencode" -Destination ".\" -Recurse -Force
Copy-Item -Path "..\템플릿-경로\.github" -Destination ".\" -Recurse -Force
```

### 방법 B: Git 복제 후 리셋 (팀 프로젝트)

```bash
git clone https://github.com/your-org/project-default-setting.git my-new-project
cd my-new-project
rm -rf .git
git init
```

---

## 2. 플레이스홀더 교체

복사 후 반드시 아래 플레이스홀더를 실제 프로젝트 정보로 교체하십시오:

| 플레이스홀더 | 설명 | 교체 대상 파일 |
|-------------|------|--------------|
| `Orchestra-FI-Stock` | 프로젝트명 | README.md, AGENT_GUIDELINES.md, AGENTS.md, RUNBOOK.md, DEVLOG.md, CHANGELOG.md, .env.example, docs/README.md, agent_knowledge/WIKI_INDEX.md, .opencode/rules.md, .github/copilot-instructions.md, pyproject.toml |
| `{PROJECT_DESCRIPTION}` | 프로젝트 설명 | README.md, AGENT_GUIDELINES.md, .github/copilot-instructions.md, pyproject.toml |
| `orchestra-fi-stock` | 프로젝트명 (kebab-case) | pyproject.toml |
| `2026-07-16` | 작성일 | AGENT_GUIDELINES.md |
| `Orchestrafistock` | GitNexus 리소스명 (CamelCase) | AGENTS.md (`gitnexus://repo/` 경로) |
| `src/core/settings.py` | 절대 수정 금지 파일 | AGENT_GUIDELINES.md §2 |
| `src/core/settings.py — 설정 관리 모듈` | 절대 수정 금지 파일 테이블 | AGENT_GUIDELINES.md §2-1 |
| `이 시스템은 ... 합니다.` | 프로젝트별 도메인 가이드 | AGENT_GUIDELINES.md §4 |
| `| 변수명 | 기본값 | 설명 |
|--------|--------|------|
| `APP_ENV` | `development` | 실행 환경 |` | 설정 파라미터 테이블 | AGENT_GUIDELINES.md §5 |
| `- `APP_ENV` 변경 시: 로깅 레벨, DB 연결 pool 영향` | 파라미터 사이드 이펙트 | AGENT_GUIDELINES.md §5 |
| `{CORE_DOMAIN_NAME}` | 핵심 도메인명 | AGENT_GUIDELINES.md §4 |
| `{CORE_SUBSYSTEM_NAME}` | 핵심 서브시스템명 | AGENT_GUIDELINES.md §6 |
| `{FAILURE_TYPE_A/B}` | 장애 유형 | RUNBOOK.md |
| `{SAFE_MODE}` | 안전 모드명 | RUNBOOK.md |

---

## 3. AI 에이전트 파이프라인 활성화 확인

아래 파일들이 모두 존재하는지 확인하십시오:

```
□ .opencode/rules.md        ← AI 에이전트 행동 규칙
□ AGENT_GUIDELINES.md       ← 전체 개발 지침서 (템플릿 -> 실제 내용 작성)
□ AGENTS.md                 ← GitNexus + 프로젝트 설정
□ .github/copilot-instructions.md ← Copilot 용 요약
□ DEVLOG.md                 ← 개발 로그
□ docs/decisions/           ← ADR 디렉토리
□ agent_knowledge/WIKI_INDEX.md ← LLM 위키
□ agent_knowledge/shared/skills/gitnexus/  ← GitNexus 스킬 6개
```

---

## 4. 프로젝트 초기화 명령어

```bash
# 1. 가상환경 생성
python -m venv .venv
.venv\Scripts\Activate  # Windows
source .venv/bin/activate  # Linux/Mac

# 2. 개발 의존성 설치
pip install -e ".[dev]"

# 3. GitNexus 인덱싱 (코드 분석 도구)
npx gitnexus analyze

# 4. 초기 린트/타입 체크
ruff check src/
mypy src/
pytest tests/
```

---

## 5. 템플릿 유지보수

이 템플릿은 실전 프로젝트의 경험을 기반으로 지속 개선됩니다.

| 파일 | 유지보수 주기 | 설명 |
|------|:----------:|------|
| `.opencode/rules.md` | 변경 시 | AI 에이전트 행동 규칙 최신화 |
| `AGENT_GUIDELINES.md` | 변경 시 | 템플릿 구조 개선 |
| GitNexus 스킬 | 버전 업 시 | 최신 GitNexus 사용법 반영 |
| `pyproject.toml` | 변경 시 | 린터/포매터 설정 최신화 |
