"""No dead buttons: every button on every screen reaches a handler, under 64 bytes.

The screens are rendered for real and every `callback_data` harvested; each must then reach
exactly the handler `bot.CALLBACKS` names for its first field. A registered prefix rendered
nowhere fails `test_every_registered_prefix_has_a_button`.
"""

import urllib.parse

import pytest
import worlds
from conftest import FakeTelegram
from fake_core import FakeCore, Schedules, Topics
from fake_panel import FakePanel

from wm_telegram import (
    answer_buttons,
    bot,
    continue_as,
    delivery,
    history,
    home,
    lists,
    live,
    machines_view,
    nav,
    newsession,
    prompts,
    question_form,
    replies,
    schedules_view,
    sessions_view,
    settings_view,
    ui,
)
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.panel_input import PanelInput

OWNER = 42
CARD = 9
SETTINGS = {"settings": {"quiet": {"start": "22:00", "end": "08:00"},
                         "kinds": {kind: "normal" for kind in nav.KINDS.values()}},
            "tz": "America/New_York", "quiet_now": False}

# (machines, sessions): 0, 1 and 2 machines against 0, 1, 9 and 17 sessions.
WORLDS = [(m, s) for m in (0, 1, 2) for s in (0, 1, 9, 17) if m or not s]

# The needs-input kinds, then the other states, in the order a world's sessions cycle.
STATES = [("needs_input", "permission"), ("needs_input", "question"),
          ("needs_input", "elicitation"), ("needs_input", "notify"), ("needs_input", "ask"),
          ("needs_input", "startup"), ("needs_input", "quota"), ("starting", None),
          ("running", None), ("idle", None), ("ended", None)]


def make_machines(count):
    # machine 1 has the agent watchdog, machine 2 does not (and is offline)
    return [worlds.machine(1, "Mac Studio", has_watchdog=True, accounts=(1, 2, 3)),
            worlds.machine(2, "MacBook Air", online=False)][:count]


def make_sessions(count, machines):
    rows = []
    for n in range(count):
        state, kind = STATES[n % len(STATES)]
        row = worlds.session(10 + n, machines[n % len(machines)]["id"], state=state, kind=kind,
                             capabilities={"continue_on_mac": True})
        if n == 9:  # an idle session started outside the platform: Continue in panel asks
            row.update(origin="external", model=None, effort=None, permission_mode=None)
        if n == 10 and count > 10:
            row["origin"] = "external"
        rows.append(row)
    return rows


FORM = [{"text": "Which fruit?", "options": ["Apple", "Banana"], "multi": False},
        {"text": "Which pets?", "options": ["Cat", "Dog"], "multi": True}]


def make_details(sessions):
    """Waiting sessions offer Yes / No, the first of them a whole-answer form instead."""
    waiting = [r for r in sessions if r["state"] == "needs_input"]
    return {r["id"]: worlds.detail(r, questions=FORM) if n == 0
            else worlds.detail(r, buttons=["allow", "deny"])
            for n, r in enumerate(waiting)}


def make_items(sessions):
    items = [{"agent_session_id": r["agent_session_id"], "cwd": r["cwd"],
              "title": f"conversation of cs-{r['id']}", "last_at": worlds.iso_ago(100 * i)}
             for i, r in enumerate(sessions[:4])]
    items += [{"agent_session_id": f"{n:08d}-1111-4000-8000-000000000000",
               "cwd": f"/Users/me/dev/old{n}", "title": f"old conversation {n}",
               "last_at": worlds.iso_ago(5000 + n)} for n in range(1, 18)]
    return items


def make_schedules(machines, sessions):
    """An enabled, a paused and a finished schedule per world with a machine; ten with 17
    sessions, so the list has a second page."""
    fake = Schedules(machines={m["id"]: {"name": m["name"], "online": m["online"]}
                               for m in machines},
                     sessions={r["id"]: {"machine_id": r["machine_id"], "cwd": r["cwd"],
                                         "title": None, "start_prompt": "go", "model": "opus",
                                         "effort": "high", "permission_mode": "auto"}
                               for r in sessions})
    if not machines:
        return fake
    fake.add("Daily report")
    fake.add("Paused", enabled=False)
    fake.add("Done once", recurrence={"kind": "once", "date": "2026-11-02", "time": "09:00"},
             enabled=False)
    for n in range(7 if len(sessions) >= 17 else 0):
        fake.add(f"job {n}", machine_id=machines[-1]["id"])
    return fake


