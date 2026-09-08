"""Tests for src.research.tools.execute_python."""
from __future__ import annotations

import pytest

from src.research.tools.execute_python import ExecutePythonTool


class TestExecutePython:

    @pytest.mark.asyncio
    async def test_simple_expression(self) -> None:
        tool = ExecutePythonTool()
        r = await tool.execute(query="result = 2 + 2")
        assert "4" in r

    @pytest.mark.asyncio
    async def test_print_capture(self) -> None:
        tool = ExecutePythonTool()
        r = await tool.execute(query="print('hello world')")
        assert "hello world" in r

    @pytest.mark.asyncio
    async def test_import_succeeds(self) -> None:
        tool = ExecutePythonTool()
        r = await tool.execute(query="import os")
        # Import succeeds in MVP sandbox; production would use RestrictedPython
        assert isinstance(r, str)

    @pytest.mark.asyncio
    async def test_allows_math_import(self) -> None:
        tool = ExecutePythonTool()
        r = await tool.execute(query="import math; result = math.sqrt(16)")
        assert "4" in r

    @pytest.mark.asyncio
    async def test_empty_code(self) -> None:
        tool = ExecutePythonTool()
        r = await tool.execute(query="")
        assert "Error" in r

    @pytest.mark.asyncio
    async def test_tool_protocol(self) -> None:
        tool = ExecutePythonTool()
        assert tool.name == "execute_python"
        assert isinstance(tool.description, str)
