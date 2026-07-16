"""
{PROJECT_NAME} — Bootstrap Initializer
Automates placeholder replacement and initial setup
when creating a new project from this template.

Usage:
    python scripts/bootstrap.py          # interactive mode
    python scripts/bootstrap.py --yes    # auto mode (use defaults)
"""

import re
import os
import sys
import json
import shutil
import subprocess
import pathlib
from datetime import date
from typing import Dict, List

if sys.stdout.encoding != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent

PLACEHOLDER_META: Dict[str, tuple] = {
    "PROJECT_NAME": (
        "프로젝트 이름",
        pathlib.Path.cwd().name,
        "예: MyService, ImageProcessor",
    ),
    "PROJECT_DESCRIPTION": (
        "프로젝트 설명 (한 줄)",
        "",
        "예: 사용자 알림을 관리하는 마이크로서비스",
    ),
    "YYYY-MM-DD": (
        "작성 기준일",
        date.today().isoformat(),
        "AGENT_GUIDELINES.md 기준일자",
    ),
    "PROJECT_ABSOLUTE_NO_TOUCH_FILES": (
        "절대 수정 금지 파일 목록",
        "src/core/settings.py — 설정 관리 모듈",
        "한 줄에 하나씩, `경로 — 이유` 형식",
    ),
    "PROJECT_CONFIG_PARAMETERS_TABLE": (
        "설정 파라미터 표",
        "| 변수명 | 기본값 | 설명 |\n|--------|--------|------|\n| `APP_ENV` | `development` | 실행 환경 |",
        "마크다운 테이블",
    ),
    "PROJECT_PARAMETER_SIDE_EFFECTS": (
        "파라미터 변경 시 사이드 이펙트",
        "- `APP_ENV` 변경 시: 로깅 레벨, DB 연결 pool 영향",
        "체크리스트 형식",
    ),
    "ABSOLUTE_NO_TOUCH_FILES": (
        "[rules.md] 절대 수정 금지 파일",
        "src/core/settings.py",
        "rules.md §3 용, 줄바꿈 구분",
    ),
    "PROJECT_SPECIFIC_DOMAIN_GUIDE": (
        "도메인 특화 지침",
        "이 시스템은 ... 합니다.",
        "도메인 지식 섹션 내용",
    ),
    "PROJECT_SPECIFIC_SECTION": (
        "서브시스템 설명",
        "## 서브시스템 A\n\n### 역할\n...",
        "AGENT_GUIDELINES.md §6",
    ),
    "ProjectName": (
        "GitNexus 리소스명 (영문 CamelCase)",
        pathlib.Path.cwd().name.replace("-", "").title(),
        "AGENTS.md GitNexus URL에 사용",
    ),
    "PROJECT_NAME_KEBAB": (
        "프로젝트명 (kebab-case, 자동 생성)",
        "",
        "PROJECT_NAME에서 자동 생성 (예: my-project)",
    ),
    "PROJECT_DESCRIPTION_COPILOT": (
        "Copilot-instructions 용 설명",
        "",
        "copilot-instructions.md 한 줄 설명",
    ),
}

SKIP_DIRS = {
    "__pycache__", ".git", ".venv", "venv", "env",
    ".mypy_cache", ".ruff_cache", ".pytest_cache",
    ".gitnexus", "node_modules",
}
SKIP_FILES = {".env"}
BINARY_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".pyc"}
# .py 파일은 Python f-string 안에 {var} 가 수없이 포함되어 있어
# 템플릿 플레이스홀더와 혼동되고, 대규모 스캔 시 매우 느림.
# 템플릿 플레이스홀더는 .md / .json / .jsonc / .yaml / .yml / .toml / .txt 만 대상.
SKIP_SOURCE_EXTENSIONS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".vue", ".svelte", ".rb",
    ".java", ".rs", ".go", ".c", ".cpp", ".h", ".hpp",
}


