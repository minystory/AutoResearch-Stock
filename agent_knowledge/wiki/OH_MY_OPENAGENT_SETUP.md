# oh-my-openagent Plugin Setup

> The multi-agent orchestration plugin powering this session (Sisyphus + 10 specialists).
> Registered in global `~/.config/opencode/opencode.json` as `"plugin": ["oh-my-openagent"]`.

---

## What it does

`oh-my-openagent` provides **11 specialized agents** for different tasks. The primary agent (this session) is **Sisyphus** — a powerful orchestrator that can delegate to the specialists below.

## Agent Roster (11 agents)

| Agent | Role | Model (default) |
|-------|------|------------------|
| **sisyphus** | Primary orchestrator (this session) | `opencode-go/minimax-m3` |
| **sisyphus-junior** | Junior orchestrator for simple tasks | `opencode-go/deepseek-v4-flash` |
| **oracle** | Architecture / debugging / deep reasoning (5-step fallback) | `opencode-go/qwen3.7-max` |
| **prometheus** | Plan-mode architect (read-only, proposes plans) | `opencode-go/glm-5.2` |
| **metis** | Pre-planning consultant (analyzes hidden intentions) | `opencode-go/kimi-k2.7-code` |
| **momus** | Plan reviewer (validates Prometheus's plans) | `opencode-go/qwen3.7-plus` |
| **atlas** | Todo-list architect (decomposes plans) | `opencode-go/kimi-k2.7-code` |
| **explore** | Codebase exploration (read-only, fast grep/glob) | `opencode-go/deepseek-v4-flash` |
| **librarian** | Multi-repo research (GitNexus, Context7, web) | `opencode-go/deepseek-v4-flash` |
| **terminal-executor** | Bash command execution | `opencode-go/deepseek-v4-flash` |
| **multimodal-looker** | Image/PDF/media analysis | `opencode-go/kimi-k2.6` |

Each agent has a **fallback chain** (1–5 models) for resilience.

## Configuration Hierarchy

```
Global (~/.config/opencode/oh-my-openagent.json)     ← shared across all projects
    ↓ override
Project (.opencode/oh-my-openagent.json)              ← this project only, committed to git
```

Both files exist. Project file **matches global by default** (all 11 agents, same models). To customize for this project, edit `.opencode/oh-my-openagent.json` — the project file takes precedence.

## When to customize the project config

- Want a specific agent to use a different model for this codebase
- Want to add project-specific fallbacks
- Want to document team-wide agent preferences in git

**To customize**, edit `.opencode/oh-my-openagent.json` and add an `agents.<name>.model` override. Example:

```json
{
  "agents": {
    "sisyphus": {
      "model": "anthropic/claude-3.5-sonnet"  // override for this project
    }
  }
}
```

## Related files

| File | Purpose |
|------|---------|
| `C:\Users\jismm\.config\opencode\opencode.json` | Global plugin registration |
| `C:\Users\jismm\.config\opencode\oh-my-openagent.json` | Global agent config (11 agents) |
| `D:\Agent Project\AutoResearchStock\.opencode\opencode.json` | Project MCP config (4 MCPs) |
| `D:\Agent Project\AutoResearchStock\.opencode\oh-my-openagent.json` | **Project agent config (11 agents, matches global)** |
| `agent_knowledge/wiki/mcp/MCP_INDEX.md` | MCP server documentation |

## Status

| Date | State | Verified |
|------|-------|----------|
| 2026-07-17 | Plugin registered globally, project config created, JSON valid, 11 agents | ✅ |

## References

- Plugin source: installed via npm (`oh-my-openagent`)
- Configuration schema: see `C:\Users\jismm\.config\opencode\oh-my-openagent.json` for full options
- This session is using the `sisyphus` agent (the primary orchestrator)
