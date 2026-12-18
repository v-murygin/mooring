"""The bot the service runs follows core: the token swap, its check with getMe, the status
report, idling with no bot, the one-time import of the env pair and the heartbeat."""

import io
import json
import threading
import urllib.error

import pytest
from conftest import FakeTelegram
from fake_core import BotConfig

from wm_telegram import bot, delivery, holder
from wm_telegram import main as tg_main
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.holder import BotHolder, Follower, Profile
from wm_telegram.link import LinkedChats

OWNER = 42
TOKEN_A = "7000001:" + "A" * 35
TOKEN_A2 = "7000001:" + "C" * 35
TOKEN_B = "7000002:" + "B" * 35


def refused(token, code=401):
    """What urllib raises for a Telegram refusal: the URL carries the token."""
    body = json.dumps({"ok": False, "error_code": code, "description": "Unauthorized"})
    return urllib.error.HTTPError(f"https://api.telegram.org/bot{token}/getMe", code,
                                  "Unauthorized", None, io.BytesIO(body.encode()))


class Bots:
    """Telegram for every token: `me[token]` is what getMe answers (a dict, or an exception it
    raises); each client made is kept in `made`."""

    def __init__(self, me):
        self.me = me
        self.chat = {"id": OWNER, "type": "private", "first_name": "Ann", "last_name": "Lee",
                     "username": "ann"}
        self.made = []

    def __call__(self, token):
        client = BotTelegram(token, self)
        self.made.append(client)
        return client

    def getme_calls(self):
        return sum(1 for c in self.made for name, _ in c.calls if name == "get_me")


class BotTelegram(FakeTelegram):
    def __init__(self, token, bots):
        super().__init__()
        self.token, self._bots = token, bots

    def get_me(self):
        self.calls.append(("get_me", {}))
        answer = self._bots.me[self.token]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def get_chat(self, chat_id):
        self.calls.append(("get_chat", {"chat_id": chat_id}))
        return self._bots.chat


def me(bot_id, username, topics=False):
    return {"id": bot_id, "is_bot": True, "first_name": "Bot", "username": username,
            "has_topics_enabled": topics}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def follower(fake_core, config, bots, clock, log, env=None):
    fake_core.router = config.route
    core = Core(fake_core.url, "t", timeout=2)
    held = BotHolder(make_client=bots)
    linked = LinkedChats(core)
    return Follower(core, held, linked, env=env, make_client=bots, clock=clock,
                    log=log.append), held, linked


def private(update_id, text, chat=OWNER):
    return {"update_id": update_id, "message": {
        "message_id": update_id, "chat": {"id": chat, "type": "private"}, "from": {"id": chat},
        "text": text}}


def test_version_change_swaps_the_token_and_resets_the_offset(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(7000001, "abot"), TOKEN_B: me(7000002, "bbot")})
    log = []
    follow, held, linked = follower(fake_core, config, bots, clock, log)
    follow.turn()
    first = held.client()
    assert (first.token, held.bot_id, held.version) == (TOKEN_A, 7000001, 1)
    first.updates = [private(10, "/help")]

    turns = {"n": 0}

    def stop():
        turns["n"] += 1
        if turns["n"] == 3:  # the owner saves another bot's token in the panel
            config.save(TOKEN_B, chats=[OWNER])
            follow.turn()
        return turns["n"] > 3

    ctx = BotContext(core=follow._core, tg=None, chat_id=0, panel=None,
                     panel_url="https://panel.example")
    bot.poll_loop(ctx, held, linked, stop, log=log.append)
    second = held.client()
    assert (second.token, held.bot_id, held.version) == (TOKEN_B, 7000002, 2)
    assert [kw["offset"] for name, kw in first.calls if name == "get_updates"] == [None, 11]
    assert [kw["offset"] for name, kw in second.calls if name == "get_updates"] == [None]
    assert [(kw["chat_id"], kw["text"]) for kw in first.sent()] == [(OWNER, bot.HELP)]
    assert config.statuses == [
        {"ok": True, "username": "abot", "error": None, "version": 1},
        {"ok": True, "username": "bbot", "error": None, "version": 2},
    ]


