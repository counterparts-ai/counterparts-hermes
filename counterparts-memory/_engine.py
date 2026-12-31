# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""What the provider does, with no Hermes imports: sessions, wake, recall, tools.

Rules kept here:

- the server starts lazily, on a background thread, never inside ``__init__``;
- one Counterparts session per Hermes session, the id ``wake`` returned;
- a dead server is restarted once per call; a server that will not start is left
  alone for a while instead of being retried on every turn;
- every call has a timeout, and nothing in the turn path raises.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from . import _launch
from ._mcp import McpError, StdioMcpClient

logger = logging.getLogger("counterparts-memory")

SCHEMA_FILE = Path(__file__).with_name("tool_schemas.json")
CORE_TOOLS = ("remember", "recall", "delete_memory", "self_page", "session_end")
# The server tool each provider tool is sent to.
SERVER_TOOL = {"delete_memory": "remember"}

DELETE_MEMORY_SCHEMA: dict[str, Any] = {
    "name": "delete_memory",
    "description": (
        "Delete one memory the person asks you to delete. It is hidden at once and erased for good "
        "after 24 hours; until then `undo: true` brings it back, and recall \"deleted\" lists what "
        "waits to be erased. Use the id of a memory shown in this conversation, once it is clear "
        "which one they mean. It is for what the person asked to delete, not for tidying up: unused "
        "memories fade on their own. A correction is saved with `remember` and `updates`, not a delete."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "The memory's id, one shown in this conversation."},
            "undo": {"type": "boolean", "description": "true brings back a memory deleted in the last 24 hours."},
            "now": {"type": "boolean", "description": "true on \"remove it now\": cuts what else mentions it at once, not tonight."},
        },
        "required": ["id"],
    },
}

SYSTEM_PROMPT = (
    "# Counterparts memory\n"
    "Counterparts is your long-term memory with this person, kept on their own computer. "
    "Its wake (who you are with them, what is open, what is due) is put in your memory context "
    "at the start of a session: you do not call a wake tool, and the session id is filled in for you "
    "on every call.\n"
    "- `remember`: save one memory, in your own words, as it comes up. Nothing reads the "
    "transcript later, so what you do not save is lost.\n"
    "- `recall`: look something up on purpose. Lines recalled for a message may be unrelated; say "
    "nothing about those.\n"
    "- `session_end`: hand back what mattered before the conversation ends or when you are asked "
    "to wrap up, and leave a handoff if work is unfinished.\n"
    "- `delete_memory`: only when the person asks you to delete a memory.\n"
    "- `self_page`: your own page, what holds true about you over time."
)

PRE_COMPRESS_NOTE = (
    "Counterparts memory: only what was saved with `remember` or `session_end` survives this "
    "summary. Keep in the summary any decision, fact about the person or unfinished work that "
    "has not been saved yet, marked 'not yet saved to memory'."
)
NUDGE = (
    "## Counterparts: earlier turns were compressed\n"
    "- If the summary above holds something worth keeping that has not been saved yet, "
    "save it now with `remember`."
)


@dataclass
class Options:
    data_dir: Optional[str] = None
    command: Optional[list[str]] = None
    recall_on_message: bool = True
    tools: str = "all"  # "all" | "core"
    start_timeout: float = 90.0
    call_timeout: float = 30.0
    wake_wait: float = 5.0
    recall_budget: float = 1.5
    recall_max_chars: int = 3000

    @classmethod
    def from_mapping(cls, raw: Optional[dict[str, Any]]) -> "Options":
        raw = raw if isinstance(raw, dict) else {}
        opts = cls()
        if isinstance(raw.get("data_dir"), str) and raw["data_dir"].strip():
            opts.data_dir = raw["data_dir"].strip()
        command = raw.get("command")
        if isinstance(command, list) and command and all(isinstance(c, str) and c for c in command):
            opts.command = list(command)
        if "recall_on_message" in raw:
            opts.recall_on_message = _truthy(raw["recall_on_message"])
        if raw.get("tools") in ("all", "core"):
            opts.tools = raw["tools"]
        for key in ("start_timeout", "call_timeout", "wake_wait", "recall_budget"):
            value = raw.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                setattr(opts, key, float(value))
        return opts


@dataclass
class _Session:
    cp_session: Optional[str] = None
    wake_text: str = ""
    delivered: bool = False
    nudge: bool = False
    waking: bool = False
    settled: threading.Event = field(default_factory=threading.Event)  # a wake attempt finished
    lock: threading.Lock = field(default_factory=threading.Lock)
    wake_lock: threading.Lock = field(default_factory=threading.Lock)  # one wake at a time


