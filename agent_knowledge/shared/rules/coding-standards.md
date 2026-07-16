# Coding Standards (Shared)

> 모든 템플릿 기반 프로젝트에 동일하게 적용되는 코딩 표준입니다.

---

## 1. 코드 품질

- 수정 후 `lsp_diagnostics`가 깨끗한지 확인한다.
- 타입 에러를 `as any` / `@ts-ignore` / `@ts-expect-error`로 무시하지 않는다.
- 기존 테스트를 삭제하여 "통과" 처리하지 않는다.
- Python 3.11+ 타입 어노테이션 필수 (`from __future__ import annotations`).
- 버그 수정 시 최소 수정 원칙을 준수한다 (버그 수정과 리팩토링을 동시에 하지 않는다).

## 2. ⛔ 절대 금지 행동 (P1 — `.opencode/rules.md SS1` P0 외 추가 금지)

- Feature flag 우회 또는 비활성화 코드 작성
- 중요 설정 파라미터를 코드 레벨에서 하드코딩
- `.env` 파일 로그 출력

## 3. 설정 파라미터 수정 방법

- 소스 코드(settings.py 기본값) 수정 ❌
- `.env` 파일로만 조정 ✅

## 4. 커밋 메시지 컨벤션

Conventional Commits 형식을 준수한다:

| 접두사 | 사용처 |
|--------|--------|
| `feat:` | 새 기능 |
| `fix:` | 버그 수정 |
| `chore:` | 설정/의존성/빌드 |
| `refactor:` | 리팩토링 (기능 변경 없음) |
| `docs:` | 문서만 변경 |
| `test:` | 테스트 추가/수정 |
| `perf:` | 성능 개선 |
