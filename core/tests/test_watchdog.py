"""The per-machine watchdog: command queue, ledger, heartbeat and the routes in front of them.

Re-keyed from AW/bot/tests/test_watchdog.py (names kept where the behaviour is the same).
"""

import json
from datetime import timedelta

import psycopg
import pytest
from conftest import TEST_DSN
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, assert_other_machine_refused, call, make_machine
from psycopg.rows import dict_row

from wm_core import http, outbox, push, scheduler, tgsettings, watchdog

CLAIM = "/api/machine/watchdog/commands/claim"
BEAT = "/api/machine/watchdog/heartbeat"
EVENTS = "/api/machine/watchdog/events"


def notifications(conn):
    return conn.execute(
        "SELECT session_id, title, text, source FROM notifications ORDER BY id"
    ).fetchall()


def events(conn, machine_id=None):
    if machine_id is None:
        return conn.execute(
            "SELECT actor, type, command_id, payload FROM watchdog_events ORDER BY id"
        ).fetchall()
    return conn.execute(
        "SELECT actor, type, command_id, payload FROM watchdog_events "
        "WHERE machine_id = %s ORDER BY id",
        (machine_id,),
    ).fetchall()


def age(conn, command_id, minutes):
    conn.execute(
        "UPDATE watchdog_commands SET requested_at = now() - make_interval(mins => %s) "
        "WHERE id = %s",
        (minutes, command_id),
    )
    conn.commit()


def wd(conn, name="A"):
    mid, token = make_machine(conn, name, has_watchdog=True)
    return mid, token


def ask(conn, mid, command="restart", actor="panel"):
    return watchdog.request(
        conn, mid, command, actor, {"tag": "v0.2.0"} if command == "update" else None
    )


# --- the module ---------------------------------------------------------------


def test_a_request_creates_one_pending_command_and_tells_the_owner(conn):
    mid, _ = wd(conn, "studio")
    out = ask(conn, mid)
    conn.commit()

    assert out["created"] is True
    assert out["command"]["status"] == "pending"
    assert out["command"]["requested_by"] == "panel"
    assert out["command"]["args"] == {}
    assert [(e["actor"], e["type"], e["command_id"]) for e in events(conn)] == [
        ("panel", "requested", out["command"]["id"])
    ]
    [note] = notifications(conn)
    assert note["source"] == "watchdog"
    assert note["title"] == "⏳ Restarting the agent · studio"


def test_every_watchdog_notification_carries_the_watchdog_kind_and_can_be_off(conn):
    conn.execute("INSERT INTO telegram_chats (chat_id, title, linked_by) VALUES (1001, 't', 'panel')")
    mid, _ = wd(conn, "studio")
    command = ask(conn, mid)["command"]
    watchdog.report_event(conn, mid, "restarted", {"reason": "alive stale"}, None, "restarted")
    conn.commit()
    kinds = conn.execute("SELECT source, kind FROM notifications ORDER BY id").fetchall()
    assert [(k["source"], k["kind"]) for k in kinds] == [("watchdog", "watchdog")] * 2
    assert "watchdog" in tgsettings.KINDS and "watchdog" not in tgsettings.NEVER_OFF
    status, _ = call(conn, "PUT", "/api/telegram/settings", TELEGRAM_TOKEN,
                     {"kinds": {"watchdog": "off"}})
    assert status == 200
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1] == {"notification": None}
    suppressed = conn.execute(
        "SELECT count(*) AS n FROM notification_deliveries WHERE suppressed_at IS NOT NULL"
    ).fetchone()
    assert suppressed["n"] == 2 and command["status"] == "pending"


def test_an_identical_pending_command_is_returned_not_duplicated(conn):
    mid, _ = wd(conn)
    first = ask(conn, mid)
    second = ask(conn, mid, actor="telegram")
    conn.commit()

    assert second["created"] is False
    assert second["command"]["id"] == first["command"]["id"]
    assert conn.execute("SELECT count(*) AS n FROM watchdog_commands").fetchone()["n"] == 1
    assert len(events(conn)) == 1
    assert len(notifications(conn)) == 1


def test_a_second_update_returns_the_pending_one_whatever_its_tag(conn):
    mid, _ = wd(conn)
    first = watchdog.request(conn, mid, "update", "panel", {"tag": "v0.2.0"})
    second = watchdog.request(conn, mid, "update", "panel", {"tag": "v0.3.0"})
    assert second["created"] is False
    assert second["command"]["id"] == first["command"]["id"]
    assert second["command"]["args"] == {"tag": "v0.2.0"}


