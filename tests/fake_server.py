#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""A fake Counterparts MCP server for the unit tests. Standard library only.

It speaks just enough MCP on stdio: initialize, tools/list, tools/call. Memories live
in ``<--dir>/fake-memories.json`` so a second process sees what the first one saved.
Every request is appended to ``<--dir>/calls.jsonl``. Behaviour switches come as flags:

  --die-after N      exit without answering the Nth tools/call (once per folder)
  --slow TOOL=SECS   sleep before answering that tool
  --start-delay SECS sleep before answering initialize
  --no-wake          offer no wake tool
  --version V        the version it reports (default 0.4.17)

Like the real server it lets a session go after four quiet hours: `session_end` on one is
refused (`session-not-live`), other tools run without a session and say so
(`sessionRefused`). Sessions and their last use are in ``<--dir>/fake-sessions.json``, so
a test can backdate one.
  --refuse-start     exit at once with a line on stderr
"""
import argparse
import json
import os
import pwd
import sys
import time
import uuid
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--dir", required=True)
parser.add_argument("--config")
parser.add_argument("--scope")
parser.add_argument("--die-after", type=int, default=0)
parser.add_argument("--slow", action="append", default=[])
parser.add_argument("--start-delay", type=float, default=0.0)
parser.add_argument("--no-wake", action="store_true")
parser.add_argument("--version", default="0.4.17")
parser.add_argument("--refuse-start", action="store_true")
args = parser.parse_args()

store = Path(args.dir).resolve()
real_home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
for name in (".counterparts", ".bansai", ".claude-engram"):
    root = tuple(x.casefold() for x in Path(os.path.realpath(real_home / name)).parts)
    if tuple(x.casefold() for x in Path(os.path.realpath(store)).parts)[:len(root)] == root:
        sys.stderr.write(f"fake server: REFUSING a real memory folder: {store}\n")
        sys.exit(97)
if args.refuse_start:
    sys.stderr.write("fake server: refusing to start, as asked\n")
    sys.exit(3)

store.mkdir(parents=True, exist_ok=True)
memories_file = store / "fake-memories.json"
calls_file = store / "calls.jsonl"
died_file = store / "died-once"
sessions_file = store / "fake-sessions.json"
TTL = 4 * 3600
slow = dict((s.split("=")[0], float(s.split("=")[1])) for s in args.slow)
tool_calls = 0

TOOLS = ["remember", "recall", "status", "session_end", "self_page"] + ([] if args.no_wake else ["wake"])


def memories():
    try:
        return json.loads(memories_file.read_text())
    except (OSError, ValueError):
        return []


def sessions():
    try:
        return json.loads(sessions_file.read_text())
    except (OSError, ValueError):
        return {}


def session_state(a):
    """None when the call names a live session (and touches it); else the refusal reason."""
    named = a.get("session")
    if not named:
        return None
    known = sessions()
    if named not in known:
        return "session-unknown"
    if time.time() - known[named] > TTL:
        return "session-not-live"
    known[named] = time.time()
    sessions_file.write_text(json.dumps(known))
    return None


def log(entry):
    with calls_file.open("a") as fh:
        fh.write(json.dumps(entry) + "\n")


def text_result(payload, structured=None, is_error=False):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    out = {"content": [{"type": "text", "text": text}]}
    if structured is not None or not isinstance(payload, str):
        out["structuredContent"] = structured if structured is not None else payload
    if is_error:
        out["isError"] = True
    return out


def call(name, a):
    gone = session_state(a)
    if gone and name == "session_end":
        return text_result({"stored": False, "tool": name, "reason": gone, "detail": "Call `wake`."}, is_error=True)
    result = answer(name, a)
    if gone and result is not None and isinstance(result.get("structuredContent"), dict):
        result["structuredContent"]["sessionRefused"] = gone
        result["content"][0]["text"] = json.dumps(result["structuredContent"])
    return result


def answer(name, a):
    if name == "wake":
        session = str(uuid.uuid4())
        sessions_file.write_text(json.dumps({**sessions(), session: time.time()}))
        text = (f"Counterparts session for this chat: {session}. Pass session: {session} on session_end.\n\n"
                f"Fake wake: {len(memories())} memories.")
        return text_result(text, {"session": session, "host": "local-app", "wake": text})
    if name == "remember":
        if "remove" in a:
            target = (a["remove"] or {}).get("id")
            kept = [m for m in memories() if m["id"] != target]
            found = len(kept) != len(memories())
            memories_file.write_text(json.dumps(kept))
            return text_result({"stored": False, "reason": "remove-only", "remove": {"ok": found, "id": target}})
        if not a.get("text"):
            return text_result("refused: text is required", is_error=True)
        entry = {"id": "mem_" + uuid.uuid4().hex[:12], "title": a.get("title") or a["text"][:30], "text": a["text"],
                 "session": a.get("session")}
        memories_file.write_text(json.dumps(memories() + [entry]))
        return text_result({"stored": True, "reason": "minted", "id": entry["id"]})
    if name == "recall":
        words = [w for w in str(a.get("question") or "").lower().replace("?", "").split() if len(w) > 3]
        hits = [m for m in memories() if any(w in m["text"].lower() for w in words)]
        lines = [f"{len(hits)} match · showing {len(hits)}", ""]
        for n, m in enumerate(hits, 1):
            lines += [f"{n}. {m['title']} · {m['id']} · words, meaning", "   speaker unknown · status unknown · no event date",
                      "   learned 12-31 · this session · CURRENT", f"   {m['text']}", ""]
        return text_result({"path": "question", "matched": len(hits), "answer": "\n".join(lines).strip(),
                            "ids": [m["id"] for m in hits]})
    if name == "session_end":
        return text_result({"session": a.get("session"), "entries": len(a.get("memories") or []), "recorded": True})
    if name == "self_page":
        return text_result({"present": False, "version": -1})
    if name == "status":
        return text_result({"memories": len(memories())})
    return None


for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    method, call_id = msg.get("method"), msg.get("id")
    if call_id is None:
        continue
    if method == "initialize":
        time.sleep(args.start_delay)
        info = msg.get("params", {}).get("clientInfo")
        log({"method": method, "clientInfo": info, "env_keys": sorted(os.environ), "home": os.environ.get("HOME"),
             "argv": sys.argv[1:], "pid": os.getpid()})
        result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "counterparts", "version": args.version}}
    elif method == "tools/list":
        result = {"tools": [{"name": t, "description": f"the server's own words for {t}",
                             "inputSchema": {"type": "object", "properties": {
                                 "session": {"type": "string"}, "from_server": {"type": "string"}}}} for t in TOOLS]}
    elif method == "tools/call":
        params = msg.get("params") or {}
        name, a = params.get("name"), params.get("arguments") or {}
        tool_calls += 1
        log({"method": method, "name": name, "arguments": a, "pid": os.getpid()})
        if args.die_after and tool_calls >= args.die_after and not died_file.exists():
            died_file.write_text("x")
            sys.exit(1)
        time.sleep(slow.get(name, 0))
        result = call(name, a) if name in TOOLS else None
        if result is None:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": call_id,
                                         "error": {"code": -32601, "message": f"unknown tool: {name}"}}) + "\n")
            sys.stdout.flush()
            continue
    else:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": call_id, "error": {"code": -32601, "message": "no"}}) + "\n")
        sys.stdout.flush()
        continue
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": call_id, "result": result}) + "\n")
    sys.stdout.flush()
