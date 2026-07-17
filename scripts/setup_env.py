"""
setup_env.py — Interactive .env setup wizard for AutoResearchStock
Usage:
    python scripts/setup_env.py              # interactive mode
    python scripts/setup_env.py --validate    # only validate existing .env
    python scripts/setup_env.py --show       # show current .env (masked secrets)

Asks the user for each required variable, validates format, and writes
to .env. Sensitive values (tokens, passwords) are entered with getpass
and never echoed to console.
"""
from __future__ import annotations

import argparse
import getpass
import pathlib
import re
import secrets
import sys
import urllib.parse

if sys.stdout.encoding != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"
ENV_EXAMPLE = PROJECT_ROOT / ".env.example"


def generate_secret_key() -> str:
    """Generate a cryptographically secure SECRET_KEY.

    Uses secrets.token_urlsafe(32) which produces a 43-character URL-safe
    base64 string (~256 bits of entropy). Meets the 32+ char minimum for
    SECRET_KEY validation in check_env.py.
    """
    return secrets.token_urlsafe(32)

# All required + optional variables grouped by section
SECTIONS: list[tuple[str, list[tuple[str, str, bool, str]]]] = [
    # (section_title, [(var_name, prompt, secret, hint), ...])
    ("System", [
        ("TZ", "Timezone (e.g. Asia/Seoul, UTC)", False, "IANA timezone"),
    ]),
    ("Database (PostgreSQL via Docker Compose)", [
        ("POSTGRES_PASSWORD", "PostgreSQL password (docker-compose will use this)", True, "Min 8 chars, avoid special chars that break shell"),
        ("DB_URL", "Database URL (psycopg format)", False, "postgresql+psycopg://user:pass@host:port/dbname"),
        ("DB_HOST_PORT", "Host DB port", False, "5432"),
    ]),
    ("Monitoring (Grafana)", [
        ("GRAFANA_HOST_PORT", "Grafana web UI port", False, "3000"),
        ("GRAFANA_SERVICE_ACCOUNT_TOKEN", "Grafana Service Account Token", True, "Grafana UI > Administration > Service Accounts > Add token"),
    ]),
    ("GitHub", [
        ("GITHUB_TOKEN", "GitHub Personal Access Token", True, "Settings > Developer settings > Personal access tokens"),
    ]),
    ("Telegram Notifications", [
        ("TELEGRAM_BOT_TOKEN", "Telegram Bot Token", True, "Get from @BotFather on Telegram"),
        ("TELEGRAM_CHAT_ID", "Telegram Chat ID (main notifications)", False, "Numeric chat ID, get from @userinfobot"),
        ("TELEGRAM_CHAT_ID_CHECKER", "Telegram Chat ID (health-checker, blank=use main)", False, "Optional, press Enter to skip"),
    ]),
    ("AI / LLM API Keys", [
        ("LLM_API_KEY_OPS", "LLM API Key (production)", True, "OpenAI, Anthropic, or other provider"),
        ("LLM_API_KEY_DEV", "LLM API Key (development)", True, "Use a separate key from production"),
    ]),
    ("NAS (Personal Server)", [
        ("NAS_SSH_HOST", "NAS SSH host", False, "hostname or IP"),
        ("NAS_SSH_PORT", "NAS SSH port", False, "22"),
        ("NAS_SSH_USER", "NAS SSH user", False, "username"),
        ("NAS_SSH_PASSWORD", "NAS SSH password", True, "Consider switching to SSH key auth"),
        ("NAS_DOMAIN", "NAS external domain", False, "https://example.com"),
        ("NAS_MCP_URL", "NAS MCP server URL", False, "https://example.com/mcp"),
    ]),
    ("Portainer (Docker Management UI)", [
        ("PORTAINER_DOMAIN", "Portainer domain", False, "https://portainer.example.com"),
        ("PORTAINER_USER", "Portainer admin user", False, "username"),
        ("PORTAINER_PASSWORD", "Portainer admin password", True, "Min 12 chars recommended"),
    ]),
]


def is_valid_url(value: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(value)
        return bool(parsed.scheme and parsed.netloc)
    except Exception:
        return False


def is_valid_port(value: str) -> bool:
    try:
        port = int(value)
        return 1 <= port <= 65535
    except (ValueError, TypeError):
        return False


def is_valid_tz(value: str) -> bool:
    return bool(re.match(r"^[A-Za-z][A-Za-z0-9_+\-/]*$", value))


def validate_value(key: str, value: str) -> str | None:
    """Return error message if invalid, None if valid."""
    if not value:
        return "값이 비어있음"
    if key in ("DB_URL", "NAS_DOMAIN", "NAS_MCP_URL", "PORTAINER_DOMAIN"):
        if not is_valid_url(value):
            return f"잘못된 URL 형식: {value}"
    if key in ("DB_HOST_PORT", "GRAFANA_HOST_PORT", "NAS_SSH_PORT"):
        if not is_valid_port(value):
            return f"잘못된 포트 번호 (1-65535): {value}"
    if key == "TZ":
        if not is_valid_tz(value):
            return f"잘못된 시간대: {value}"
    if key == "TELEGRAM_CHAT_ID" or key == "TELEGRAM_CHAT_ID_CHECKER":
        if value and not value.lstrip("-").isdigit():
            return f"Chat ID는 숫자여야 함: {value}"
    return None


def prompt_value(key: str, prompt: str, secret: bool, hint: str) -> str:
    """Prompt the user for a value, with validation retry."""
    while True:
        try:
            if secret:
                value = getpass.getpass(f"{prompt}: ")
            else:
                value = input(f"{prompt}: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n취소됨")
            sys.exit(1)
        if not value:
            print(f"  (건너뜀 — 나중에 .env에서 직접 채우기)")
            return ""
        err = validate_value(key, value)
        if err:
            print(f"  [오류] {err}")
            print(f"  힌트: {hint}")
            continue
        # For secrets, don't echo the value back
        if secret:
            print("  [OK] 입력 완료 (마스킹됨)")
        return value


def parse_env_file(path: pathlib.Path) -> dict[str, str]:
    if not path.exists():
        return {}
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        result[key.strip()] = value
    return result


def mask_value(value: str) -> str:
    """Mask a secret value for display (show first/last 2 chars)."""
    if not value:
        return "(empty)"
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:2]}{'*' * (len(value) - 4)}{value[-2:]}"


