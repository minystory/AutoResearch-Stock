"""
AutoResearchStock — Karpathy-style single research agent.

Implements a synchronous think→act→observe loop where a single LLM
iterates up to 8 times, calling tools to gather data and producing
a final Markdown research report.

Key guardrails (non-negotiable):
  - LLM NEVER calculates scores — it only assigns labels.
  - LLM NEVER places orders — rule engine handles all trading decisions.
  - All tool outputs are deterministic; LLM only interprets.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

logger = logging.getLogger("autoresearchstock.research")

MAX_ITERATIONS = 8

SYSTEM_PROMPT = """\
You are a Korean stock research analyst following Andrej Karpathy's
autoresearch methodology. Your job is to gather data and produce a
structured research report.

RULES (violating any of these is a critical failure):
1. NEVER calculate a BUY/SELL score. Only assign labels.
2. NEVER suggest specific prices or quantities.
3. NEVER modify backtest results — only cite them.
4. ALWAYS cite the tool that produced each data point.
5. When you have enough data, produce a final Markdown report.

LABEL SCHEME:
- 호재 (positive) — favorable news, strong fundamentals, improving momentum
- 악재 (negative) — unfavorable news, deteriorating fundamentals, weakening momentum
- 중립 (neutral)  — no clear signal

OUTPUT FORMAT:
After gathering sufficient data, produce a Markdown report with sections:
# Research Report — {date}
## Universe Summary
## Top Findings
## Risk Factors
## Recommendation Summary
"""


class ResearchLoopExhausted(RuntimeError):
    """Raised when the agent exceeds MAX_ITERATIONS without producing a report."""


class Tool(Protocol):
    """Protocol for agent-callable tools."""

    name: str
    description: str

    async def execute(self, **kwargs: str) -> str: ...


class LLMClient(Protocol):
    """Async LLM client with a chat-completions method."""

    async def complete(self, **kwargs: Any) -> Any: ...


@dataclass
class ResearchReport:
    """Final output of a research run."""

    date: str
    content: str  # Markdown report
    tool_calls: int = 0
    model: str = ""


@dataclass
class ResearchAgent:
    """Single-LLM research agent with think→act→observe loop.

    Usage:
        agent = ResearchAgent(llm_client, tools=[news_tool, fund_tool])
        report = await agent.run(date="2024-06-15", universe=["005930", "000660"])
    """

    llm: LLMClient
    tools: list[Tool] = field(default_factory=list)
    model: str = "gpt-4o"

    async def run(self, date: str, universe: list[str]) -> ResearchReport:
        """Execute the research loop and return a report.

        Args:
            date: Research date string (YYYY-MM-DD).
            universe: List of stock codes to research.

        Returns:
            ResearchReport with Markdown content.
        """
        user_prompt = _build_user_prompt(date, universe)
        messages: list[dict[str, object]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        tool_schemas = [_tool_schema(t) for t in self.tools]
        tool_map = {t.name: t for t in self.tools}
        tool_calls = 0

        for _ in range(MAX_ITERATIONS):
            response = await self.llm.complete(
                messages=messages,
                model=self.model,
                tools=tool_schemas if tool_schemas else None,
            )

            choice = response.choices[0]
            msg = choice.message

            if msg.tool_calls:
                messages.append(msg.model_dump())
                for tc in msg.tool_calls:
                    tool = tool_map.get(tc.function.name)
                    if tool is None:
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": f"Tool {tc.function.name} not found.",
                        })
                        continue

                    result = await tool.execute(**tc.function.arguments)
                    tool_calls += 1
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result,
                    })
                continue

            content = msg.content or ""
            return ResearchReport(
                date=date,
                content=content.strip(),
                tool_calls=tool_calls,
                model=self.model,
            )

        raise ResearchLoopExhausted(
            f"Agent did not produce a report within {MAX_ITERATIONS} iterations."
        )


def _tool_schema(tool: Tool) -> dict[str, object]:
    """Convert a Tool to OpenAI function-calling schema."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query or parameters"}
                },
                "required": ["query"],
            },
        },
    }


def _build_user_prompt(date: str, universe: list[str]) -> str:
    codes = ", ".join(universe[:20])
    return (
        f"Research date: {date}\n"
        f"Universe ({len(universe)} stocks): {codes}\n\n"
        "1. Use the available tools to gather data on these stocks.\n"
        "2. Assign 호재/악재/중립 labels based on your findings.\n"
        "3. Produce a final Markdown report when you have enough data."
    )