def test_a_new_token_of_the_same_bot_keeps_the_offset(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(7000001, "abot"), TOKEN_A2: me(7000001, "abot")})
    follow, held, linked = follower(fake_core, config, bots, clock, [])
    follow.turn()
    first = held.client()
    first.updates = [private(10, "/help")]
    turns = {"n": 0}

    def stop():
        turns["n"] += 1
        if turns["n"] == 2:  # revoked in BotFather, the new token pasted
            config.save(TOKEN_A2)
            follow.turn()
        return turns["n"] > 2

    ctx = BotContext(core=follow._core, tg=None, chat_id=0, panel=None, panel_url="https://p")
    bot.poll_loop(ctx, held, linked, stop, log=[].append)
    assert held.client().token == TOKEN_A2
    assert [kw["offset"] for name, kw in held.client().calls if name == "get_updates"] == [11]


def test_a_bot_switched_between_the_config_and_the_token_reads_waits_for_the_next_turn(
        fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(7000001, "abot"), TOKEN_B: me(7000002, "bbot")})
    log = []
    follow, held, _ = follower(fake_core, config, bots, clock, log)
    switch = {"armed": True}

    def route(method, path, body):
        answer = config.route(method, path, body)
        if (method, path) == ("GET", "/api/telegram/config") and switch.pop("armed", False):
            config.save(TOKEN_B, chats=[OWNER])  # the owner switches bots in the panel
        return answer

    fake_core.router = route
    follow.turn()
    assert held.client() is None
    assert config.statuses == [] and bots.getme_calls() == 0 and log == []
    clock.now += holder.CONFIG_SECONDS
    follow.turn()
    assert (held.client().token, held.bot_id, held.version) == (TOKEN_B, 7000002, 2)
    assert config.statuses == [{"ok": True, "username": "bbot", "error": None, "version": 2}]


def test_getme_id_must_equal_bot_id(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(9999999, "someone")})
    follow, held, _ = follower(fake_core, config, bots, clock, [])
    follow.turn()
    assert held.client() is None
    assert config.statuses == [{"ok": False, "username": None,
                                "error": holder.OTHER_BOT, "version": 1}]


def test_status_reported_without_the_token(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: refused(TOKEN_A)})
    log = []
    follow, _, _ = follower(fake_core, config, bots, clock, log)
    follow.turn()
    bots.me[TOKEN_A] = me(7000001, "abot")
    clock.now += holder.CHECK_SECONDS
    follow.turn()
    assert config.statuses == [
        {"ok": False, "username": None, "error": "Telegram refuses this token", "version": 1},
        {"ok": True, "username": "abot", "error": None, "version": 1},
    ]
    secret = TOKEN_A.split(":", 1)[1]
    written = json.dumps(config.statuses) + "\n".join(log)
    assert secret not in written and "/bot" not in written


def test_status_reported_every_10_minutes_while_running(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(7000001, "abot")})
    follow, held, _ = follower(fake_core, config, bots, clock, [])
    follow.turn()
    client = held.client()
    clock.now += holder.CHECK_SECONDS - 1
    follow.turn()
    assert len(config.statuses) == 1
    clock.now += 1
    follow.turn()
    assert len(config.statuses) == 2 and bots.getme_calls() == 2
    assert held.client() is client  # the same token: the running client is kept


def test_no_bot_idles_and_logs_once(fake_core, clock, tg):
    config = BotConfig()
    log = []
    follow, held, linked = follower(fake_core, config, Bots({}), clock, log)
    for _ in range(3):
        follow.turn()
        clock.now += holder.CHECK_SECONDS
    assert held.client() is None
    assert log == ["no bot configured"]
    assert config.statuses == []

    sleeps = []
    ctx = BotContext(core=follow._core, tg=None, chat_id=0, panel=None, panel_url="https://p")
    turns = iter([False, False, True])
    bot.poll_loop(ctx, held, linked, lambda: next(turns), log=log.append, sleep=sleeps.append)
    assert sleeps == [bot.IDLE_SECONDS] * 2

    claims = len(fake_core.calls)
    delivered = []
    delivery.delivery_loop(follow._core, held, lambda: len(delivered) >= 2,
                           sleep_fn=delivered.append, log=log.append)
    assert delivered == [delivery.POLL_SECONDS] * 2
    assert len(fake_core.calls) == claims  # nothing claimed with no bot to send it


