"""The words of every notice core builds: a headline naming the session and the Mac, one line of
meaning, an italic context line and, apart, the content the owner asked for."""

import re
from datetime import UTC, datetime, timedelta

from wm_core import notify, scheduler, schedules, telegram_chats, watchdog
from wm_core.states import Marker, SessionView

BOOT = datetime(2026, 11, 22, 8, 30, tzinfo=UTC)


def view(**overrides) -> SessionView:
    base = {
        "id": 42, "machine_id": 1, "origin": "platform", "state": "running",
        "needs_input_kind": None, "markers": (), "generation": 2, "prompted": True,
        "title": "Fix login bug", "machine_name": "MacBook",
    }
    base.update(overrides)
    return SessionView(**base)


def shown(n: notify.Notice) -> tuple:
    return n.title, n.text, n.quote, n.facts


MAC = ("MacBook",)

NEEDS_INPUT_ROWS = [
    ("permission", "Bash",
     ("⏸️ Needs your OK · Fix login bug", "Claude wants to use Bash.", "", MAC)),
    ("question", "Which database?",
     ("⏸️ Has a question · Fix login bug", "", "Which database?", MAC)),
    ("elicitation", "Pick a color",
     ("⏸️ Needs an answer · Fix login bug", "", "Pick a color", MAC)),
    ("notify", "A sandboxed command needs network access",
     ("⏸️ Needs input · Fix login bug", "A sandboxed command needs network access", "", MAC)),
    ("notify", "Claude is waiting for your input",
     ("⏸️ Needs input · Fix login bug", "", "", MAC)),
    ("quota", "Usage limit reached",
     ("⏸️ Usage limit · Fix login bug",
      "Choose to wait for the reset or switch accounts.", "", MAC)),
    ("ask", "Ship it?", ("⏸️ Asks you · Fix login bug", "", "Ship it?", MAC)),
    ("startup", "",
     ("⏸️ Waiting to start · Fix login bug",
      "Claude did not start on MacBook. Check that it is signed in there.", "", MAC)),
]


def test_needs_input_texts():
    for kind, detail, expected in NEEDS_INPUT_ROWS:
        n = notify.needs_input(view(), kind, detail, "e-1")
        assert (n.kind, n.silent, shown(n)) == ("needs_input", False, expected), (kind, detail)


def test_needs_input_keeps_its_marker_and_buttons():
    marker = Marker(id=3, kind="permission", call_key="k", agent_id=None, tool_name="Bash",
                    options=("allow", "deny"), multi=False, notified=True, text=None,
                    request_id="r1")
    v = view(state="needs_input", needs_input_kind="permission", markers=(marker,))
    n = notify.needs_input(v, "permission", "Bash", "e-1")
    assert n.marker_id == 3 and [c["data"] for c in n.callbacks] == ["ans:42:3:allow",
                                                                      "ans:42:3:deny"]
    assert n.dedupe_key == "platform:42:e:e-1"
    assert notify.needs_input(v, "startup", "", "e-2").dedupe_key == "platform:42:g2:startup"


def test_report_texts():
    done = notify.report(view(), "done", "All green.", 2)
    assert shown(done) == ("✅ Done · Fix login bug", "", "All green.", MAC)
    failed = notify.report(view(), "failed", "Tests broke.", 2)
    assert shown(failed) == ("⚠️ Could not finish · Fix login bug", "", "Tests broke.", MAC)
    assert (done.kind, done.silent, done.dedupe_key) == ("report", False, "platform:42:g2:report")
    assert notify.report(view(), "done", "", 2).quote == ""


def test_failed_texts():
    rows = [
        ("crashed", 1, ("❌ Crashed · Fix login bug",
                        "Claude quit unexpectedly. Resume it from the panel.", "", MAC)),
        ("vanished", None, ("❌ Stopped · Fix login bug", "Its terminal closed unexpectedly.", "", MAC)),
        ("start_failed", "The folder is outside every root.\nSecond line",
         ("❌ Did not start · Fix login bug", "The folder is outside every root.", "", MAC)),
        ("stop_failure", "authentication_failed",
         ("❌ Stopped on an error · Fix login bug", "Claude could not sign in.", "", MAC)),
    ]
    for reason, detail, expected in rows:
        n = notify.failed(view(), reason, detail, "e-1")
        assert (n.kind, n.silent, shown(n)) == ("failed", False, expected), reason
    assert notify.failed(view(title=None), "start_failed", "", 2).text == "Claude did not start."
    long = notify.failed(view(), "start_failed", "x" * 300, 2)
    assert len(long.text) == notify.REASON_CHARS


