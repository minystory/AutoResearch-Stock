# AutoResearchStock — 운영 런북

운영 중 장애 대응과 정기 점검을 표준화하기 위한 실행 문서입니다.

---

## 1) 공통 대응 원칙

- 신규 장애 대응 시 **안전 모드(Safe Mode) 진입 여부**를 최우선 확인
- 모든 판단은 시스템 상태, 로그, 메트릭을 기준으로 수행
- 상태 불명확 시 서비스 재개보다 헬스체크/진단을 먼저 수행

---

## 2) 장애 유형별 1차 대응

### A. KIS OPEN API 장애 (인증 실패 / 시세 지연 / 주문 거부)

1. `.env`의 `KIS_APP_KEY`, `KIS_APP_SECRET` 재확인. `KIS_IS_PAPER_TRADING`과 `KIS_BASE_URL`이 일치하는지 검증
2. KIS API 포털(https://apiportal.koreainvestment.com) 상태 확인. 공지/장애 게시 여부 점검
3. 일시적 장애 시: 30초~1분 대기 후 재시도. 지속 시 `SAFE_MODE=True`로 전환하고 Telegram/Slack 알림 발송
4. 토큰 만료 시: 토큰 재발급 후 `.env` 갱신 → 서비스 재기동
5. 복구 후: `SAFE_MODE` 해제 절차(섹션 3) 진행

### B. 트레이딩 루프 멈춤 / DB 연결 풀 고갈

1. 서비스 프로세스 상태 확인 (`ps aux | grep autoresearchstock` 또는 Docker 컨테이너 상태)
2. PostgreSQL `pg_stat_activity` 조회 → 활성 쿼리 중 30초 이상 실행 중인 것 식별 → 필요시 `pg_terminate_backend`
3. `.env`의 `DB_POOL_SIZE`가 PostgreSQL `max_connections`를 초과하지 않는지 확인. 필요시 풀 크기 감소
4. `SAFE_MODE=True`로 전환하여 신규 주문 차단 → DB 부하 안정화 대기
5. `DEVLOG.md`에 장애 시작/종료 시각, 원인, 조치 기록

---

## 3) SAFE_MODE 해제 절차

1. 원인 코드 확인
2. 진단/헬스체크 성공 여부 확인
3. 아래 3개 충족 시에만 해제:
   - 최근 N분 치명 오류 재발 없음
   - 데이터베이스/리비전 정상
   - 헬스체크 정상
4. 해제 후 최초 1~2사이클은 로그/메트릭 집중 모니터링

---

## 4) 키/토큰 로테이션 절차

1. 새 키 발급
2. `.env` 갱신 (평문 공유 금지)
3. 배포 반영 전 사전 점검 (secret scan)
4. 서비스 재기동
5. 구 키 즉시 폐기

---

## 5) 정기 점검 체크리스트

- [ ] KIS API 토큰 만료일 확인 (발급 후 1년). 30일 이내 만료 시 재발급 계획 수립
- [ ] PostgreSQL 자동 백업 정상 동작 확인 (일 1회). 백업 파일 크기/시점 이상 유무 점검
- [ ] 디스크 사용량 80% 미만 유지. 로그 로테이션 정상 동작 확인
- [ ] 로그/메트릭 이상 유무 확인
- [ ] 백업 상태 확인

---

## 6) 배포 절차

1. `git pull` 후 `pip install -e ".[dev]"`로 최신 의존성 설치. `ruff check src/`, `mypy src/`, `pytest tests/ -v` 전부 통과 확인
2. `DEVLOG.md`에 배포 내용 기록. 변경 파일, 작업 이유, 사이드 이펙트 검토 항목 포함
3. alembic 마이그레이션 필요 시 `alembic upgrade head` 실행 (DB 스키마 변경 반영)
4. `SAFE_MODE=True`로 전환 후 스테이징 환경 배포 → 헬스체크 정상 확인
5. 스테이징 검증 완료 후 운영 배포. 배포 직후 30분간 로그/메트릭 집중 모니터링, 이상 시 `KILL_SWITCH=True`로 즉시 중단