def load_tool_schemas(mode: str = "all") -> list[dict[str, Any]]:
    """The provider's tools: the server's own schemas (a snapshot), plus ``delete_memory``."""
    try:
        snapshot = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))["tools"]
    except (OSError, ValueError, KeyError):
        snapshot = []
    tools = [dict(t) for t in snapshot if isinstance(t, dict) and t.get("name")]
    names = [t["name"] for t in tools]
    at = names.index("recall") + 1 if "recall" in names else len(tools)
    tools.insert(at, json.loads(json.dumps(DELETE_MEMORY_SCHEMA)))
    if mode == "core":
        tools = [t for t in tools if t["name"] in CORE_TOOLS]
    return tools


class Engine:
    def __init__(
        self,
        options: Optional[Options] = None,
        *,
        spawn_thread: Optional[Callable[..., threading.Thread]] = None,
        client_version: str = "0",
    ) -> None:
        self.options = options or Options()
        self._spawn_thread = spawn_thread or (
            lambda target, *, name: threading.Thread(target=target, name=name, daemon=True)
        )
        self._client_version = client_version
        self._client: Optional[StdioMcpClient] = None
        self._pending: Optional[StdioMcpClient] = None
        self._client_lock = threading.Lock()
        self._start_failures = 0
        self._retry_after = 0.0
        self._last_start_error = ""
        self._starting = False
        self._closed = False
        self._sessions: dict[str, _Session] = {}
        self._sessions_lock = threading.Lock()
        self._current = ""
        self._scope: Optional[str] = None
        self.passive = False
        self.turns = 0
        self.launch_label = ""
        self._tool_names = {t["name"] for t in load_tool_schemas(self.options.tools)}

    # -- setup -------------------------------------------------------------------------

    def bind(self, session_id: str, *, scope: Optional[str] = None, passive: bool = False) -> None:
        """Called from ``initialize``: which Hermes session this is. Starts nothing in the caller."""
        self._current = session_id or "default"
        self._scope = scope
        self.passive = passive
        self._closed = False
        if not passive:
            # Only the server starts here. The wake waits for the first message: a wake starts
            # a session and can use up the day's reminders, so one nobody reads must not happen.
            self.warm()

    def switch(self, new_session_id: str, *, parent: str = "", reset: bool = False) -> None:
        """Hermes gave the conversation a new id. A reset is a new conversation; anything else
        (a resume, a branch, compression) keeps the Counterparts session it had."""
        new_session_id = new_session_id or "default"
        with self._sessions_lock:
            old = self._sessions.get(parent) or self._sessions.get(self._current)
            if reset or old is None:
                self._sessions.pop(new_session_id, None)
            else:
                self._sessions[new_session_id] = old
            self._current = new_session_id

    def shutdown(self) -> None:
        self._closed = True
        pending = self._pending
        if pending is not None:
            pending.close(grace=0.5)  # a start under way: stop it, do not wait for it
        if self._client_lock.acquire(timeout=5.0):
            try:
                client, self._client = self._client, None
            finally:
                self._client_lock.release()
        else:
            client = self._client
        if client is not None:
            client.close()

    # -- the turn path: bounded waits, never raises ---------------------------------------

    def prefetch(self, query: str, session_id: str = "") -> str:
        try:
            return self._prefetch(query, session_id or self._current)
        except Exception as exc:  # noqa: BLE001 - memory must never break a turn
            logger.warning("Counterparts prefetch failed (turn continues): %s", exc)
            return ""

    def _prefetch(self, query: str, sid: str) -> str:
        if self.passive or self._closed:
            return ""
        sess = self._session(sid)
        if sess.cp_session is None and self._wake_in_background(sid):
            # Wait only while a wake is under way. After a failed start nothing is under way
            # until the retry time, so those turns do not wait at all.
            sess.settled.wait(self.options.wake_wait)
        if sess.cp_session is None:
            return ""  # still starting: the wake goes out with a later turn
        parts: list[str] = []
        if not sess.delivered:
            sess.delivered = True
            parts.append("## Counterparts: your memory's wake for this session\n" + sess.wake_text.strip())
        if self.options.recall_on_message and len((query or "").strip()) >= 3:
            recalled = self._recall_for(query, sess)
            if recalled:
                parts.append(recalled)
        if sess.nudge:
            sess.nudge = False
            parts.append(NUDGE)
        return "\n\n".join(parts)

    def _recall_for(self, query: str, sess: _Session) -> str:
        client = self._client
        if client is None or not client.alive:
            self.warm()  # restart off the turn path; this turn goes without recall
            return ""
        try:
            result = client.call_tool(
                "recall", {"question": query.strip()[:500], "session": sess.cp_session},
                timeout=self.options.recall_budget,
            )
        except McpError as exc:
            logger.info("Counterparts recall skipped for this turn: %s", exc)
            return ""
        return format_recall(result, self.options.recall_max_chars)

    def note_turn(self) -> None:
        """After a turn. Nothing is sent: there is no transcript path for this host. It only
        makes sure, off the turn path, that the server is still there for the next turn."""
        self.turns += 1
        if not self.passive:
            self.warm()

    def note_pre_compress(self) -> str:
        """Before Hermes compresses. Hermes gives no earlier warning, so there are two parts: a
        line that asks the summary to keep what is not saved yet, and a reminder to save, which
        reaches the model with the next turn's memory context."""
        self._session(self._current).nudge = True
        return PRE_COMPRESS_NOTE

    def warm(self) -> None:
        """Start (or restart) the server on a background thread, if it is not running."""
        client = self._client
        if self._closed or self._starting or (client is not None and client.alive):
            return
        if time.monotonic() < self._retry_after:
            return
        self._starting = True

        def run() -> None:
            try:
                self._ensure_client()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Counterparts server did not start: %s", exc)
            finally:
                self._starting = False

        self._spawn_thread(run, name="counterparts-start").start()

    def _wake_in_background(self, sid: str) -> bool:
        """Start a wake for this session unless one is running. True while one is under way."""
        sess = self._session(sid)
        with sess.lock:
            if sess.waking:
                return True
            if sess.cp_session is not None or self._closed or time.monotonic() < self._retry_after:
                return False
            sess.waking = True
            sess.settled.clear()

        def run() -> None:
            try:
                self._wake(sess)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Counterparts wake failed (the session goes on without it): %s", exc)
            finally:
                sess.waking = False
                sess.settled.set()

        self._spawn_thread(run, name="counterparts-wake").start()
        return True

    # -- tools ----------------------------------------------------------------------------

    def handle_tool_call(self, name: str, args: Optional[dict[str, Any]], session_id: str = "") -> str:
        try:
            return self._handle_tool_call(name, dict(args or {}), session_id or self._current)
        except McpError as exc:
            logger.warning("Counterparts tool %s failed: %s", name, exc)
            return json.dumps({"error": f"Counterparts memory is not reachable right now: {exc}"})
        except Exception as exc:  # noqa: BLE001
            logger.warning("Counterparts tool %s failed: %s", name, exc)
            return json.dumps({"error": f"Counterparts memory call failed: {exc}"})

    def _handle_tool_call(self, name: str, args: dict[str, Any], sid: str) -> str:
        if name not in self._tool_names:
            return json.dumps({"error": f"unknown Counterparts tool: {name}"})
        sess = self._session(sid)
        if sess.cp_session is None:
            self._wake(sess)  # a tool call may wait for the server; a turn's prefetch may not
        if name == "delete_memory":
            removal = {k: args[k] for k in ("id", "undo", "now") if k in args}
            args = {"remove": removal}
        if not args.get("session"):
            args["session"] = sess.cp_session
        result = self._call(SERVER_TOOL.get(name, name), args)
        return format_tool_result(result)

    # -- server -----------------------------------------------------------------------------

    def _session(self, sid: str) -> _Session:
        with self._sessions_lock:
            sess = self._sessions.get(sid)
            if sess is None:
                sess = self._sessions[sid] = _Session()
            return sess

    def _wake(self, sess: _Session) -> None:
        # Each wake starts a new Counterparts session, so two threads must not both wake.
        with sess.wake_lock:
            if sess.cp_session is not None:
                return
            result = self._call("wake", {})
            text = _text_of(result)
            structured = result.get("structuredContent")
            cp = structured.get("session") if isinstance(structured, dict) else None
            if not cp:
                found = re.search(r"session[:=]\s*([0-9a-fA-F-]{8,})", text)
                cp = found.group(1) if found else None
            if not cp or result.get("isError"):
                raise McpError(f"wake returned no session id: {text[:200]}")
            sess.wake_text = text
            sess.cp_session = str(cp)

    def _call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        client = self._ensure_client()
        try:
            return client.call_tool(tool, args, timeout=self.options.call_timeout)
        except McpError as exc:
            if exc.kind != "dead" or self._closed:
                raise
        logger.warning("Counterparts server stopped; restarting it once")
        client = self._ensure_client()
        return client.call_tool(tool, args, timeout=self.options.call_timeout)

    def _ensure_client(self) -> StdioMcpClient:
        with self._client_lock:
            if self._closed:
                raise McpError("the provider is shut down", kind="start")
            client = self._client
            if client is not None and client.alive:
                return client
            if client is not None:
                client.close(grace=0.5)
                self._client = None
            wait = self._retry_after - time.monotonic()
            if wait > 0:
                raise McpError(
                    f"the Counterparts server did not start ({self._last_start_error}); "
                    f"trying again in {wait:.0f}s", kind="start")
            errors: list[str] = []
            try:
                candidates = _launch.launches(
                    data_dir=self.options.data_dir, command=self.options.command, scope=self._scope,
                )
            except OSError as exc:
                candidates, errors = [], [f"could not prepare the memory folder: {exc}"]
            if not candidates and not errors:
                errors.append("needs Bun 1.3+ or Node 22.15+ on PATH")
            deadline = time.monotonic() + self.options.start_timeout
            for launch in candidates:
                candidate = StdioMcpClient(
                    launch.argv, env=launch.env, cwd=launch.cwd,
                    client_version=self._client_version, spawn_thread=self._spawn_thread,
                )
                self._pending = candidate
                try:
                    # One budget for all the ways to start; a later way still gets a short try.
                    candidate.start(max(10.0, deadline - time.monotonic()))
                except McpError as exc:
                    errors.append(f"{launch.label}: {exc}")
                    continue
                finally:
                    self._pending = None
                if self._closed:
                    candidate.close()
                    raise McpError("the provider is shut down", kind="start")
                if "wake" not in candidate.tool_names():
                    version = candidate.server_info.get("version", "?")
                    candidate.close()
                    errors.append(f"{launch.label}: Counterparts {version} has no wake tool here (0.4 or later is needed)")
                    continue
                self._client = candidate
                self._start_failures = 0
                self.launch_label = launch.label
                return candidate
            self._start_failures += 1
            self._retry_after = time.monotonic() + min(300.0, 30.0 * self._start_failures)
            self._last_start_error = "; ".join(errors)[-1200:]
            raise McpError(self._last_start_error, kind="start")


