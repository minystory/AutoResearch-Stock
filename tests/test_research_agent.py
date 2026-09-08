"""
Tests for src.research.agent — ResearchAgent with mocked LLM.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.research.agent import (
    MAX_ITERATIONS,
    ResearchAgent,
    ResearchLoopExhausted,
    ResearchReport,
)


class FakeTool:
    """A tool that returns a fixed response."""
    name = "test_tool"
    description = "A test tool"

    async def execute(self, **kwargs: str) -> str:
        return f"Result for {kwargs.get('query', '?')}"


def _make_choice(content: str | None = None, tool_calls: list | None = None) -> MagicMock:
    """Build a mock OpenAI choice object."""
    msg = MagicMock()
    msg.content = content
    msg.model_dump.return_value = {}

    tc_objs = []
    if tool_calls:
        for tc in tool_calls:
            tc_obj = MagicMock()
            tc_obj.id = tc.get("id", "call_0")
            func = MagicMock()
            func.name = tc.get("name", "")
            func.arguments = tc.get("args", {})
            tc_obj.function = func
            tc_objs.append(tc_obj)
    msg.tool_calls = tc_objs or None

    choice = MagicMock()
    choice.message = msg
    return choice


def _mock_llm(*responses: list) -> MagicMock:
    """Create mock LLM that returns sequential responses."""
    llm = MagicMock()
    llm.complete = AsyncMock()
    llm.complete.side_effect = responses
    return llm


class TestResearchAgent:

    @pytest.mark.asyncio
    async def test_produces_report_without_tools(self) -> None:
        c = _make_choice(content="# Report\nAll clear.")
        resp = MagicMock()
        resp.choices = [c]
        llm = _mock_llm(resp)
        agent = ResearchAgent(llm=llm, tools=[])
        report = await agent.run("2024-01-01", ["005930"])
        assert isinstance(report, ResearchReport)
        assert "Report" in report.content

    @pytest.mark.asyncio
    async def test_calls_tool_then_produces_report(self) -> None:
        tool = FakeTool()
        r1 = MagicMock()
        r1.choices = [_make_choice(tool_calls=[{"id": "c1", "name": "test_tool", "args": {"query": "005930"}}])]
        r2 = MagicMock()
        r2.choices = [_make_choice(content="# Report\nDone.")]
        llm = _mock_llm(r1, r2)
        agent = ResearchAgent(llm=llm, tools=[tool])
        report = await agent.run("2024-01-01", ["005930"])
        assert report.tool_calls == 1

    @pytest.mark.asyncio
    async def test_exhausts_iterations(self) -> None:
        tool = FakeTool()
        responses = []
        for i in range(MAX_ITERATIONS):
            r = MagicMock()
            r.choices = [_make_choice(tool_calls=[{"id": f"c{i}", "name": "test_tool", "args": {"query": "x"}}])]
            responses.append(r)
        llm = _mock_llm(*responses)
        agent = ResearchAgent(llm=llm, tools=[tool])
        with pytest.raises(ResearchLoopExhausted):
            await agent.run("2024-01-01", ["005930"])

    @pytest.mark.asyncio
    async def test_unknown_tool_continues(self) -> None:
        r1 = MagicMock()
        r1.choices = [_make_choice(tool_calls=[{"id": "c1", "name": "nonexistent", "args": {}}])]
        r2 = MagicMock()
        r2.choices = [_make_choice(content="# Report\nOK.")]
        llm = _mock_llm(r1, r2)
        agent = ResearchAgent(llm=llm, tools=[])
        report = await agent.run("2024-01-01", ["005930"])
        assert "Report" in report.content
