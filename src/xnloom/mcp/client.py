"""Tools from MCP servers: local programs xnloom starts, or remote addresses.

Every server has its own task on one background loop, which opens the connection, keeps it and closes it. A server that
fails is shown with its error and tried again when its tools are next asked for; it never stops the others.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import threading
from concurrent.futures import Future

from xnloom.config import McpConfig, get_secret
from xnloom.permissions import policy
from xnloom.tools.registry import Tool

CONNECT_SECONDS, CALL_SECONDS = 30, 600


class _Server:
    def __init__(self, config: McpConfig):
        self.config, self.status, self.error = config, "connecting", None
        self.tools, self.session, self.stop = [], None, asyncio.Event()
        self.ready = asyncio.Event()

    async def live(self) -> None:
        try:
            from mcp import ClientSession, StdioServerParameters
            if self.config.url:
                from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
                token = get_secret(f"mcp:{self.config.name}")
                http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"} if token else {})
                transport = streamable_http_client(self.config.url, http_client=http)
            else:
                from mcp.client.stdio import stdio_client
                command, *arguments = self.config.command
                # The server gets a plain environment plus the one secret the user stored for it, never all of them.
                env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "USER", "SHELL", "TERM", "TMPDIR") if k in os.environ}
                if token := get_secret(f"mcp:{self.config.name}"):
                    env["MCP_TOKEN"] = token
                transport = stdio_client(StdioServerParameters(command=command, args=arguments, env=env))
            async with transport as streams, ClientSession(streams[0], streams[1]) as session:
                async with asyncio.timeout(CONNECT_SECONDS):
                    await session.initialize()
                    self.tools = (await session.list_tools()).tools
                self.session, self.status = session, "connected"
                self.ready.set()
                await self.stop.wait()
            self.status = "stopped"
        except asyncio.CancelledError:
            raise
        except ImportError:
            self.status, self.error = "failed", "MCP support is not installed (pip install 'xnloom[mcp]')"
        except BaseException as exc:  # noqa: BLE001 - the library raises groups; any of them is this server's failure
            while isinstance(exc, BaseExceptionGroup):
                exc = exc.exceptions[0]
            self.status, self.error = "failed", f"{type(exc).__name__}: {exc}"[:300]
        finally:
            self.session = None
            self.ready.set()


class McpTools:
    def __init__(self):
        self._servers: dict[str, _Server] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def _do(self, work, timeout: float):
        return asyncio.run_coroutine_threadsafe(work, self._loop).result(timeout)

    def use(self, configs: list[McpConfig]) -> None:
        """Start what is new or failed, stop what is gone or changed."""
        wanted = {c.name: c for c in configs if c.enabled}

        async def apply():
            for name, server in list(self._servers.items()):
                if wanted.get(name) != server.config or server.status == "failed":
                    server.stop.set()
                    del self._servers[name]
            for name, config in wanted.items():
                if name not in self._servers:
                    server = self._servers[name] = _Server(config)
                    server.task = asyncio.create_task(server.live())
            await asyncio.gather(*(s.ready.wait() for s in self._servers.values()))

        with self._lock:
            # Most local sessions never use MCP. Start its worker only on the first enabled server.
            if self._loop is None:
                if not wanted:
                    return
                loop = asyncio.new_event_loop()
                threading.Thread(target=loop.run_forever, daemon=True, name="mcp").start()
                self._loop = loop
            self._do(apply(), CONNECT_SECONDS + 10)

    def status(self) -> list[dict]:
        return [{"name": s.config.name, "status": s.status, "error": s.error, "tools": [t.name for t in s.tools],
                 "where": "remote" if s.config.url else "local"} for s in self._servers.values()]

    def tools(self) -> list[Tool]:
        found = []
        for server in self._servers.values():
            if server.status != "connected":
                continue
            for tool in server.tools:
                name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{server.config.name}__{tool.name}")[:64]
                schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None)
                found.append(Tool(name, (tool.description or tool.name)[:2000], schema or {"type": "object", "properties": {}},
                                  self._runner(server, tool.name), policy.EXTERNAL, lambda a, d=f"{server.config.name}/{tool.name}": d,
                                  source=f"mcp:{server.config.name}"))
        return found

    def _runner(self, server: _Server, name: str):
        def run(context, **arguments):
            if server.session is None:
                return {"error": f"the MCP server {server.config.name} is not connected"}
            future: Future = asyncio.run_coroutine_threadsafe(server.session.call_tool(name, arguments), self._loop)
            for _ in range(CALL_SECONDS * 5):
                try:
                    return _plain(future.result(0.2))
                except TimeoutError:
                    if future.done():
                        return {"error": "the MCP server did not answer in time"}
                    if context.cancelled():
                        break
            future.cancel()
            return {"error": "stopped before the MCP server answered"}
        return run

    def close(self) -> None:
        self.use([])
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)


def _plain(result) -> dict:
    data = result.model_dump(mode="json", by_alias=True)
    parts = []
    for item in data.get("content") or []:
        if item.get("type") == "text":
            parts.append(item["text"])
        elif item.get("type") == "resource" and (item.get("resource") or {}).get("text"):
            parts.append(item["resource"]["text"])
        else:
            parts.append(f"[{item.get('type')} content]")
    text = "\n".join(parts) or json.dumps(data.get("structuredContent") or {}, ensure_ascii=False)
    return {"error": text or "the tool failed"} if data.get("isError") else {"output": text}
