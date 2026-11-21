"""The forwarder: the spool to core, every event exactly once across restarts."""
import json
import logging
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

from tests.test_external import FakeClient
from wm_agent import forwarder, spool
from wm_agent.attribution import Attributor
from wm_agent.external import ExternalTracker
from wm_agent.forwarder import Forwarder
from wm_agent.http import CoreUnreachable
from wm_agent.session_map import SessionMap

EVENTS = "/api/machine/events"
TODAY = datetime.now(UTC).strftime("%Y-%m-%d")


def ids(numbers):
    return [str(uuid.UUID(int=n + 1)) for n in numbers]


def record(n, *, event_type="Stop", fields=None, session_id=5):
    return {"v": 1, "event_id": ids([n])[0], "at": datetime.now(UTC).isoformat(),
            "type": event_type, "claude_session_id": "c-1", "cwd": "/w", "claude_pid": 1000,
            "claude_pid_start": None, "wm_session_id": session_id, "session_id": session_id,
            "generation": 0, "fields": fields or {}}


def line(rec):
    return (json.dumps(rec) + "\n").encode()


def write_lines(where, records, day=TODAY):
    where.mkdir(parents=True, exist_ok=True)
    with open(where / f"{day}.jsonl", "ab") as f:
        f.writelines(line(rec) for rec in records)


def attributor_platform(client=None):
    """Every record here carries `session_id` (an agent-written line), so attribution
    is rule (1) and touches neither core nor the map."""
    client = client or FakeClient()
    return Attributor(client, SessionMap(), ExternalTracker(client))


def make(client, where, offsets, attributor=None):
    return Forwarder(client, where, offsets, attributor or attributor_platform(),
                     sleep=lambda s: None)


def sent_ids(client):
    return [e["event_id"] for body in client.delivered(EVENTS) for e in body["events"]]


def test_offsets_survive_a_restart_with_no_loss_and_no_repeat(tmp_path):   # revert-proof
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    write_lines(where, [record(i) for i in range(5)])
    client = FakeClient()
    client.script(EVENTS, [CoreUnreachable("URLError"), 200, 200])
    f1 = make(client, where, offsets)
    assert f1.forward_once() is False                    # post fails; forward_once never raises
    f2 = make(client, where, offsets)                    # "restart"
    assert f2.flush(time.monotonic() + 2) is True
    write_lines(where, [record(5)])
    assert make(client, where, offsets).flush(time.monotonic() + 2) is True
    assert sorted(sent_ids(client)) == sorted(ids(range(6)))   # every event, each exactly once
    assert json.loads(offsets.read_text()) == {f"{TODAY}.jsonl": (where / f"{TODAY}.jsonl")
                                               .stat().st_size}


def test_a_partial_last_line_waits_and_a_garbage_line_is_skipped_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    where.mkdir()
    path = where / f"{TODAY}.jsonl"
    good, later = line(record(0)), line(record(1))
    garbage = b'{garbage-SECRET-TEXT\n'
    path.write_bytes(good + garbage + later[:20])
    client = FakeClient()
    fwd = make(client, where, offsets)

    assert fwd.forward_once() is True
    assert sent_ids(client) == ids([0])
    assert json.loads(offsets.read_text()) == {path.name: len(good) + len(garbage)}
    skips = [r.getMessage() for r in caplog.records if "spool line skipped" in r.getMessage()]
    assert skips == [f"spool line skipped at {path.name}:{len(good)} (JSONDecodeError)"]
    assert "SECRET" not in caplog.text

    with open(path, "ab") as f:
        f.write(later[20:])
    assert fwd.forward_once() is True
    assert sent_ids(client) == ids([0, 1])
    assert make(client, where, offsets).forward_once() is True
    assert sent_ids(client) == ids([0, 1])
    assert len([m for m in caplog.messages if "spool line skipped" in m]) == 1


def test_a_line_that_is_not_a_v1_object_is_skipped(tmp_path):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    where.mkdir()
    (where / f"{TODAY}.jsonl").write_bytes(b'[1, 2]\n{"v": 2}\n' + line(record(0)))
    client = FakeClient()
    assert make(client, where, offsets).forward_once() is True
    assert sent_ids(client) == ids([0])


def test_report_blob_is_inlined_and_deleted_after_ack(tmp_path):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    name = f"{ids([0])[0]}.json"
    spool.write_blob(name, {"summary": "# done", "attachments": [{"name": "a.json",
                                                                 "content": {"k": 1}}]},
                     spool=where)
    write_lines(where, [record(0, event_type="wm.report",
                               fields={"status": "done", "blob": name}),
                        record(1, event_type="wm.report",
                               fields={"status": "failed", "blob": "missing.json"})])
    client = FakeClient()
    client.script(EVENTS, [500])
    fwd = make(client, where, offsets)

    assert fwd.forward_once() is False
    assert spool.blob_path(name, where).exists()
    assert fwd.forward_once() is True
    assert not spool.blob_path(name, where).exists()
    events = client.delivered(EVENTS)[0]["events"]
    assert events[0]["fields"] == {"status": "done", "summary": "# done",
                                   "attachments": [{"name": "a.json", "content": {"k": 1}}]}
    assert events[1]["fields"] == {"status": "failed", "summary": None, "blob_missing": True}


