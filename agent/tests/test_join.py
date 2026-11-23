import base64
import hashlib
import json
import logging
import os
import signal
import socket
import stat

import pytest

from tests import contract
from tests.fakes import FakeClock, FakeJoinCore
from wm_agent import cli, cliout, config, join, paths
from wm_agent.config import Credentials
from wm_agent.http import CoreUnreachable

SERVER = "https://agents.example.test"
SECRET = bytes(range(32))
SECRET_TEXT = base64.urlsafe_b64encode(SECRET).rstrip(b"=").decode()
TOKEN = "tok-join-7c1e9a2b4d6f8e0a"
PENDING = (200, {"state": "pending"})
APPROVED = (200, {"state": "approved", "machine_id": 5, "name": "MacBook", "token": TOKEN})


def run(core, *, clock=None, secret=SECRET, emit=None, name="MacBook"):
    lines = []
    clock = clock or FakeClock()
    code = join.run(SERVER, name, emit=emit or lines.append, client_factory=core.client,
                    sleep=clock.sleep, secret=secret, monotonic=clock.monotonic)
    return code, lines


def done_error(lines):
    assert [line["t"] for line in lines].count("done") == 1 and lines[-1]["t"] == "done"
    return lines[-1]["error"]


def test_request_pending_approved_saves_0600_credentials(caplog):
    caplog.set_level(logging.INFO)
    core = FakeJoinCore(polls=[PENDING, PENDING, APPROVED])
    clock = FakeClock()
    code, lines = run(core, clock=clock)
    assert code == 0
    assert core.servers == [SERVER]
    create = core.calls("/api/machines/join")
    assert create == [{"method": "POST", "path": "/api/machines/join", "retry": False,
                       "timeout": join.REQUEST_TIMEOUT,
                       "body": {"name": "MacBook", "hostname": socket.gethostname(),
                                "agent_version": cli.agent_version(),
                                "secret_sha256": hashlib.sha256(SECRET).hexdigest()}}]
    polls = core.calls("/api/machines/join/poll")
    assert [call["body"] for call in polls] == [
        {"id": FakeJoinCore.CREATED["id"], "secret": SECRET_TEXT}] * 3
    assert all(call["retry"] is False for call in polls)
    assert len(SECRET_TEXT) == 43 and "=" not in SECRET_TEXT
    assert clock.sleeps == [3, 3, 3]
    assert lines[0] == {"t": "request", "id": FakeJoinCore.CREATED["id"],
                        "fingerprint": "BRW6-K5HH",
                        "expires_at": FakeJoinCore.CREATED["expires_at"], "server": SERVER}
    assert lines[1:] == [{"t": "done", "ok": True, "machine_id": 5, "name": "MacBook",
                          "replaced_machine_id": None, "error": None}]
    assert config.load_credentials() == Credentials(SERVER, 5, TOKEN)
    assert stat.S_IMODE(paths.credentials_path().stat().st_mode) == 0o600
    assert stat.S_IMODE(paths.config_dir().stat().st_mode) == 0o700
    assert [r.getMessage() for r in caplog.records if r.name == join.log.name] == [
        "join: request made", "join: approved as machine 5"]


def test_connecting_again_names_the_machine_it_replaced(capsys):
    config.save_credentials(Credentials("https://old.example.test", 4, "old-token"))
    code, lines = run(FakeJoinCore(polls=[(200, {"state": "denied"})]))
    assert code == 1 and lines[-1]["replaced_machine_id"] is None
    assert config.load_credentials() == Credentials("https://old.example.test", 4, "old-token")
    code, lines = run(FakeJoinCore(polls=[APPROVED]))
    assert code == 0 and lines[-1]["replaced_machine_id"] == 4
    assert config.load_credentials() == Credentials(SERVER, 5, TOKEN)


def test_stream_matches_the_contract(capsys):
    core = FakeJoinCore(polls=[PENDING, CoreUnreachable("URLError"), PENDING, APPROVED])
    assert run(core, emit=cliout.emit_line)[0] == 0
    approved = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    fixture = contract.load_lines("wm-join-v1.jsonl")
    assert [line["t"] for line in approved] == [line["t"] for line in fixture]
    for line, expected in zip(approved, fixture, strict=True):
        contract.assert_shape(line, expected)
    assert [line["reachable"] for line in approved[1:3]] == [False, True]

    core = FakeJoinCore(polls=[(200, {"state": "denied"})])
    assert run(core, emit=cliout.emit_line)[0] == 1
    denied = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    fixture = contract.load_lines("wm-join-denied-v1.jsonl")
    assert [line["t"] for line in denied] == [line["t"] for line in fixture]
    for line, expected in zip(denied, fixture, strict=True):
        contract.assert_shape(line, expected)
    assert denied[-1]["error"] == fixture[-1]["error"]