def test_a_removed_bot_stops_both_loops_and_logs_once(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(7000001, "abot")})
    log = []
    follow, held, linked = follower(fake_core, config, bots, clock, log)
    follow.turn()
    assert held.client() is not None
    config.token, config.version, config.chats = None, 2, []
    config.ever_configured = True
    follow.turn()
    follow.turn()
    assert held.client() is None
    assert not linked.contains(OWNER, refresh=False)
    assert log == ["no bot configured"]


def test_a_token_core_can_no_longer_read_stops_the_bot_at_the_same_version(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(7000001, "abot")})
    log = []
    follow, held, _ = follower(fake_core, config, bots, clock, log)
    follow.turn()
    assert held.client() is not None
    config.token, config.ever_configured = None, True  # core lost its key: same row, same version
    follow.turn()
    assert config.version == 1 and held.client() is None
    assert log == ["no bot configured"]


def test_refused_token_retries_getme_every_10_min(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: refused(TOKEN_A)})
    follow, held, _ = follower(fake_core, config, bots, clock, [])
    follow.turn()
    for step in (30, 300, holder.CHECK_SECONDS - 1):
        clock.now = 1000.0 + step
        follow.turn()
    assert bots.getme_calls() == 1 and held.client() is None
    bots.me[TOKEN_A] = me(7000001, "abot")
    clock.now = 1000.0 + holder.CHECK_SECONDS
    follow.turn()
    assert bots.getme_calls() == 2
    assert held.client().token == TOKEN_A


def test_a_getme_telegram_does_not_answer_is_tried_again_next_turn(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: urllib.error.URLError("down")})
    log = []
    follow, held, _ = follower(fake_core, config, bots, clock, log)
    follow.turn()
    assert held.client() is None and config.statuses == []
    bots.me[TOKEN_A] = me(7000001, "abot")
    clock.now += holder.CONFIG_SECONDS
    follow.turn()
    assert held.client().token == TOKEN_A
    assert log[0] == "telegram getMe failed: URLError"


def test_import_exactly_once_and_never_after_ever_configured(fake_core, clock):
    config = BotConfig()
    bots = Bots({TOKEN_A: me(7000001, "abot")})
    follow, held, linked = follower(fake_core, config, bots, clock, [], env=(TOKEN_A, OWNER))
    follow.turn()
    assert config.imports == [{"token": TOKEN_A, "chat_id": OWNER,
                               "chat_title": "Ann Lee (@ann)"}]
    for _ in range(3):
        clock.now += holder.CHECK_SECONDS
        follow.turn()
    assert len(config.imports) == 1
    assert (held.client().token, held.version) == (TOKEN_A, 1)
    assert linked.contains(OWNER, refresh=False)

    removed = BotConfig(ever_configured=True)
    log = []
    follow, held, linked = follower(fake_core, removed, bots, clock, log, env=(TOKEN_A, OWNER))
    for _ in range(3):
        follow.turn()
        clock.now += holder.CHECK_SECONDS
    assert removed.imports == [] and held.client() is None
    assert not linked.contains(OWNER, refresh=False)
    assert log == ["no bot configured"]


def test_an_import_core_refuses_runs_on_the_env_pair_and_tries_again_later(fake_core, clock):
    config = BotConfig()
    config.import_answer = (503, {"detail": "This server cannot keep a bot token"})
    bots = Bots({TOKEN_A: me(7000001, "abot")})
    log = []
    follow, held, linked = follower(fake_core, config, bots, clock, log, env=(TOKEN_A, OWNER))
    follow.turn()
    assert (held.client().token, held.bot_id, held.version) == (TOKEN_A, 7000001, 0)
    assert linked.contains(OWNER, refresh=False)
    assert config.statuses == [{"ok": True, "username": "abot", "error": None,
                                "version": None}]
    clock.now += holder.CONFIG_SECONDS
    follow.turn()
    assert len(config.imports) == 1
    clock.now += holder.CHECK_SECONDS
    follow.turn()
    assert len(config.imports) == 2
    assert "telegram import refused: 503" in log


