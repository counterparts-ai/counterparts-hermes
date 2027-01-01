# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""How the local Counterparts server is found and started. No Hermes imports, no network.

The server is the npm package ``counterparts`` (its ``counterparts-mcp`` bin). It needs
Bun 1.3+ or Node 22.15+. Where the memory lives:

- nothing configured: the server's own default, ``~/.counterparts``, so this memory is
  the same one Claude Code uses on this computer;
- ``data_dir`` configured: that folder, laid out like the default one
  (``<folder>/claude-code.json`` beside ``<folder>/store``).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

PACKAGE_NAME = "counterparts"
# The one Counterparts release this provider downloads when none is installed. It is the
# release the tests ran against. BUMP IT PER RELEASE, after `scripts/test.sh --real` passes
# on the new one; nothing here ever asks npm for "latest".
PINNED_VERSION = "0.4.18"
# The oldest release this provider will talk to. An installed copy older than this is not
# started (and nothing newer is run on its memory behind its back): the person updates it.
MIN_VERSION = "0.4.17"
PACKAGE = f"{PACKAGE_NAME}@{PINNED_VERSION}"
BIN = "counterparts-mcp"
MIN_NODE = (22, 15)
CONFIG_NAME = "claude-code.json"
STORE_NAME = "store"

# Set by the tests. With it, a launch that would open a real memory is refused here,
# at the one place every launch goes through.
TEST_GUARD_ENV = "COUNTERPARTS_HERMES_TEST_GUARD"
_PROTECTED = (".counterparts", ".bansai", ".claude-engram")

# What the child process may inherit. Model keys and other secrets in Hermes's
# environment are not on this list, so they never reach the server.
_ENV_KEEP = {
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TZ", "TMPDIR", "TEMP", "TMP",
    "TERM", "COLORTERM", "NO_COLOR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy",
    "https_proxy", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS",
    "SYSTEMROOT", "SystemRoot", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "PATHEXT", "COMSPEC",
    "NVM_DIR", "NVM_BIN", "BUN_INSTALL", "VOLTA_HOME", "FNM_DIR",
}
_ENV_KEEP_PREFIXES = ("LC_", "XDG_", "npm_config_", "NPM_CONFIG_", "BUN_CONFIG_", "COUNTERPARTS_")
# Session-shaped values of another host: this server must not take them for its own.
_ENV_DROP = {"COUNTERPARTS_SESSION", "COUNTERPARTS_SCOPE"}


class LaunchRefused(Exception):
    """The launch would open a memory the test guard protects."""


class LaunchBlocked(Exception):
    """Nothing may be started, and the message says what the person can do about it."""


# Every refusal, kept so a test run can fail on one even where the caller logs and goes on.
REFUSALS: list[str] = []


def _refuse(why: str) -> "LaunchRefused":
    REFUSALS.append(why)
    return LaunchRefused(why)


@dataclass(frozen=True)
class Launch:
    label: str
    argv: list[str]
    env: dict[str, str]
    cwd: Optional[str]


def real_home() -> Path:
    """The account's home from the password database: an overridden ``$HOME`` does not move it."""
    try:
        import pwd

        return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    except (ImportError, KeyError, OSError):  # no pwd on Windows
        return Path(os.environ.get("USERPROFILE") or os.path.expanduser("~")).resolve()


def _folded(path: Any) -> tuple[str, ...]:
    """A path's parts with symlinks resolved and case folded (macOS and Windows ignore case)."""
    return tuple(part.casefold() for part in Path(os.path.realpath(os.path.expanduser(str(path)))).parts)


def is_protected(path: Optional[str]) -> bool:
    """True when *path* is, or is inside, a real memory folder of this account. Symlinks are
    followed and case is ignored, so a link into ``~/.counterparts`` or ``~/.Counterparts`` counts."""
    if not path:
        return False
    parts = _folded(path)
    for name in _PROTECTED:
        root = _folded(real_home() / name)
        if parts[:len(root)] == root:
            return True
    return False


def parse_version(text: Any) -> Optional[tuple[int, int, int]]:
    """``0.4.17`` (or ``v0.4.17-beta``) as numbers; None when it is not a version."""
    try:
        parts = str(text).strip().lstrip("v").split("-")[0].split("+")[0].split(".")
        return int(parts[0]), int(parts[1]), int(parts[2])
    except (ValueError, IndexError):
        return None


def too_old(version: Any) -> bool:
    found = parse_version(version)
    return found is not None and found < parse_version(MIN_VERSION)


def update_message(version: Any) -> str:
    return (
        f"Counterparts {version} is installed on this computer, and this provider needs {MIN_VERSION} "
        "or later. Update it with `npm install -g counterparts@latest` (or `bun add -g counterparts@latest`), "
        "then start a new Hermes session."
    )


def installed_version(bin_path: Optional[str]) -> Optional[str]:
    """The version of the ``counterparts-mcp`` found on PATH, read from its package.json.
    A file read, no process and no network. None when it cannot be told."""
    if not bin_path:
        return None
    try:
        here = Path(os.path.realpath(bin_path))
        for parent in list(here.parents)[:8]:
            manifest = parent / "package.json"
            if manifest.is_file():
                data = json.loads(manifest.read_text(encoding="utf-8"))
                if data.get("name") == PACKAGE_NAME and isinstance(data.get("version"), str):
                    return data["version"]
    except (OSError, ValueError):
        pass
    return None


