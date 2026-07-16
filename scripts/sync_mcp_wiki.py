"""
MCP Wiki Sync — Auto-discovers MCP configs from opencode.json and syncs to wiki.

Discovery sources:
  1. ~/.config/opencode/opencode.json (global)
  2. .opencode/opencode.json (project)

Only the section between <!-- MCP-AUTO-DISCOVERED:START --> and
<!-- MCP-AUTO-DISCOVERED:END --> markers is auto-managed.
Content outside these markers is preserved as-is.

Usage:
    python scripts/sync_mcp_wiki.py              # show diff
    python scripts/sync_mcp_wiki.py --apply      # apply changes
    python scripts/sync_mcp_wiki.py --init       # create MCP_INDEX.md if missing
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Dict, List, Tuple

if sys.stdout.encoding != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
WIKI_PATH = PROJECT_ROOT / "agent_knowledge" / "wiki" / "mcp" / "MCP_INDEX.md"
GLOBAL_OPENCODE = pathlib.Path.home() / ".config" / "opencode" / "opencode.json"
PROJECT_OPENCODE = PROJECT_ROOT / ".opencode" / "opencode.json"

AUTO_START = "<!-- MCP-AUTO-DISCOVERED:START -->"
AUTO_END = "<!-- MCP-AUTO-DISCOVERED:END -->"


def _safe_load_json(path: pathlib.Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, Exception):
        return {}


def discover_mcp_configs() -> List[Dict]:
    """Scan opencode.json files and return list of MCP configs.

    Each entry: {name, source (global|project), type, command}
    """
    mcps: List[Dict] = []
    seen: set = set()

    for source, path in [("global", GLOBAL_OPENCODE), ("project", PROJECT_OPENCODE)]:
        data = _safe_load_json(path)
        for name, cfg in data.get("mcp", {}).items():
            if name in seen:
                continue
            seen.add(name)
            cmd_raw = cfg.get("command", [])
            mcps.append({
                "name": name,
                "source": source,
                "type": cfg.get("type", "unknown"),
                "command": cmd_raw if isinstance(cmd_raw, list) else [str(cmd_raw)],
            })

    mcps.sort(key=lambda m: (m["name"].lower(), m["source"]))
    return mcps


def read_mcp_index(path: pathlib.Path) -> Tuple[str, str]:
    """Read existing MCP_INDEX.md.

    Returns (full_content, auto_section_content).
    auto_section_content is empty if markers are missing.
    """
    if not path.exists():
        return "", ""

    content = path.read_text(encoding="utf-8")
    start = content.find(AUTO_START)
    end = content.find(AUTO_END)

    if start == -1 or end == -1:
        return content, ""

    raw = content[start + len(AUTO_START) : end]
    return content, raw.strip()


def _parse_sections(auto_content: str) -> Dict[str, str]:
    """Parse auto section into {mcp_name: section_text}."""
    sections: Dict[str, str] = {}
    if not auto_content:
        return sections

    current_name: str | None = None
    buf: List[str] = []

    for line in auto_content.split("\n"):
        if line.startswith("### "):
            if current_name is not None:
                sections[current_name] = "\n".join(buf).strip()
            # e.g. "### 1. GitNexus (global)" -> name = "gitnexus" (lowercase)
            rest = line[4:].strip()
            if ". " in rest:
                rest = rest.split(". ", 1)[1]
            if "(" in rest:
                rest = rest.split("(")[0].strip()
            current_name = rest.lower()
            buf = [line]
        elif current_name is not None:
            buf.append(line)

    if current_name is not None:
        sections[current_name] = "\n".join(buf).strip()

    return sections


def _section_for(
    mcp: Dict, index: int,
    existing_text: str = "",
    is_new: bool = False,
    is_deprecated: bool = False,
) -> str:
    """Build single wiki section for one MCP."""
    cmd = " ".join(mcp["command"]) if isinstance(mcp["command"], list) else str(mcp["command"])
    src_label = "global" if mcp["source"] == "global" else "project"
    src_path = "~/.config/opencode/opencode.json" if src_label == "global" else ".opencode/opencode.json"

    lines = [
        f"### {index}. {mcp['name']} ({src_label})",
        "",
    ]

    if existing_text:
        # Preserve existing content for stable MCPs
        exist_lines = existing_text.split("\n")
        for el in exist_lines:
            if el.startswith("### "):
                continue
            elif el.startswith("- **설정**:"):
                lines.append(f"- **설정**: {src_label} (`{src_path}`)")
            elif el.startswith("- **명령어**:"):
                lines.append(f"- **명령어**: `{cmd}`")
            elif is_deprecated and el.startswith("- **상태**:"):
                lines.append("- **상태**: ⛔ deprecated (더 이상 설정되지 않음)")
            else:
                lines.append(el)
        return "\n".join(lines)

    # New MCP — generate skeleton
    lines += [
        "- **상태**: ⚠️ 자동 등록됨 (세부 내용 확인 필요)",
        f"- **설정**: {src_label} (`{src_path}`)",
        f"- **명령어**: `{cmd}`",
        "- **기능**: ⚠️ 자동 등록됨 — 내용 입력 필요",
        "",
        "#### 제공 도구",
        "| 도구 | 설명 |",
        "|------|------|",
        "| ⚠️ 자동 감지 불가 | `opencode.json`은 MCP 명령어만 포함 |",
        "",
        "#### 사용 상황",
        "- ⚠️ LLM이 추론하여 채우거나 직접 입력",
        "",
        "---",
    ]
    return "\n".join(lines)


def generate_auto_section(
    mcps: List[Dict], existing_auto: str
) -> Tuple[str, List[str], List[str]]:
    """Build new auto section content.

    Returns (new_auto_text, new_names, removed_names).
    """
    existing = _parse_sections(existing_auto)
    current_names = {m["name"] for m in mcps}
    exist_names = set(existing.keys())

    new_names = sorted(current_names - exist_names)
    removed_names = sorted(exist_names - current_names)

    blocks: List[str] = []
    idx = 1

    # Order: active (stable) → active (new) → deprecated
    stable = [m for m in mcps if m["name"] in exist_names]
    for mcp in stable:
        blocks.append(_section_for(mcp, idx, existing.get(mcp["name"], "")))
        idx += 1

    fresh = [m for m in mcps if m["name"] not in exist_names]
    for mcp in fresh:
        blocks.append(_section_for(mcp, idx, is_new=True))
        idx += 1

    for name in removed_names:
        pseudo_mcp = {"name": name, "source": "unknown", "command": ["—"], "type": "unknown"}
        blocks.append(_section_for(pseudo_mcp, idx, existing[name], is_deprecated=True))
        idx += 1

    return "\n\n".join(blocks) + "\n", new_names, removed_names


def write_mcp_index(path: pathlib.Path, full_content: str, new_auto: str) -> bool:
    """Write updated MCP_INDEX.md."""
    path.parent.mkdir(parents=True, exist_ok=True)

    if not full_content:
        # First creation
        body = f"""# MCP (Model Context Protocol) Reference