def test_paused_text():
    n = notify.paused(view(), "e-1")
    assert (n.kind, n.silent, shown(n)) == (
        "paused", True,
        ("💤 Paused at the usage limit · Fix login bug",
         "It can go on after the limit resets, or on another account.", "", MAC))


def test_restarted_text():
    n = notify.restarted("MacBook", 2, 4, BOOT)
    assert shown(n) == ("⚠️ Restarted · MacBook", "2 sessions ended. Resume them from the panel.",
                        "", ())
    assert notify.restarted("MacBook", 1, 4, BOOT).text == "1 session ended. Resume it from the panel."


def _command(type_, status, **over):
    return {"id": 9, "type": type_, "status": status, "session_id": 42, "args": {},
            "result": None, "detail": None, **over}


def test_command_not_done_texts():
    stop = notify.command_not_done
    rows = [
        (stop("MacBook", _command("stop", "expired"), "Fix login bug"),
         ("❌ Not stopped · Fix login bug", "MacBook is offline, so the stop never reached it.")),
        (stop("MacBook", _command("stop", "failed"), "Fix login bug"),
         ("❌ Not stopped · Fix login bug", "MacBook did not answer in time.")),
        (stop("MacBook", _command("stop", "failed", result={"status": "failed"},
                                  detail="Not running.\nmore"), "Fix login bug"),
         ("❌ Not stopped · Fix login bug", "Not running.")),
        (stop("MacBook", _command("worktree_remove", "expired"), "Fix login bug"),
         ("❌ Worktree not removed · Fix login bug",
          "MacBook is offline, so the removal never reached it.")),
        (stop("MacBook", _command("worktree_remove", "failed"), "Fix login bug"),
         ("❌ Worktree not removed · Fix login bug", "MacBook did not answer in time.")),
        (stop("MacBook", _command("worktree_remove", "failed", result={"status": "failed"},
                                  detail="It has changes."), "Fix login bug"),
         ("❌ Worktree not removed · Fix login bug", "It has changes.")),
        (stop("MacBook", _command("switch_account", "expired", args={"account": 2}), None, "work"),
         ("❌ Not switched to work · MacBook",
          "MacBook is offline, so the switch never reached it.")),
        (stop("MacBook", _command("switch_account", "failed", args={"account": 2}), None, "work"),
         ("❌ Not switched to work · MacBook", "MacBook did not answer in time.")),
    ]
    for notice, expected in rows:
        assert (notice.title, notice.text, notice.quote, notice.facts) == (*expected, "", ())
        silent = notice.title.startswith("❌ Worktree not removed")
        assert (notice.kind, notice.silent) == ("command_not_done", silent)


def test_machine_down_and_back_texts():
    down = notify.machine_down("MacBook", "10:42", "15 min", "k1")
    assert (down.kind, down.silent, down.source, down.dedupe_key) == (
        "machine_down", False, "scheduler", "k1")
    assert shown(down) == (
        "🔴 Offline · MacBook",
        DOWN, "", ())
    back = notify.machine_back("MacBook", "32 min", "k2")
    assert (back.kind, back.silent, back.source) == ("machine_back", True, "scheduler")
    assert shown(back) == ("🟢 Back online · MacBook", "It was offline for 32 min.", "", ())


EXPIRED = (
    "Its watchdog did not pick it up within 15 minutes - it may not be running. Check the Mac."
)
GAVE_UP = (
    "The watchdog restarted it 3 times in an hour and stopped trying. "
    "Start it from here, the panel or the Mac."
)
DOWN = (
    "No word from its Mooring agent since 10:42 (15 min). "
    "Its sessions show as unknown until it is back."
)


def _row(command, tag=None, summary=None):
    return {"command": command, "args": {"tag": tag} if tag else {}, "summary": summary}


