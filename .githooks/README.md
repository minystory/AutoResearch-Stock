# Git hooks (AutoResearchStock)

## post-checkout

`git checkout`, branch 전환 후 `.opencode/`, `tools/`, `.claude/` 설정 동기화를 확인합니다.

## post-merge

`git pull`, `git merge` 후 MCP 설정 및 MCP repo 상태를 확인합니다.
tools/mcp-sequential-thinking/ 변경 시 pip 재설치 안내를 출력합니다.

## Git hooks 설정

```bash
git config core.hooksPath .githooks
```

클론 시 자동 활성화되지는 않습니다. 위 명령어로 수동 설정하거나 `.git/config`에 추가합니다.
