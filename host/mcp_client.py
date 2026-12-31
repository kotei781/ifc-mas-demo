"""MCP Host: mở kết nối stdio tới 3 MCP Server, định tuyến tool-call từ các Agent và ghi log từng bước."""
from __future__ import annotations

import json
import os
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, Optional

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from core.state import PipelineState


def _short(args: dict, n: int = 110) -> str:
    s = ", ".join(f"{k}={(str(v)[:40] + '…') if len(str(v)) > 40 else v}" for k, v in args.items())
    return s if len(s) <= n else s[:n] + "…"


class McpHub:
    def __init__(self, base_dir: Path, state: Optional[PipelineState] = None) -> None:
        self.base, self.state = base_dir, state
        self.cfg = json.loads((base_dir / "config" / "mcp_servers_config.json").read_text(encoding="utf-8"))["mcpServers"]
        self.tools: dict[str, tuple[str, ClientSession]] = {}
        self.stack = AsyncExitStack()

    def _set(self, server: str, status: str) -> None:
        if self.state:
            self.state.mcp[server] = status

    async def __aenter__(self) -> "McpHub":
        await self.stack.__aenter__()
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "IFC_BASE_DIR": str(self.base)}
        try:
            for name, spec in self.cfg.items():
                cmd = sys.executable if spec["command"] in ("python", "python3") else spec["command"]
                args = [str(self.base / a) if a.endswith(".py") else a for a in spec.get("args", [])]
                params = StdioServerParameters(command=cmd, args=args, env=env, cwd=str(self.base))
                read, write = await self.stack.enter_async_context(stdio_client(params))
                sess = await self.stack.enter_async_context(ClientSession(read, write))
                await sess.initialize()
                for t in (await sess.list_tools()).tools:
                    self.tools[t.name] = (name, sess)
                self._set(name, "connected")
                if self.state:
                    self.state.log("HOST", "INFO", "mcp", f"Kết nối MCP server '{name}': "
                                   f"{', '.join(t for t, (s, _) in self.tools.items() if s == name)}")
        except BaseException:
            await self.__aexit__(None, None, None)
            raise
        return self

    async def __aexit__(self, *exc: Any) -> None:
        try:
            await self.stack.aclose()
        finally:
            for n in self.cfg:
                self._set(n, "idle")

    async def call(self, agent: str, tool: str, args: dict) -> Any:
        if tool not in self.tools:
            raise KeyError(f"Không có MCP tool '{tool}'")
        server, sess = self.tools[tool]
        self._set(server, "active")
        t0 = time.time()
        try:
            res = await sess.call_tool(tool, args)
        finally:
            self._set(server, "connected")
        text = "".join(getattr(c, "text", "") for c in res.content)
        ms = int((time.time() - t0) * 1000)
        if self.state:
            self.state.log(agent, "ERROR" if res.isError else "INFO", "mcp_tool",
                           f"{agent} → {server}.{tool}({_short(args)}) · {ms}ms · {len(text):,}B",
                           {"server": server, "tool": tool, "ms": ms})
        if res.isError:
            raise RuntimeError(f"MCP tool {server}.{tool} lỗi: {text[:600]}")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