def test_watchdog_command_texts():
    texts = watchdog.command_texts
    update = _row("update", "v0.6.0")
    table = [
        (update, "requested", "⏳ Updating to 0.6.0 · MacBook", "Waiting for MacBook's watchdog to pick it up."),
        (update, "claimed", "⏳ Updating to 0.6.0 · MacBook",
         "Installing - the agent restarts when it is done."),
        (update, "done", "✅ Updated to 0.6.0 · MacBook", "The agent runs the new version."),
        (update, "failed", "❌ Update to 0.6.0 failed · MacBook", "Installing failed."),
        (update, "expired", "❌ Update to 0.6.0 not picked up · MacBook",
         EXPIRED),
        (_row("restart"), "requested", "⏳ Restarting the agent · MacBook",
         "Waiting for MacBook's watchdog to pick it up."),
        (_row("restart"), "claimed", "⏳ Restarting the agent · MacBook", "Working on it."),
        (_row("restart"), "done", "✅ Agent restarted · MacBook", ""),
        (_row("restart"), "failed", "❌ Agent restart failed · MacBook", "It did not work."),
        (_row("restart"), "expired", "❌ Agent restart not picked up · MacBook",
         EXPIRED),
        (_row("start"), "claimed", "⏳ Starting the agent · MacBook", "Working on it."),
        (_row("start"), "done", "✅ Agent started · MacBook", ""),
        (_row("start"), "failed", "❌ Agent start failed · MacBook", "It did not work."),
        (_row("start"), "expired", "❌ Agent start not picked up · MacBook",
         EXPIRED),
        (_row("stop"), "claimed", "⏳ Stopping the agent · MacBook", "Working on it."),
        (_row("stop"), "done", "✅ Agent stopped · MacBook",
         "Sessions keep running in tmux; start it again from here, the panel or the Mac."),
        (_row("stop"), "failed", "❌ Agent stop failed · MacBook", "It did not work."),
        (_row("stop"), "expired", "❌ Agent stop not picked up · MacBook",
         EXPIRED),
    ]
    for row, step, title, text in table:
        assert texts("MacBook", row, step) == (title, text), (row["command"], step)


def test_a_05_watchdog_failure_gets_the_plain_line():
    # a 0.5 watchdog sends no summary: the notice says the plain line, never the step log
    update = _row("update", "v0.6.0", summary=None)
    assert watchdog.command_texts("MacBook", update, "failed")[1] == "Installing failed."
    assert watchdog.command_texts("MacBook", _row("stop"), "failed")[1] == "It did not work."
    row = {"command": "restart", "args": {}}
    assert watchdog.command_texts("MacBook", row, "failed")[1] == "It did not work."
    said = _row("update", "v0.6.0", summary="Installing the release failed. MacBook still runs 0.5.0.")
    assert watchdog.command_texts("MacBook", said, "failed")[1] == (
        "Installing the release failed. MacBook still runs 0.5.0.")


def test_watchdog_event_texts():
    texts = watchdog.event_texts
    rows = [
        ("restarted", {"ok": True}, None, "✅ Agent restarted · MacBook",
         "It had stopped responding; the watchdog restarted it."),
        ("restarted", {"ok": False}, None, "❌ Agent restart failed · MacBook",
         "The watchdog tries again on its next pass."),
        ("gave_up", {"restarts": 3}, None, "⚠️ Agent keeps stopping · MacBook",
         GAVE_UP),
        ("launcher_fallback", None, None, "⚠️ Agent starts without Mooring · MacBook",
         "Mooring.app is gone from the Mac, so the agent now starts directly."),
        ("disk_full", None, "The disk is full.\nmore", "⚠️ Watchdog: disk full · MacBook",
         "The disk is full."),
        ("disk_full", None, None, "⚠️ Watchdog: disk full · MacBook", ""),
    ]
    for type_, payload, detail, title, text in rows:
        assert texts("MacBook", type_, payload, detail) == (title, text), (type_, payload)


def _noticed(monkeypatch, fn, *args):
    seen = []
    monkeypatch.setattr(schedules.notify, "write",
                        lambda conn, notice, **kw: seen.append(notice))
    fn(None, *args)
    return seen[0]


SCHEDULE = {"id": 5, "name": "Daily review", "tz": "America/New_York"}
STUDIO = {"name": "MacBook"}
DUE = datetime(2026, 11, 23, 14, 0, tzinfo=UTC)  # Mon 09:00 in New York
NOW_SAME_DAY = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)


