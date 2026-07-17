"""
check_env.py — Validate .env file for AutoResearchStock
Usage:
    python scripts/check_env.py              # check .env
    python scripts/check_env.py --strict     # exit non-zero on warnings too

Checks:
  - Required variables are present and non-empty
  - URL formats (DB_URL, NAS_DOMAIN, NAS_MCP_URL, PORTAINER_DOMAIN)
  - Port numbers are integers (DB_HOST_PORT, GRAFANA_HOST_PORT, NAS_SSH_PORT)
  - Timezone is valid (TZ)
  - SSH password not left as default
"""
from __future__ import annotations

import os
import pathlib
import re
import sys
import urllib.parse

if sys.stdout.encoding != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"
ENV_EXAMPLE = PROJECT_ROOT / ".env.example"

# Required variables (must be non-empty)
REQUIRED = [
    "TZ",
    "POSTGRES_PASSWORD",
    "DB_URL",
    "GRAFANA_SERVICE_ACCOUNT_TOKEN",
    "GITHUB_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "LLM_API_KEY_OPS",
    "LLM_API_KEY_DEV",
    "NAS_SSH_HOST",
    "NAS_SSH_USER",
    "NAS_SSH_PASSWORD",
    "NAS_DOMAIN",
    "NAS_MCP_URL",
    "PORTAINER_DOMAIN",
    "PORTAINER_USER",
    "PORTAINER_PASSWORD",
    "SECRET_KEY",
]

# Optional (can be empty)
OPTIONAL = [
    "DB_HOST_PORT",
    "GRAFANA_HOST_PORT",
    "NAS_SSH_PORT",
    "TELEGRAM_CHAT_ID_CHECKER",
]

# Placeholder patterns that indicate the user hasn't replaced defaults
PLACEHOLDER_PATTERNS = [
    r"^your[-_].*[-_]here$",
    r"^changeme$",
    r"^change[-_]me.*$",
    r"^placeholder$",
    r"^example\.com$",
    r"^TODO$",
    r"^FIXME$",
    r"^<.*>$",
]


def parse_env_file(path: pathlib.Path) -> dict[str, str]:
    """Parse a .env file into a dict. Strips comments and blank lines."""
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
        # Strip surrounding quotes
        value = value.strip()
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        result[key.strip()] = value
    return result


def is_placeholder(value: str) -> bool:
    """Check if a value looks like an unfilled placeholder."""
    if not value:
        return True
    for pattern in PLACEHOLDER_PATTERNS:
        if re.match(pattern, value, re.IGNORECASE):
            return True
    return False


def is_valid_url(value: str) -> bool:
    """Check if a string is a valid URL with scheme and netloc."""
    try:
        parsed = urllib.parse.urlparse(value)
        return bool(parsed.scheme and parsed.netloc)
    except Exception:
        return False


def is_valid_port(value: str) -> bool:
    """Check if a string is a valid port number (1-65535)."""
    try:
        port = int(value)
        return 1 <= port <= 65535
    except (ValueError, TypeError):
        return False


def is_valid_tz(value: str) -> bool:
    """Basic timezone validation: must be a non-empty string matching IANA-ish format."""
    if not value:
        return False
    # Allow common formats: "Asia/Seoul", "UTC", "GMT+9", "America/New_York"
    return bool(re.match(r"^[A-Za-z][A-Za-z0-9_+\-/]*$", value))


def main() -> int:
    strict = "--strict" in sys.argv

    if not ENV_FILE.exists():
        print(f"❌ .env 파일이 없습니다: {ENV_FILE}")
        print(f"   → cp .env.example .env 후 실제 값을 채우십시오.")
        return 1

    env = parse_env_file(ENV_FILE)
    errors: list[str] = []
    warnings: list[str] = []

    # ── Required variables ──
    for key in REQUIRED:
        value = env.get(key, "")
        if not value:
            errors.append(f"필수 변수 누락: {key} (값이 비어있음)")
        elif is_placeholder(value):
            errors.append(f"플레이스홀더 값: {key}={value} (실제 값으로 교체 필요)")

    # ── Optional variables ──
    for key in OPTIONAL:
        value = env.get(key, "")
        if value and not is_valid_port(value):
            warnings.append(f"잘못된 포트 번호: {key}={value} (1-65535 사이 정수 필요)")

    # ── Format validations ──
    for url_key in ("DB_URL", "NAS_DOMAIN", "NAS_MCP_URL", "PORTAINER_DOMAIN"):
        value = env.get(url_key, "")
        if value and not is_valid_url(value):
            errors.append(f"잘못된 URL 형식: {url_key}={value}")

    for port_key in ("DB_HOST_PORT", "GRAFANA_HOST_PORT", "NAS_SSH_PORT"):
        value = env.get(port_key, "")
        if value and not is_valid_port(value):
            errors.append(f"잘못된 포트: {port_key}={value}")

    tz = env.get("TZ", "")
    if tz and not is_valid_tz(tz):
        errors.append(f"잘못된 시간대: TZ={tz} (예: Asia/Seoul, UTC)")

    # ── .env.example consistency ──
    if ENV_EXAMPLE.exists():
        example = parse_env_file(ENV_EXAMPLE)
        example_keys = set(example.keys())
        env_keys = set(env.keys())
        missing_in_env = example_keys - env_keys
        extra_in_env = env_keys - example_keys
        if missing_in_env:
            warnings.append(
                f".env에 없는 키 ({len(missing_in_env)}개): "
                + ", ".join(sorted(missing_in_env)[:5])
                + ("..." if len(missing_in_env) > 5 else "")
            )
        if extra_in_env:
            warnings.append(
                f".env.example에 없는 키 ({len(extra_in_env)}개): "
                + ", ".join(sorted(extra_in_env)[:5])
                + ("..." if len(extra_in_env) > 5 else "")
            )

    # ── Report ──
    print("=" * 60)
    print("  [CHECK] AutoResearchStock - .env validation result")
    print("=" * 60)
    print(f"  [FILE] Target: {ENV_FILE}")
    print(f"  [INFO] Variables found: {len(env)}")
    print()

    if not errors and not warnings:
        print("  [OK] All checks passed! .env is properly configured.")
        return 0

    if errors:
        print(f"  [ERROR] Errors ({len(errors)}):")
        for e in errors:
            print(f"     - {e}")
        print()

    if warnings:
        print(f"  [WARN] Warnings ({len(warnings)}):")
        for w in warnings:
            print(f"     - {w}")
        print()

    if errors:
        print("  [TIP] How to fix:")
        print("     1. Open .env in a text editor")
        print("     2. Replace the above error items with actual values")
        print("     3. Run python scripts/check_env.py again")
        return 1

    if strict and warnings:
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