def test_a_refused_item_is_skipped_alone(tmp_path, caplog):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    write_lines(where, [record(0), record(1, event_type="Notification"), record(2)])
    bad = ids([1])[0]

    def core(body):
        events = body["events"]
        if len(events) > 1 or events[0]["event_id"] == bad:
            return 422
        return 200

    client = FakeClient()
    client.script(EVENTS, [core] * 4)
    fwd = make(client, where, offsets)

    assert fwd.forward_once() is True
    assert sent_ids(client) == ids([0, 2])
    assert json.loads(offsets.read_text()) == {f"{TODAY}.jsonl": (where / f"{TODAY}.jsonl")
                                               .stat().st_size}
    assert f"event refused by core: {bad} Notification" in caplog.messages
    assert fwd.acked(ids([0])[0]) and fwd.acked(ids([2])[0]) and not fwd.acked(bad)
    assert fwd.forward_once() is True
    assert len(client.posted(EVENTS)) == 4


def test_an_item_too_large_for_core_is_skipped_so_the_spool_never_stalls(tmp_path, caplog):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    huge = "secret " * (200 * 1024)
    write_lines(where, [record(0), record(1, event_type="wm.ask", fields={"text": huge}),
                        record(2)])
    big = ids([1])[0]

    def core(body):
        return 413 if any(e["event_id"] == big for e in body["events"]) else 200

    client = FakeClient()
    client.script(EVENTS, [core] * 6)
    fwd = make(client, where, offsets)
    assert fwd.flush(time.monotonic() + 2) is True
    assert sent_ids(client) == ids([0, 2])
    assert not fwd.acked(big)
    assert f"event refused by core: {big} wm.ask" in caplog.messages
    assert all("secret" not in m for m in caplog.messages)
    assert fwd.forward_once() is True
    assert json.loads(offsets.read_text()) == {f"{TODAY}.jsonl": (where / f"{TODAY}.jsonl")
                                               .stat().st_size}


def test_a_single_retry_that_fails_keeps_the_rest(tmp_path):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    write_lines(where, [record(0), record(1), record(2)])
    client = FakeClient()
    client.script(EVENTS, [400, 200, 503])
    fwd = make(client, where, offsets)
    assert fwd.forward_once() is False
    assert sent_ids(client) == ids([0])
    assert fwd.forward_once() is True
    assert sent_ids(client) == ids([0, 1, 2])


def test_acked_is_true_only_after_a_2xx(tmp_path):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    write_lines(where, [record(0)])
    client = FakeClient()
    client.script(EVENTS, [503, 401])
    fwd = make(client, where, offsets)
    event_id = ids([0])[0]
    assert fwd.forward_once() is False and not fwd.acked(event_id)
    assert fwd.forward_once() is False and not fwd.acked(event_id)
    assert not offsets.exists()
    assert fwd.forward_once() is True and fwd.acked(event_id)


def test_batches_are_bounded_by_count_and_bytes(tmp_path):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    write_lines(where, [record(i) for i in range(150)])
    client = FakeClient()
    fwd = make(client, where, offsets)
    assert fwd.forward_once() is False
    assert fwd.forward_once() is True
    assert [len(b["events"]) for b in client.delivered(EVENTS)] == [forwarder.BATCH_MAX, 50]

    big = "x" * (100 * 1024)
    write_lines(where, [record(200 + i, fields={"message": big}) for i in range(6)])
    assert fwd.flush(time.monotonic() + 2) is True
    sizes = [len(json.dumps(b["events"])) for b in client.delivered(EVENTS)[2:]]
    assert len(sizes) == 2 and all(s <= forwarder.BATCH_MAX_BYTES for s in sizes)
    assert len(set(sent_ids(client))) == 156


def test_unreachable_attribution_sends_the_records_before_it(tmp_path):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    write_lines(where, [record(0), record(1), record(2)])
    client = FakeClient()
    real = attributor_platform(client)
    calls = []

    class Flaky:
        def attribute(self, rec):
            calls.append(rec["event_id"])
            if rec["event_id"] == ids([1])[0] and calls.count(rec["event_id"]) == 1:
                raise CoreUnreachable("URLError")
            return real.attribute(rec)

    fwd = make(client, where, offsets, Flaky())
    assert fwd.forward_once() is False
    assert sent_ids(client) == ids([0])
    assert fwd.forward_once() is True
    assert sent_ids(client) == ids([0, 1, 2])


def test_a_skipped_attribution_moves_past_the_record(tmp_path):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    nameless = record(0, session_id=None) | {"claude_pid": None}
    write_lines(where, [nameless, record(1)])
    client = FakeClient()
    fwd = make(client, where, offsets, attributor_platform(client))
    assert fwd.forward_once() is True
    assert sent_ids(client) == ids([1])


def test_old_forwarded_files_are_deleted(tmp_path):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    now = datetime.now(UTC)
    old = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    write_lines(where, [record(0)], day=old)
    write_lines(where, [record(1)], day=yesterday)
    client = FakeClient()
    assert make(client, where, offsets).forward_once() is True
    assert sent_ids(client) == ids([0, 1])
    assert not (where / f"{old}.jsonl").exists()
    assert (where / f"{yesterday}.jsonl").exists()
    assert list(json.loads(offsets.read_text())) == [f"{yesterday}.jsonl"]


def test_run_forwards_until_stopped_and_reports_progress(tmp_path):
    where, offsets = tmp_path / "spool", tmp_path / "offsets.json"
    write_lines(where, [record(0)])
    client = FakeClient()
    fwd = make(client, where, offsets)
    stop, progress = threading.Event(), []
    thread = threading.Thread(target=fwd.run, args=(stop, lambda: progress.append(1)))
    thread.start()
    deadline = time.monotonic() + 3
    while not fwd.acked(ids([0])[0]) and time.monotonic() < deadline:
        time.sleep(0.01)
    stop.set()
    thread.join(3)
    assert not thread.is_alive()
    assert sent_ids(client) == ids([0]) and progress
