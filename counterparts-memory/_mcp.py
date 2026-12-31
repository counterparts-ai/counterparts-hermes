# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""A small MCP client over stdio: one child process, JSON-RPC, one line per message.

Standard library only, and no Hermes imports, so it can be tested on its own.
Every wait has a timeout. Nothing here raises anything but ``McpError``.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

PROTOCOL_VERSION = "2025-06-18"


class McpError(Exception):
    """The server could not be started, did not answer in time, or answered with an error."""

    def __init__(self, message: str, *, kind: str = "error") -> None:
        super().__init__(message)
        self.kind = kind  # "start" | "timeout" | "dead" | "error"


class _Waiter:
    __slots__ = ("event", "reply")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.reply: Optional[dict] = None


class StdioMcpClient:
    """One MCP server as a child process. Thread-safe: any thread may call it."""

    def __init__(
        self,
        argv: list[str],
        *,
        env: dict[str, str],
        cwd: Optional[str] = None,
        client_name: str = "hermes-agent",
        client_version: str = "0",
        spawn_thread: Optional[Callable[..., threading.Thread]] = None,
    ) -> None:
        self.argv = list(argv)
        self._env = dict(env)
        self._cwd = cwd
        self._client = {"name": client_name, "version": client_version}
        self._spawn_thread = spawn_thread or _plain_thread
        self._proc: Optional[subprocess.Popen] = None
        self._write_lock = threading.Lock()
        self._waiters: dict[int, _Waiter] = {}
        self._waiters_lock = threading.Lock()
        self._next_id = 0
        self._stderr_tail: deque[str] = deque(maxlen=20)
        self.server_info: dict[str, Any] = {}
        self.instructions: str = ""
        self.tools: list[dict[str, Any]] = []

    # -- lifecycle ---------------------------------------------------------------------

    def start(self, timeout: float) -> None:
        """Spawn the server and finish the MCP handshake, or raise ``McpError(kind="start")``."""
        deadline = time.monotonic() + timeout
        try:
            self._proc = subprocess.Popen(
                self.argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self._env,
                cwd=self._cwd,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                # Its own process group: the launcher (npx, sh, bun) is a chain, and
                # closing down has to reach every link of it.
                start_new_session=True,
            )
        except OSError as exc:
            raise McpError(f"could not start {self.argv[0]}: {exc}", kind="start") from exc
        self._spawn_thread(self._read_stdout, name="counterparts-mcp-out").start()
        self._spawn_thread(self._read_stderr, name="counterparts-mcp-err").start()
        try:
            reply = self._request(
                "initialize",
                {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": self._client},
                timeout=max(0.1, deadline - time.monotonic()),
            )
            self.server_info = dict(reply.get("serverInfo") or {})
            self.instructions = str(reply.get("instructions") or "")
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            listed = self._request("tools/list", {}, timeout=max(0.1, deadline - time.monotonic()))
            self.tools = list(listed.get("tools") or [])
        except McpError as exc:
            detail = self.stderr_tail()
            self.close()
            raise McpError(f"{exc}{' | ' + detail if detail else ''}", kind="start") from exc

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def tool_names(self) -> set[str]:
        return {str(t.get("name")) for t in self.tools}

    def stderr_tail(self) -> str:
        return " / ".join(self._stderr_tail)[-600:]

    def close(self, grace: float = 3.0) -> None:
        """Stop the child: close its stdin (it exits on that), then signal the group."""
        proc, self._proc = self._proc, None
        if proc is None:
            return
        self._fail_waiters()
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        if _wait(proc, grace):
            _close_pipes(proc)
            return
        for sig, wait in ((signal.SIGTERM, 2.0), (getattr(signal, "SIGKILL", signal.SIGTERM), 2.0)):
            _signal_group(proc, sig)
            if _wait(proc, wait):
                break
        _close_pipes(proc)

    # -- calls -------------------------------------------------------------------------

    def call_tool(self, name: str, arguments: dict[str, Any], timeout: float) -> dict[str, Any]:
        """``tools/call``. Returns the MCP result (``content``, ``structuredContent``, ``isError``)."""
        return self._request("tools/call", {"name": name, "arguments": arguments}, timeout=timeout)

    def _request(self, method: str, params: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        if not self.alive:
            raise McpError("the Counterparts server is not running", kind="dead")
        waiter = _Waiter()
        with self._waiters_lock:
            self._next_id += 1
            call_id = self._next_id
            self._waiters[call_id] = waiter
        try:
            self._send({"jsonrpc": "2.0", "id": call_id, "method": method, "params": params})
            if not waiter.event.wait(timeout):
                kind = "timeout" if self.alive else "dead"
                raise McpError(f"{method} did not answer within {timeout:.0f}s", kind=kind)
        finally:
            with self._waiters_lock:
                self._waiters.pop(call_id, None)
        reply = waiter.reply
        if reply is None:
            raise McpError("the Counterparts server stopped", kind="dead")
        if "error" in reply:
            err = reply["error"] or {}
            raise McpError(str(err.get("message") or err), kind="error")
        result = reply.get("result")
        return result if isinstance(result, dict) else {}

    def _send(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise McpError("the Counterparts server is not running", kind="dead")
        line = json.dumps(message, ensure_ascii=False) + "\n"
        try:
            with self._write_lock:
                proc.stdin.write(line)
                proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise McpError(f"the Counterparts server stopped: {exc}", kind="dead") from exc

    # -- reader threads ----------------------------------------------------------------

    def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(message, dict) or "id" not in message or "method" in message:
                    continue  # a notification or a server-side request: nothing here needs them
                with self._waiters_lock:
                    waiter = self._waiters.get(message["id"])
                if waiter is not None:
                    waiter.reply = message
                    waiter.event.set()
        except (OSError, ValueError):
            pass
        finally:
            self._fail_waiters()

    def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                line = line.strip()
                if line:
                    self._stderr_tail.append(line[:300])
        except (OSError, ValueError):
            pass

    def _fail_waiters(self) -> None:
        with self._waiters_lock:
            waiters = list(self._waiters.values())
        for waiter in waiters:
            waiter.event.set()


def _plain_thread(target: Callable[..., Any], *, name: str) -> threading.Thread:
    return threading.Thread(target=target, name=name, daemon=True)


def _wait(proc: subprocess.Popen, seconds: float) -> bool:
    try:
        proc.wait(timeout=seconds)
        return True
    except subprocess.TimeoutExpired:
        return False


def _signal_group(proc: subprocess.Popen, sig: int) -> None:
    try:
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, sig)
        else:  # Windows
            proc.terminate() if sig == signal.SIGTERM else proc.kill()
    except (OSError, ProcessLookupError):
        pass


def _close_pipes(proc: subprocess.Popen) -> None:
    for pipe in (proc.stdout, proc.stderr):
        try:
            if pipe:
                pipe.close()
        except OSError:
            pass