def show_current() -> None:
    """Show current .env values (with secrets masked)."""
    if not ENV_FILE.exists():
        print(f"[ERROR] .env 파일이 없습니다: {ENV_FILE}")
        return
    env = parse_env_file(ENV_FILE)
    print("=" * 60)
    print("  현재 .env 상태 (비밀값 마스킹)")
    print("=" * 60)
    for section_title, vars_list in SECTIONS:
        print(f"\n[{section_title}]")
        for key, _, secret, _ in vars_list:
            value = env.get(key, "")
            if secret:
                print(f"  {key} = {mask_value(value)}")
            else:
                print(f"  {key} = {value if value else '(empty)'}")


def interactive_setup() -> None:
    """Run the interactive setup wizard."""
    print("=" * 60)
    print("  AutoResearchStock — .env Setup Wizard")
    print("=" * 60)
    print(f"  대상 파일: {ENV_FILE}")
    print()
    if ENV_FILE.exists():
        print(f"  기존 .env 파일이 있습니다. 기존 값을 유지하고 빈 값만 채웁니다.")
        print(f"  전체 다시 설정하려면 .env 파일을 먼저 삭제하세요.")
        print()
        existing = parse_env_file(ENV_FILE)
    else:
        # Copy from .env.example as starting point
        if ENV_EXAMPLE.exists():
            ENV_FILE.write_text(ENV_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
            print(f"  .env.example을 기반으로 .env를 생성했습니다.")
        else:
            ENV_FILE.touch()
            print(f"  빈 .env 파일을 생성했습니다.")
        existing = {}

    new_values: dict[str, str] = {}
    for section_title, vars_list in SECTIONS:
        print(f"\n--- {section_title} ---")
        for key, prompt, secret, hint in vars_list:
            current = existing.get(key, "")
            if current:
                display = mask_value(current) if secret else current
                print(f"\n  {key} = {display} (기존 값 유지, Enter로 유지)")
                action = input(f"  새 값 입력? (y/N): ").strip().lower()
                if action != "y":
                    continue
            value = prompt_value(key, prompt, secret, hint)
            if value:
                new_values[key] = value

    if "SECRET_KEY" not in new_values and not existing.get("SECRET_KEY"):
        generated = generate_secret_key()
        new_values["SECRET_KEY"] = generated
        print(f"\n  [AUTO] SECRET_KEY 자동 생성됨 (길이: {len(generated)})")
    elif "SECRET_KEY" not in new_values and existing.get("SECRET_KEY"):
        new_values["SECRET_KEY"] = existing["SECRET_KEY"]

    if not new_values:
        print("\n변경된 값이 없습니다. 종료합니다.")
        return

    # Read current .env, replace values, write back
    text = ENV_FILE.read_text(encoding="utf-8")
    lines = text.splitlines()
    new_lines = []
    updated = set()
    for line in lines:
        key_match = re.match(r"^([A-Z_][A-Z0-9_]*)\s*=", line)
        if key_match and key_match.group(1) in new_values:
            new_lines.append(f"{key_match.group(1)}={new_values[key_match.group(1)]}")
            updated.add(key_match.group(1))
        else:
            new_lines.append(line)
    # Add any keys that weren't in the file
    for key, value in new_values.items():
        if key not in updated:
            new_lines.append(f"{key}={value}")

    ENV_FILE.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    print()
    print("=" * 60)
    print(f"  [OK] {len(new_values)}개 변수를 .env에 저장했습니다.")
    print("=" * 60)
    print()
    print("다음 단계:")
    print("  1. python scripts/check_env.py 실행하여 검증")
    print("  2. docker-compose up -d 로 스택 시작")
    print()


def main() -> int:
    parser = argparse.ArgumentParser(description="AutoResearchStock .env setup")
    parser.add_argument("--validate", action="store_true", help="Only validate existing .env")
    parser.add_argument("--show", action="store_true", help="Show current .env (masked)")
    args = parser.parse_args()

    if args.show:
        show_current()
        return 0

    if args.validate:
        # Delegate to check_env.py
        import subprocess
        result = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "scripts" / "check_env.py")],
            cwd=PROJECT_ROOT,
        )
        return result.returncode

    interactive_setup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
