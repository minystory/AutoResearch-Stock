# Loading Strategy — Scope Mode

## Purpose
AI 에이전트가 Shared/Project Wiki를 로딩하는 범위 제어 전략.

## Scope Modes
| Mode | 동작 | 권장 상황 |
|------|------|-----------|
| `project_only` | 프로젝트 KB만 로딩 | 레거시 호환, 단일 프로젝트 |
| `org_only` | Shared KB만 로딩 | 툴체인/컨벤션 작업 |
| `cascade` | 프로젝트 우선, 충돌 시 프로젝트 승 | **권장** — 멀티 프로젝트 |
| `union` | 프로젝트 + Shared 모두, 먼저 발견된 것 승 | 크로스 프로젝트 검색 |

## Loading Phases
1. Schema Layer (.opencode/rules.md) — 항상 로딩 (~50 tokens)
2. Shared Layer (shared/meta/loading_strategy.md) — 항상 로딩 (~200 tokens)
3. Project Layer (WIKI_INDEX.md) — Lazy Loading, 필요 시에만