def test_the_same_command_on_two_machines_is_two_rows(conn):
    a, _ = wd(conn, "A")
    b, _ = wd(conn, "B")
    assert ask(conn, a)["created"] is True
    assert ask(conn, b)["created"] is True


def test_a_duplicate_press_that_races_the_claim_returns_the_claimed_row(conn):
    """The press's INSERT meets the pending row and the watchdog's claim commits before the
    press reads it back; the read must still find the (now claimed) row, not None."""
    mid, _ = wd(conn)
    first = ask(conn, mid)
    conn.commit()
    other = psycopg.connect(TEST_DSN, row_factory=dict_row)

    class ClaimedInBetween:
        def execute(self, sql, params=None):
            result = conn.execute(sql, params)
            if sql.startswith("INSERT INTO watchdog_commands"):
                watchdog.claim(other, mid)
                other.commit()
            return result

    try:
        out = watchdog.request(ClaimedInBetween(), mid, "restart", "panel")
    finally:
        other.close()
    assert out["created"] is False
    assert (out["command"]["id"], out["command"]["status"]) == (first["command"]["id"], "claimed")
    conn.rollback()


def test_a_different_command_is_its_own_row(conn):
    mid, _ = wd(conn)
    a = ask(conn, mid, "restart")
    b = ask(conn, mid, "update")
    assert b["created"] is True
    assert a["command"]["id"] != b["command"]["id"]