def test_an_env_token_telegram_refuses_is_not_imported(fake_core, clock):
    config = BotConfig()
    bots = Bots({TOKEN_A: refused(TOKEN_A)})
    follow, held, linked = follower(fake_core, config, bots, clock, [], env=(TOKEN_A, OWNER))
    follow.turn()
    assert config.imports == [] and held.client() is None
    assert not linked.contains(OWNER, refresh=False)
    assert config.statuses == [{"ok": False, "username": None,
                                "error": "Telegram refuses this token", "version": None}]


def test_heartbeat_file_turns_while_idle(fake_core, tmp_path, monkeypatch):
    fake_core.router = BotConfig().route
    core = Core(fake_core.url, "t", timeout=2)
    held = BotHolder(make_client=Bots({}))
    linked = LinkedChats(core)
    follow = Follower(core, held, linked, log=[].append)
    stop = threading.Event()
    beats = {}
    monkeypatch.setattr(bot, "IDLE_SECONDS", 0.01)
    ctx = BotContext(core=core, tg=None, chat_id=0, panel=None, panel_url="https://p")
    threads = [
        threading.Thread(target=bot.poll_loop, daemon=True, name="telegram",
                         args=(ctx, held, linked, tg_main.turning(beats, "telegram", stop))),
        threading.Thread(target=delivery.delivery_loop, daemon=True, name="delivery",
                         args=(core, held, tg_main.turning(beats, "delivery", stop)),
                         kwargs={"sleep_fn": lambda _s: stop.wait(0.01)}),
        threading.Thread(target=follow.run, daemon=True, name="config",
                         args=(tg_main.turning(beats, "config", stop), lambda _s: stop.wait(0.01))),
    ]
    for thread in threads:
        thread.start()
    heartbeat = tmp_path / "alive"
    result = {}
    supervisor = threading.Thread(target=lambda: result.update(code=tg_main.supervise(
        threads, beats, stop, str(heartbeat), sleep=lambda _s: stop.wait(0.01))))
    supervisor.start()
    for _ in range(200):
        if heartbeat.exists():
            break
        stop.wait(0.01)
    stop.set()
    supervisor.join(5)
    for thread in threads:
        thread.join(5)
    assert heartbeat.exists()
    assert result == {"code": 0}
    assert held.client() is None
    assert not any(path == "/api/outbox/claim" for _, path, _ in fake_core.calls)



def test_an_import_core_already_has_is_answered_200_and_kept_once(fake_core, clock):
    """Another instance of the service imported the same pair after this one read the config:
    core answers the repeat 200 and keeps the one bot."""
    config = BotConfig()
    bots = Bots({TOKEN_A: me(7000001, "abot")})
    log = []
    follow, held, _ = follower(fake_core, config, bots, clock, log, env=(TOKEN_A, OWNER))
    raced = {"armed": True}

    def route(method, path, body):
        answer = config.route(method, path, body)
        if (method, path) == ("GET", "/api/telegram/config") and raced.pop("armed", False):
            config.route("POST", "/api/telegram/import",
                         {"token": TOKEN_A, "chat_id": OWNER, "chat_title": "Ann Lee (@ann)"})
        return answer

    fake_core.router = route
    follow.turn()
    assert len(config.imports) == 2
    assert "telegram bot imported from the env" in log
    assert not any(line.startswith("telegram import refused") for line in log)
    assert (config.token, config.version, config.chats) == (
        TOKEN_A, 1, [{"chat_id": OWNER, "muted": False}])
    assert held.client().token == TOKEN_A
    # a different pair once a bot exists is still refused
    assert config.route("POST", "/api/telegram/import",
                        {"token": TOKEN_B, "chat_id": OWNER})[0] == 409