def test_denied(caplog):
    caplog.set_level(logging.INFO)
    code, lines = run(FakeJoinCore(polls=[PENDING, (200, {"state": "denied"})]))
    assert code == 1
    assert lines[-1] == {"t": "done", "ok": False, "machine_id": None, "name": None,
                         "replaced_machine_id": None,
                         "error": {"code": "join_denied",
                                   "message": "The request was denied in the panel"}}
    assert not paths.credentials_path().exists()
    assert [r.getMessage() for r in caplog.records if r.name == join.log.name] == [
        "join: request made", "join: denied"]


def test_expired():
    code, lines = run(FakeJoinCore(polls=[PENDING, (200, {"state": "expired"})]))
    assert code == 1
    assert done_error(lines) == {"code": "join_expired",
                                 "message": "Nobody approved the request in time - ask again"}
    assert not paths.credentials_path().exists()


def test_429_is_join_busy():
    core = FakeJoinCore(create=(429, {"detail": join.cliout.ERRORS["join_busy"]}))
    code, lines = run(core)
    assert code == 1 and [line["t"] for line in lines] == ["done"]
    assert done_error(lines) == {
        "code": "join_busy", "message": "Too many Macs are waiting to connect. Approve or deny "
                                        "them in the panel, or pair with a code."}
    assert core.calls("/api/machines/join/poll") == []


@pytest.mark.parametrize("status", [404, 401])
def test_404_or_401_on_create_is_join_unsupported(status):
    core = FakeJoinCore(create=(status, {"detail": "not found"}))
    code, lines = run(core)
    assert code == 1 and [line["t"] for line in lines] == ["done"]
    assert done_error(lines) == {
        "code": "join_unsupported",
        "message": f"{SERVER} does not take connect requests - pair with a code"}
    assert core.calls("/api/machines/join/poll") == []


def test_create_that_never_reaches_core_is_unreachable():
    for failure, detail in ((CoreUnreachable("URLError"), "URLError"),
                            ((503, {}), "HTTP 503")):
        code, lines = run(FakeJoinCore(create=failure))
        assert code == 1 and [line["t"] for line in lines] == ["done"]
        assert done_error(lines) == {"code": "unreachable",
                                     "message": f"Cannot reach {SERVER}: {detail}"}


def test_another_refusal_on_create_carries_cores_detail():
    code, lines = run(FakeJoinCore(create=(400, {"detail": "name must be a non-empty string"})))
    assert code == 1
    assert done_error(lines) == {
        "code": "refused",
        "message": f"{SERVER} refused the connect request (HTTP 400): name must be a non-empty "
                   "string"}


@pytest.mark.parametrize("create, polls", [
    ((201, {"fingerprint": "BRW6-K5HH"}), [PENDING]),
    ((201, {**FakeJoinCore.CREATED, "id": 7}), [PENDING]),
    (None, [(200, {"state": "approved", "machine_id": "5", "name": "MacBook", "token": TOKEN})]),
    (None, [(200, {"state": "approved", "machine_id": 5, "name": "MacBook", "token": ""})]),
    (None, [(200, {"state": "approved", "machine_id": True, "name": "MacBook", "token": TOKEN})]),
    (None, [(200, {"state": "something"})]),
    (None, [(404, {"detail": "not found"})]),
])
def test_a_garbled_answer_saves_nothing(create, polls):
    code, lines = run(FakeJoinCore(create=create, polls=polls))
    assert code == 1 and done_error(lines) == {
        "code": "bad_answer",
        "message": f"{SERVER} gave an unexpected answer to the connect request: nothing was saved"}
    assert not paths.credentials_path().exists()


def test_network_blip_keeps_polling_and_prints_reachable_once_per_change():
    blip = CoreUnreachable("URLError")
    core = FakeJoinCore(polls=[PENDING, blip, blip, (503, {}), PENDING, PENDING, blip, PENDING,
                               APPROVED])
    code, lines = run(core)
    assert code == 0
    assert [(line["t"], line.get("reachable")) for line in lines] == [
        ("request", None), ("waiting", False), ("waiting", True), ("waiting", False),
        ("waiting", True), ("done", None)]
    assert len(core.calls("/api/machines/join/poll")) == 9


