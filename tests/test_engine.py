# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Resonant Ventures LLC
"""The hook mapping, against the fake server: sessions, wake, recall, tools, failures."""
from __future__ import annotations

import json
import os
import time

from conftest import calls, engine


def tool_calls(memory_dir, name=None):
    return [c for c in calls(memory_dir) if c["method"] == "tools/call" and (name is None or c["name"] == name)]


def wait_until(check, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return False


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# -- start and wake ----------------------------------------------------------------------


def test_nothing_starts_until_the_engine_is_bound(make_engine, memory_dir):
    make_engine()
    time.sleep(0.2)
    assert calls(memory_dir) == []


def test_bind_starts_the_server_in_the_background_but_does_not_wake(make_engine, memory_dir):
    eng = make_engine()
    started = time.monotonic()
    eng.bind("hermes-1")
    assert time.monotonic() - started < 0.5  # initialize does not wait for the server
    assert wait_until(lambda: eng._client is not None and eng._client.alive)
    time.sleep(0.2)
    assert tool_calls(memory_dir) == []  # a session nobody speaks in is never woken
    assert calls(memory_dir)[0]["clientInfo"]["name"] == "hermes-agent"  # a local app, so wake is offered


def test_the_first_prefetch_wakes_and_delivers_the_wake_once(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    first = eng.prefetch("tell me about the harbour", "hermes-1")
    assert "Counterparts: your memory's wake" in first and "Fake wake: 0 memories" in first
    assert "wake" not in eng.prefetch("and the lighthouse there", "hermes-1").lower()
    assert len(tool_calls(memory_dir, "wake")) == 1


def test_every_call_carries_the_session_id_wake_returned(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    eng.prefetch("anything at all", "hermes-1")
    session = eng._session("hermes-1").cp_session
    assert session
    eng.handle_tool_call("remember", {"text": "Invented: the ferry leaves at seven."})
    eng.handle_tool_call("recall", {"question": "ferry"})
    eng.handle_tool_call("session_end", {"memories": []})
    for name in ("remember", "recall", "session_end"):
        assert all(c["arguments"]["session"] == session for c in tool_calls(memory_dir, name)), name


def test_a_tool_call_before_any_prefetch_wakes_first_and_the_wake_still_reaches_the_model(make_engine, memory_dir):
    eng = make_engine()
    eng.passive = True  # as in a cron run: nothing woke in the background
    eng._current = "hermes-1"
    out = json.loads(eng.handle_tool_call("remember", {"text": "Invented: the gate code is a secret word."}))
    assert out["stored"] is True
    assert [c["name"] for c in tool_calls(memory_dir)] == ["wake", "remember"]
    eng.passive = False
    assert "Fake wake" in eng.prefetch("what is the gate code", "hermes-1")
    assert len(tool_calls(memory_dir, "wake")) == 1


def test_a_passive_run_injects_nothing_and_wakes_nothing(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("cron-run", passive=True)
    assert eng.prefetch("the nightly report please", "cron-run") == ""
    eng.note_turn()
    time.sleep(0.2)
    assert calls(memory_dir) == []


def test_two_hermes_sessions_get_two_counterparts_sessions(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    eng.prefetch("first conversation", "hermes-1")
    eng.switch("hermes-2", reset=True)
    assert "Fake wake" in eng.prefetch("second conversation", "hermes-2")
    assert eng._session("hermes-1").cp_session != eng._session("hermes-2").cp_session
    assert len(tool_calls(memory_dir, "wake")) == 2


def test_a_new_id_after_compression_keeps_the_same_counterparts_session(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    eng.prefetch("first conversation", "hermes-1")
    eng.switch("hermes-1-compressed", parent="hermes-1", reset=False)
    assert "Fake wake" not in eng.prefetch("still the same talk", "hermes-1-compressed")
    assert eng._session("hermes-1-compressed") is eng._session("hermes-1")
    assert len(tool_calls(memory_dir, "wake")) == 1


# -- recall on the message ------------------------------------------------------------------


def test_prefetch_recalls_for_the_message_as_bullets(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    eng.handle_tool_call("remember", {"text": "Invented: the parrot is called Quillon.", "title": "The parrot"})
    block = eng.prefetch("what is the parrot called?", "hermes-1")
    assert block.startswith("## Counterparts: recalled for this message (may be unrelated)")
    assert "\n- The parrot · mem_" in block and "\n  Invented: the parrot is called Quillon." in block
    assert "learned" not in block and "words, meaning" not in block  # lines that change between turns
    assert eng.prefetch("how tall is the tower?", "hermes-1") == ""  # no match, nothing injected


def test_recall_on_the_message_can_be_turned_off(make_engine, memory_dir):
    eng = make_engine(recall_on_message=False)
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    eng.handle_tool_call("remember", {"text": "Invented: the parrot is called Quillon."})
    assert eng.prefetch("what is the parrot called?", "hermes-1") == ""
    assert len(tool_calls(memory_dir, "recall")) == 0


def test_a_slow_recall_is_dropped_and_the_turn_is_not_held(make_engine, memory_dir):
    eng = make_engine("--slow", "recall=3", recall_budget=0.3)
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    started = time.monotonic()
    assert eng.prefetch("what is the parrot called?", "hermes-1") == ""
    assert time.monotonic() - started < 1.5


def test_a_slow_start_gives_an_empty_prefetch_now_and_the_wake_later(make_engine, memory_dir):
    eng = make_engine("--start-delay", "1.5", wake_wait=0.2)
    eng.bind("hermes-1")
    started = time.monotonic()
    assert eng.prefetch("first message here", "hermes-1") == ""
    assert time.monotonic() - started < 1.0
    assert wait_until(lambda: eng._session("hermes-1").cp_session is not None)
    assert "Fake wake" in eng.prefetch("second message here", "hermes-1")
    assert len(tool_calls(memory_dir, "wake")) == 1


# -- tools -----------------------------------------------------------------------------------


def test_delete_memory_goes_to_remember_as_a_removal(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    saved = json.loads(eng.handle_tool_call("remember", {"text": "Invented: the old phone number."}))
    out = json.loads(eng.handle_tool_call("delete_memory", {"id": saved["id"], "now": True}))
    assert out["remove"] == {"ok": True, "id": saved["id"]}
    sent = tool_calls(memory_dir, "remember")[-1]["arguments"]
    assert sent["remove"] == {"id": saved["id"], "now": True} and "text" not in sent


def test_self_page_carries_the_session_too(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    eng.handle_tool_call("self_page", {})
    assert tool_calls(memory_dir, "self_page")[-1]["arguments"]["session"] == eng._session("hermes-1").cp_session


def test_a_refusal_from_the_server_comes_back_as_an_error_not_an_exception(make_engine):
    eng = make_engine()
    eng.bind("hermes-1")
    assert "error" in json.loads(eng.handle_tool_call("remember", {}))
    assert "unknown Counterparts tool" in json.loads(eng.handle_tool_call("wake", {}))["error"]


EVERY_TOOL = ["remember", "recall", "delete_memory", "session_end", "chapter", "self_page", "status", "meet",
              "dream", "reflect"]


def test_before_any_server_has_started_the_tools_are_names_and_short_descriptions():
    tools = engine.static_tool_schemas("all")
    assert [t["name"] for t in tools] == EVERY_TOOL
    assert [t["name"] for t in engine.static_tool_schemas("core")] == [
        "remember", "recall", "delete_memory", "session_end", "self_page"]
    for tool in tools:
        assert 0 < len(tool["description"]) < 200 and tool["parameters"]["type"] == "object"
        assert "session" not in tool["parameters"]["properties"]  # the provider fills it in


def test_the_tool_list_comes_from_the_running_server_and_is_kept_for_the_next_session(make_engine, hermetic):
    cache = hermetic / "hermes-home" / "counterparts-memory"
    eng = make_engine(cache_dir=str(cache))
    eng.bind("hermes-1")
    tools = {t["name"]: t for t in eng.tool_schemas()}  # waits a moment for the first start
    assert list(tools) == EVERY_TOOL  # the provider's names, whatever the server lists
    assert tools["remember"]["description"] == "the server's own words for remember"
    assert "from_server" in tools["remember"]["parameters"]["properties"]
    assert "session" not in tools["remember"]["parameters"]["properties"]
    assert "only when the person asks" in tools["delete_memory"]["description"]  # always the provider's own
    assert "the server's own" not in tools["chapter"]["description"]  # the fake has no chapter: the short one stands
    saved = json.loads((cache / "tools.json").read_text())
    assert saved["version"] == "0.4.17" and {t["name"] for t in saved["tools"]} >= {"remember", "recall"}

    saved["version"] = "0.4.16"  # a list kept from another version is not used
    stale = hermetic / "hermes-home" / "stale"
    stale.mkdir(parents=True)
    (stale / "tools.json").write_text(json.dumps(saved))
    old = engine.Engine(engine.Options(data_dir=str(hermetic / "unused"), cache_dir=str(stale)))
    assert old._read_tool_cache() is None

    later = make_engine("--refuse-start", cache_dir=str(cache))  # next session, server not up
    later.bind("hermes-2", passive=True)
    assert {t["name"]: t for t in later.tool_schemas()}["recall"]["description"] == "the server's own words for recall"


def test_with_no_cache_and_no_server_the_tool_list_does_not_wait_long(make_engine, hermetic):
    eng = make_engine("--start-delay", "3", cache_dir=str(hermetic / "hermes-home" / "cp"), schema_wait=0.3)
    eng.bind("hermes-1")
    started = time.monotonic()
    assert [t["name"] for t in eng.tool_schemas()] == EVERY_TOOL
    assert time.monotonic() - started < 1.5


# -- the hooks that must not block -----------------------------------------------------------


def test_note_turn_returns_at_once_and_restarts_a_dead_server_off_the_turn_path(make_engine, memory_dir):
    eng = make_engine("--start-delay", "0.5")
    eng.bind("hermes-1")
    assert wait_until(lambda: eng._client is not None and eng._client.alive)
    first_pid = calls(memory_dir)[0]["pid"]
    eng._client._proc.kill()
    assert wait_until(lambda: not eng._client.alive)
    started = time.monotonic()
    eng.note_turn()
    assert time.monotonic() - started < 0.2  # sync_turn never waits for the server
    assert wait_until(lambda: eng._client is not None and eng._client.alive and eng._client._proc.pid != first_pid)


def test_pre_compress_leaves_a_line_for_the_summary_and_a_reminder_next_turn(make_engine):
    eng = make_engine()
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    assert "not yet saved to memory" in eng.note_pre_compress()
    assert "save it now with `remember`" in eng.prefetch("carry on with the plan", "hermes-1")
    assert eng.prefetch("carry on with the plan", "hermes-1") == ""  # said once


# -- failure: log and continue ---------------------------------------------------------------


def test_a_server_that_dies_is_restarted_once_and_the_call_goes_through(make_engine, memory_dir):
    eng = make_engine("--die-after", "2")  # dies on the first remember, once
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    out = json.loads(eng.handle_tool_call("remember", {"text": "Invented: kept across a restart."}))
    assert out["stored"] is True
    starts = [c for c in calls(memory_dir) if c["method"] == "initialize"]
    assert len(starts) == 2 and starts[0]["pid"] != starts[1]["pid"]


def test_a_server_that_will_not_start_never_breaks_the_turn(make_engine, memory_dir):
    eng = make_engine("--refuse-start", wake_wait=5.0)
    eng.bind("hermes-1")
    started = time.monotonic()
    assert eng.prefetch("hello there friend", "hermes-1") == ""
    assert time.monotonic() - started < 3.0  # the failed start ends the wait; it is not sat out
    assert wait_until(lambda: eng._retry_after > time.monotonic())
    started = time.monotonic()
    assert eng.prefetch("and a second message", "hermes-1") == ""
    assert time.monotonic() - started < 0.2  # while it is left alone, a turn does not wait at all
    out = json.loads(eng.handle_tool_call("remember", {"text": "Invented: not saved."}))
    assert "not reachable" in out["error"]
    eng.note_turn()
    eng.note_pre_compress()
    assert eng._retry_after > time.monotonic()  # left alone for a while, not retried every turn


def test_a_server_too_old_to_have_wake_is_refused_with_a_reason(make_engine):
    eng = make_engine("--no-wake")
    eng.bind("hermes-1")
    out = json.loads(eng.handle_tool_call("recall", {"question": "anything"}))
    assert "offers no wake tool" in out["error"]


def test_a_server_older_than_the_minimum_is_not_used_and_the_person_is_told_how_to_update(make_engine, memory_dir):
    eng = make_engine("--version", "0.4.2")
    eng.bind("hermes-1")
    assert eng.prefetch("hello there friend", "hermes-1") == ""
    out = json.loads(eng.handle_tool_call("remember", {"text": "Invented: not saved."}))
    assert "Counterparts 0.4.2 is installed" in out["error"] and "needs 0.4.17 or later" in out["error"]
    assert "npm install -g counterparts@latest" in out["error"]
    assert tool_calls(memory_dir) == []  # nothing was asked of the old server


def test_a_tool_call_while_the_server_is_still_starting_answers_at_once_to_try_again(make_engine, memory_dir):
    eng = make_engine("--start-delay", "2", tool_start_wait=0.3)
    eng.bind("hermes-1")
    started = time.monotonic()
    out = json.loads(eng.handle_tool_call("remember", {"text": "Invented: said too early."}))
    assert time.monotonic() - started < 1.5
    assert out == {"error": "Counterparts memory is still starting. Try again in a moment."}
    assert wait_until(lambda: eng._client is not None and eng._client.alive)
    assert json.loads(eng.handle_tool_call("remember", {"text": "Invented: said in time."}))["stored"] is True


def test_a_call_that_hangs_times_out(make_engine):
    eng = make_engine("--slow", "status=5", call_timeout=0.5)
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    started = time.monotonic()
    assert "did not answer" in json.loads(eng.handle_tool_call("status", {}))["error"]
    assert time.monotonic() - started < 3.0


def test_shutdown_stops_the_child_process(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    pid = calls(memory_dir)[0]["pid"]
    assert pid_alive(pid)
    eng.shutdown()
    assert wait_until(lambda: not pid_alive(pid), 5.0)
    assert eng.prefetch("after the end", "hermes-1") == ""


def test_the_child_sees_the_temp_home_and_none_of_the_hosts_secrets(make_engine, memory_dir, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "invented-key")
    monkeypatch.setenv("CLAUDECODE", "1")
    eng = make_engine()
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    start = calls(memory_dir)[0]
    assert start["home"] == os.environ["HOME"]
    assert "OPENAI_API_KEY" not in start["env_keys"] and "CLAUDECODE" not in start["env_keys"]
    assert str(memory_dir / "store") in start["argv"]


# -- a session the server has let go: quiet for hours, or from another day --------------------

NOON = 1_800_000_000.0 - (1_800_000_000.0 % 86400) + 20 * 3600  # a fixed moment, mid-day in most zones


def backdate(memory_dir, session, hours):
    path = memory_dir / "store" / "fake-sessions.json"
    known = json.loads(path.read_text())
    known[session] -= hours * 3600
    path.write_text(json.dumps(known))


def test_session_end_on_a_session_gone_quiet_wakes_again_and_goes_through(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    old = eng._session("hermes-1").cp_session
    backdate(memory_dir, old, 5)  # the server lets a session go after four quiet hours
    out = json.loads(eng.handle_tool_call("session_end", {"memories": [{"content": "Invented: a late hand-back."}]}))
    new = eng._session("hermes-1").cp_session
    assert out["recorded"] is True and out["session"] == new and new != old
    sent = [c["arguments"]["session"] for c in tool_calls(memory_dir, "session_end")]
    assert sent == [old, new]  # refused once, then retried once under the new session
    assert len(tool_calls(memory_dir, "wake")) == 2
    block = eng.prefetch("and now the next thing", "hermes-1")
    assert "your memory's wake" in block and new in block  # the new wake reaches the model


def test_a_save_on_a_session_gone_quiet_is_not_repeated_and_the_next_call_has_a_live_session(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    old = eng._session("hermes-1").cp_session
    backdate(memory_dir, old, 5)
    out = json.loads(eng.handle_tool_call("remember", {"text": "Invented: saved while the session was gone."}))
    assert out["stored"] is True
    assert "sessionRefused" not in out and "sessionNote" not in out  # the model has no wake tool to call
    assert len(tool_calls(memory_dir, "remember")) == 1  # carried out once; a retry would save it twice
    assert wait_until(lambda: eng._session("hermes-1").cp_session not in (None, old))
    out = json.loads(eng.handle_tool_call("remember", {"text": "Invented: saved under the new session."}))
    assert "sessionRefused" not in out
    assert tool_calls(memory_dir, "remember")[-1]["arguments"]["session"] == eng._session("hermes-1").cp_session


def test_after_hours_of_quiet_the_provider_wakes_before_it_calls(make_engine, memory_dir):
    eng = make_engine()
    eng._clock = lambda: NOON
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    old = eng._session("hermes-1").cp_session
    eng._clock = lambda: NOON + 3.6 * 3600  # the same day, past the provider's own limit
    out = json.loads(eng.handle_tool_call("remember", {"text": "Invented: after a long quiet."}))
    assert out["stored"] is True and "sessionRefused" not in out
    sent = tool_calls(memory_dir, "remember")[-1]["arguments"]["session"]
    assert sent == eng._session("hermes-1").cp_session and sent != old


def test_a_new_day_brings_a_new_wake_to_a_session_that_never_ended(make_engine, memory_dir):
    eng = make_engine()
    eng._clock = lambda: NOON
    eng.bind("hermes-1")
    assert "your memory's wake" in eng.prefetch("good evening to you", "hermes-1")
    assert "your memory's wake" not in eng.prefetch("one more thing tonight", "hermes-1")
    old = eng._session("hermes-1").cp_session
    eng._clock = lambda: NOON + 24 * 3600
    morning = eng.prefetch("good morning to you", "hermes-1")
    new = eng._session("hermes-1").cp_session
    assert "your memory's wake" in morning and new != old and new in morning
    assert len(tool_calls(memory_dir, "wake")) == 2


def test_a_session_the_model_names_itself_is_left_alone(make_engine, memory_dir):
    eng = make_engine()
    eng.bind("hermes-1")
    eng.prefetch("hello there friend", "hermes-1")
    ours = eng._session("hermes-1").cp_session
    out = json.loads(eng.handle_tool_call("session_end", {"session": "an-id-a-night-run-named", "memories": []}))
    assert "session-unknown" in out["error"]  # passed back as the server said it
    assert eng._session("hermes-1").cp_session == ours and len(tool_calls(memory_dir, "wake")) == 1