def test_the_database_holds_one_pending_row_per_machine_and_command(conn):
    mid, _ = wd(conn)
    conn.execute(
        "INSERT INTO watchdog_commands (machine_id, command, requested_by) VALUES (%s, 'stop', 'x')",
        (mid,),
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(
            "INSERT INTO watchdog_commands (machine_id, command, requested_by) "
            "VALUES (%s, 'stop', 'y')",
            (mid,),
        )
    conn.rollback()


def test_an_unknown_command_is_refused(conn):
    mid, _ = wd(conn)
    with pytest.raises(ValueError):
        watchdog.request(conn, mid, "reboot", "panel")


def test_claim_takes_the_oldest_pending_command_one_at_a_time(conn):
    mid, _ = wd(conn)
    a = ask(conn, mid, "stop")
    b = ask(conn, mid, "start")
    conn.commit()

    first = watchdog.claim(conn, mid)
    second = watchdog.claim(conn, mid)
    third = watchdog.claim(conn, mid)
    conn.commit()

    assert (first["id"], first["status"]) == (a["command"]["id"], "claimed")
    assert first["claimed_at"] is not None
    assert second["id"] == b["command"]["id"]
    assert third is None
    assert [e["type"] for e in events(conn)] == ["requested", "requested", "claimed", "claimed"]
    assert events(conn)[2]["actor"] == "watchdog"


def test_a_claimed_command_frees_the_slot_for_a_new_request(conn):
    mid, _ = wd(conn)
    first = ask(conn, mid)
    watchdog.claim(conn, mid)
    second = ask(conn, mid)
    assert second["created"] is True
    assert second["command"]["id"] != first["command"]["id"]


def test_a_pending_command_older_than_15_minutes_expires_instead_of_running(conn):
    mid, _ = wd(conn, "studio")
    row = ask(conn, mid)["command"]
    conn.commit()
    age(conn, row["id"], watchdog.PENDING_TTL_MINUTES + 1)

    assert watchdog.claim(conn, mid) is None
    conn.commit()

    stored = conn.execute("SELECT * FROM watchdog_commands WHERE id = %s", (row["id"],)).fetchone()
    assert stored["status"] == "expired"
    assert stored["finished_at"] is not None
    assert [(e["actor"], e["type"]) for e in events(conn)] == [
        ("panel", "requested"),
        ("core", "expired"),
    ]
    last = notifications(conn)[-1]
    assert last["title"] == "❌ Agent restart not picked up · studio"
    assert last["text"] == (
        "Its watchdog did not pick it up within 15 minutes - it may not be running. "
        "Check the Mac.")


def test_a_command_just_inside_the_window_still_runs(conn):
    mid, _ = wd(conn)
    row = ask(conn, mid)["command"]
    conn.commit()
    age(conn, row["id"], watchdog.PENDING_TTL_MINUTES - 1)
    assert watchdog.claim(conn, mid)["id"] == row["id"]


def test_an_expired_command_does_not_block_a_fresh_request(conn):
    mid, _ = wd(conn)
    old = ask(conn, mid)["command"]
    conn.commit()
    age(conn, old["id"], 60)
    new = ask(conn, mid)
    assert new["created"] is True
    assert new["command"]["id"] != old["id"]


def test_the_scheduler_tick_expires_a_command_a_dead_watchdog_never_claims(conn):
    mid, _ = wd(conn)
    row = ask(conn, mid)["command"]
    conn.commit()
    age(conn, row["id"], 30)

    logs = []
    scheduler.run_tick(conn, http.utcnow(), {}, logs.append)
    conn.commit()
    assert logs == []

    assert (
        conn.execute("SELECT status FROM watchdog_commands WHERE id = %s", (row["id"],)).fetchone()[
            "status"
        ]
        == "expired"
    )


def test_a_claimed_command_is_never_expired(conn):
    mid, _ = wd(conn)
    row = ask(conn, mid, "update")["command"]
    watchdog.claim(conn, mid)
    conn.commit()
    age(conn, row["id"], 120)
    watchdog.expire_stale(conn)
    assert (
        conn.execute("SELECT status FROM watchdog_commands WHERE id = %s", (row["id"],)).fetchone()[
            "status"
        ]
        == "claimed"
    )


def test_finish_records_the_result_and_tells_the_owner(conn):
    mid, _ = wd(conn, "studio")
    row = ask(conn, mid)["command"]
    watchdog.claim(conn, mid)

    done = watchdog.finish(conn, mid, row["id"], "done", "kickstarted pid 412")
    conn.commit()

    assert done["status"] == "done"
    assert done["detail"] == "kickstarted pid 412"
    assert done["finished_at"] is not None
    assert events(conn)[-1]["type"] == "done"
    assert notifications(conn)[-1]["title"] == "✅ Agent restarted · studio"
    assert "kickstarted" not in notifications(conn)[-1]["text"]


def test_a_failed_result_says_so(conn):
    mid, _ = wd(conn)
    row = ask(conn, mid, "update")["command"]
    watchdog.claim(conn, mid)
    failed = watchdog.finish(conn, mid, row["id"], "failed", "git fetch: no such tag")
    assert failed["status"] == "failed"
    assert notifications(conn)[-1]["text"] == "Installing failed."
    assert "git fetch" not in notifications(conn)[-1]["text"]


def test_a_repeated_result_is_idempotent(conn):
    mid, _ = wd(conn)
    row = ask(conn, mid)["command"]
    watchdog.claim(conn, mid)
    watchdog.finish(conn, mid, row["id"], "done", None)
    again = watchdog.finish(conn, mid, row["id"], "done", None)
    assert again["status"] == "done"
    assert [e["type"] for e in events(conn)].count("done") == 1


@pytest.mark.parametrize("setup", ["pending", "expired", "failed"])
def test_a_result_for_a_command_the_watchdog_does_not_hold_is_refused(conn, setup):
    mid, _ = wd(conn)
    row = ask(conn, mid)["command"]
    if setup == "expired":
        conn.commit()
        age(conn, row["id"], 60)
        watchdog.expire_stale(conn)
    if setup == "failed":
        watchdog.claim(conn, mid)
        watchdog.finish(conn, mid, row["id"], "failed", None)
    with pytest.raises(watchdog.CommandStateError):
        watchdog.finish(conn, mid, row["id"], "done", None)


def test_finish_answers_none_for_no_such_command(conn):
    mid, _ = wd(conn)
    assert watchdog.finish(conn, mid, 999, "done", None) is None


def test_the_heartbeat_upserts_one_row_per_machine(conn):
    mid, _ = wd(conn)
    watchdog.record_heartbeat(conn, mid, "1", 10, {"agent": {"loaded": True}})
    watchdog.record_heartbeat(conn, mid, "1", 11, {"agent": {"loaded": False}})
    conn.commit()
    rows = conn.execute("SELECT * FROM watchdog_heartbeat").fetchall()
    assert len(rows) == 1
    assert rows[0]["pid"] == 11
    assert rows[0]["state"] == {"agent": {"loaded": False}}


def test_the_age_is_none_until_this_machine_beats_and_ignores_the_others(conn):
    a, _ = wd(conn, "A")
    b, _ = wd(conn, "B")
    assert watchdog.heartbeat_age_seconds(conn, a) is None
    watchdog.record_heartbeat(conn, b, "1", 2, {})
    conn.commit()
    assert watchdog.heartbeat_age_seconds(conn, a) is None
    watchdog.record_heartbeat(conn, a, "1", 1, {})
    conn.execute(
        "UPDATE watchdog_heartbeat SET at = now() - interval '1 hour' WHERE machine_id = %s", (a,)
    )
    conn.commit()
    assert 3590 < watchdog.heartbeat_age_seconds(conn, a) < 3610
    assert watchdog.heartbeat_age_seconds(conn, b) < 5


def test_status_carries_the_beat_the_commands_and_the_ledger(conn):
    mid, _ = wd(conn)
    assert watchdog.status(conn, mid) == {
        "heartbeat": None,
        "commands": [],
        "events": [],
        "pending_ttl_seconds": 900,
    }
    watchdog.record_heartbeat(conn, mid, "7", 99, {"docker_up": True})
    row = ask(conn, mid)["command"]
    conn.commit()

    out = watchdog.status(conn, mid)
    json.dumps(out)
    assert set(out["heartbeat"]) == {"at", "age_seconds", "version", "pid", "state"}
    assert out["heartbeat"]["state"] == {"docker_up": True}
    assert 0 <= out["heartbeat"]["age_seconds"] < 5
    assert [c["id"] for c in out["commands"]] == [row["id"]]
    assert out["events"][0]["type"] == "requested"


def test_status_is_per_machine(conn):
    a, _ = wd(conn, "A")
    b, _ = wd(conn, "B")
    watchdog.record_heartbeat(conn, a, "1", 5, {})
    ask(conn, a)
    watchdog.report_event(conn, a, "restarted", None, None, None)
    conn.commit()

    seen_by_b = watchdog.status(conn, b)
    assert seen_by_b["heartbeat"] is None
    assert seen_by_b["commands"] == []
    assert seen_by_b["events"] == []
    seen_by_a = watchdog.status(conn, a)
    assert seen_by_a["heartbeat"]["pid"] == 5
    assert len(seen_by_a["commands"]) == 1
    assert len(seen_by_a["events"]) == 2


def test_a_reported_event_lands_on_the_ledger_and_in_the_outbox(conn):
    mid, _ = wd(conn, "studio")
    watchdog.report_event(
        conn,
        mid,
        "restarted",
        {"reason": "alive stale"},
        None,
        "agent restarted: alive file 340 s old",
    )
    conn.commit()
    [e] = events(conn)
    assert (e["actor"], e["type"], e["payload"]) == (
        "watchdog",
        "restarted",
        {"reason": "alive stale"},
    )
    [note] = notifications(conn)
    assert note["text"] == "It had stopped responding; the watchdog restarted it."
    assert note["title"] == "✅ Agent restarted · studio"


def test_an_event_naming_another_machines_command_is_a_lookup_error(conn):
    a, _ = wd(conn, "A")
    b, _ = wd(conn, "B")
    cid = ask(conn, a)["command"]["id"]
    with pytest.raises(LookupError):
        watchdog.report_event(conn, b, "restarted", None, cid, None)


# --- the routes ---------------------------------------------------------------


def test_watchdog_routes_refuse_a_machine_without_has_watchdog(conn):
    _, token = make_machine(conn, "A", has_watchdog=False)
    for path in (CLAIM, BEAT, EVENTS, "/api/machine/watchdog/commands/1/result"):
        status, _ = call(
            conn,
            "POST",
            path,
            token,
            {"version": "0.1.0", "pid": 1, "state": {}, "type": "x", "status": "done"},
        )
        assert status == 403, path


def test_the_panel_asks_and_the_ledger_names_the_panel(conn):
    mid, _ = wd(conn)
    status, body = call(
        conn,
        "POST",
        f"/api/machines/{mid}/watchdog/commands",
        PANEL_TOKEN,
        {"command": "restart", "actor": "someone-else"},
    )
    assert status == 201, body
    assert body["created"] is True
    assert body["command"]["command"] == "restart"
    assert body["command"]["status"] == "pending"
    assert body["command"]["requested_by"] == "panel"

    status, again = call(
        conn, "POST", f"/api/machines/{mid}/watchdog/commands", PANEL_TOKEN, {"command": "restart"}
    )
    assert status == 200
    assert again["created"] is False
    assert again["command"]["id"] == body["command"]["id"]


def test_a_command_request_is_validated(conn):
    mid, _ = wd(conn)
    path = f"/api/machines/{mid}/watchdog/commands"
    for payload in ({}, {"command": "reboot"}, {"command": 1}, {"command": "stop\x00"}):
        assert call(conn, "POST", path, PANEL_TOKEN, payload)[0] == 400, payload


def test_update_needs_a_tag(conn):
    mid, token = wd(conn)
    path = f"/api/machines/{mid}/watchdog/commands"
    assert call(conn, "POST", path, PANEL_TOKEN, {"command": "update"})[0] == 400
    assert call(conn, "POST", path, PANEL_TOKEN, {"command": "update", "tag": "main"})[0] == 400
    assert call(conn, "POST", path, PANEL_TOKEN, {"command": "update", "tag": 5})[0] == 400
    for tag in ("v0.2.0\n", "v\u0661.2.0", "v0.2.0-rc1", " v0.2.0"):
        assert call(conn, "POST", path, PANEL_TOKEN, {"command": "update", "tag": tag})[0] == 400
        with pytest.raises(ValueError):
            watchdog.request(conn, mid, "update", "panel", {"tag": tag})
    assert call(conn, "POST", path, PANEL_TOKEN, {"command": "update", "tag": "v0.2.0"})[0] == 201
    status, claimed = call(conn, "POST", CLAIM, token)
    assert status == 200
    assert claimed["command"]["args"] == {"tag": "v0.2.0"}


def test_request_to_a_machine_without_a_watchdog_is_409(conn):
    mid, _ = make_machine(conn, "A", has_watchdog=False)
    status, _ = call(
        conn, "POST", f"/api/machines/{mid}/watchdog/commands", PANEL_TOKEN, {"command": "restart"}
    )
    assert status == 409
    assert conn.execute("SELECT count(*) AS n FROM watchdog_commands").fetchone()["n"] == 0


def test_an_unknown_or_removed_machine_is_404(conn):
    mid, _ = wd(conn)
    conn.execute("UPDATE machines SET state = 'removed' WHERE id = %s", (mid,))
    conn.commit()
    for m in (mid, 9999):
        assert (
            call(
                conn,
                "POST",
                f"/api/machines/{m}/watchdog/commands",
                PANEL_TOKEN,
                {"command": "restart"},
            )[0]
            == 404
        )
        assert call(conn, "GET", f"/api/machines/{m}/watchdog", PANEL_TOKEN)[0] == 404
    assert call(conn, "GET", "/api/machines/99999999999/watchdog", PANEL_TOKEN) == (
        404, {"detail": "not found"})
    assert call(conn, "POST", "/api/machines/99999999999/watchdog/commands", PANEL_TOKEN,
                {"command": "restart"}) == (404, {"detail": "not found"})


def test_the_whole_round_trip_over_the_wire(conn):
    mid, token = wd(conn)
    _, asked = call(
        conn, "POST", f"/api/machines/{mid}/watchdog/commands", PANEL_TOKEN, {"command": "stop"}
    )
    cid = asked["command"]["id"]

    status, claimed = call(conn, "POST", CLAIM, token, {})
    assert status == 200
    assert (claimed["command"]["id"], claimed["command"]["status"]) == (cid, "claimed")
    assert call(conn, "POST", CLAIM, token) == (200, {"command": None})

    status, done = call(
        conn,
        "POST",
        f"/api/machine/watchdog/commands/{cid}/result",
        token,
        {"status": "done", "detail": "stopped"},
    )
    assert status == 200, done
    assert (done["status"], done["detail"]) == ("done", "stopped")

    status, view = call(conn, "GET", f"/api/machines/{mid}/watchdog", PANEL_TOKEN)
    assert status == 200
    assert view["commands"][0]["status"] == "done"
    assert [e["type"] for e in view["events"]] == ["done", "claimed", "requested"]


def test_a_result_is_validated_and_bound_to_a_claimed_command(conn):
    mid, token = wd(conn)
    cid = call(
        conn, "POST", f"/api/machines/{mid}/watchdog/commands", PANEL_TOKEN, {"command": "stop"}
    )[1]["command"]["id"]
    path = f"/api/machine/watchdog/commands/{cid}/result"
    assert call(conn, "POST", path, token, {"status": "maybe"})[0] == 400
    assert call(conn, "POST", path, token, {"status": "done", "detail": 5})[0] == 400
    assert call(conn, "POST", path, token, {"status": "done", "detail": "a\x00b"})[0] == 400
    assert call(conn, "POST", path, token, {"status": "done"})[0] == 409
    assert (
        call(conn, "POST", "/api/machine/watchdog/commands/999/result", token, {"status": "done"})[
            0
        ]
        == 404
    )
    assert call(conn, "POST", "/api/machine/watchdog/commands/99999999999/result", token,
                {"status": "done"}) == (404, {"detail": "not found"})


def test_machine_b_cannot_claim_machine_as_watchdog_command(conn):
    a, a_tok = wd(conn, "A")
    _, b_tok = wd(conn, "B")
    cid = call(
        conn, "POST", f"/api/machines/{a}/watchdog/commands", PANEL_TOKEN, {"command": "restart"}
    )[1]["command"]["id"]
    assert call(conn, "POST", CLAIM, b_tok) == (200, {"command": None})
    assert (
        call(
            conn, "POST", f"/api/machine/watchdog/commands/{cid}/result", b_tok, {"status": "done"}
        )[0]
        == 404
    )
    assert call(conn, "POST", CLAIM, a_tok)[1]["command"]["id"] == cid


def _a_command(conn, a_id):
    cid = ask(conn, a_id)["command"]["id"]
    conn.commit()
    return cid


def test_machine_b_cannot_post_a_result_against_machine_a(conn):
    def claimed_first(a_id):
        cid = _a_command(conn, a_id)
        watchdog.claim(conn, a_id)
        conn.commit()
        return cid

    assert (
        assert_other_machine_refused(
            conn,
            "POST",
            lambda a: f"/api/machine/watchdog/commands/{claimed_first(a)}/result",
            {"status": "done"},
            b_has_watchdog=True,
        )
        == 404
    )


def test_machine_b_cannot_report_an_event_against_machine_a_command(conn):
    assert (
        assert_other_machine_refused(
            conn,
            "POST",
            lambda a: EVENTS,
            lambda a: {"type": "restarted", "command_id": _a_command(conn, a)},
            b_has_watchdog=True,
        )
        == 404
    )


def test_watchdog_heartbeat_answers_the_agent_age(conn):
    mid, token = wd(conn)
    status, body = call(conn, "POST", BEAT, token, {"version": "1", "pid": 77, "state": {}})
    assert (status, body) == (200, {"agent_age_seconds": None})

    conn.execute(
        "UPDATE machines SET last_seen_at = now() - interval '90 seconds' WHERE id = %s", (mid,)
    )
    conn.commit()
    status, body = call(conn, "POST", BEAT, token, {"version": "1", "pid": 77, "state": {}})
    assert status == 200
    assert 89 < body["agent_age_seconds"] < 100


def test_the_agent_age_is_read_on_cores_clock(conn, monkeypatch):
    """`last_seen_at` is written from core's clock; its age must not mix in the database's."""
    mid, token = wd(conn)
    stamp = http.utcnow() - timedelta(days=30)
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s",
                 (stamp - timedelta(seconds=42), mid))
    conn.commit()
    monkeypatch.setattr(http, "utcnow", lambda: stamp)
    assert call(conn, "POST", BEAT, token, {}) == (200, {"agent_age_seconds": 42.0})


