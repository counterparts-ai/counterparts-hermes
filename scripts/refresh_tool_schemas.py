#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""Rewrite counterparts-memory/tool_schemas.json from a real Counterparts server.

It starts the server the way the provider does, on a temporary home and a temporary
memory folder (never a real one), asks it for its tools, and saves their schemas.
Run it when a Counterparts release changes a tool:  python3 scripts/refresh_tool_schemas.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "counterparts-memory"
SKIP = {"wake", "scope"}  # wake: the provider calls it; scope: on/off is the person's, from a terminal
KEEP_SESSION = {"self_page"}


def load(name: str):
    if "cpmem" not in sys.modules:
        pkg = types.ModuleType("cpmem")
        pkg.__path__ = [str(PLUGIN)]
        sys.modules["cpmem"] = pkg
    spec = importlib.util.spec_from_file_location(f"cpmem.{name}", PLUGIN / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"cpmem.{name}"] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    launch = load("_launch")
    mcp = load("_mcp")
    tmp = Path(tempfile.mkdtemp(prefix="cp-hermes-schemas-")).resolve()
    try:
        home = tmp / "home"
        home.mkdir()
        env = dict(os.environ, HOME=str(home))
        env[launch.TEST_GUARD_ENV] = "1"
        errors = []
        for candidate in launch.launches(data_dir=str(tmp / "memory"), scope=str(home), base_env=env):
            client = mcp.StdioMcpClient(candidate.argv, env=candidate.env, cwd=candidate.cwd)
            try:
                client.start(120)
            except mcp.McpError as exc:
                errors.append(f"{candidate.label}: {exc}")
                continue
            tools, version = client.tools, client.server_info.get("version", "?")
            client.close()
            if "wake" not in {t.get("name") for t in tools}:
                errors.append(f"{candidate.label}: Counterparts {version} offers no wake")
                continue
            break
        else:
            print("could not start a Counterparts server:\n  " + "\n  ".join(errors), file=sys.stderr)
            return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out = []
    for tool in tools:
        if tool["name"] in SKIP:
            continue
        params = json.loads(json.dumps(tool.get("inputSchema") or {"type": "object", "properties": {}}))
        if tool["name"] not in KEEP_SESSION:
            params.get("properties", {}).pop("session", None)  # the provider fills it in
        if not params.get("required"):
            params.pop("required", None)
        out.append({"name": tool["name"], "description": tool.get("description", ""), "parameters": params})
    target = PLUGIN / "tool_schemas.json"
    target.write_text(
        json.dumps({"source": f"counterparts {version}, tools/list as a local app sees it", "tools": out},
                   indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"{target}: {len(out)} tools from counterparts {version}: {', '.join(t['name'] for t in out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
