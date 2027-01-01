# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""How the server is found and started, and the guard that keeps tests off real memory."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from conftest import PLUGIN, REAL_HOME, launch


def fake_bin(folder: Path, name: str, body: str = "exit 0") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def env_with_path(folder: Path) -> dict[str, str]:
    return {"PATH": str(folder), "HOME": os.environ["HOME"], launch.TEST_GUARD_ENV: "1"}


# -- the guard ---------------------------------------------------------------------------


def test_guard_refuses_a_launch_with_no_folder(expect_refusal):
    with pytest.raises(launch.LaunchRefused):
        launch.launches(data_dir=None)
    assert expect_refusal


@pytest.mark.parametrize("name", [".counterparts", ".bansai", ".claude-engram"])
def test_guard_refuses_a_real_memory_folder(expect_refusal, name):
    for inside in (REAL_HOME / name, REAL_HOME / name / "store"):
        with pytest.raises(launch.LaunchRefused):
            launch.launches(data_dir=str(inside))


def test_guard_refuses_the_real_home_as_home(expect_refusal, memory_dir):
    env = dict(os.environ, HOME=str(REAL_HOME))
    with pytest.raises(launch.LaunchRefused):
        launch.launches(data_dir=str(memory_dir), base_env=env)


def test_real_home_does_not_follow_the_home_variable():
    assert os.environ["HOME"] != str(REAL_HOME)  # the fixture moved it
    assert launch.real_home() == REAL_HOME
    assert launch.is_protected(str(REAL_HOME / ".counterparts" / "store"))
    assert not launch.is_protected(os.environ["HOME"] + "/.counterparts")  # a temp home's is not the real one


# -- the folder and the command line -----------------------------------------------------


def test_a_named_folder_gets_its_own_config_and_store(memory_dir, fake_command):
    (only,) = launch.launches(data_dir=str(memory_dir), command=fake_command)
    config = memory_dir / "claude-code.json"
    assert json.loads(config.read_text()) == {"dataDir": str(memory_dir / "store")}
    tail = only.argv[len(fake_command):]
    assert tail == ["--config", str(config), "--dir", str(memory_dir / "store")]
    assert only.env["COUNTERPARTS_REQUIRE_EXPLICIT_DIR"] == "1"


def test_an_existing_config_is_left_alone(memory_dir, fake_command):
    memory_dir.mkdir()
    (memory_dir / "claude-code.json").write_text('{"dataDir": "elsewhere", "kept": true}')
    launch.launches(data_dir=str(memory_dir), command=fake_command)
    assert json.loads((memory_dir / "claude-code.json").read_text())["kept"] is True


def test_scope_is_passed_only_for_a_real_directory(memory_dir, fake_command, hermetic):
    (with_scope,) = launch.launches(data_dir=str(memory_dir), command=fake_command, scope=str(hermetic))
    assert with_scope.argv[-2:] == ["--scope", str(hermetic)] and with_scope.cwd == str(hermetic)
    (without,) = launch.launches(data_dir=str(memory_dir), command=fake_command, scope="/no/such/place")
    assert "--scope" not in without.argv and without.cwd is None


def test_child_env_keeps_what_the_server_needs_and_nothing_else():
    env = launch.child_env({
        "PATH": "/bin", "HOME": "/h", "LC_ALL": "C", "npm_config_cache": "/c", "COUNTERPARTS_CONFIG": "/x.json",
        "OPENAI_API_KEY": "invented-key", "ANTHROPIC_API_KEY": "invented-key", "HERMES_HOME": "/hh",
        "CLAUDECODE": "1", "CLAUDE_PROJECT_DIR": "/p", "CLAUDE_CODE_ENTRYPOINT": "cli",
        "COUNTERPARTS_SESSION": "another-hosts-session", "COUNTERPARTS_SCOPE": "/p",
    })
    assert set(env) == {"PATH", "HOME", "LC_ALL", "npm_config_cache", "COUNTERPARTS_CONFIG"}


