#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""The real-path driver: two Hermes sessions on a real Counterparts server.

Run by test_real_path.py in its own process, with HOME and HERMES_HOME already pointing
at temporary folders. It installs the plugin the way a user's copy sits
(``$HERMES_HOME/plugins/counterparts-memory``), loads it through Hermes's own memory
provider loader, and drives it with Hermes's provider harness: a real agent and a real
memory manager, with only the model faked (no key, no model call, no cost).

Usage: real_session.py <plugin dir> <hermes checkout> <memory folder>   -> one JSON line
"""
import json
import os
import shutil
import sys
from pathlib import Path

plugin_src, hermes_repo, memory = (Path(a).resolve() for a in sys.argv[1:4])
hermes_home = Path(os.environ["HERMES_HOME"]).resolve()
FACT = "Invented for a test: the lighthouse keeper's parrot is called Quillon."

shutil.copytree(plugin_src, hermes_home / "plugins" / "counterparts-memory",
                ignore=shutil.ignore_patterns("__pycache__"))
os.chdir(hermes_repo)
sys.path.insert(0, str(hermes_repo))
from plugins.memory import load_memory_provider  # noqa: E402
from tests.plugins.memory.provider_harness import ProviderHarness  # noqa: E402

out = {}


def engine_facts(provider):
    engine = getattr(provider, "_engine", None)
    client = getattr(engine, "_client", None)
    return {
        "launcher": getattr(engine, "launch_label", None),
        "server": getattr(client, "server_info", None),
        "argv": getattr(client, "argv", None),
        "session": engine._session(engine._current).cp_session if engine else None,
    }


# The folder is saved the way `hermes memory setup` saves it: through the provider's save_config.
load_memory_provider("counterparts-memory").save_config({"data_dir": str(memory)}, str(hermes_home))
settings_file = hermes_home / "counterparts-memory.json"
out["saved_settings"] = json.loads(settings_file.read_text())
# By default the provider picks its own launcher, as it would for a user. To pin one:
# REAL_PATH_LAUNCHER=npx (or bunx) scripts/test.sh --real
PINNED = {
    "npx": ["npx", "-y", "-p", "counterparts@latest", "counterparts-mcp"],
    "bunx": ["bun", "x", "--package", "counterparts@latest", "counterparts-mcp"],
}
if os.environ.get("REAL_PATH_LAUNCHER"):
    settings_file.write_text(json.dumps({**out["saved_settings"], "command": PINNED[os.environ["REAL_PATH_LAUNCHER"]]}))

first = load_memory_provider("counterparts-memory")
out["provider_class"] = type(first).__name__
out["available"] = first.is_available()
with ProviderHarness(first, session_id="hermes-session-one") as h:
    h.turn("Good morning. I want to tell you about the lighthouse.")
    out["first_recall"] = h.latest_recall
    # The harness's fake model cannot call tools, so the save goes through the memory
    # manager's own tool door, the one a model's tool call would reach.
    out["remember"] = json.loads(h.agent._memory_manager.handle_tool_call(
        "remember", {"text": FACT, "title": "The keeper's parrot", "about": "owner"}))
    out["tool_names"] = sorted(t["name"] for t in first.get_tool_schemas())
    out["first"] = engine_facts(first)
    out["turn_start_kwargs"] = sorted(next(kw for hook, kw in h.events if hook == "on_turn_start"))
    # Compression, as the manager announces it: a line for the summary, then the session's new id.
    manager = h.agent._memory_manager
    out["pre_compress"] = manager.on_pre_compress(list(h.history))
    manager.on_session_switch("hermes-session-one-compressed", parent_session_id="hermes-session-one")
    h.agent.session_id = "hermes-session-one-compressed"
    h.turn("Thank you. Please carry on with the lighthouse story.")
    out["after_compress_recall"] = h.latest_recall
    out["after_compress"] = engine_facts(first)
    h.end_session()
out["first_hooks"] = h.hook_order

second = load_memory_provider("counterparts-memory")
out["fresh_instance"] = second is not first
with ProviderHarness(second, session_id="hermes-session-two") as h:
    h.turn("What is the lighthouse keeper's parrot called?")
    out["second_recall"] = h.latest_recall
    out["second"] = engine_facts(second)
out["second_hooks"] = h.hook_order

print("REAL_SESSION_RESULT " + json.dumps(out))