def test_backoff_caps_at_30s():
    blip = CoreUnreachable("TimeoutError")
    clock = FakeClock()
    core = FakeJoinCore(polls=[*[blip] * 7, PENDING, APPROVED])
    assert run(core, clock=clock)[0] == 0
    assert clock.sleeps == [3, 3, 6, 12, 24, 30, 30, 30, 3]


def test_polling_ends_on_the_server_state_not_the_local_clock():
    # By this Mac's clock core's expires_at passed long ago; core still answers pending.
    create = (201, {**FakeJoinCore.CREATED, "expires_at": "2000-01-01T00:00:00+00:00"})
    clock = FakeClock()
    core = FakeJoinCore(create=create, polls=[*[PENDING] * 400, APPROVED])
    code, lines = run(core, clock=clock)
    assert code == 0 and lines[-1]["ok"] is True
    assert sum(clock.sleeps) > join.GIVE_UP_SECONDS
    assert config.load_credentials() == Credentials(SERVER, 5, TOKEN)


def test_an_unreachable_core_gives_up_once_no_request_can_still_be_claimed():
    clock = FakeClock()
    core = FakeJoinCore(polls=[CoreUnreachable("URLError")])
    code, lines = run(core, clock=clock)
    assert code == 1 and done_error(lines)["code"] == "join_expired"
    assert join.GIVE_UP_SECONDS <= sum(clock.sleeps) < join.GIVE_UP_SECONDS + 30
    assert join.GIVE_UP_SECONDS == 20 * 60


def test_sigterm_sends_one_cancel_with_2s_timeout():
    before = signal.getsignal(signal.SIGTERM)

    class Clock(FakeClock):
        def sleep(self, seconds):
            super().sleep(seconds)
            if len(self.sleeps) == 2:
                os.kill(os.getpid(), signal.SIGTERM)

    core = FakeJoinCore(polls=[PENDING])
    code, lines = run(core, clock=Clock())
    assert code == 1
    assert done_error(lines) == {"code": "cancelled", "message": "Stopped by you"}
    assert core.calls("/api/machines/join/cancel") == [{
        "method": "POST", "path": "/api/machines/join/cancel", "retry": False, "timeout": 2,
        "body": {"id": FakeJoinCore.CREATED["id"], "secret": SECRET_TEXT}}]
    assert len(core.calls("/api/machines/join/poll")) == 1
    assert signal.getsignal(signal.SIGTERM) is before


def test_a_failed_cancel_still_ends_the_stream():
    def interrupt():
        raise KeyboardInterrupt

    core = FakeJoinCore(polls=[interrupt], cancel=CoreUnreachable("TimeoutError"))
    code, lines = run(core)
    assert code == 1 and done_error(lines)["code"] == "cancelled"
    assert len(core.calls("/api/machines/join/cancel")) == 1


