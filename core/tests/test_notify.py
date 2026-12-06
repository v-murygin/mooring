import uuid
from datetime import UTC, datetime, timedelta, timezone

from wm_core import commands, notify, tgsettings
from wm_core.states import SessionView

BOOT = datetime(2026, 11, 20, 8, 30, tzinfo=UTC)


def view(**overrides) -> SessionView:
    base = {
        "id": 7, "machine_id": 1, "origin": "platform", "state": "running",
        "needs_input_kind": None, "markers": (), "generation": 2, "prompted": True,
        "title": None, "machine_name": "studio",
    }
    base.update(overrides)
    return SessionView(**base)


def command(type_, status, *, result=None, detail=None, args=None, session_id=None):
    return {
        "id": str(uuid.uuid4()), "type": type_, "status": status, "session_id": session_id,
        "args": args or {}, "result": result, "detail": detail,
        "claimed_at": BOOT, "finished_at": BOOT + timedelta(seconds=95),
    }


def test_command_not_done_for_stop_and_switch_only(monkeypatch):
    monkeypatch.setattr(commands, "CLAIMED_TIMEOUTS", {"stop": 90, "switch_account": 90},
                        raising=False)
    stop = command("stop", "expired", session_id=7, args={"session_id": 7},
                   detail="not claimed within 60 s")
    n = notify.command_not_done("studio", stop)
    assert (n.title, n.text, n.dedupe_key, n.facts, n.silent, n.kind) == (
        "❌ Not stopped · Session 7", "studio is offline, so the stop never reached it.",
        f"command:{stop['id']}:expired", (), False, "command_not_done")
    switch = command("switch_account", "failed", args={"account": 2}, detail="cswap said no",
                     result={"status": "failed", "detail": "cswap said no", "data": None})
    n = notify.command_not_done("studio", switch, account="work")
    assert (n.title, n.text, n.dedupe_key) == (
        "❌ Not switched to work · studio", "cswap said no",
        f"command:{switch['id']}:failed")
    timed_out = command("stop", "failed", session_id=7, detail="no result within 90 s")
    assert notify.command_not_done("studio", timed_out).text == (
        "studio did not answer in time.")
    continued = command("resume", "expired", session_id=7,
                        args={"stop_external": {"agent_pid": 1}})
    n = notify.command_not_done("studio", continued, "build")
    assert (n.title, n.text) == (
        "❌ Not continued in panel · build",
        "studio is offline, so the request never reached it.")
    handed = command("stop", "expired", session_id=7,
                     args={"session_id": 7, "handoff": {"agent": "claude"}})
    n = notify.command_not_done("studio", handed, "build")
    assert (n.title, n.text) == (
        "❌ Not continued on the Mac · build",
        "studio is offline, so the request never reached it.")
    handed_failed = command("stop", "failed", session_id=7, args=handed["args"],
                            detail="no result within 90 s")
    n = notify.command_not_done("studio", handed_failed, "build")
    assert (n.title, n.text) == (
        "❌ Not continued on the Mac · build", "studio did not answer in time.")
    for row in (command("list_dir", "expired"), command("start", "failed", detail="x"),
                command("resume", "expired"), command("stop", "done")):
        assert notify.command_not_done("studio", row) is None


def test_keys_have_the_exact_shapes():
    assert notify.key_event(7, "e-1") == "platform:7:e:e-1"
    assert notify.key_generation(7, 3, "report") == "platform:7:g3:report"
    assert notify.key_boot(4, BOOT) == "machine:4:boot:2026-11-20T08:30:00+00:00"
    n = notify.restarted("studio", 2, 4, BOOT)
    assert (n.title, n.text, n.dedupe_key, n.facts) == (
        "⚠️ Restarted · studio", "2 sessions ended. Resume them from the panel.",
        "machine:4:boot:2026-11-20T08:30:00+00:00", ())
    assert notify.restarted("studio", 1, 4, BOOT).text == "1 session ended. Resume it from the panel."


def test_one_boot_is_one_key_whatever_its_offset():
    from zoneinfo import ZoneInfo

    for tz in (timezone(timedelta(hours=-5)), ZoneInfo("Europe/Berlin")):
        assert notify.key_boot(4, BOOT.astimezone(tz)) == notify.key_boot(4, BOOT)


def test_open_button_uses_the_public_url(monkeypatch):
    monkeypatch.delenv("WM_PANEL_PUBLIC_URL", raising=False)
    assert notify.open_button(7) == {"text": "Open in panel", "url": "https://agents.murygin.app/sessions/7"}
    monkeypatch.setenv("WM_PANEL_PUBLIC_URL", "https://panel.example.test/")
    assert notify.open_button(9) == {"text": "Open in panel", "url": "https://panel.example.test/sessions/9"}