def test_the_heartbeat_route_stores_the_beat_for_this_machine_only(conn):
    a, a_tok = wd(conn, "A")
    b, _ = wd(conn, "B")
    call(conn, "POST", BEAT, a_tok, {"version": "1", "pid": 77, "state": {"agent": {"pid": 412}}})
    seen = call(conn, "GET", f"/api/machines/{a}/watchdog", PANEL_TOKEN)[1]
    assert seen["heartbeat"]["pid"] == 77
    assert seen["heartbeat"]["state"] == {"agent": {"pid": 412}}
    assert call(conn, "GET", f"/api/machines/{b}/watchdog", PANEL_TOKEN)[1]["heartbeat"] is None


def test_an_empty_watchdog_beat_still_counts(conn):
    mid, token = wd(conn)
    assert call(conn, "POST", BEAT, token, {})[0] == 200
    assert watchdog.heartbeat_age_seconds(conn, mid) is not None


@pytest.mark.parametrize(
    "payload",
    [
        {"version": 1},
        {"version": []},
        {"pid": "soon"},
        {"pid": True},
        {"state": [1, 2]},
        {"state": {"k": "a\x00b"}},
    ],
)
def test_a_watchdog_beat_of_the_wrong_shape_is_a_400(conn, payload):
    _, token = wd(conn)
    assert call(conn, "POST", BEAT, token, payload)[0] == 400


