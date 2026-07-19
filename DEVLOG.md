# Dev Log — AutoResearchStock

---
## [2026-07-19] Sisyphus — pykrx KRX API retry + pre-existing issues cleanup + KRX env

### 변경 파일 (collector)
- `src/collector/__init__.py` — `retry_pykrx_call()` 공유 유틸리티 + `load_dotenv()`로 KRX_ID/KRX_PW os.environ 적재
- `src/collector/price.py` — `_fetch_ticker_with_retry()` 재시도 로직 + ticker 간 delay
- `src/collector/universe_history.py` — retry_pykrx_call() 적용
- `src/collector/universe_manager.py` — retry_pykrx_call() 적용 + # noqa PLC0415
- `src/collector/news.py` — PLR0911 return 7→6 (except ValueError → pass)
- `tests/test_collector_price.py` — skipif pykrx installed + side_effect retry 보정

### 변경 파일 (설정)
- `.env.example` — KRX_ID/KRX_PW 필드 추가
- `DEVLOG.md` — 작업 기록

### 작업 내용
1. **pykrx retry 로직**: KRX 공개 API(`api.krx.co.kr`)의 간헐적 Connection refused/ConnectError 대응 — exponential backoff 3회 재시도 + 요청 간 지연
2. **Pre-existing 이슈 수정**: news.py PLR0911 (return 7→6), universe_manager.py PLC0415 (noqa 추가), 테스트 skipif
3. **KRX_ID/KRX_PW 환경변수**: pykrx 1.2.8의 `build_krx_session()`이 import 시점에 `os.getenv("KRX_ID")`로 읽으므로, `load_dotenv()`로 `.env` → `os.environ` 사전 적재

### 검증
- ruff: 0 errors
- mypy: 통과
- pytest: 7 passed, 1 skipped (pykrx 설치 skip)

### Wiki 갱신
- 해당 없음


## [2026-07-18] 작업자: minimax-m3 (Sisyphus / OhMyOpenCode)

### 변경 파일
- `.opencode/opencode.json` — `plugin: ["oh-my-openagent"]` 항목 추가 (MCP 4개 정의 보존)

### 작업 내용 (What)
사용자 요청으로 oh-my-openagent 플러그인을 OpenCode 데스크톱에 적용함. 프로젝트 레벨 설정 파일(`.opencode/opencode.json`)에 `plugin` 배열을 추가하여 팀원이 레포지토리 clone만 해도 oh-my-openagent가 자동 로드되도록 명시화. 기존 MCP 4개(gitnexus, filesystem, playwright, sequential-thinking) 정의는 그대로 유지.

### 작업 이유 (Why)
- 전역 설정(`~/.config/opencode/opencode.json`)에 이미 `plugin: ["oh-my-openagent"]`가 등록되어 있어 동작에는 문제 없었음
- 그러나 프로젝트 레벨 `opencode.json`에 plugin 참조가 없어, 신규 팀원이 clone만으로는 명시적 의도 확인 불가
- 프로젝트 자체 설명성(self-documenting) 및 명시적 의존성 표명을 위해 추가

### 사이드 이펙트 검토
- [x] JSON 파싱 검증 완료 (PowerShell `ConvertFrom-Json`)
- [x] `$schema`, 기존 MCP 4개 정의 보존 확인
- [x] Plugin 배열 형식 — `customize-opencode` skill 명세 일치 (문자열 배열)
- [x] P0-3 시크릿 — 영향 없음 (인증키 미포함)
- [ ] **OpenCode 재시작 필요** — 현재 세션은 이미 로드된 설정으로 동작 중 (skill 명시 사항)
- [x] Feature flag 적용 — N/A (설정 파일 변경)
- [x] 테스트 추가 — N/A (설정 파일 변경)
- [ ] AGENT_GUIDELINES.md 업데이트 — DO NOT TOUCH 사유 추가 검토 가능

### 주의사항 (전역 plugin override)
- OpenCode는 프로젝트 설정이 전역을 **deep-merge**하며 배열은 **대체**(replace)됨
- 향후 `~/.config/opencode/opencode.json`에 다른 plugin 추가 시 프로젝트 `plugin` 배열에 명시적으로 추가해야 함
- 현재 두 설정 모두 `["oh-my-openagent"]`로 동일하므로 영향 없음

### 미완료 / 다음 작업
- **사용자 작업**: OpenCode Desktop 종료 후 재시작 (변경 사항 반영)
- 후속 작업: git commit 결정 (사용자 승인 대기)

---
## [2026-07-17] 작업자: bootstrap.py (자동 초기화)

### 변경 파일
- 전체 프로젝트 — 템플릿 플레이스홀더를 실제 값으로 치환

### 작업 내용 (What)
AutoResearchStock 템플릿을 기반으로 신규 프로젝트 초기화.
모든 플레이스홀더를 실제 프로젝트 정보로 교체하고 개발 환경을 설정함.

### 작업 이유 (Why)
템플릿 기반 프로젝트 생성을 통해 일관된 개발 규칙과
AI 에이전트 작업 파이프라인 확보.

### 사이드 이펙트 검토
- [x] 플레이스홀더 전수 치환 완료
- [ ] .env 파일에 실제 값 입력 필요
- [ ] AGENT_GUIDELINES.md 도메인 지식 내용 보강 필요
- [ ] RUNBOOK.md 실제 운영 내용으로 채우기 필요

### 미완료 / 다음 작업
- .env 파일에 실제 API 키/DB URL 등의 값 입력
- AGENT_GUIDELINES.md §4 (도메인 지식) 실제 내용으로 채움
- RUNBOOK.md 실제 장애 대응 절차로 채움

---
