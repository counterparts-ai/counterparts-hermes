# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""Counterparts as a Hermes memory provider.

It starts the local Counterparts server (the npm package ``counterparts``) as a child
process and calls its tools over MCP on stdio. No keys, no sign-in. The memory stays
on this computer, in ``~/.counterparts`` unless the provider's ``data_dir`` names
another folder. The work is in ``_engine.py``; this file is the Hermes side of it.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

from hermes_sdk import Plugin
from hermes_sdk.memory import MemoryProvider, spawn_context_thread

from . import _launch
from ._engine import SYSTEM_PROMPT, Engine, Options, static_tool_schemas

logger = logging.getLogger("counterparts-memory")

NAME = "counterparts-memory"
VERSION = "0.1.0"
CONFIG_FILE = f"{NAME}.json"
# Runs that are not the person's own conversation: no wake of their own, nothing injected.
_PASSIVE_CONTEXTS = {"cron", "subagent", "flush"}


def _read_config(hermes_home: Optional[str]) -> dict[str, Any]:
    if not hermes_home:
        return {}
    try:
        data = json.loads((Path(hermes_home) / CONFIG_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class CounterpartsMemoryProvider(MemoryProvider):
    """One instance per memory manager. Everything it holds is bound in ``initialize``."""

    name = NAME

    def __init__(self) -> None:
        self._engine: Optional[Engine] = None
        self._runtime: Optional[dict[str, Any]] = None

    # -- availability and setup ----------------------------------------------------------

    def is_available(self) -> bool:
        """Bun, or Node 22.15+, on PATH. A local check: nothing here touches the network."""
        if self._runtime is None:
            self._runtime = _launch.runtime()
        return _launch.can_run(self._runtime)

    def unavailable_reason(self) -> str:
        """Which of the reasons it is: no Bun or Node, a Node that is too old, or an installed
        Counterparts that is too old (with the command that updates it)."""
        if self._runtime is None:
            self._runtime = _launch.runtime()
        return _launch.unavailable_reason(self._runtime) or ""

    def get_status_config(self, provider_config: Any = None) -> dict[str, Any]:
        """Lines for `hermes memory status`: which server a session would start, and, when the
        provider is not available, why. Local checks only."""
        runtime = _launch.runtime()
        lines: dict[str, Any] = dict(provider_config) if isinstance(provider_config, dict) else {}
        reason = _launch.unavailable_reason(runtime)
        if reason:
            lines["not available because"] = reason
        else:
            lines["server"] = _launch.describe(runtime)
        return lines

    def get_config_schema(self) -> list[dict[str, Any]]:
        return [
            {
                "key": "data_dir",
                "description": (
                    "Folder for the memory. Leave empty to use ~/.counterparts, "
                    "the same memory Claude Code uses on this computer"
                ),
                "default": "",
            },
        ]

    def save_config(self, values: dict[str, Any], hermes_home: str) -> None:
        """Keep the answers in ``$HERMES_HOME/counterparts-memory.json``; other keys there stay."""
        path = Path(hermes_home) / CONFIG_FILE
        config = _read_config(hermes_home)
        for key, value in (values or {}).items():
            if value is None or (isinstance(value, str) and not value.strip()):
                config.pop(key, None)
            else:
                config[key] = value.strip() if isinstance(value, str) else value
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def initialize(self, session_id: str, **kwargs: Any) -> None:
        hermes_home = kwargs.get("hermes_home")
        options = Options.from_mapping(_read_config(hermes_home))
        if hermes_home:
            options.cache_dir = str(Path(hermes_home) / NAME)  # the server's tool list, between sessions
        if self._engine is not None:
            self._engine.shutdown()
        self._engine = Engine(
            options,
            spawn_thread=lambda target, *, name: spawn_context_thread(target, name=name),
            client_version=VERSION,
        )
        passive = str(kwargs.get("agent_context") or "primary") in _PASSIVE_CONTEXTS
        # The server starts on a background thread from here; initialize does not wait for it,
        # and the wake itself waits for the first message.
        self._engine.bind(session_id, scope=kwargs.get("cwd") or None, passive=passive)

    def shutdown(self) -> None:
        engine, self._engine = self._engine, None
        if engine is not None:
            engine.shutdown()

    # -- what reaches the model ----------------------------------------------------------

    def system_prompt_block(self) -> str:
        return SYSTEM_PROMPT

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        """The wake, once per session, then what recall finds for this message. Waits are short
        and bounded; a server that is still starting means "" now and the wake on a later turn."""
        return self._engine.prefetch(query, session_id) if self._engine else ""

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        """The local server's own tool list once it has started (in this session or an earlier
        one). Before that, and when Hermes only inspects the plugin: names and short descriptions."""
        return self._engine.tool_schemas() if self._engine else static_tool_schemas()

    def handle_tool_call(self, tool_name: str, args: dict[str, Any], **kwargs: Any) -> str:
        if self._engine is None:
            return json.dumps({"error": "Counterparts memory is not started in this session."})
        return self._engine.handle_tool_call(tool_name, args)

    # -- lifecycle hooks: none of these waits on the server -------------------------------

    def sync_turn(self, user_content: str, assistant_content: str, *, session_id: str = "",
                  messages: Optional[list[dict[str, Any]]] = None) -> None:
        """Sends nothing: Counterparts keeps what the model chose to save, not the transcript.
        It only checks, on a background thread, that the server is there for the next turn."""
        if self._engine:
            self._engine.note_turn()

    def on_pre_compress(self, messages: list[dict[str, Any]]) -> str:
        """A line for the summary, and a reminder to save with the next turn's memory context."""
        return self._engine.note_pre_compress() if self._engine else ""

    def on_session_end(self, messages: list[dict[str, Any]]) -> None:
        """Nothing to hand back from here: a memory is written by the model, in its own words,
        and this hook has no model. The model hands back with the ``session_end`` tool."""
        logger.debug("Counterparts: session ended after %s turns", self._engine.turns if self._engine else 0)

    def on_session_switch(self, new_session_id: str, *, parent_session_id: str = "", reset: bool = False,
                          rewound: bool = False, **kwargs: Any) -> None:
        if self._engine:
            self._engine.switch(new_session_id, parent=parent_session_id, reset=reset)


plugin = Plugin()
plugin.memory(CounterpartsMemoryProvider)