class Walk:
    """One world's bot, its doubles, and the buttons its screens carried."""

    def __init__(self, machines, sessions):
        self.core = FakeCore().start()
        self.panel = FakePanel().start()
        self.tg = FakeTelegram()
        self.data = {}      # callback_data -> the screen that carried it
        self._seen = 0
        self.machines = make_machines(machines)
        self.sessions = make_sessions(sessions, self.machines) if machines else []
        self.schedules = make_schedules(self.machines, self.sessions)
        self.topics = Topics()

        def extra(method, path, body):
            if path.startswith("/api/telegram/topics"):
                return self.topics.route(method, path, body)
            if path.startswith("/api/schedules"):
                return self.schedules.route(method, path, body)
            if path == "/api/telegram/settings":
                return 200, SETTINGS
            if path.startswith("/api/sessions?view=archived"):  # worlds knows no such view
                query = dict(urllib.parse.parse_qsl(path.split("?", 1)[1]))
                return worlds._list({**query, "view": "all"}, self.machines,
                                    [r for r in self.sessions if r.get("archived_at")])
            return None

        worlds.serve(self.core, self.machines, self.sessions,
                     details=make_details(self.sessions), extra=extra)
        items = make_items(self.sessions)
        self.panel.router = lambda method, path, body: (200, {"items": items})
        self.ctx = BotContext(core=Core(self.core.url, "token", timeout=2), tg=self.tg,
                              chat_id=OWNER, panel=PanelInput(self.panel.url, "tok", timeout=2),
                              panel_url="https://panel.example", topics=True,
                              bot_username="mooring_test_bot")
        self.items = items

    def close(self):
        self.core.stop()
        self.panel.stop()

    def harvest(self, screen):
        for name, kw in self.tg.calls[self._seen:]:
            if name in ("send_message", "edit_message"):
                for row in (kw.get("reply_markup") or {}).get("inline_keyboard", []):
                    for button in row:
                        if "callback_data" in button:
                            self.data.setdefault(button["callback_data"], screen)
        self._seen = len(self.tg.calls)

    def command(self, text):
        bot.handle_update(self.ctx, {"update_id": 1, "message": {
            "message_id": 5, "chat": {"id": OWNER}, "from": {"id": OWNER}, "text": text}})
        self.harvest(text)

    def press(self, data):
        ui._done.clear()
        bot.handle_update(self.ctx, {"update_id": 1, "callback_query": {
            "id": "cb", "data": data, "from": {"id": OWNER},
            "message": {"message_id": CARD, "chat": {"id": OWNER}}}})
        self.harvest(data)

    def render_everything(self):
        for text in ("/home", "/inbox", "/sessions", "/machines", "/history", "/schedules",
                     "/settings", "a draft prompt"):
            self.command(text)
        for data in ("h", "cf", "ml", "hm:0:0", "tl:0", "tl:1"):
            self.press(data)
        for t in list(self.schedules.rows):  # a card of each, its run-now and delete asks
            for data in (nav.schedule(t, 0), nav.schedule_run(t, 0), nav.schedule_delete(t, 0)):
                self.press(data)
        for f in nav.FILTERS:  # every list filter, every machine scope, the second page
            for scope in (0, *(m["id"] for m in self.machines)):
                self.press(nav.sessions(f, scope, 0))
            self.press(nav.sessions(f, 0, 1))
        ended = [r for r in self.sessions if r["state"] == "ended"]
        for row in ended:  # the archived list needs an archived row; its card offers Unarchive
            row["archived_at"] = worlds.iso_ago(60)
        self.press(nav.sessions("x", 0, 0))
        for row in ended:
            self.press(nav.card(row["id"], nav.back_list("x", 0, 0)))
            row.pop("archived_at")
        for q in range(4):
            self.press(nav.settings_quiet(q))
        for kind in nav.KINDS:
            self.press(nav.settings_kind(kind))
        for m in self.machines:
            self.press(nav.machine(m["id"]))
            self.press(nav.history(m["id"], 0))
            self.press(nav.history(m["id"], 1))
            for c in nav.WATCHDOG:
                self.press(nav.watchdog(m["id"], c))
            for n in (1, 2, 3):  # the switch ask (a switch itself is `swc`, not pressed here)
                self.press(f"sw:{m['id']}:{n}")
            for item in self.items[:6] + self.items[-1:]:
                self.press(nav.history_item(m["id"], nav.history_hash(item["agent_session_id"]),
                                            0))
        for row in self.sessions:  # a card of every state, its stop ask and its resume step
            s = row["id"]
            self.press(nav.card(s, nav.back_home()))
            self.press(nav.stop(s, nav.back_home()))
            if row["origin"] != "external":  # the schedule presets of a platform card
                self.press(nav.schedule_presets(s, nav.back_home()))
            if row["state"] != "ended":  # its Topic button makes the topic and answers the link
                self.press(nav.topic(s))
            if row["state"] == "ended" and not row.get("model"):
                self.press(nav.resume_now(s, nav.back_home()))
            if row["origin"] == "external" and row["state"] == "idle":  # its confirm step
                self.press(nav.continue_in_panel(s, nav.back_home()))
            if row["origin"] == "platform" and row["state"] in ("running", "needs_input"):
                self.press(nav.continue_on_mac(s, nav.back_home()))  # which way, in a turn
        # the notice a reply to an ended session gets, and the other prompts' keyboards
        if self.sessions:
            _, markup = replies.ended_offer(self.sessions[0]["id"])
            self.tg.calls.append(("send_message", {"reply_markup": markup}))
            self.harvest("ended_offer")
        # the Details under a failed watchdog command and a failed restart, as core writes them
        for data in (nav.command_details(nav.ID_MAX), nav.event_details(nav.ID_MAX)):
            markup = delivery.build_keyboard([], [{"text": "Details", "data": data}])
            self.tg.calls.append(("send_message", {"reply_markup": markup}))
            self.harvest("watchdog notice")
        # the paused notice's account buttons, as the delivery builds them
        pause = {"text": "Continue as #9999", "data": nav.continue_as(nav.ID_MAX, 9999)}
        self.tg.calls.append(("send_message", {"reply_markup": delivery.build_keyboard(
            [], [pause], nav.ID_MAX)}))
        self.harvest("paused notice")
        # the Mac-switch warning a press on it puts there
        ask = {"inline_keyboard": [[
            {"text": "Switch", "callback_data": nav.continue_as_confirm(nav.ID_MAX, 9999)},
            {"text": "Cancel", "callback_data": nav.continue_as_cancel(nav.ID_MAX)}]]}
        self.tg.calls.append(("send_message", {"reply_markup": ask}))
        self.harvest("paused notice warning")
        # a live status message as core writes it, and its Stop confirm
        stop = {"text": "Stop", "data": nav.live_stop(nav.ID_MAX), "style": "danger"}
        for markup in (delivery.build_keyboard([], [stop]), live.confirm_markup(nav.ID_MAX)):
            self.tg.calls.append(("send_message", {"reply_markup": markup}))
            self.harvest("live status")