def test_schedule_texts(monkeypatch):
    started = _noticed(monkeypatch, schedules._notify_started, SCHEDULE, STUDIO, 1, 42)
    assert (started.kind, started.silent, shown(started)) == (
        "schedule", True, ("▶️ Started · Daily review", "", "", MAC))
    skipped = _noticed(monkeypatch, schedules._notify_skipped, SCHEDULE, 1, 41)
    assert (skipped.kind, skipped.silent, shown(skipped)) == (
        "schedule", True, ("⏭️ Skipped · Daily review", "The previous run is still going.", "", ()))
    rows = [
        ("offline", "", "MacBook was offline at 09:00."),
        ("core_down", "", "Mooring's server was down at 09:00."),
        ("removed", "", "Its machine was removed."),
        ("failed", "The folder is outside every root.\nx", "The folder is outside every root."),
    ]
    for cause, detail, text in rows:
        n = _noticed(monkeypatch, schedules._notify_missed, SCHEDULE, STUDIO, 1, "missed", DUE,
                     NOW_SAME_DAY, cause, detail)
        assert (n.kind, n.silent, shown(n)) == (
            "schedule_missed", False, ("❌ Did not run · Daily review", text, "", ())), cause


def test_untitled_session_is_session_42():
    assert notify.name_of(view(title=None)) == "Session 42"
    assert notify.name_of(view(title="  ")) == "Session 42"
    assert notify.name_of(view(title="Fix login bug\nsecond line")) == "Fix login bug"
    assert notify.needs_input(view(title=None), "ask", "Ship it?", "e-1").title == "⏸️ Asks you · Session 42"
    assert notify.report(view(title=None), "done", "ok", 2).title == "✅ Done · Session 42"
    note = notify.command_not_done("MacBook", _command("stop", "expired"), None)
    assert note.title == "❌ Not stopped · Session 42"


def test_switch_names_label_then_local_part_then_account_n():
    accounts = [
        {"agent": "claude", "id": 1, "label": "work"},
        {"agent": "claude", "id": 2, "label": "second@example.com"},
        {"agent": "claude", "id": 3, "label": ""},
        {"agent": "codex", "id": 4, "label": "codex four"},
    ]
    assert notify.account_name(accounts, 1) == "work"
    assert notify.account_name(accounts, 2) == "second"
    assert notify.account_name(accounts, 3) == "account 3"
    assert notify.account_name(accounts, 9) == "account 9"
    assert notify.account_name(None, 2) == "account 2"
    # an account is named within its agent: a switch is Claude's
    assert notify.account_name(accounts, 4) == "account 4"
    assert notify.account_name(accounts, 4, "codex") == "codex four"


def test_weekday_added_only_when_not_today_in_the_owner_zone():
    zone = scheduler.OWNER_TZ
    # 03:00 UTC on Mon Nov 23 is still Sunday evening in New York
    now = datetime(2026, 11, 23, 3, 0, tzinfo=UTC)
    assert notify.clock(datetime(2026, 11, 22, 15, 42, tzinfo=UTC), zone, now) == "10:42"
    assert notify.clock(datetime(2026, 11, 21, 15, 42, tzinfo=UTC), zone, now) == "Sat 10:42"
    assert notify.clock(datetime(2026, 11, 23, 14, 0, tzinfo=UTC), zone, now) == "Mon 09:00"
    # a due time on another day shows its weekday in the schedule's own words
    n = schedules._missed_text(SCHEDULE, STUDIO, DUE, DUE + timedelta(days=1), "offline", "")
    assert n == "MacBook was offline at Mon 09:00."


def test_times_use_the_owner_zone_not_utc():
    zone = scheduler.OWNER_TZ
    now = datetime(2026, 11, 22, 16, 0, tzinfo=UTC)
    assert notify.clock(datetime(2026, 11, 22, 15, 42, tzinfo=UTC), zone, now) == "10:42"
    summer = datetime(2026, 7, 22, 15, 42, tzinfo=UTC)
    assert notify.clock(summer, zone, summer) == "11:42"
    sched = {**SCHEDULE, "tz": "Europe/Berlin"}
    text = schedules._missed_text(sched, STUDIO, DUE, NOW_SAME_DAY, "core_down", "")
    assert text == "Mooring's server was down at 15:00."


def test_stop_failure_table_and_unknown_value():
    assert notify.STOP_FAILURE_TEXTS["authentication_failed"].format(agent="Claude") == (
        "Claude could not sign in.")
    assert notify.STOP_FAILURE_TEXTS["billing_error"] == "The account has a billing problem."
    assert notify.STOP_FAILURE_TEXTS["server_error"] == "Anthropic's servers had a problem."
    for error in notify.STOP_FAILURE_TEXTS:
        n = notify.failed(view(), "stop_failure", error, "e-1")
        assert n.text == notify.STOP_FAILURE_TEXTS[error].format(agent="Claude")
        assert len(n.text) <= notify.MEANING_CHARS
    for unknown in ("overloaded", "", None, 7):
        assert notify.failed(view(), "stop_failure", unknown, "e-1").text == (
            "Claude stopped with an error.")


