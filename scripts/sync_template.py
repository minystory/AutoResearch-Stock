"""
Sync Template — Propagate template changes to existing projects.

Usage:
    python scripts/sync_template.py --target "/path/to/target-project"
    python scripts/sync_template.py --target "/path/to/target-project" --apply
"""

import sys
import difflib
import pathlib
from typing import List, Tuple, Optional

if sys.stdout.encoding != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

TEMPLATE_ROOT = pathlib.Path(__file__).resolve().parent.parent

SYNC_MAP: List[Tuple[str, str, str]] = [
    (".template-version", ".template-version", "Template version tracker"),
    (".opencode/rules.md", ".opencode/rules.md", "OpenCode rules (§0 synced)"),
    ("AGENTS.md", "AGENTS.md", "AGENTS.md (Phase 0 trigger)"),
    ("agent_knowledge/shared/rules/ROUTING.md", "agent_knowledge/shared/rules/ROUTING.md", "Rules routing guide"),
    ("agent_knowledge/shared/rules/common-ai-rules.md", "agent_knowledge/shared/rules/common-ai-rules.md", "Common AI rules"),
    ("agent_knowledge/shared/rules/coding-standards.md", "agent_knowledge/shared/rules/coding-standards.md", "Coding standards"),
    ("agent_knowledge/shared/rules/documentation.md", "agent_knowledge/shared/rules/documentation.md", "Documentation standards"),
    ("agent_knowledge/shared/rules/session-termination.md", "agent_knowledge/shared/rules/session-termination.md", "Session protocol"),
    ("agent_knowledge/shared/skills/", "agent_knowledge/shared/skills/", "Shared skills (dir)"),
    ("scripts/bootstrap.py", "scripts/bootstrap.py", "Bootstrap script"),
    ("scripts/sync_template.py", "scripts/sync_template.py", "Sync script"),
    ("scripts/sync_mcp_wiki.py", "scripts/sync_mcp_wiki.py", "MCP Wiki sync script"),
]

FILES_WITH_PLACEHOLDERS = {"AGENTS.md", ".opencode/rules.md"}
DIR_ENTRIES = {"agent_knowledge/shared/skills/"}