def test_secret_in_no_output_log_or_file(agent_env, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    blip = CoreUnreachable("URLError")
    for emit in (cliout.emit_line, join.human("MacBook")):
        paths.credentials_path().unlink(missing_ok=True)
        core = FakeJoinCore(polls=[PENDING, blip, PENDING, APPROVED])
        assert run(core, emit=emit)[0] == 0
    run(FakeJoinCore(polls=[(200, {"state": "denied"})]), emit=join.human("MacBook"))
    out, err = capsys.readouterr()
    assert "Connected as MacBook" in out
    forms = [SECRET_TEXT, SECRET.hex(), base64.b64encode(SECRET).decode()]
    for text in (out, err, caplog.text):
        assert not any(form in text for form in forms)
        assert TOKEN not in text
    home = agent_env.home.parent
    files = [path for path in home.rglob("*") if path.is_file()]
    assert paths.credentials_path() in files
    for path in files:
        data = path.read_bytes()
        assert SECRET not in data and not any(form.encode() in data for form in forms), path


def test_a_random_secret_each_run():
    first, second = FakeJoinCore(polls=[APPROVED]), FakeJoinCore(polls=[APPROVED])
    run(first, secret=None)
    run(second, secret=None)
    hashes = [core.calls("/api/machines/join")[0]["body"]["secret_sha256"]
              for core in (first, second)]
    sent = [core.calls("/api/machines/join/poll")[0]["body"]["secret"] for core in (first, second)]
    assert hashes[0] != hashes[1]
    for digest, secret in zip(hashes, sent, strict=True):
        raw = base64.urlsafe_b64decode(secret + "=")
        assert len(raw) == 32 and hashlib.sha256(raw).hexdigest() == digest


def test_fingerprint_vector_and_wm_never_trusts_cores_copy():
    digest = hashlib.sha256(SECRET).hexdigest()
    assert digest == "630dcd2966c4336691125448bbb25b4ff412a49c732db2c8abc1b8581bd710dd"
    assert join.fingerprint(digest) == "BRW6-K5HH"
    create = (201, {**FakeJoinCore.CREATED, "fingerprint": "AAAA-AAAA"})
    code, lines = run(FakeJoinCore(create=create, polls=[APPROVED]))
    assert code == 0 and lines[0]["fingerprint"] == "BRW6-K5HH"


def test_human_output(capsys):
    blip = CoreUnreachable("URLError")
    run(FakeJoinCore(polls=[blip, APPROVED]), emit=join.human("MacBook"))
    out, err = capsys.readouterr()
    assert out.splitlines() == [
        "Code BRW6-K5HH",
        ('In the panel, approve "New Mac MacBook wants to connect" - only if it shows the '
         f"same code. This request ends at {cliout.clock(FakeJoinCore.CREATED['expires_at'])}."),
        f"Cannot reach {SERVER} - still trying",
        f"Reached {SERVER} again",
        f"Connected as MacBook (machine 5) with {SERVER}"]
    assert err == ""
    run(FakeJoinCore(polls=[(200, {"state": "denied"})]), emit=join.human("MacBook"))
    assert capsys.readouterr().err == "The request was denied in the panel\n"


def test_bad_server_exits_2_with_json(capsys, monkeypatch):
    monkeypatch.setattr(join, "run", lambda *a, **k: pytest.fail("no request for a bad server"))
    assert join.main(["--server", "http://example.com", "--name", "MacBook", "--json"]) == 2
    out, err = capsys.readouterr()
    assert err == "" and json.loads(out) == {
        "v": 1, "ok": False,
        "error": {"code": "bad_server", "message": "The server must be https://..., or "
                  "http://127.0.0.1:<port> or http://localhost:<port>"}}
    assert join.main(["--server", "http://example.com", "--name", "MacBook"]) == 2
    assert capsys.readouterr().err.endswith("; got http://example.com\n")


def test_main_streams_json_lines_for_a_good_server(capsys, monkeypatch):
    seen = {}

    def fake_run(server, name, *, emit):
        seen.update(server=server, name=name, emit=emit)
        return 0

    monkeypatch.setattr(join, "run", fake_run)
    assert join.main(["--server", "http://127.0.0.1:58129/", "--name", "MacBook", "--json"]) == 0
    assert seen == {"server": "http://127.0.0.1:58129", "name": "MacBook",
                    "emit": cliout.emit_line}
    assert join.main(["--server", SERVER, "--name", "MacBook"]) == 0
    assert seen["emit"] is not cliout.emit_line


def test_main_writes_its_log_lines_to_the_agent_log(monkeypatch, capsys):
    real_run, clock, core = join.run, FakeClock(), FakeJoinCore(polls=[APPROVED])
    monkeypatch.setattr(join, "run", lambda server, name, *, emit: real_run(
        server, name, emit=emit, client_factory=core.client, sleep=clock.sleep, secret=SECRET,
        monotonic=clock.monotonic))
    assert join.main(["--server", SERVER, "--name", "MacBook", "--json"]) == 0
    text = (paths.state_dir() / "agent.log").read_text()
    assert "join: request made" in text and "join: approved as machine 5" in text
    assert TOKEN not in text and SECRET_TEXT not in text


def test_join_is_an_added_command():
    assert "join" in cli.ADDED_COMMANDS


def sigterm():
    os.kill(os.getpid(), signal.SIGTERM)


def test_a_signal_once_the_token_is_in_hand_still_ends_connected(monkeypatch):
    config.save_credentials(Credentials("https://old.example.test", 4, "old-token"))
    real_save = join.pairing.save_credentials

    def save_while_signalled(*args):
        sigterm()
        path = real_save(*args)
        sigterm()
        return path

    monkeypatch.setattr(join.pairing, "save_credentials", save_while_signalled)
    core = FakeJoinCore(polls=[APPROVED])
    code, lines = run(core)
    assert code == 0
    assert lines[-1] == {"t": "done", "ok": True, "machine_id": 5, "name": "MacBook",
                         "replaced_machine_id": 4, "error": None}
    assert core.calls("/api/machines/join/cancel") == []
    assert config.load_credentials() == Credentials(SERVER, 5, TOKEN)


def test_a_signal_during_the_create_cancels_the_request_it_made():
    def created_while_signalled():
        sigterm()
        return (201, dict(FakeJoinCore.CREATED))

    core = FakeJoinCore(create=created_while_signalled)
    code, lines = run(core)
    assert code == 1 and [line["t"] for line in lines] == ["done"]
    assert done_error(lines)["code"] == "cancelled"
    assert [call["body"] for call in core.calls("/api/machines/join/cancel")] == [
        {"id": FakeJoinCore.CREATED["id"], "secret": SECRET_TEXT}]
    assert core.calls("/api/machines/join/poll") == []


def test_a_signal_during_a_failed_create_ends_cancelled_without_a_cancel():
    def refused_while_signalled():
        sigterm()
        return (429, {})

    core = FakeJoinCore(create=refused_while_signalled)
    code, lines = run(core)
    assert code == 1 and done_error(lines)["code"] == "cancelled"
    assert core.calls("/api/machines/join/cancel") == []


def test_a_second_signal_while_stopping_is_ignored():
    def interrupted():
        sigterm()
        return PENDING

    def cancel_while_signalled():
        sigterm()
        return (200, {"ok": True})

    lines = []

    def emit(line):
        if line["t"] == "done":
            sigterm()
        lines.append(line)

    core = FakeJoinCore(polls=[interrupted], cancel=cancel_while_signalled)
    code, _ = run(core, emit=emit)
    assert code == 1 and done_error(lines)["code"] == "cancelled"
    assert len(core.calls("/api/machines/join/cancel")) == 1


def signal_on_done(lines):
    def emit(line):
        lines.append(line)
        if line["t"] == "done":
            sigterm()

    return emit


@pytest.mark.parametrize("create, polls, code", [
    ((429, {}), [PENDING], "join_busy"),
    ((404, {}), [PENDING], "join_unsupported"),
    (CoreUnreachable("URLError"), [PENDING], "unreachable"),
    ((201, {"fingerprint": "BRW6-K5HH"}), [PENDING], "bad_answer"),
    (None, [(200, {"state": "denied"})], "join_denied"),
    (None, [(200, {"state": "expired"})], "join_expired"),
    (None, [(200, {"state": "cancelled"})], "cancelled"),
    (None, [(200, {"state": "something"})], "bad_answer"),
    (None, [(200, {"state": "approved", "machine_id": 5, "name": "MacBook", "token": ""})],
     "bad_answer"),
    (None, [CoreUnreachable("URLError")], "join_expired"),
])
def test_a_signal_right_after_the_done_line_adds_nothing(create, polls, code):
    lines = []
    core = FakeJoinCore(create=create, polls=polls)
    assert run(core, emit=signal_on_done(lines))[0] == 1
    assert done_error(lines)["code"] == code
    assert core.calls("/api/machines/join/cancel") == []


def test_a_signal_right_after_the_connected_line_adds_nothing():
    lines = []
    core = FakeJoinCore(polls=[APPROVED])
    assert run(core, emit=signal_on_done(lines))[0] == 0
    assert done_error(lines) is None and lines[-1]["machine_id"] == 5
    assert core.calls("/api/machines/join/cancel") == []


def test_a_signal_while_the_approving_poll_is_in_flight_cancels_and_keeps_the_old_pairing():
    config.save_credentials(Credentials("https://old.example.test", 4, "old-token"))

    def approved_while_signalled():
        sigterm()
        return APPROVED

    core = FakeJoinCore(polls=[approved_while_signalled])
    code, lines = run(core)
    assert code == 1 and done_error(lines)["code"] == "cancelled"
    assert lines[-1]["replaced_machine_id"] is None
    assert len(core.calls("/api/machines/join/cancel")) == 1
    assert config.load_credentials() == Credentials("https://old.example.test", 4, "old-token")