def test_notices_name_the_sessions_agent():
    codex = view(agent="codex")
    assert notify.needs_input(codex, "permission", "Bash", "e-1").text == "Codex wants to use Bash."
    assert notify.needs_input(codex, "startup", "", "e-1").text == (
        "Codex did not start on MacBook. Check that it is signed in there.")
    assert notify.failed(codex, "crashed", 1, "e-1").text == (
        "Codex quit unexpectedly. Resume it from the panel.")
    assert notify.failed(codex, "start_failed", "", "e-1").text == "Codex did not start."
    assert notify.failed(codex, "stop_failure", "authentication_failed", "e-1").text == (
        "Codex could not sign in.")
    assert notify.failed(codex, "stop_failure", "weird", "e-1").text == (
        "Codex stopped with an error.")
    # an agent without a display label is named as the Mac reports it
    other = view(agent="open-code")
    assert notify.needs_input(other, "permission", "Bash", "e-1").text == (
        "open-code wants to use Bash.")
    assert notify.agent_label("claude") == "Claude"


def test_quote_cut_at_600():
    assert notify.quote_of("x" * 600) == "x" * 600
    assert notify.quote_of("x" * 601) == "x" * 600 + "..."
    assert notify.needs_input(view(), "question", "q" * 700, "e-1").quote == "q" * 600 + "..."
    assert notify.report(view(), "done", "s" * 700, 2).quote == "s" * 600 + "..."
    assert notify.quote_of(None) == ""


FORBIDDEN = [r"rc=", r"cs-", r"#\d", r"http", r"launchctl", r"/Users", r"~/"]
EMOJIS = (notify.WAITING, notify.FAILED, notify.WARNING, notify.OFFLINE, notify.DONE,
          notify.BACK, notify.PROGRESS, notify.STARTED, notify.SKIPPED, notify.PAUSED,
          notify.INFO)
EMOJI = re.compile("|".join(map(re.escape, EMOJIS)))
HEADLINE = re.compile(f"(?:{EMOJI.pattern}) [A-Z][^·]* · [^·]+")


def test_no_built_text_carries_codes_ids_urls_or_paths(monkeypatch):
    built = []
    for kind, detail, _ in NEEDS_INPUT_ROWS:
        built.append(notify.needs_input(view(), kind, detail, "e-1"))
        built.append(notify.needs_input(view(title=None), kind, detail, "e-1"))
    for status in ("done", "failed"):
        built.append(notify.report(view(), status, "All green.", 2))
    for reason, detail in [("crashed", 1), ("vanished", None), ("start_failed", "No such folder."),
                           ("start_failed", ""), *(("stop_failure", e) for e in
                                                   (*notify.STOP_FAILURE_TEXTS, "weird"))]:
        built.append(notify.failed(view(), reason, detail, "e-1"))
    built += [notify.paused(view(), "e-1"), notify.restarted("MacBook", 2, 4, BOOT),
              notify.restarted("MacBook", 1, 4, BOOT),
              notify.machine_down("MacBook", "10:42", "15 min", "k"),
              notify.machine_back("MacBook", "32 min", "k")]
    for type_ in ("stop", "worktree_remove", "switch_account"):
        for status, extra in (("expired", {}), ("failed", {}),
                              ("failed", {"result": {"status": "failed"}, "detail": "Busy."})):
            built.append(notify.command_not_done(
                "MacBook", _command(type_, status, args={"account": 2}, **extra),
                "Fix login bug", "work"))
    built.append(_noticed(monkeypatch, schedules._notify_started, SCHEDULE, STUDIO, 1, 42))
    built.append(_noticed(monkeypatch, schedules._notify_skipped, SCHEDULE, 1, 41))
    for cause in ("offline", "core_down", "busy", "removed", "failed"):
        built.append(_noticed(monkeypatch, schedules._notify_missed, SCHEDULE, STUDIO, 1,
                              "missed", DUE, NOW_SAME_DAY, cause, "No such folder."))
    titles = [n.title for n in built]
    texts = [n.text for n in built] + [f for n in built for f in n.facts]
    for command in watchdog.COMMANDS:
        for step in ("requested", "claimed", "done", "failed", "expired"):
            row = _row(command, "v0.6.0" if command == "update" else None)
            title, text = watchdog.command_texts("MacBook", row, step)
            titles.append(title)
            texts.append(text)
    for type_, payload in [("restarted", {"ok": True}), ("restarted", {"ok": False}),
                           ("gave_up", None), ("launcher_fallback", None), ("other", None)]:
        title, text = watchdog.event_texts("MacBook", type_, payload, None)
        titles.append(title)
        texts.append(text)
    titles += [telegram_chats.LINKED_NOTICE[0], telegram_chats.UNLINKED_NOTICE[0],
               telegram_chats.TEST_NOTICE[0]]
    for title in titles:
        # one emoji, only at the start, then the status in words and the subject
        assert HEADLINE.fullmatch(title), title
        assert not EMOJI.search(title.split(" ", 1)[1]), title
    texts += titles
    assert texts and all(isinstance(t, str) for t in texts)
    for text in texts:
        for pattern in FORBIDDEN:
            assert not re.search(pattern, text), (pattern, text)
        assert len(text.splitlines()) <= 1, text