def test_the_watchdog_reports_an_event(conn):
    _, token = wd(conn, "studio")
    status, body = call(
        conn,
        "POST",
        EVENTS,
        token,
        {
            "type": "gave_up",
            "payload": {"restarts": 3},
            "detail": "3 restarts in an hour; stopped trying",
        },
    )
    assert status == 201, body
    [e] = events(conn)
    assert e["type"] == "gave_up"
    assert notifications(conn)[0]["title"] == "⚠️ Agent keeps stopping · studio"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"type": "Has Spaces"},
        {"type": "restarted\n"},
        {"type": "ok", "payload": [1]},
        {"type": "ok", "detail": 3},
        {"type": "ok", "command_id": "x"},
        {"type": "ok", "detail": "a\x00b"},
    ],
)
def test_a_watchdog_event_of_the_wrong_shape_is_a_400(conn, payload):
    _, token = wd(conn)
    assert call(conn, "POST", EVENTS, token, payload)[0] == 400


def test_a_watchdog_event_naming_no_command_is_a_404(conn):
    _, token = wd(conn)
    assert call(conn, "POST", EVENTS, token, {"type": "restarted", "command_id": 999})[0] == 404


def test_the_panel_cannot_act_as_the_watchdog(conn):
    mid, _ = wd(conn)
    call(
        conn, "POST", f"/api/machines/{mid}/watchdog/commands", PANEL_TOKEN, {"command": "restart"}
    )
    for path, payload in (
        (CLAIM, {}),
        ("/api/machine/watchdog/commands/1/result", {"status": "done"}),
        (BEAT, {}),
        (EVENTS, {"type": "restarted"}),
    ):
        assert call(conn, "POST", path, PANEL_TOKEN, payload)[0] == 403, path
    assert conn.execute("SELECT status FROM watchdog_commands").fetchone()["status"] == "pending"