def test_a_status_report_of_a_replaced_token_is_refused_and_the_bot_kept(fake_core, clock):
    """The panel saved another token between the check and its report: core answers 409, the
    report is logged, and the next turn checks and runs the new token."""
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(7000001, "abot"), TOKEN_A2: me(7000001, "abot")})
    log = []
    follow, held, _ = follower(fake_core, config, bots, clock, log)
    saved = {"armed": True}

    def route(method, path, body):
        if (method, path) == ("POST", "/api/telegram/status") and saved.pop("armed", False):
            config.save(TOKEN_A2)  # the owner pasted a new token meanwhile
        return config.route(method, path, body)

    fake_core.router = route
    follow.turn()
    assert log == ["telegram status report failed: CoreRefused"]
    assert (held.client().token, held.version) == (TOKEN_A, 1)
    follow.turn()
    assert (held.client().token, held.version) == (TOKEN_A2, 2)
    assert [s["version"] for s in config.statuses] == [1, 2]
    assert log == ["telegram status report failed: CoreRefused"]


def test_a_status_report_for_a_removed_bot_is_404(fake_core):
    config = BotConfig(ever_configured=True)
    config.removed = True
    assert config.route("POST", "/api/telegram/status",
                        {"ok": True, "username": None, "error": None, "version": 1}) == (
        404, {"detail": "No bot is configured"})
    assert BotConfig().route("POST", "/api/telegram/status", {"ok": True})[0] == 200
    config.status_answer = (503, {"detail": "down"})
    assert config.route("POST", "/api/telegram/status", {"ok": True})[0] == 503


def test_a_verified_bot_with_topic_mode_sets_the_profile(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(7000001, "mooring_test_bot", topics=True)})
    follow, held, _ = follower(fake_core, config, bots, clock, [])
    assert held.profile() == Profile(False, None)
    follow.turn()
    assert held.profile() == Profile(True, "mooring_test_bot")


@pytest.mark.parametrize("flag", [False, "yes", None, 1])
def test_topic_mode_is_off_when_getme_omits_it_or_says_false(fake_core, clock, flag):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    answer = me(7000001, "mooring_test_bot")
    if flag is None:
        del answer["has_topics_enabled"]
    else:
        answer["has_topics_enabled"] = flag
    follow, held, _ = follower(fake_core, config, Bots({TOKEN_A: answer}), clock, [])
    follow.turn()
    assert held.profile() == Profile(False, "mooring_test_bot")


def test_a_toggle_is_seen_on_the_next_check_without_a_new_version(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(7000001, "mooring_test_bot", topics=False)})
    follow, held, _ = follower(fake_core, config, bots, clock, [])
    follow.turn()
    assert held.profile().topics is False
    bots.me[TOKEN_A] = me(7000001, "mooring_test_bot", topics=True)
    follow.turn()  # not due yet: getMe is not asked again
    assert held.profile().topics is False
    clock.now += holder.CHECK_SECONDS
    follow.turn()
    assert held.version == 1
    assert held.profile() == Profile(True, "mooring_test_bot")


def test_clear_and_a_refused_token_reset_the_profile(fake_core, clock):
    config = BotConfig(token=TOKEN_A, chats=[OWNER])
    bots = Bots({TOKEN_A: me(7000001, "mooring_test_bot", topics=True)})
    follow, held, _ = follower(fake_core, config, bots, clock, [])
    follow.turn()
    assert held.profile().topics is True
    held.clear()
    assert held.profile() == Profile(False, None)

    clock.now += holder.CHECK_SECONDS
    follow.turn()  # the holder is empty: verified again
    assert held.profile().topics is True
    bots.me[TOKEN_A] = refused(TOKEN_A)
    clock.now += holder.CHECK_SECONDS
    follow.turn()
    assert held.client() is None
    assert held.profile() == Profile(False, None)


def test_swap_resets_the_profile(fake_core, clock):
    held = BotHolder(make_client=Bots({}))
    held.set_profile(True, "mooring_test_bot")
    held.swap(TOKEN_A, 7000001, 1)
    assert held.profile() == Profile(False, None)


def test_the_env_pair_sets_the_profile_too(fake_core, clock):
    config = BotConfig()
    bots = Bots({TOKEN_A: me(7000001, "mooring_test_bot", topics=True)})
    follow, held, _ = follower(fake_core, config, bots, clock, [], env=(TOKEN_A, OWNER))
    follow.turn()
    assert held.profile() == Profile(True, "mooring_test_bot")
