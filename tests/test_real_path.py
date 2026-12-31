# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""The one real-path test. Run it with:  scripts/test.sh --real

Real: Hermes (its plugin validator, its memory provider loader, its agent and memory
manager) and a real ``counterparts-mcp`` child process on a temporary memory folder.
Faked: only the model (Hermes's own provider harness answers "ok" in its place).
No key, no account, no model call.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import PLUGIN, ROOT, assert_not_real

HERMES_CHECKOUT = os.environ.get("HERMES_CHECKOUT", "")
pytestmark = pytest.mark.skipif(
    not HERMES_CHECKOUT, reason="real-path test: run scripts/test.sh --real (it sets HERMES_CHECKOUT)")


def hermes(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    exe = Path(sys.executable).with_name("hermes")
    return subprocess.run([str(exe), *args], env=env, capture_output=True, text=True, timeout=300)


def test_validate_then_two_sessions_on_a_real_server(hermetic, memory_dir, capsys):
    hermes_home = assert_not_real(hermetic / "hermes-home")
    hermes_home.mkdir(exist_ok=True)
    # HOME and the guard come from the fixture. Without the last switch Hermes starts a detached
    # install of its default plugins (its own Python, hundreds of MB) that outlives the test.
    env = dict(os.environ, HERMES_HOME=str(hermes_home), HERMES_DISABLE_LAZY_INSTALLS="1")

    # 1. Hermes's own admission check, on the provider and on the portable package beside it.
    validate = hermes("plugins", "validate", str(PLUGIN), "--require-sdk", env=env)
    with capsys.disabled():
        print("\n--- hermes plugins validate counterparts-memory --require-sdk ---")
        print(validate.stdout.strip() or validate.stderr.strip())
    assert validate.returncode == 0, validate.stdout + validate.stderr
    assert "Validation passed" in validate.stdout
    # The root as a clone has it (tracked and new files, not the local .real-path or venvs).
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-co", "--exclude-standard"],
                            capture_output=True, text=True, check=True).stdout.split("\n")
    clone = hermetic / "repo-as-cloned"
    for name in filter(None, listed):
        (clone / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, clone / name)
    portable = hermes("plugins", "validate", str(clone), env=env)
    with capsys.disabled():
        print("--- hermes plugins validate <repo root> (the hosted package) ---")
        print(portable.stdout.strip() or portable.stderr.strip())
    assert portable.returncode == 0, portable.stdout + portable.stderr

    # 2. Two sessions through the real loader, agent and manager, on a real server.
    run = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("real_session.py")), str(PLUGIN), HERMES_CHECKOUT, str(memory_dir)],
        env=env, capture_output=True, text=True, timeout=600,
    )
    lines = [line for line in run.stdout.splitlines() if line.startswith("REAL_SESSION_RESULT ")]
    assert run.returncode == 0 and lines, run.stdout[-3000:] + run.stderr[-3000:]
    out = json.loads(lines[-1].split(" ", 1)[1])
    with capsys.disabled():
        print(f"--- real server: counterparts {out['first']['server'].get('version')} via {out['first']['launcher']}: "
              f"{' '.join(out['first']['argv'][:5])} ---")

    assert out["provider_class"] == "CounterpartsMemoryProvider" and out["available"] and out["fresh_instance"]
    assert {"remember", "recall", "delete_memory", "self_page", "session_end"} <= set(out["tool_names"])
    assert out["first"]["server"]["name"] == "counterparts"
    assert str(memory_dir / "store") in out["first"]["argv"]  # the temp folder, passed explicitly

    # Session one: the wake reached the model, the fact was stored, the hooks ran in Hermes's order.
    assert "Counterparts: your memory's wake" in out["first_recall"]
    assert out["remember"]["stored"] is True and out["remember"]["id"].startswith("mem_")
    for hook in ("initialize", "prefetch", "sync_turn", "on_session_end"):
        assert hook in out["first_hooks"], out["first_hooks"]

    # The tool list is the running server's own, read live and kept for the next session.
    assert out["remember_description_chars"] > 500
    assert out["tool_cache"] == out["first"]["server"]["version"]

    # A session quiet past the server's four hours: session_end is refused once, the provider
    # wakes again and retries, and the new wake reaches the model with the next turn.
    late = out["late_session_end"]
    assert late.get("deposited") == 1 and not late.get("reason") == "session-not-live", late
    assert out["after_quiet"]["session"] not in (None, out["first"]["session"])
    assert late["session"] == out["after_quiet"]["session"]
    assert "your memory's wake" in out["after_quiet_recall"]
    assert out["after_quiet"]["session"] in out["after_quiet_recall"]

    # A new local day: a new wake, a new session.
    assert out["next_day"]["session"] not in (out["first"]["session"], out["after_quiet"]["session"])
    assert "your memory's wake" in out["next_day_recall"] and out["next_day"]["session"] in out["next_day_recall"]

    # The folder went through the provider's own save_config, as `hermes memory setup` does it.
    assert out["saved_settings"] == {"data_dir": str(memory_dir)}

    # Compression in session one: a line for the summary, the same Counterparts session under the
    # new Hermes id (no second wake), and the reminder to save in the next memory context.
    assert "not yet saved to memory" in out["pre_compress"]
    assert out["after_compress"]["session"] == out["next_day"]["session"]
    assert "your memory's wake" not in out["after_compress_recall"]
    assert "save it now with `remember`" in out["after_compress_recall"]

    # Session two: a new Counterparts session, and its memory context shows the fact.
    assert out["first"]["session"] and out["second"]["session"]
    assert out["first"]["session"] != out["second"]["session"]
    assert "Counterparts: your memory's wake" in out["second_recall"]
    assert out["second"]["session"] in out["second_recall"]
    assert "Quillon" in out["second_recall"]
    assert out["remember"]["id"] in out["second_recall"]

    # The memory is where it was told to be, and no server outlives its provider.
    assert (memory_dir / "store" / "counterparts.sqlite").exists()
    ps = subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True).stdout
    left = [line for line in ps.splitlines() if str(hermetic) in line]
    assert not left, left  # no server, and nothing of Hermes's either, still running on this test's folders