def test_meaning_stays_one_line_of_at_most_200():
    noisy = "first line\n" + "x" * 500
    for n in (notify.needs_input(view(), "notify", noisy, "e-1"),
              notify.failed(view(), "start_failed", noisy, 2),
              notify.command_not_done("MacBook", _command("stop", "failed", result={"s": 1},
                                                          detail=noisy))):
        assert "\n" not in n.text and len(n.text) <= notify.MEANING_CHARS


def test_a_written_notice_stores_its_quote(conn):
    note = notify.needs_input(view(), "question", "Which database?", "e-1")
    nid = notify.write(conn, note, session_id=None)
    plain = notify.write(conn, notify.paused(view(), "e-2"), session_id=None)
    conn.commit()
    rows = {r["id"]: r for r in conn.execute("SELECT id, text, quote FROM notifications")}
    assert (rows[nid]["text"], rows[nid]["quote"]) == ("", "Which database?")
    assert rows[plain]["quote"] is None


DIRTY = (
    "launchctl bootstrap gui/501 /Users/ann/Library/LaunchAgents/x.plist: rc=5 (see "
    "https://example.com/help) for cs-42 #12 at ~/.local/state, git@github.com:o/r.git\n"
    "second line"
)


def test_plain_line_drops_urls_paths_codes_labels_and_ids():
    assert notify.plain_line("No such folder: /Users/ann/src/app.") == "No such folder"
    assert notify.plain_line("uv tool install rc=1") == "uv tool install"
    assert notify.plain_line("exit code 3 from the hook") == "from the hook"
    assert notify.plain_line("/Users/ann/x\nThe disk is full.") == "The disk is full."
    assert notify.plain_line("https://example.com/a\n~/x rc=2") == ""
    assert notify.plain_line("Use start/stop and 50/50 odds.") == "Use start/stop and 50/50 odds."
    assert notify.plain_line(None) == "" and len(notify.plain_line("word " * 100)) <= 160


def test_plain_line_keeps_a_lone_slash_command():
    assert notify.plain_line("run claude /login") == "run claude /login"
    assert notify.plain_line("Not signed in: run /login, then try again.") == (
        "Not signed in: run /login, then try again.")
    assert notify.plain_line("run claude /login in /Users/ann/src") == "run claude /login in"


def test_supplied_detail_never_brings_a_code_id_url_or_path(monkeypatch):
    built = [
        notify.needs_input(view(), "notify", DIRTY, "e-1"),
        notify.failed(view(), "start_failed", DIRTY, "e-1"),
        notify.command_not_done("MacBook", _command("stop", "failed", result={"s": 1},
                                                    detail=DIRTY)),
        _noticed(monkeypatch, schedules._notify_missed, SCHEDULE, STUDIO, 1, "missed", DUE,
                 NOW_SAME_DAY, "failed", DIRTY),
    ]
    texts = [n.text for n in built]
    texts.append(watchdog.command_texts("MacBook", _row("update", "v0.6.0", DIRTY), "failed")[1])
    texts.append(watchdog.event_texts("MacBook", "disk_full", None, DIRTY)[1])
    for text in texts:
        assert text, texts
        for pattern in FORBIDDEN:
            assert not re.search(pattern, text), (pattern, text)
    # a detail that is nothing but noise falls back to the plain line
    noise = "https://example.com/x rc=1"
    assert notify.failed(view(), "start_failed", noise, "e-1").text == "Claude did not start."
    assert watchdog.command_texts("MacBook", _row("stop", None, noise), "failed")[1] == (
        "It did not work.")