def test_a_watchdog_machine_cannot_ask_for_a_command(conn):
    mid, token = wd(conn)
    assert (
        call(conn, "POST", f"/api/machines/{mid}/watchdog/commands", token, {"command": "restart"})[
            0
        ]
        == 403
    )
    assert call(conn, "GET", f"/api/machines/{mid}/watchdog", token)[0] == 403


def test_the_watchdog_read_needs_a_credential(conn):
    mid, _ = wd(conn)
    assert call(conn, "GET", f"/api/machines/{mid}/watchdog", None)[0] == 401


# --- threads, summaries, details -------------------------------------------------------


def _threads(conn):
    rows = conn.execute(
        "SELECT thread_key, thread_step FROM notifications ORDER BY id"
    ).fetchall()
    conn.rollback()
    return [(r["thread_key"], r["thread_step"]) for r in rows]


def _result(conn, token, cid, body):
    return call(conn, "POST", f"/api/machine/watchdog/commands/{cid}/result", token, body)


def _callbacks(conn):
    rows = conn.execute("SELECT callbacks FROM notifications ORDER BY id").fetchall()
    conn.rollback()
    return [r["callbacks"] for r in rows]


def test_each_transition_has_its_thread_key_and_step(conn):
    mid, _ = wd(conn)
    done = ask(conn, mid, "update")["command"]["id"]
    watchdog.claim(conn, mid)
    watchdog.finish(conn, mid, done, "done", None)
    failed = ask(conn, mid, "stop")["command"]["id"]
    watchdog.claim(conn, mid)
    watchdog.finish(conn, mid, failed, "failed", "launchctl: 5")
    expired = ask(conn, mid, "start")["command"]["id"]
    age(conn, expired, watchdog.PENDING_TTL_MINUTES + 1)
    watchdog.expire_stale(conn)
    watchdog.report_event(conn, mid, "gave_up", {"restarts": 3}, None, None)
    conn.commit()
    key = "watchdog:command:{}".format
    assert _threads(conn) == [
        (key(done), "first"), (key(done), "progress"), (key(done), "final_ok"),
        (key(failed), "first"), (key(failed), "progress"), (key(failed), "final_fail"),
        (key(expired), "first"), (key(expired), "final_fail"),
        (None, None),
    ]


