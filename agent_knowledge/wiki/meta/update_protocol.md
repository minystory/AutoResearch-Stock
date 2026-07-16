# Wiki Update Protocol

## 1. Code Change → Wiki Update Mapping

| Change Type | Required Wiki Update |
|-------------|---------------------|
| ADR 변경 | `domain/adr_index.md` 갱신 |
| 아키텍처 변경 | `architecture/system_map.md` 갱신 |
| 설정/모델 변경 | `architecture/system_map.md` 갱신 |
| API/인터페이스 변경 | `architecture/system_map.md` 갱신 |
| 기타 작업 | `meta/log.md`에 append-only 기록 |

## 2. Update Rules

1. 코드 변경 후 관련 wiki 문서를 갱신하십시오
2. wiki 갱신 시 `raw/`의 원본 문서를 cross-check하십시오
3. 모든 wiki 작업은 `log.md`에 append-only로 기록하십시오
4. 새 디렉토리 추가 시 해당 디렉토리의 `index.md`도 함께 생성하십시오
5. `WIKI_INDEX.md`의 링크는 항상 상대 경로를 사용하고, 모든 참조 문서의 존재를 확인하십시오

## Last Updated
- 2026-07-16: 템플릿 일반화 — EPG/도메인 특화 데이터 제거