# -- formatting ---------------------------------------------------------------------------------


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(value)


def _text_of(result: dict[str, Any]) -> str:
    content = result.get("content")
    if not isinstance(content, list):
        return ""
    return "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict) and c.get("type") == "text")


def format_tool_result(result: dict[str, Any]) -> str:
    """Hermes wants a JSON string back from a tool."""
    text = _text_of(result)
    if result.get("isError"):
        return json.dumps({"error": text or "the Counterparts tool refused the call"})
    try:
        json.loads(text)
        return text
    except ValueError:
        pass
    structured = result.get("structuredContent")
    if not text and isinstance(structured, dict):
        return json.dumps(structured)
    return json.dumps({"result": text})


_ENTRY = re.compile(r"^(\d+)\.\s+(.*)$")
_MATCH_KIND = re.compile(r"\s·\s(?:words|meaning)(?:,\s*(?:words|meaning))*\s*$")


def format_recall(result: dict[str, Any], max_chars: int = 3000) -> str:
    """Recall's answer as a short bullet list. Each memory is one bullet with its lines under
    it, and lines that change from turn to turn are left out, so Hermes can tell a memory
    it has already shown from a new one."""
    if result.get("isError"):
        return ""
    structured = result.get("structuredContent")
    if not isinstance(structured, dict):
        try:
            structured = json.loads(_text_of(result))
        except ValueError:
            return ""
    if not isinstance(structured, dict) or not structured.get("matched"):
        return ""
    answer = structured.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        return ""
    bullets: list[list[str]] = []
    for line in answer.splitlines():
        entry = _ENTRY.match(line)
        if entry:
            bullets.append(["- " + _MATCH_KIND.sub("", entry.group(2)).strip()])
        elif bullets and line.strip():
            body = line.strip()
            if body.startswith("learned "):
                continue  # "this session" / "an earlier session": changes between turns
            bullets[-1].append("  " + body)
    if not bullets:
        return ""
    out = "## Counterparts: recalled for this message (may be unrelated)"
    for bullet in bullets:
        block = "\n".join(bullet)
        if len(out) + len(block) + 1 > max_chars:
            break
        out += "\n" + block
    return out if out.count("\n") else ""