def test_summary_accepted_capped_and_nul_refused(conn):
    mid, token = wd(conn)
    stored = []
    for summary, status in (("a\x00b", 400), (5, 400), ("x" * 250, 200), (None, 200),
                            ("", 200), ("The agent is not loaded - start it instead.", 200)):
        cid = ask(conn, mid)["command"]["id"]
        watchdog.claim(conn, mid)
        conn.commit()
        got = _result(conn, token, cid, {"status": "failed", "detail": "rc=3", "summary": summary})
        assert got[0] == status, (summary, got)
        if status == 400:
            _result(conn, token, cid, {"status": "failed"})
            continue
        stored.append(conn.execute(
            "SELECT summary FROM watchdog_commands WHERE id = %s", (cid,)
        ).fetchone()["summary"])
        conn.rollback()
    assert stored == ["x" * 200, None, None, "The agent is not loaded - start it instead."]


def test_failed_text_uses_the_summary_else_the_plain_line(conn):
    mid, token = wd(conn, "MacBook")
    cases = (
        ("update", "Installing the release failed. MacBook still runs 0.5.0.\nmore",
         "Installing the release failed. MacBook still runs 0.5.0."),
        ("update", None, "Installing failed."),
        ("restart", None, "It did not work."),
    )
    for command, summary, text in cases:
        cid = ask(conn, mid, command)["command"]["id"]
        watchdog.claim(conn, mid)
        conn.commit()
        body = {"status": "failed", "detail": "uv tool install rc=1"}
        if summary is not None:
            body["summary"] = summary
        assert _result(conn, token, cid, body)[0] == 200
        assert notifications(conn)[-1]["text"] == text


