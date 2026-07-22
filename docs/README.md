# Orchestra-FI-Stock — 문서 인덱스

> 이 파일은 프로젝트 전체 문서의 네비게이션 가이드입니다.

---

## 🥇 필수 읽기 (AI 에이전트 / 개발자)

| 순서 | 문서 | 역할 |
|:----:|------|------|
| 1 | [AGENT_GUIDELINES.md](../AGENT_GUIDELINES.md) | AI 개발 규칙 (**정책 원본**, 최우선 읽기) |
| 2 | [AGENTS.md](../AGENTS.md) | 프로젝트 설정 및 GitNexus 가이드 |
| 3 | [DEVLOG.md](../DEVLOG.md) | 작업 이력 — 최근 항목으로 현재 상태 파악 |
| 4 | [README.md](../README.md) | 프로젝트 소개 + 빠른 시작 |

## 🤖 AI 에이전트 규칙 계층

```
AGENT_GUIDELINES.md          ← 정책 원본 (Single Source of Truth)
  ├── .opencode/rules.md     ← OpenCode 통합 규칙 (모든 AI 에이전트)
  └── .github/copilot-instructions.md  ← Copilot 요약
```

> **충돌 시**: `AGENT_GUIDELINES.md`가 항상 우선합니다.

## 📋 운영 문서

| 문서 | 역할 |
|------|------|
| [RUNBOOK.md](../RUNBOOK.md) | 장애 대응, 정기 점검, 배포 절차 |
| [CHANGELOG.md](../CHANGELOG.md) | 릴리즈 이력 |

## 🏗️ 설계·아키텍처 문서

| 문서 | 역할 |
|------|------|
| [decisions/](./decisions/) | ADR (Architecture Decision Records) |
| [decisions/ADR-000-template.md](./decisions/ADR-000-template.md) | ADR 템플릿 |

## 🧠 LLM Wiki (Karpathy Pattern)

| 문서 | 역할 |
|------|------|
| [agent_knowledge/WIKI_INDEX.md](../agent_knowledge/WIKI_INDEX.md) | 지식 베이스 라우팅 맵 |
| [agent_knowledge/wiki/](../agent_knowledge/wiki/) | 도메인/아키텍처/런북 지식 |

## 🔄 세션 종료 규칙

| 문서 | 역할 |
|------|------|
| [.opencode/rules.md](../.opencode/rules.md) §11 | Session Termination Protocol |