def test_report_excerpt_is_cut_at_600_characters():
    n = notify.report(view(title="fix tests"), "done", "x" * 601, 2)
    assert (n.title, n.quote, n.dedupe_key) == (
        "✅ Done · fix tests", "x" * 600 + "...", "platform:7:g2:report")
    n = notify.report(view(), "failed", "y" * 600, 2)
    assert (n.title, n.quote) == ("⚠️ Could not finish · Session 7", "y" * 600)


def test_failed_and_ended_texts():
    v = view()
    assert notify.ended(v, "crashed", 3).text == "Claude quit unexpectedly. Resume it from the panel."
    assert notify.ended(v, "vanished").text == "Its terminal closed unexpectedly."
    detail = "The machine did not pick up the start (machine unreachable)."
    n = notify.ended(v, "start_failed", detail)
    assert (n.title, n.text, n.kind, n.silent) == ("❌ Did not start · Session 7", detail, "failed", False)
    for reason in ("stopped", "exited", "rebooted"):
        assert notify.ended(v, reason) is None
    assert notify.ended(v, "vanished").dedupe_key == "platform:7:g2:end"
    assert notify.ended(view(origin="external"), "crashed", 1) is None
    n = notify.failed(v, "stop_failure", "overloaded", "e-9")
    assert (n.text, n.dedupe_key) == ("Claude stopped with an error.", "platform:7:e:e-9")
    p = notify.paused(v, "e-9")
    assert (p.title, p.silent, p.dedupe_key) == (
        "💤 Paused at the usage limit · Session 7", True, "platform:7:e:e-9")


def test_write_passes_buttons_callbacks_and_source_platform(monkeypatch):
    calls = []

    def recorder(conn, title, text, **kw):
        calls.append((conn, title, text, kw))
        return 41, True

    monkeypatch.setattr(notify.db, "insert_notification", recorder)
    monkeypatch.delenv("WM_PANEL_PUBLIC_URL", raising=False)
    n = notify.paused(view(), "e-1")
    assert notify.write("CONN", n, session_id=7) == 41
    conn, title, text, kw = calls[-1]
    assert (conn, title, text) == ("CONN", n.title, n.text)
    assert kw == {
        "facts": ["studio"], "buttons": [notify.open_button(7)], "callbacks": [],
        "silent": True, "dedupe_key": "platform:7:e:e-1", "source": "platform", "session_id": 7,
        "kind": "paused", "quote": None,
    }
    cb = ({"text": "Allow", "data": "ans:7:1:allow"},)
    with_cb = notify.Notice(kind="needs_input", title="t", text="x", dedupe_key="k",
                            silent=False, facts=(), marker_id=1, callbacks=cb)
    notify.write("CONN", with_cb, session_id=7)
    assert calls[-1][3]["callbacks"] == list(cb)
    override = [{"text": "Deny", "data": "ans:7:1:deny"}]
    notify.write("CONN", with_cb, session_id=7, callbacks=override)
    assert calls[-1][3]["callbacks"] == override
    notify.write("CONN", notify.restarted("studio", 2, 4, BOOT), session_id=None)
    assert (calls[-1][3]["buttons"], calls[-1][3]["session_id"]) == ([], None)


def test_every_notice_writes_its_kind(conn, monkeypatch):
    monkeypatch.setattr(commands, "CLAIMED_TIMEOUTS", {"stop": 90, "switch_account": 90},
                        raising=False)
    v = view()
    notices = [
        notify.needs_input(v, "permission", "Allow Bash?", "e-1"),
        notify.report(v, "done", "all green", 2),
        notify.failed(v, "stop_failure", "overloaded", "e-2"),
        notify.ended(v, "crashed", 1),
        notify.paused(v, "e-3"),
        notify.restarted("studio", 2, 4, BOOT),
        notify.command_not_done("studio", command("stop", "expired", session_id=7)),
    ]
    ids = [notify.write(conn, n, session_id=None) for n in notices]
    conn.commit()
    rows = conn.execute(
        "SELECT id, kind FROM notifications WHERE id = ANY(%s) ORDER BY id", (ids,)
    ).fetchall()
    assert [r["kind"] for r in rows] == [n.kind for n in notices]
    assert {n.kind for n in notices} == {
        "needs_input", "report", "failed", "paused", "restarted", "command_not_done"}
    # every kind a builder writes is one the settings can set
    assert {n.kind for n in notices} <= set(tgsettings.KINDS)