def read_file(path: pathlib.Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except Exception:
        return None


def show_diff(label: str, template_content: str, project_content: str) -> bool:
    if template_content == project_content:
        return False

    t_lines = template_content.splitlines(keepends=True)
    p_lines = project_content.splitlines(keepends=True)
    diff = list(
        difflib.unified_diff(
            p_lines,
            t_lines,
            fromfile=f"project/{label}",
            tofile=f"template/{label}",
            n=3,
        )
    )
    if diff:
        print(f"\n  ── {label} ──")
        for line in diff[:30]:  # limit output
            print(f"    {line.rstrip()}")
        if len(diff) > 30:
            print(f"    ... ({len(diff) - 30} more lines)")
        return True
    return False


def sync_file(
    template_path: pathlib.Path,
    project_path: pathlib.Path,
    label: str,
    apply: bool,
) -> str:
    template_content = read_file(template_path)
    project_content = read_file(project_path)

    if template_content is None:
        return "⏭  SKIP (template file missing)"

    if project_content is None:
        if apply:
            project_path.parent.mkdir(parents=True, exist_ok=True)
            project_path.write_text(template_content, encoding="utf-8")
            return f"✅  CREATED (new)"
        else:
            return f"🆕  NEW FILE (use --apply to create)"

    if template_content == project_content:
        return "✅  IDENTICAL"

    has_diff = show_diff(label, template_content, project_content)
    if not has_diff:
        return "✅  IDENTICAL (after normalization)"

    if apply:
        if label in FILES_WITH_PLACEHOLDERS:
            return "⚠️  SKIP (contains project-specific placeholders — sync manually)"
        project_path.write_text(template_content, encoding="utf-8")
        return "✅  UPDATED"

    return "🔄  CHANGED (use --apply to update)"


def sync_section_0(target_agents: pathlib.Path, apply: bool) -> str:
    """Surgically add §0 / Phase 0 trigger to AGENTS.md or rules.md."""
    content = read_file(target_agents)
    if content is None:
        return "⏭  SKIP (file not found)"

    # Check if Phase 0 section already exists
    if "Auto-Initialization Trigger" in content or "템플릿 초기화 감지" in content:
        return "✅  Already has Phase 0 section"

    # Determine which file we're editing and add appropriate section
    fname = target_agents.name

    if fname == "AGENTS.md":
        trigger_section = """
---

## ⚡ Phase 0: Auto-Initialization Trigger

**README.md**에 `{PROJECT_NAME}` (또는 미치환 플레이스홀더)가 존재하면,
이 프로젝트는 **템플릿에서 막 복사된 미초기화 상태**입니다.
AI 에이전트는 사용자 확인 후 `python scripts/bootstrap.py`를 실행하여
초기화를 진행해야 합니다.

"""
        # Insert after first heading
        lines = content.split("\n", 2)
        if len(lines) >= 2:
            new_content = lines[0] + "\n" + lines[1] + trigger_section
            if len(lines) >= 3:
                new_content += lines[2]
        else:
            new_content = content + trigger_section

    elif fname == "rules.md":
        trigger_section = """
## 0. 템플릿 초기화 감지 (Phase 0 — 가장 먼저 확인)

README.md에 `{PROJECT_NAME}` 문자열이 존재하면 **미초기화 템플릿 상태**입니다.
AI 에이전트는 사용자 확인 후 `python scripts/bootstrap.py`를 실행하십시오.

"""
        lines = content.split("\n", 4)
        new_content = lines[0] + "\n" + lines[1] + lines[2] + lines[3] + trigger_section
        if len(lines) >= 5:
            new_content += lines[4]

    else:
        return "⏭  SKIP (unknown file type)"

    if apply:
        target_agents.write_text(new_content, encoding="utf-8")
        return "✅  Phase 0 section ADDED"

    return "🔄  Phase 0 section NEEDED (use --apply)"


def sync_directory(
    template_dir: pathlib.Path,
    project_dir: pathlib.Path,
    label: str,
    apply: bool,
) -> str:
    """Sync entire directory from template to project."""
    if not template_dir.exists() or not template_dir.is_dir():
        return "⏭  SKIP (template directory missing)"

    changes: list[str] = []
    for item in template_dir.rglob("*"):
        if item.is_dir():
            continue
        rel = item.relative_to(template_dir)
        project_file = project_dir / rel

        if not project_file.exists():
            if apply:
                project_file.parent.mkdir(parents=True, exist_ok=True)
                project_file.write_text(item.read_text(encoding="utf-8"), encoding="utf-8")
            changes.append(f"🆕 {rel}")
            continue

        template_text = item.read_text(encoding="utf-8")
        project_text = project_file.read_text(encoding="utf-8")
        if template_text != project_text:
            if apply:
                project_file.write_text(template_text, encoding="utf-8")
            changes.append(f"🔄 {rel}")
            continue

    if not changes:
        return "✅  IDENTICAL"

    if not apply:
        for c in changes[:10]:
            print(f"    {c}")
        if len(changes) > 10:
            print(f"    ... ({len(changes) - 10} more)")
        return f"🔄  ({len(changes)} files different, use --apply)"

    for c in changes[:5]:
        print(f"    {c}")
    if len(changes) > 5:
        print(f"    ... ({len(changes) - 5} more)")
    return f"✅  ({len(changes)} files synced)"


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Sync template changes to projects")
    parser.add_argument("--target", required=True, help="Target project path")
    parser.add_argument("--apply", action="store_true", help="Apply changes")
    parser.add_argument("--diff", action="store_true", help="Show diff only")
    args = parser.parse_args()

    target = pathlib.Path(args.target).resolve()
    if not target.exists():
        print(f"❌ Target not found: {target}")
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"  🔄 Template Sync")
    print(f"  From: {TEMPLATE_ROOT.name}")
    print(f"  To:   {target.name}")
    print(f"{'='*60}")

    # ── Step 1: Phase 0 section sync ──
    print(f"\n📋 Phase 0 trigger sections:")
    for fname in ["AGENTS.md", ".opencode/rules.md"]:
        result = sync_section_0(
            target / fname,
            apply=args.apply,
        )
        print(f"  {fname}: {result}")

    # ── Step 2: File sync ──
    print(f"\n📋 File sync:")
    for t_rel, p_rel, desc in SYNC_MAP:
        template_path = TEMPLATE_ROOT / t_rel
        project_path = target / p_rel

        if p_rel in DIR_ENTRIES:
            result = sync_directory(
                template_path, project_path, p_rel, apply=args.apply,
            )
        elif args.diff:
            result = sync_file(template_path, project_path, p_rel, apply=False)
        else:
            result = sync_file(template_path, project_path, p_rel, apply=args.apply)
        print(f"  {p_rel}: {result}")

    # ── Summary ──
    if not args.apply and not args.diff:
        print(f"\n💡 Run with --apply to apply changes, or --diff for detailed diff.")
    elif args.apply:
        print(f"\n✅ Sync complete for {target.name}")
    print()


if __name__ == "__main__":
    main()
