# Orchestra-FI-Stock

> **프로젝트 설명**: AI-driven quantitative stock trading system for Korean markets
>
> 🤖 **AI 에이전트 / 코딩 어시스턴트**: 코드를 수정하기 전에 반드시 **[AGENT_GUIDELINES.md](./AGENT_GUIDELINES.md)** 를 먼저 읽으십시오.
> 지침 미준수 시 예기치 않은 동작 또는 장애가 발생할 수 있습니다.

## AI 에이전트 작업 시작 파이프라인

새로운 AI 에이전트가 이 프로젝트에서 작업을 시작할 때 아래 파이프라인을 따릅니다:

```
Phase 0: 환경 인식 (프로젝트 메타 + 규칙 파일 확인)
Phase 1: 규칙 계층 로딩 (AGENT_GUIDELINES.md → .opencode/rules.md)
Phase 2: 지식 베이스 Lazy Loading (WIKI_INDEX.md → 관련 wiki 문서)
Phase 3: 코드베이스 탐색 (GitNexus 활용)
Phase 4: 작업 분석 및 영향도 평가
Phase 5: 계획 수립
Phase 6: 구현
Phase 7: 검증 (ruff → mypy → pytest)
Phase 8: 문서화 및 마무리 (DEVLOG.md → ADR → Wiki)
```

상세 내용은 `docs/README.md` 참조.

## 빠른 시작

1. `.env.example`을 `.env`로 복사 후 값 입력
2. `pip install -e ".[dev]"` (개발 의존성)
3. `ruff check src/` + `mypy src/` + `pytest tests/ -v`

## 프로젝트 구조

```
orchestra-fi-stock/
├── src/                    ← 🔴 핵심 애플리케이션 코드
├── tests/                  ← 단위 + 통합 테스트
│   ├── unit/
│   └── integration/
├── libs/                   ← 🟢 공유 라이브러리
├── services/               ← 🟡 마이크로서비스
├── scripts/                ← 유틸리티 스크립트
├── docs/                   ← 문서
│   └── decisions/          ← 아키텍처 결정 기록 (ADR)
├── agent_knowledge/        ← LLM Wiki (Karpathy Pattern)
│   └── WIKI_INDEX.md
├── .opencode/rules.md      ← AI 에이전트 행동 규칙
└── AGENT_GUIDELINES.md     ← 전체 개발 지침서
```

## 컨벤션

- Python 3.11+ 타입 힌트 필수 (`from __future__ import annotations`)
- Ruff (린트/포맷), mypy (타입 체크), pytest (테스트)
- `structlog` 로깅, `print()` 금지
- 커밋 메시지: Conventional Commits (`feat:`, `fix:`, `chore:`)