def test_a_named_folder_overrides_inherited_counterparts_paths(memory_dir, fake_command):
    env = dict(os.environ, COUNTERPARTS_CONFIG="/somewhere/else.json", COUNTERPARTS_DATA_DIR="/somewhere")
    (only,) = launch.launches(data_dir=str(memory_dir), command=fake_command, base_env=env)
    assert "COUNTERPARTS_CONFIG" not in only.env and "COUNTERPARTS_DATA_DIR" not in only.env


# -- which launcher ----------------------------------------------------------------------


def test_nothing_to_run_means_no_launch_and_not_available(memory_dir, hermetic):
    empty = hermetic / "bin-empty"
    empty.mkdir()
    assert launch.launches(data_dir=str(memory_dir), base_env=env_with_path(empty)) == []
    assert not launch.can_run(launch.runtime(str(empty)))


def test_an_old_node_alone_is_not_enough(memory_dir, hermetic):
    bin_dir = hermetic / "bin-old-node"
    fake_bin(bin_dir, "node", "echo v20.19.1")
    fake_bin(bin_dir, "npx")
    rt = launch.runtime(str(bin_dir))
    assert rt["node"] is None and rt["node_version"] == (20, 19)
    assert not launch.can_run(rt)
    assert launch.launches(data_dir=str(memory_dir), base_env=env_with_path(bin_dir)) == []


def installed_copy(folder: Path, bin_dir: Path, version: str) -> None:
    """A ``counterparts-mcp`` on PATH the way npm leaves one: a link into the package."""
    package = folder / f"lib-{version}" / "node_modules" / "counterparts"
    (package / "bin").mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"name": "counterparts", "version": version}))
    target = package / "bin" / "serve.mjs"
    target.write_text("#!/bin/sh\nexit 0\n")
    target.chmod(target.stat().st_mode | stat.S_IEXEC)
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "counterparts-mcp").symlink_to(target)


def test_one_version_is_pinned_and_nothing_asks_for_latest():
    assert launch.PACKAGE == f"counterparts@{launch.PINNED_VERSION}" == "counterparts@0.4.18"
    assert launch.parse_version(launch.MIN_VERSION) <= launch.parse_version(launch.PINNED_VERSION)
    for source in PLUGIN.glob("*.py"):
        code = "\n".join(line.split("#")[0] for line in source.read_text().splitlines())
        assert "@latest" not in code.replace("counterparts@latest`", ""), source  # only inside the update advice


def test_a_new_node_uses_npx_with_the_pinned_version_then_offline(memory_dir, hermetic):
    bin_dir = hermetic / "bin-node"
    fake_bin(bin_dir, "node", "echo v22.15.0")
    fake_bin(bin_dir, "npx")
    found = launch.launches(data_dir=str(memory_dir), base_env=env_with_path(bin_dir))
    assert [f.label for f in found] == ["npx", "npx, offline"]
    assert found[0].argv[:5] == [str(bin_dir / "npx"), "-y", "-p", "counterparts@0.4.18", "counterparts-mcp"]
    assert "npm_config_offline" not in found[0].env and found[1].env["npm_config_offline"] == "true"


def test_bun_beside_an_old_node_skips_npx(memory_dir, hermetic):
    bin_dir = hermetic / "bin-bun-old-node"
    fake_bin(bin_dir, "bun")
    fake_bin(bin_dir, "node", "echo v20.19.1")
    fake_bin(bin_dir, "npx")
    found = launch.launches(data_dir=str(memory_dir), base_env=env_with_path(bin_dir))
    assert [f.label for f in found] == ["bun x"]  # under an old Node, npm can refuse the package
    assert found[0].argv[:5] == [str(bin_dir / "bun"), "x", "--package", "counterparts@0.4.18", "counterparts-mcp"]


