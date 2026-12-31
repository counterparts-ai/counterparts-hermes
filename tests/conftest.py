# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""Shared fixtures. The rule they keep: no test may open a real memory.

- every test gets its own temporary home and its own temporary memory folder, both
  made here and removed here, and passes the folder explicitly;
- the launcher's test guard is on for the whole run, so a launch with no folder, a
  folder inside the real ``~/.counterparts`` (or ``~/.bansai``, ``~/.claude-engram``),
  or the real home as HOME is refused before any process starts;
- a refusal fails the test that caused it, even if the code under test logged it and
  went on.
"""
from __future__ import annotations

import importlib.util
import os
import pwd
import shutil
import sys
import tempfile
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "counterparts-memory"
FAKE_SERVER = Path(__file__).with_name("fake_server.py")
REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()  # not $HOME: the tests move that
PROTECTED = tuple(REAL_HOME / name for name in (".counterparts", ".bansai", ".claude-engram"))


def assert_not_real(path) -> Path:
    """Fail loudly if *path* is, or is inside, a real memory folder."""
    resolved = Path(os.path.realpath(path))
    folded = tuple(part.casefold() for part in resolved.parts)
    for root in PROTECTED:
        mine = tuple(part.casefold() for part in Path(os.path.realpath(root)).parts)
        if folded[:len(mine)] == mine:
            pytest.fail(f"HERMETIC GUARD: {resolved} is inside the real {root}", pytrace=False)
    return resolved


def load_plugin_module(name: str):
    """The plugin's Hermes-free modules, under a stand-in package, without its __init__.py."""
    if "cpmem" not in sys.modules:
        package = types.ModuleType("cpmem")
        package.__path__ = [str(PLUGIN)]
        sys.modules["cpmem"] = package
    full = f"cpmem.{name}"
    if full not in sys.modules:
        spec = importlib.util.spec_from_file_location(full, PLUGIN / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[full] = module
        spec.loader.exec_module(module)
    return sys.modules[full]


launch = load_plugin_module("_launch")
mcp = load_plugin_module("_mcp")
engine = load_plugin_module("_engine")


@pytest.fixture(autouse=True)
def hermetic(monkeypatch):
    """A temporary home, the guard on, other hosts' variables gone; a refused launch fails the test."""
    tmp = Path(tempfile.mkdtemp(prefix="cp-hermes-test-")).resolve()
    home = tmp / "home"
    home.mkdir()
    assert_not_real(tmp)
    for key in list(os.environ):
        if key.startswith(("COUNTERPARTS_", "CLAUDE")):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOME", str(home))
    # Anything of Hermes's a test starts gets a temporary Hermes home too, and never Hermes's
    # detached download of its default plugins (hundreds of MB, and it outlives the test).
    monkeypatch.setenv("HERMES_HOME", str(tmp / "hermes-home"))
    monkeypatch.setenv("HERMES_DISABLE_LAZY_INSTALLS", "1")
    monkeypatch.setenv(launch.TEST_GUARD_ENV, "1")
    launch.REFUSALS.clear()
    yield tmp
    refused = list(launch.REFUSALS)
    launch.REFUSALS.clear()
    shutil.rmtree(tmp, ignore_errors=True)
    if refused:
        pytest.fail("HERMETIC GUARD refused a launch: " + "; ".join(refused), pytrace=False)


@pytest.fixture
def expect_refusal():
    """For the tests of the guard itself: a refusal is what they want."""
    seen: list[str] = launch.REFUSALS
    yield seen
    assert seen, "this test expected the guard to refuse a launch, and it did not"
    seen.clear()  # expected here, so not a failure at teardown


@pytest.fixture
def memory_dir(hermetic) -> Path:
    """A fresh memory folder for this test. Not created yet: the launcher makes it."""
    return assert_not_real(hermetic / "memory")


@pytest.fixture
def fake_command():
    """The command line of the fake server; extra flags may be appended."""
    return [sys.executable, str(FAKE_SERVER)]


@pytest.fixture
def make_engine(memory_dir, fake_command):
    """Engines on the fake server and this test's folder, shut down afterwards."""
    made = []

    def make(*flags: str, **options):
        settings = {"start_timeout": 15.0, "call_timeout": 5.0, **options}
        opts = engine.Options(data_dir=str(memory_dir), command=[*fake_command, *flags], **settings)
        eng = engine.Engine(opts)
        made.append(eng)
        return eng

    yield make
    for eng in made:
        eng.shutdown()


def calls(memory_dir: Path) -> list[dict]:
    import json

    path = memory_dir / "store" / "calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
