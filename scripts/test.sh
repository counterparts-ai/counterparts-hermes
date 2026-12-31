#!/bin/sh
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
#
# One command for the tests.
#
#   scripts/test.sh          unit tests: a fake MCP server, no Hermes, no network after pytest is there
#   scripts/test.sh --real   the unit tests plus the real-path test: Hermes itself and a real
#                            counterparts-mcp on a temporary folder. The first run downloads
#                            Python 3.14 (through uv), hermes-agent at a pinned commit, and the
#                            counterparts npm package; it needs git, and bun or Node 22.15+.
#
# Every test makes and removes its own temporary home and memory folder. None opens ~/.counterparts.
set -eu

# Whatever of Hermes this script starts gets a temporary Hermes home, and never Hermes's
# detached download of its default plugins. The tests set their own; this covers the rest.
HERMES_HOME="${TMPDIR:-/tmp}/cp-hermes-script-home"
HERMES_DISABLE_LAZY_INSTALLS=1
export HERMES_HOME HERMES_DISABLE_LAZY_INSTALLS
mkdir -p "$HERMES_HOME"
cd "$(dirname "$0")/.."

# hermes-agent commit the real-path test runs against (its hermes_sdk is in beta: bump on purpose).
HERMES_SHA="${HERMES_SHA:-f821bdd41398ad0af85d12616ab4d8502a3cba13}"
WORK=".real-path"

PY="${PYTHON:-python3}"
if ! "$PY" -c 'import pytest' 2>/dev/null; then
    [ -x .venv-test/bin/python ] || "$PY" -m venv .venv-test
    .venv-test/bin/python -c 'import pytest' 2>/dev/null || .venv-test/bin/pip install -q --disable-pip-version-check pytest
    PY=.venv-test/bin/python
fi

if [ "${1:-}" != "--real" ]; then
    exec "$PY" -m pytest tests -q "$@"
fi
shift

UV="$(command -v uv || true)"
if [ -z "$UV" ]; then
    [ -x .venv-test/bin/python ] || "$PY" -m venv .venv-test
    [ -x .venv-test/bin/uv ] || .venv-test/bin/pip install -q --disable-pip-version-check uv
    UV=.venv-test/bin/uv
fi
mkdir -p "$WORK"
if [ "$(cat "$WORK/hermes-sha" 2>/dev/null || true)" != "$HERMES_SHA" ]; then
    rm -f "$WORK/hermes-sha"
    if [ ! -d "$WORK/hermes-agent/.git" ]; then
        git init -q "$WORK/hermes-agent"
        git -C "$WORK/hermes-agent" remote add origin https://github.com/NousResearch/hermes-agent.git
    fi
    git -C "$WORK/hermes-agent" fetch -q --depth 1 origin "$HERMES_SHA"
    git -C "$WORK/hermes-agent" checkout -q FETCH_HEAD
    [ -x "$WORK/venv/bin/python" ] || "$UV" venv -q --python 3.14 "$WORK/venv"
    "$UV" pip install -q --python "$WORK/venv/bin/python" -e "$WORK/hermes-agent" pytest
    echo "$HERMES_SHA" > "$WORK/hermes-sha"
fi
HERMES_CHECKOUT="$(pwd)/$WORK/hermes-agent" exec "$WORK/venv/bin/python" -m pytest tests -q "$@"
