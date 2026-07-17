"""
test_setup_env.py — Tests for scripts/setup_env.py
"""
from __future__ import annotations


def test_generate_secret_key_length() -> None:
    """generate_secret_key returns a key meeting the 32+ char requirement."""
    from scripts.setup_env import generate_secret_key
    key = generate_secret_key()
    assert isinstance(key, str)
    assert len(key) >= 32, f"SECRET_KEY too short: {len(key)} chars"
    assert len(key) >= 43, f"Expected ~43 chars from token_urlsafe(32), got {len(key)}"


def test_generate_secret_key_uniqueness() -> None:
    """generate_secret_key produces unique values (not deterministic)."""
    from scripts.setup_env import generate_secret_key
    keys = {generate_secret_key() for _ in range(100)}
    assert len(keys) == 100, "SECRET_KEY generation is not random enough"


def test_generate_secret_key_urlsafe() -> None:
    """generate_secret_key produces URL-safe characters only (no +, /, =)."""
    import string
    from scripts.setup_env import generate_secret_key
    key = generate_secret_key()
    allowed = set(string.ascii_letters + string.digits + "-_")
    assert set(key) <= allowed, f"Key contains non-URL-safe chars: {set(key) - allowed}"


def test_generate_secret_key_entropy() -> None:
    """generate_secret_key has sufficient entropy (no obvious patterns)."""
    from scripts.setup_env import generate_secret_key
    key = generate_secret_key()
    assert len(set(key)) >= 20, f"Key has too few unique chars ({len(set(key))}), low entropy"


def test_env_file_constants() -> None:
    """setup_env.py module constants point to correct paths."""
    from scripts.setup_env import ENV_FILE, ENV_EXAMPLE, PROJECT_ROOT
    assert ENV_FILE.name == ".env"
    assert ENV_EXAMPLE.name == ".env.example"
    assert PROJECT_ROOT.name in ("AutoResearchStock", "autoresearchstock")
