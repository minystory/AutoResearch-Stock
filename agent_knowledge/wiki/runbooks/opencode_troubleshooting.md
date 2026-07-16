# OpenCode 문제 해결 가이드

> **마지막 업데이트**: 2026-06-06

## "4 of 5 requests failed: Unexpected server error"

### 증상
```
Error: 4 of 5 requests failed: Unexpected server error. Check server logs for details.
Affected startup requests: config.providers, provider.list, app.agents, config.get
    at af (B:/~BUN/root/chunk-vjms4vjp.js:467:117)
```

OpenCode 실행 시 위와 같은 에러와 함께 TUI가 시작되지 않음.

### 원인
`.opencode/opencode.json`에 OpenCode v1.16.2 스키마가 인식하지 못하는 필드가 포함된 경우 `ConfigInvalidError`가 발생합니다.
가장 흔한 원인은 최상위 `"name"` 키입니다. (OpenCode v1.16.2에서 `opencode.json` 스키마가 `name` 필드를 제거함)

서버 로그에서 실제 원인 확인:
```
C:\Users\<USER>\.local\share\opencode\log\YYYY-MM-DDThhmmss.log
```
로그에서 다음 패턴을 찾으세요:
```
error=ConfigInvalidError cause=ConfigInvalidError: ConfigInvalidError
    at Config.loadInstanceState (...)
```
원인 상세는 `instance dispose failed` 줄에서 확인 가능:
```json
"issues":[{"code":"unrecognized_keys","keys":["name"],"message":"Unrecognized key: name"}]
```

### 해결 방법
1. 프로젝트의 `.opencode/opencode.json`을 연다
2. `"name"` 필드를 제거한다

```diff
 {
   "$schema": "https://opencode.ai/config.json",
-  "name": "Orchestra-FI-Stock"
 }
```

3. OpenCode 재실행

### 다른 가능한 원인 (GitHub Issues 참조)
- `auth.json` 파일 손상 (whitespace-only) → `%USERPROFILE%\.local\share\opencode\auth.json` 확인
- MCP 설정 오류 (`type: "stdio"` → `type: "local"`로 변경 필요)
- `.opencode/agent/` 디렉토리 내 잘못된 설정 파일
- Provider API 5xx 에러

### 참고
- GitHub Issue: https://github.com/anomalyco/opencode/issues/27530
- OpenCode 공식 문서: https://opencode.ai/docs/troubleshooting/