def node_version(node: str) -> Optional[tuple[int, int]]:
    """``node --version`` as (major, minor). A local command, nothing on the network."""
    try:
        out = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=5).stdout
        major, minor = out.strip().lstrip("v").split(".")[:2]
        return int(major), int(minor)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def runtime(path: Optional[str] = None) -> dict[str, Any]:
    """What is on PATH that can run the server. No network call."""
    bun = shutil.which("bun", path=path)
    node = shutil.which("node", path=path)
    version = node_version(node) if node else None
    return {
        "bun": bun,
        "node": node if version is not None and version >= MIN_NODE else None,
        "node_version": version,
        "npx": shutil.which("npx", path=path),
        "installed": (installed := shutil.which(BIN, path=path)),
        "installed_version": installed_version(installed),
    }


def can_run(rt: dict[str, Any]) -> bool:
    return unavailable_reason(rt) is None


def unavailable_reason(rt: dict[str, Any]) -> Optional[str]:
    """Why Counterparts cannot run here, in words for the person; None when it can."""
    if not (rt["bun"] or rt["node"]):
        if rt["node_version"]:
            major, minor = rt["node_version"]
            return (f"Node {major}.{minor} is on your PATH, and Counterparts needs Node 22.15 or later, "
                    "or Bun 1.3 or later. Update Node or install Bun (https://bun.sh), then start Hermes again.")
        return ("Counterparts needs Bun 1.3+ or Node 22.15+ on your PATH, and neither was found. "
                "Install one (https://bun.sh or https://nodejs.org), then start Hermes again.")
    if rt["installed"] and too_old(rt["installed_version"]):
        return update_message(rt["installed_version"])
    return None


def describe(rt: dict[str, Any]) -> str:
    """Which server a session would start, in a line."""
    if rt["installed"]:
        return f"counterparts-mcp {rt['installed_version'] or '(version not read)'} on your PATH ({rt['installed']})"
    how = "npx" if rt["npx"] and rt["node"] else "bun x"
    return f"none installed; {how} downloads {PACKAGE} at the first start"


def child_env(base: Optional[dict[str, str]] = None, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    base = dict(os.environ if base is None else base)
    env = {
        k: v for k, v in base.items()
        if (k in _ENV_KEEP or k.startswith(_ENV_KEEP_PREFIXES)) and k not in _ENV_DROP
    }
    env.update(extra or {})
    return env


def resolve_folder(data_dir: Optional[str]) -> Optional[Path]:
    text = (data_dir or "").strip()
    return Path(os.path.expanduser(text)).resolve() if text else None


def prepare_folder(folder: Path) -> tuple[Path, Path]:
    """Make *folder* a Counterparts folder: its config file and where its store goes."""
    folder.mkdir(parents=True, exist_ok=True)
    config = folder / CONFIG_NAME
    store = folder / STORE_NAME
    if not config.exists():
        config.write_text(json.dumps({"dataDir": str(store)}, indent=2) + "\n", encoding="utf-8")
    return config, store


def launches(
    *,
    data_dir: Optional[str] = None,
    command: Optional[list[str]] = None,
    scope: Optional[str] = None,
    base_env: Optional[dict[str, str]] = None,
) -> list[Launch]:
    """Every way to start the server, best first. The caller tries them in order."""
    folder = resolve_folder(data_dir)
    base = dict(os.environ if base_env is None else base_env)
    if base.get(TEST_GUARD_ENV):
        if folder is None:
            raise _refuse("test guard: no data_dir was given, so this would open the real ~/.counterparts")
        for place in (folder, folder / STORE_NAME, folder / CONFIG_NAME):
            if is_protected(str(place)):  # each is resolved: a link into a real memory counts
                raise _refuse(f"test guard: {place} is inside a real memory folder")
        if is_protected(base.get("HOME")) or _folded(base.get("HOME") or "/") == _folded(real_home()):
            raise _refuse("test guard: HOME is the real home; point it at a temporary folder")

    tail: list[str] = []
    extra: dict[str, str] = {}
    if folder is not None:
        config, store = prepare_folder(folder)
        tail += ["--config", str(config), "--dir", str(store)]
        # A named folder is the whole answer: never fall back to the default one.
        extra["COUNTERPARTS_REQUIRE_EXPLICIT_DIR"] = "1"
    cwd = scope if scope and os.path.isdir(scope) else None
    if cwd:
        tail += ["--scope", cwd]
    env = child_env(base, extra)
    if folder is not None:
        env.pop("COUNTERPARTS_CONFIG", None)
        env.pop("COUNTERPARTS_DATA_DIR", None)

    if command:
        return [Launch("configured command", [*command, *tail], env, cwd)]

    rt = runtime(env.get("PATH"))
    if not (rt["bun"] or rt["node"]):
        return []
    if rt["installed"]:
        # The person's own install, the one Claude Code uses on this memory: it is the only
        # candidate, whether it is the pinned release or a newer one. Too old, and nothing starts.
        if too_old(rt["installed_version"]):
            raise LaunchBlocked(update_message(rt["installed_version"]))
        return [Launch("counterparts-mcp on PATH", [rt["installed"], *tail], env, cwd)]
    found: list[Launch] = []
    if rt["npx"] and rt["node"]:  # under an older Node, npm can refuse the package outright
        npx = [rt["npx"], "-y", "-p", PACKAGE, BIN, *tail]
        found.append(Launch("npx", npx, env, cwd))
        # With no network npx still asks the registry; offline mode runs the copy npm cached.
        found.append(Launch("npx, offline", npx, {**env, "npm_config_offline": "true"}, cwd))
    if rt["bun"]:
        # bun runs an exact version from its cache without a network.
        found.append(Launch("bun x", [rt["bun"], "x", "--package", PACKAGE, BIN, *tail], env, cwd))
    return found