> 이 문서는 프로젝트에서 사용 가능한 MCP 서버와 도구를 정리합니다.
> 아래 `MCP-AUTO-DISCOVERED` 섹션은 `scripts/sync_mcp_wiki.py`가 자동 관리합니다.

---

## MCP 설정 위치

- **글로벌 (모든 프로젝트 공용)**: `~/.config/opencode/opencode.json`
- **프로젝트별**: `.opencode/opencode.json`

---

## MCP 목록 (자동 발견)

{AUTO_START}

{new_auto}
{AUTO_END}

---

## 수동 관리 섹션

OpenCode 내장 도구(Built-in)와 같이 `opencode.json`에 등록되지 않은 도구는
아래에 직접 작성하여 관리하십시오.
"""
        path.write_text(body, encoding="utf-8")
        return True

    start = full_content.find(AUTO_START)
    end = full_content.find(AUTO_END)

    if start == -1:
        # Append auto section
        new_content = full_content.rstrip() + f"\n\n---\n\n{AUTO_START}\n{new_auto}\n{AUTO_END}\n"
    else:
        new_content = (
            full_content[: start + len(AUTO_START)]
            + "\n"
            + new_auto
            + full_content[end:]
        )

    path.write_text(new_content, encoding="utf-8")
    return True


def diff_display(new_names: List[str], removed_names: List[str]) -> None:
    """Print human-readable diff."""
    if not new_names and not removed_names:
        print("  [OK] MCP Wiki is up to date — no changes.")
        return
    if new_names:
        print(f"\n  [NEW] New MCPs detected ({len(new_names)}):")
        for n in new_names:
            print(f"    + {n}")
    if removed_names:
        print(f"\n  [DEL] Removed MCPs ({len(removed_names)}):")
        for n in removed_names:
            print(f"    - {n}")


def main() -> None:
    parser = argparse.ArgumentParser(description="MCP Wiki Sync")
    parser.add_argument("--apply", action="store_true", help="Apply changes")
    parser.add_argument("--init", action="store_true", help="Create if missing")
    args = parser.parse_args()

    mcps = discover_mcp_configs()
    full_content, existing_auto = read_mcp_index(WIKI_PATH)

    if args.init and not WIKI_PATH.exists():
        new_auto, _, _ = generate_auto_section(mcps, "")
        write_mcp_index(WIKI_PATH, "", new_auto)
        print(f"  [OK] MCP_INDEX.md created at {WIKI_PATH.relative_to(PROJECT_ROOT)}")
        print(f"  [INFO] {len(mcps)} MCP(s) discovered")
        return

    new_auto, new_names, removed_names = generate_auto_section(mcps, existing_auto)

    if args.apply:
        write_mcp_index(WIKI_PATH, full_content, new_auto)
        print("  [OK] MCP_INDEX.md updated")
        diff_display(new_names, removed_names)
    else:
        diff_display(new_names, removed_names)
        if new_names or removed_names:
            print('\n  [HINT] Run with --apply to update MCP_INDEX.md')


if __name__ == "__main__":
    main()