def collect_placeholders(root: pathlib.Path) -> Dict[str, List[pathlib.Path]]:
    placeholders: Dict[str, List[pathlib.Path]] = {}
    pattern = re.compile(r"\{(\w[\w-]*)\}")

    for filepath in root.rglob("*"):
        if any(part in SKIP_DIRS for part in filepath.parts):
            continue
        if filepath.name in SKIP_FILES:
            continue
        if filepath.suffix in BINARY_EXTENSIONS:
            continue
        if filepath.suffix in SKIP_SOURCE_EXTENSIONS:
            continue
        if not filepath.is_file():
            continue

        try:
            text = filepath.read_text(encoding="utf-8")
        except (UnicodeDecodeError, Exception):
            continue

        for match in pattern.finditer(text):
            key = match.group(1)
            if key not in placeholders:
                placeholders[key] = []
            placeholders[key].append(filepath)

    return placeholders


def detect_project_name(root: pathlib.Path) -> str:
    readme = root / "README.md"
    if readme.exists():
        m = re.search(r"#\s+(.+)", readme.read_text(encoding="utf-8"))
        if m:
            name = m.group(1).strip()
            if "{" not in name:
                return name
    pyproject = root / "pyproject.toml"
    if pyproject.exists():
        m = re.search(r'name\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8"))
        if m:
            name = m.group(1).strip()
            if "{" not in name:
                return name
    return root.name


def prompt_values(
    placeholders: Dict, auto_yes: bool = False
) -> Dict[str, str]:
    values: Dict[str, str] = {}
    known_keys = [k for k in PLACEHOLDER_META if k in placeholders]
    unknown_keys = [k for k in placeholders if k not in PLACEHOLDER_META]

    print("\n" + "=" * 60)
    print(f"  🚀  {PROJECT_ROOT.name} — Bootstrap Initializer")
    print("=" * 60)

    detected_name = detect_project_name(PROJECT_ROOT)
    if "{PROJECT_NAME}" in placeholders and "{" not in detected_name:
        PLACEHOLDER_META["PROJECT_NAME"] = (
            "프로젝트 이름",
            detected_name,
            f"자동 감지됨",
        )

    for key in known_keys:
        question, default, hint = PLACEHOLDER_META[key]
        files = placeholders[key]
        file_list = "\n       ".join(
            sorted(set(str(f.relative_to(PROJECT_ROOT)) for f in files))
        )

        if auto_yes:
            values[key] = default
            print(f"  ✔  {key} → {default or '(empty)'}")
            continue

        print(f"\n  ── {key} ──")
        print(f"     📄 적용 파일: {file_list}")
        print(f"     💡 {hint}")
        prompt_text = f"     값{' [' + default + ']' if default else '' }: "
        user_input = input(prompt_text).strip()
        values[key] = user_input if user_input else default

    # 자동 생성 플레이스홀더 (unknown_keys 처리 전에 먼저 설정)
    if "PROJECT_NAME" in values and values["PROJECT_NAME"] and "PROJECT_NAME_KEBAB" in placeholders:
        values["PROJECT_NAME_KEBAB"] = values["PROJECT_NAME"].lower().replace(" ", "-").replace("_", "-")
        PLACEHOLDER_META["PROJECT_NAME_KEBAB"] = (
            "프로젝트명 (kebab-case, 자동 생성)",
            values["PROJECT_NAME_KEBAB"],
            f"자동 생성됨",
        )

    for key in unknown_keys:
        if key in values:
            continue  # 이미 자동 생성됨
        files = placeholders[key]
        file_list = "\n       ".join(
            sorted(set(str(f.relative_to(PROJECT_ROOT)) for f in files))
        )
        print(f"\n  ── {key} (알 수 없는 플레이스홀더) ──")
        print(f"     📄 적용 파일: {file_list}")
        if auto_yes:
            values[key] = ""
            continue
        user_input = input(f"     값: ").strip()
        values[key] = user_input

    return values


def replace_placeholders(
    root: pathlib.Path,
    placeholders: Dict[str, List[pathlib.Path]],
    values: Dict[str, str],
) -> int:
    replaced_count = 0

    for key, files in placeholders.items():
        value = values.get(key, "")
        for filepath in files:
            try:
                text = filepath.read_text(encoding="utf-8")
                new_text = text.replace(
                    "{" + key + "}", value if value else f"{{{key}}}"
                )
                if new_text != text:
                    filepath.write_text(new_text, encoding="utf-8")
                    replaced_count += 1
            except Exception as e:
                print(f"  ⚠  {filepath.relative_to(root)} 치환 실패: {e}")

    return replaced_count


def setup_env(root: pathlib.Path) -> None:
    env_example = root / ".env.example"
    env_file = root / ".env"
    if env_example.exists() and not env_file.exists():
        shutil.copy2(env_example, env_file)
        print(f"\n  📋 .env 생성 완료 (.env.example → .env)")
        print(f"     ⚠  .env 파일을 열어 실제 값을 입력하세요.")
    elif env_file.exists():
        print(f"\n  📋 .env 이미 존재, 스킵")


def setup_opencode_json(root: pathlib.Path, project_name: str) -> None:
    opencode_json = root / ".opencode" / "opencode.json"
    if not opencode_json.exists():
        return

    try:
        data = json.loads(opencode_json.read_text(encoding="utf-8"))
        if not data.get("name") or "{" in str(data.get("name", "")):
            data["name"] = project_name
            opencode_json.write_text(
                json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            print(f"  📋 opencode.json name → '{project_name}'")
    except Exception as e:
        print(f"  ⚠  opencode.json 설정 실패: {e}")


def setup_pyproject(root: pathlib.Path, project_name: str, description: str) -> None:
    pyproject = root / "pyproject.toml"
    if not pyproject.exists():
        return
    try:
        text = pyproject.read_text(encoding="utf-8")
        if description:
            text = text.replace("{PROJECT_DESCRIPTION}", description)
        pyproject.write_text(text, encoding="utf-8")
    except Exception as e:
        print(f"  ⚠  pyproject.toml 설정 실패: {e}")


# ── MCP 감지 ──────────────────────────────────────────────────
GLOBAL_OPENCODE = pathlib.Path.home() / ".config" / "opencode" / "opencode.json"


def _read_mcp(json_path: pathlib.Path) -> Dict[str, dict]:
    try:
        if not json_path.exists():
            return {}
        data = json.loads(json_path.read_text(encoding="utf-8"))
        return data.get("mcp", {}) or {}
    except Exception:
        return {}


def report_mcp_servers() -> None:
    print("\n  🔌 MCP (Model Context Protocol) 서버 현황")
    print("  ──────────────────────────────────────────")

    # 글로벌 MCP
    global_mcps = _read_mcp(GLOBAL_OPENCODE)
    print(f"\n  🌐 글로벌 (PC 전체): {GLOBAL_OPENCODE}")
    if global_mcps:
        for name, cfg in global_mcps.items():
            cmd = " ".join(cfg.get("command", [])) if isinstance(cfg.get("command"), list) else ""
            print(f"     • {name}: {cmd}")
    else:
        print(f"     (글로벌 MCP 서버 없음)")

    # 현재 프로젝트의 opencode.json MCP
    project_json = PROJECT_ROOT / ".opencode" / "opencode.json"
    project_mcps = _read_mcp(project_json)
    print(f"\n  📁 이 프로젝트 (.opencode/opencode.json):")
    if project_mcps:
        for name, cfg in project_mcps.items():
            cmd = " ".join(cfg.get("command", [])) if isinstance(cfg.get("command"), list) else ""
            print(f"     • {name}: {cmd}")
    else:
        print(f"     (프로젝트 MCP 서버가 설정되지 않았습니다)")

    # 안내
    print(f"""
  📌 MCP 안내
     - 글로벌 MCP: 모든 프로젝트에서 자동 사용 가능합니다.
     - 프로젝트 MCP: .opencode/opencode.json 의 "mcp" 섹션을 편집하여 추가하세요.
       (예: MyProject는 duckdb, postgres MCP 사용 중)
     - MCP 서버가 필요한 서비스(DB, API 등)가 있다면 프로젝트에 등록하는 것을 권장합니다.
""")


def init_mcp_wiki(root: pathlib.Path) -> None:
    sync_script = root / "scripts" / "sync_mcp_wiki.py"
    if not sync_script.exists():
        print(f"  ⚠  sync_mcp_wiki.py 없음 (스킵)")
        return
    try:
        subprocess.run(
            [sys.executable, str(sync_script), "--init"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
        print(f"  📋 MCP Wiki 초기화 완료")
    except subprocess.CalledProcessError as e:
        print(f"  ⚠  MCP Wiki 초기화 실패 (stderr): {e.stderr}")
    except Exception as e:
        print(f"  ⚠  MCP Wiki 초기화 실패: {e}")


def check_gitnexus(root: pathlib.Path) -> None:
    """GitNexus 코드 인텔리전스 설치 상태 확인 및 안내"""
    print("\n  🔍 GitNexus 코드 인텔리전스 상태")
    print("  ──────────────────────────────────────────")

    gitnexus_dir = root / ".gitnexus"
    global_json = pathlib.Path.home() / ".config" / "opencode" / "opencode.json"
    project_json = root / ".opencode" / "opencode.json"

    # 1. CLI 설치 확인
    cli_installed = True
    try:
        result = subprocess.run(
            ["npx", "gitnexus", "--version"],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode != 0:
            cli_installed = False
    except (FileNotFoundError, subprocess.TimeoutExpired):
        cli_installed = False

    # 2. 인덱스 확인
    is_indexed = gitnexus_dir.exists()

    # 3. MCP 설정 확인
    def has_gitnexus_mcp(json_path: pathlib.Path) -> bool:
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
            return "gitnexus" in data.get("mcp", {})
        except Exception:
            return False

    mcp_configured = has_gitnexus_mcp(global_json) or has_gitnexus_mcp(project_json)

    # 상태 출력
    status_cli = "✅" if cli_installed else "❌"
    status_index = "✅" if is_indexed else "❌"
    status_mcp = "✅" if mcp_configured else "❌"

    print(f"     {status_cli} CLI 설치: {'npx gitnexus' if cli_installed else '미설치'}")
    print(f"     {status_index} 인덱스: {'.gitnexus/' if is_indexed else '미생성'}")
    print(f"     {status_mcp} MCP 설정: {'등록됨' if mcp_configured else '미등록'}")

    if cli_installed and is_indexed and mcp_configured:
        print(f"\n     ✅ GitNexus 완전 설정됨 — 코드 인텔리전스 사용 가능")
        return

    # 설치 안내
    print(f"\n     📌 GitNexus 활성화 방법:")
    steps: list[str] = []
    if not cli_installed:
        steps.append(f"       npm install -g gitnexus")
    if not is_indexed:
        steps.append(f"       npx gitnexus analyze")
    if not mcp_configured:
        steps.append(
            f'       .opencode/opencode.json의 "mcp"에 추가:\n'
            f'         "gitnexus": {{\n'
            f'           "command": ["gitnexus.cmd", "mcp"]\n'
            f'         }}'
        )
    for i, step in enumerate(steps, 1):
        print(f"        {i}. {step}")
    print(f"\n     💡 GitNexus 상세 가이드: AGENTS.md (gitnexus 섹션)")


def check_playwright_mcp(root: pathlib.Path) -> None:
    """Playwright MCP 설정 상태 확인"""
    project_json = root / ".opencode" / "opencode.json"

    try:
        data = json.loads(project_json.read_text(encoding="utf-8"))
        has_playwright = "playwright" in data.get("mcp", {})
    except Exception:
        has_playwright = False

    if has_playwright:
        print(f"\n  🎭 Playwright MCP: ✅ 등록됨 (npx @playwright/mcp@latest)")
    else:
        print(f"\n  🎭 Playwright MCP: ❌ 미등록")
        print(f"     📌 .opencode/opencode.json의 \"mcp\"에 추가:")
        print(f'        "playwright": {{')
        print(f'          "type": "local",')
        print(f'          "command": ["npx", "@playwright/mcp@latest"],')
        print(f'          "enabled": true')
        print(f'        }}')


def check_sequential_thinking(root: pathlib.Path) -> None:
    """Sequential Thinking MCP 설치 상태 확인 및 안내"""
    repo_path = root / "tools" / "mcp-sequential-thinking"
    project_json = root / ".opencode" / "opencode.json"

    # MCP 설정 확인
    try:
        data = json.loads(project_json.read_text(encoding="utf-8"))
        has_config = "sequential-thinking" in data.get("mcp", {})
    except Exception:
        has_config = False

    # 레포 클론 확인
    is_cloned = repo_path.exists() and (repo_path / "pyproject.toml").exists()

    print(f"\n  🧠 Sequential Thinking MCP")
    print(f"  ──────────────────────────────────────────")
    print(f"     {'✅' if has_config else '❌'} MCP 설정: {'등록됨' if has_config else '미등록'}")
    print(f"     {'✅' if is_cloned else '❌'} 설치: {'tools/mcp-sequential-thinking/' if is_cloned else '미설치'}")

    if not is_cloned or not has_config:
        print(f"\n     📌 Sequential Thinking 설치 방법:")
        print(f"        1. git clone https://github.com/arben-adm/mcp-sequential-thinking tools/mcp-sequential-thinking")
        print(f"        2. cd tools/mcp-sequential-thinking && uv pip install -e .")
        if not has_config:
            print(f"        3. .opencode/opencode.json의 \"mcp\"에 추가:")
            print(f'           "sequential-thinking": {{')
            print(f'             "command": ["uv", "run", "--directory",')
            print(f'             "tools/mcp-sequential-thinking", "-m",')
            print(f'             "mcp_sequential_thinking.server"]')
            print(f'           }}')
    else:
        print(f"\n     ✅ Sequential Thinking 완전 설정됨")


def check_opencode_auth() -> None:
    """opencode-go provider 인증 상태 확인 및 안내"""
    api_key = os.environ.get("OPENCODE_GO_API_KEY", "")
    key_file = pathlib.Path.home() / ".opencode-keys.env"

    if api_key:
        return

    print("  ⚠  OPENCODE_GO_API_KEY 환경변수가 설정되지 않았습니다.")
    print("     opencode-go provider 인증에 필요합니다.")

    if key_file.exists():
        print(f"     키 파일 발견: {key_file}")
        print(f"     해결 방법:")
        print(f"       1. setx OPENCODE_GO_API_KEY <키값>  (영구 등록)")
        print(f"       2. ~\\.local\\bin\\opencode.cmd 사용  (자동 로드)")
    else:
        print(f"     키 파일이 없습니다: {key_file}")
        print(f"     .opencode-keys.env 파일에 다음 형식으로 키를 저장하세요:")
        print(f"       OPENCODE_GO_KEY_1=sk-xxxx...")


def init_git(root: pathlib.Path) -> None:
    git_dir = root / ".git"
    if not git_dir.exists():
        try:
            subprocess.run(
                ["git", "init"],
                cwd=root,
                capture_output=True,
                text=True,
                check=True,
            )
            print(f"  📋 Git 저장소 초기화 완료")
        except Exception as e:
            print(f"  ⚠  Git init 실패: {e}")
    else:
        print(f"  📋 Git 이미 초기화됨")


def write_devlog(root: pathlib.Path, project_name: str) -> None:
    devlog = root / "DEVLOG.md"
    today = date.today().isoformat()
    content = f"""# Dev Log — {project_name}

---
## [{today}] 작업자: bootstrap.py (자동 초기화)

### 변경 파일
- 전체 프로젝트 — 템플릿 플레이스홀더를 실제 값으로 치환

### 작업 내용 (What)
{project_name} 템플릿을 기반으로 신규 프로젝트 초기화.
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
"""
    devlog.write_text(content, encoding="utf-8")
    print(f"  📋 DEVLOG.md 초기 항목 작성 완료")


def print_summary(
    placeholders: Dict[str, List[pathlib.Path]],
    values: Dict[str, str],
    replaced_count: int,
) -> None:
    total_files = len(set(f for files in placeholders.values() for f in files))
    remaining = [k for k, v in values.items() if not v]

    print("\n" + "=" * 60)
    print("  ✅  Bootstrap Initialization Complete!")
    print("=" * 60)
    print(f"\n  📊 요약")
    print(f"     - 발견된 플레이스홀더: {len(placeholders)} 개")
    print(f"     - 적용된 파일: {total_files} 개")
    print(f"     - 치환 횟수: {replaced_count} 회")

    if remaining:
        print(f"\n  ⚠  다음 플레이스홀더가 빈 값으로 남았습니다:")
        for key in remaining:
            print(f"     - {{{key}}}")
        print(f"     필요 시 직접 수정하세요.")

    print(f"\n  📋 다음 단계")
    print(f"     1. .env 파일을 열어 실제 값 입력")
    print(f"     2. AGENT_GUIDELINES.md §4 도메인 지식 채우기")
    print(f"     3. RUNBOOK.md 실제 장애 대응 절차로 채우기")
    print(f"     4. pip install -e \".[dev]\" (개발 의존성 설치)")
    print(f"     5. npx gitnexus analyze (GitNexus 인덱싱)")
    print(f"     6. git add . && git commit -m \"feat: initialize from template\"")
    print()
    print(f"  ⚠️  템플릿 동기화 주의사항")
    print(f"     ------------------------------------------------------------------")
    print(f"     AGENTS.md와 .opencode/rules.md는 프로젝트별 고유 내용 포함합니다.")
    print(f"     scripts/sync_template.py --apply 시 이 두 파일은 자동 덮어쓰기되지")
    print(f"     않고 Phase 0 / 섹션 0만 동기화됩니다. 나머지는 수동 병합하세요.")
    print(f"     공통 규칙은 agent_knowledge/shared/rules/ 에 작성하면 자동 동기화됩니다.")
    print(f"     ------------------------------------------------------------------")


def main():
    auto_yes = "--yes" in sys.argv

    print(f"🔍 프로젝트 루트: {PROJECT_ROOT}")

    placeholders = collect_placeholders(PROJECT_ROOT)

    if not placeholders:
        print("\n  ✅ 플레이스홀더가 발견되지 않았습니다. 이미 초기화된 프로젝트입니다.")
        return

    print(f"  → {len(placeholders)} 개 플레이스홀더 발견")

    values = prompt_values(placeholders, auto_yes)

    report_mcp_servers()

    print("\n🔧 플레이스홀더 치환 중...")
    replaced_count = replace_placeholders(PROJECT_ROOT, placeholders, values)
    print(f"  → {replaced_count} 회 치환 완료")

    project_name = values.get("PROJECT_NAME", pathlib.Path.cwd().name)
    description = values.get("PROJECT_DESCRIPTION", "")

    setup_env(PROJECT_ROOT)
    # setup_opencode_json 생략: opencode.json의 "name" 필드는 OpenCode v1.16.2+에서
    # ConfigInvalidError를 유발하므로 더 이상 자동 추가하지 않음.
    # setup_opencode_json(PROJECT_ROOT, project_name)
    setup_pyproject(PROJECT_ROOT, project_name, description)
    init_git(PROJECT_ROOT)
    write_devlog(PROJECT_ROOT, project_name)
    init_mcp_wiki(PROJECT_ROOT)
    check_opencode_auth()
    check_gitnexus(PROJECT_ROOT)
    check_playwright_mcp(PROJECT_ROOT)
    check_sequential_thinking(PROJECT_ROOT)

    print_summary(placeholders, values, replaced_count)


if __name__ == "__main__":
    main()