def test_bun_beside_a_new_node_gets_npx_first(memory_dir, hermetic):
    bin_dir = hermetic / "bin-both"
    fake_bin(bin_dir, "bun")
    fake_bin(bin_dir, "node", "echo v24.1.0")
    fake_bin(bin_dir, "npx")
    found = launch.launches(data_dir=str(memory_dir), base_env=env_with_path(bin_dir))
    assert [f.label for f in found] == ["npx", "npx, offline", "bun x"]


# -- a copy already installed ------------------------------------------------------------------


@pytest.mark.parametrize("version", ["0.4.17", "0.4.18", "0.5.0", "1.0.0"])
def test_an_installed_copy_at_or_above_the_minimum_is_the_only_candidate(memory_dir, hermetic, version):
    bin_dir = hermetic / "bin-installed"
    fake_bin(bin_dir, "bun")
    installed_copy(hermetic, bin_dir, version)  # newer than the pin: still the person's own install
    rt = launch.runtime(str(bin_dir))
    assert rt["installed_version"] == version and launch.can_run(rt)
    found = launch.launches(data_dir=str(memory_dir), base_env=env_with_path(bin_dir))
    assert [f.label for f in found] == ["counterparts-mcp on PATH"]
    assert found[0].argv[0] == str(bin_dir / "counterparts-mcp")
    assert version in launch.describe(rt)


def test_an_installed_copy_below_the_minimum_is_not_started_and_says_how_to_update(memory_dir, hermetic):
    bin_dir = hermetic / "bin-old-copy"
    fake_bin(bin_dir, "bun")
    installed_copy(hermetic, bin_dir, "0.3.10")
    with pytest.raises(launch.LaunchBlocked) as blocked:
        launch.launches(data_dir=str(memory_dir), base_env=env_with_path(bin_dir))
    for text in (str(blocked.value), launch.unavailable_reason(launch.runtime(str(bin_dir)))):
        assert "Counterparts 0.3.10 is installed" in text and "needs 0.4.17 or later" in text
        assert "npm install -g counterparts@latest" in text
    assert not launch.can_run(launch.runtime(str(bin_dir)))


def test_the_reason_it_is_not_available_names_what_is_missing(hermetic):
    empty = hermetic / "bin-none"
    empty.mkdir()
    assert "neither was found" in launch.unavailable_reason(launch.runtime(str(empty)))
    old = hermetic / "bin-node-20"
    fake_bin(old, "node", "echo v20.19.1")
    reason = launch.unavailable_reason(launch.runtime(str(old)))
    assert "Node 20.19 is on your PATH" in reason and "22.15" in reason
    good = hermetic / "bin-good"
    fake_bin(good, "bun")
    assert launch.unavailable_reason(launch.runtime(str(good))) is None


# -- the guard sees through links and letter case ------------------------------------------------


def test_guard_refuses_a_folder_that_is_a_link_into_a_real_memory(expect_refusal, hermetic):
    link = hermetic / "looks-harmless"
    link.symlink_to(REAL_HOME / ".counterparts")  # the link is made; nothing is opened through it
    with pytest.raises(launch.LaunchRefused):
        launch.launches(data_dir=str(link))


def test_guard_refuses_a_folder_whose_store_is_a_link_into_a_real_memory(expect_refusal, hermetic, fake_command):
    folder = hermetic / "memory-with-linked-store"
    folder.mkdir()
    (folder / "store").symlink_to(REAL_HOME / ".counterparts" / "store")
    with pytest.raises(launch.LaunchRefused):
        launch.launches(data_dir=str(folder), command=fake_command)
    assert not (folder / "claude-code.json").exists()  # refused before anything was written


def test_guard_ignores_letter_case(expect_refusal):
    for spelled in (".Counterparts", ".COUNTERPARTS/Store", ".Bansai"):
        assert launch.is_protected(str(REAL_HOME / spelled)), spelled
    with pytest.raises(launch.LaunchRefused):
        launch.launches(data_dir=str(REAL_HOME / ".Counterparts"))