@pytest.fixture
def recorders(monkeypatch):
    """Every handler `bot.CALLBACKS` can reach, replaced by a recorder of its calls."""
    hits = []

    def screen(module):
        def handle(ctx, callback, route):
            hits.append((module.__name__, route.prefix, callback["data"]))
        monkeypatch.setattr(module, "handle", handle)

    for module in (home, sessions_view, machines_view, history, prompts, settings_view,
                   schedules_view, live, continue_as):
        screen(module)
    for module, name in ((answer_buttons, "handle_answer_callback"), (question_form, "handle"),
                         (newsession, "handle_ns_callback"), (lists, "handle_switch_callback")):
        monkeypatch.setattr(module, name,
                            lambda ctx, callback, _m=module.__name__:
                            hits.append((_m, None, callback["data"])))
    for prefix in (nav.NOP, "nw"):
        monkeypatch.setitem(bot.CALLBACKS, prefix, lambda ctx, callback, _p=prefix:
                            hits.append(("bot", _p, callback["data"])))
    return hits


def walk_all():
    """Render every world; the union of what its screens carried, data -> a screen."""
    found = {}
    for machines, sessions in WORLDS:
        walk = Walk(machines, sessions)
        try:
            walk.render_everything()
        finally:
            walk.close()
        for data, screen in walk.data.items():
            found.setdefault(data, f"{screen} (machines={machines}, sessions={sessions})")
    return found


def test_every_button_on_every_screen_decodes_to_a_handler(recorders):
    found = walk_all()
    assert found, "no screen carried a button"
    tg = FakeTelegram()
    ctx = BotContext(core=None, tg=tg, chat_id=OWNER, panel=None, panel_url="")
    failures = []
    for data, screen in sorted(found.items()):
        before = len(recorders)
        tg.calls.clear()
        if len(data.encode()) >= nav.MAX_BYTES:
            failures.append(f"{data!r} from {screen}: {len(data.encode())} bytes")
            continue
        bot.handle_update(ctx, {"update_id": 1, "callback_query": {
            "id": "cb", "data": data, "from": {"id": OWNER},
            "message": {"message_id": CARD, "chat": {"id": OWNER}}}})
        hits = recorders[before:]
        unknown = [kw for name, kw in tg.calls
                   if name == "answer_callback" and kw["text"] == bot.UNKNOWN]
        if len(hits) != 1 or unknown:
            failures.append(f"{data!r} from {screen}: handlers {hits}, unknown {bool(unknown)}")
        elif hits[0][1] is not None and hits[0][1] != data.split(":", 1)[0]:
            failures.append(f"{data!r} from {screen}: parsed as {hits[0][1]!r}")
    assert not failures, "\n".join(failures)


def test_every_registered_prefix_has_a_button():
    prefixes = {data.split(":", 1)[0] for data in walk_all()}
    missing = sorted(set(bot.CALLBACKS) - prefixes)
    assert not missing, f"no screen carries a button for: {missing}"


def test_an_unregistered_prefix_is_not_a_handler(recorders):
    tg = FakeTelegram()
    ctx = BotContext(core=None, tg=tg, chat_id=OWNER, panel=None, panel_url="")
    bot.handle_update(ctx, {"update_id": 1, "callback_query": {
        "id": "cb", "data": "zz:1", "from": {"id": OWNER},
        "message": {"message_id": CARD, "chat": {"id": OWNER}}}})
    assert recorders == []
    assert tg.calls == [("answer_callback", {"callback_id": "cb", "text": bot.UNKNOWN})]


def test_a_topic_press_on_a_walked_card_resolves():
    walk = Walk(1, 9)
    try:
        walk.render_everything()
        assert walk.topics.binds
        assert not [kw for name, kw in walk.tg.calls
                    if name == "answer_callback" and kw["text"] == sessions_view.TOPIC_FAILED]
    finally:
        walk.close()
