"""실전/페이퍼 경계 내 레거시 `src.rule_engine` import 유입 차단 정적 가드 (Stage 2-D)."""

from __future__ import annotations

import ast
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_ALLOWED_LEGACY_FILES = frozenset({"src/executor/scheduler.py"})


def _find_rule_engine_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "src.rule_engine" or alias.name.startswith("src.rule_engine."):
                    found.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == "src.rule_engine" or mod.startswith("src.rule_engine."):
                found.append(mod)
    return found


def test_no_legacy_rule_engine_imports_in_live_boundary() -> None:
    """`src/executor/`(scheduler 레거시 호환 제외)와 `src/broker/`는 rule_engine import 0건."""
    violations: dict[str, list[str]] = {}
    for folder in ("src/executor", "src/broker"):
        for py_file in sorted((_REPO_ROOT / folder).rglob("*.py")):
            rel = py_file.relative_to(_REPO_ROOT).as_posix()
            if rel in _ALLOWED_LEGACY_FILES:
                continue
            hits = _find_rule_engine_imports(py_file)
            if hits:
                violations[rel] = hits
    assert violations == {}, f"Unexpected legacy rule_engine imports: {violations}"