def test_detail_routes_answer_the_detail_or_404(conn):
    mid, token = wd(conn)
    cid = ask(conn, mid)["command"]["id"]
    watchdog.claim(conn, mid)
    watchdog.finish(conn, mid, cid, "failed", "kickstart -k: rc=5\nno such process")
    watchdog.report_event(conn, mid, "restarted", {"ok": False, "detail": "rc=5 out"}, None, None)
    watchdog.report_event(conn, mid, "gave_up", {"restarts": 3}, None, None)
    conn.commit()
    restarted, gave_up = (r["id"] for r in conn.execute(
        "SELECT id FROM watchdog_events WHERE type IN ('restarted', 'gave_up') ORDER BY id"
    ).fetchall())
    conn.rollback()
    for token_ in (TELEGRAM_TOKEN, PANEL_TOKEN):
        assert call(conn, "GET", f"/api/watchdog/commands/{cid}", token_) == (
            200, {"detail": "kickstart -k: rc=5\nno such process"})
        assert call(conn, "GET", f"/api/watchdog/events/{restarted}", token_) == (
            200, {"detail": "rc=5 out"})
    assert call(conn, "GET", f"/api/watchdog/events/{gave_up}", TELEGRAM_TOKEN) == (
        200, {"detail": None})
    for path in ("/api/watchdog/commands/999", "/api/watchdog/events/999",
                 "/api/watchdog/commands/99999999999"):
        assert call(conn, "GET", path, TELEGRAM_TOKEN) == (404, {"detail": "not found"}), path
    assert call(conn, "GET", f"/api/watchdog/commands/{cid}", None)[0] == 401
    assert call(conn, "GET", f"/api/watchdog/commands/{cid}", token)[0] == 403
    assert call(conn, "GET", f"/api/watchdog/events/{restarted}", token)[0] == 403


def test_final_fail_has_a_details_button_under_64_bytes(conn):
    mid, _ = wd(conn)
    with_detail = ask(conn, mid)["command"]["id"]
    watchdog.claim(conn, mid)
    watchdog.finish(conn, mid, with_detail, "failed", "kickstart -k: rc=5")
    without = ask(conn, mid, "stop")["command"]["id"]
    watchdog.claim(conn, mid)
    watchdog.finish(conn, mid, without, "failed", None)
    expired = ask(conn, mid, "start")["command"]["id"]
    age(conn, expired, watchdog.PENDING_TTL_MINUTES + 1)
    watchdog.expire_stale(conn)
    watchdog.report_event(conn, mid, "restarted", {"ok": False, "detail": "rc=5"}, None, None)
    watchdog.report_event(conn, mid, "restarted", {"ok": True, "detail": "rc=0"}, None, None)
    watchdog.report_event(conn, mid, "restarted", {"ok": False}, None, None)
    conn.commit()
    event = conn.execute(
        "SELECT id FROM watchdog_events WHERE type = 'restarted' ORDER BY id LIMIT 1"
    ).fetchone()["id"]
    conn.rollback()
    details = [{"text": "Show output", "data": f"wo:{with_detail}"}]
    assert _callbacks(conn) == [
        [], [], details,
        [], [], [],
        [], [],
        [{"text": "Show output", "data": f"we:{event}"}], [], [],
    ]
    assert all(len(c["data"].encode()) < 64 for row in _callbacks(conn) for c in row)
    # the widest id a serial column holds still fits Telegram's 64 bytes with room
    assert len(f"wo:{2**31 - 1}".encode()) == 13


def test_a_command_pushes_only_its_failure(conn):
    push.upsert_subscription(conn, {"endpoint": "https://push.example.com/1",
                                    "keys": {"p256dh": "B" * 87, "auth": "a" * 22}})
    mid, _ = wd(conn)
    done = ask(conn, mid)["command"]["id"]
    watchdog.claim(conn, mid)
    watchdog.finish(conn, mid, done, "done", None)
    failed = ask(conn, mid, "stop")["command"]["id"]
    watchdog.claim(conn, mid)
    watchdog.finish(conn, mid, failed, "failed", None)
    conn.commit()
    pushed = []
    while (row := outbox.push_claim(conn, http.utcnow())["notification"]) is not None:
        pushed.append(row["thread_step"])
        outbox.mark_pushed(conn, row["id"], [], [], [], http.utcnow())
        conn.commit()
    # the owner's own press and its success arrive silent: only the failure makes a sound
    assert pushed == ["final_fail"]
    silent = [(r["thread_step"], r["silent"]) for r in conn.execute(
        "SELECT thread_step, silent FROM notifications ORDER BY id")]
    assert silent == [("first", True), ("progress", True), ("final_ok", True),
                      ("first", True), ("progress", True), ("final_fail", False)]
