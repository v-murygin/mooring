"""holder.py - the bot the service runs, and the loop that follows core's bot settings.

The owner saves the bot token in the panel; core keeps it and answers `GET /api/telegram/config`
with a version that goes up on every save. The config loop reads that every CONFIG_SECONDS; on a
new version it reads the token, checks it with getMe and swaps the client in `BotHolder`, which
the poll and delivery loops read at the top of each turn. With no bot anywhere both loops idle.

The env pair (WM_TELEGRAM_BOT_TOKEN, WM_TELEGRAM_CHAT_ID) seeds an install that never had a bot
in core: it is imported once and, while core cannot take it, run as is. Once a bot row exists
(`ever_configured`) the env pair is never used again, also after the bot is removed.

Log lines name exception types only: a Telegram URL holds the token.
"""

import collections
import http.client
import threading
import time
import urllib.error

from .core import CoreDown, CoreRefused
from .link import chat_title
from .tgapi import TelegramApi

CONFIG_SECONDS = 30
# How often a token in use, or one Telegram refused, is checked with getMe again and reported.
CHECK_SECONDS = 600
# The version the holder carries while it runs on the env pair: core counts saves from 1.
ENV_VERSION = 0
REFUSED = "Telegram refuses this token"
OTHER_BOT = "This token belongs to another bot"
# getMe answers about the token itself; anything else is about the moment.
_REFUSING_CODES = frozenset({401, 403, 404})
_TRANSPORT = (urllib.error.URLError, OSError, ValueError, http.client.HTTPException)


# What getMe says about the bot besides who it is: `topics` is `has_topics_enabled`, `username` the
# bot's @name (None when getMe gives none). The default is a bot with no topic mode.
Profile = collections.namedtuple("Profile", "topics username")
_NO_PROFILE = Profile(False, None)


def bot_id_of(token: str) -> int:
    """The bot's own user id: the numeric prefix of its token (`123456:ABC...`), 0 when the
    token has none."""
    prefix = token.split(":", 1)[0]
    return int(prefix) if prefix.isascii() and prefix.isdigit() else 0


class BotHolder:
    """The bot both loops talk through. `client()` is None while there is no bot to run."""

    def __init__(self, make_client=TelegramApi):
        self._make = make_client
        self._lock = threading.Lock()
        self._client = None
        self._bot_id = 0
        self._version = None
        self._profile = _NO_PROFILE

    def client(self):
        with self._lock:
            return self._client

    def current(self) -> tuple:
        """The client and its bot id, read together."""
        with self._lock:
            return self._client, self._bot_id

    @property
    def bot_id(self) -> int:
        with self._lock:
            return self._bot_id

    @property
    def version(self) -> int | None:
        with self._lock:
            return self._version

    def profile(self) -> Profile:
        with self._lock:
            return self._profile

    def set_profile(self, topics: bool, username: str | None) -> None:
        with self._lock:
            self._profile = Profile(topics, username)

    def swap(self, token: str, bot_id: int, version: int) -> None:
        client = self._make(token)
        with self._lock:
            self._client, self._bot_id, self._version = client, bot_id, version
            self._profile = _NO_PROFILE

    def clear(self) -> None:
        with self._lock:
            self._client, self._bot_id, self._version = None, 0, None
            self._profile = _NO_PROFILE


class Follower:
    """One turn reads core's config and brings the holder and the linked set in line with it.
    `env` is the `(token, chat_id)` pair from the service's env, or None."""

    def __init__(self, core, holder: BotHolder, linked, *, env=None, make_client=TelegramApi,
                 clock=time.monotonic, log=print):
        self._core, self._holder, self._linked = core, holder, linked
        self._env, self._make, self._clock, self._log = env, make_client, clock, log
        self._checked = None      # the version last checked with getMe (ENV_VERSION: the env pair)
        self._next_check = 0.0
        self._idle_logged = False
        self._core_failing = False

    def run(self, should_stop, wait) -> None:
        """Turn every CONFIG_SECONDS until should_stop(); `wait` is the stop flag's wait."""
        while not should_stop():
            try:
                self.turn()
            except Exception as err:  # noqa: BLE001 - never crash the config thread
                self._log(f"telegram config turn failed: {type(err).__name__}")
            wait(CONFIG_SECONDS)

    def turn(self) -> None:
        try:
            config = self._core.telegram_config()
        except (CoreDown, CoreRefused) as err:
            if not self._core_failing:
                self._log(f"telegram config read failed: {type(err).__name__}")
            self._core_failing = True
            return
        self._core_failing = False
        chats = config.get("chats") or []
        if config.get("configured"):
            self._idle_logged = False
            if config.get("version") != self._checked or self._due():
                self._check_saved(config.get("bot_id"), config.get("version"))
            self._linked.update(chats)
            self._linked.use_env_chat(None)
        elif not config.get("ever_configured") and self._env is not None:
            self._idle_logged = False
            self._run_on_env()
        else:
            self._linked.update(chats)
            self._linked.use_env_chat(None)
            self._idle()

    def _due(self) -> bool:
        return self._clock() >= self._next_check

    def _checked_now(self, version) -> None:
        self._checked, self._next_check = version, self._clock() + CHECK_SECONDS

    def _check_saved(self, bot_id, config_version) -> None:
        """The panel's token: read, checked with getMe, in use when Telegram accepts it."""
        try:
            answer = self._core.bot_token()
        except CoreRefused as err:
            if err.status == 404:  # unreadable or removed since the config was read
                self._idle()
                return
            self._log(f"telegram token read failed: {type(err).__name__}")
            return
        except CoreDown as err:
            self._log(f"telegram token read failed: {type(err).__name__}")
            return
        token, version = answer.get("token"), answer.get("version")
        if version != config_version:  # saved again between the two reads: the next turn rereads
            return
        verdict = self._verify(token, bot_id, version)
        if verdict is None:  # Telegram did not answer: the next turn tries again
            return
        ok, username, error, topics = verdict
        self._checked_now(version)
        if not ok:
            self._holder.clear()
        else:
            if self._holder.version != version or self._holder.client() is None:
                self._holder.swap(token, bot_id, version)
            self._holder.set_profile(topics, username)
        self._report(ok, username, error, version)

    def _run_on_env(self) -> None:
        """No bot was ever saved in core: import the env pair once, and run it meanwhile."""
        if self._checked == ENV_VERSION and not self._due():
            return
        token, chat_id = self._env
        bot_id = bot_id_of(token)
        verdict = self._verify(token, bot_id, "env")
        if verdict is None:
            return
        ok, username, error, topics = verdict
        self._checked_now(ENV_VERSION)
        if not ok:
            self._holder.clear()
            self._linked.use_env_chat(None)
            self._report(False, None, error, None)
            return
        self._import(token, chat_id)
        if self._holder.version != ENV_VERSION:
            self._holder.swap(token, bot_id, ENV_VERSION)
        self._holder.set_profile(topics, username)
        self._linked.use_env_chat(chat_id)
        self._report(True, username, None, None)

    def _import(self, token: str, chat_id: int) -> None:
        """Hand the env pair to core. Once that lands (or a bot was saved meanwhile, 409) core
        answers `ever_configured`, so this never runs again."""
        try:
            chat = self._make(token).get_chat(chat_id)
        except _TRANSPORT:
            chat = {}
        title = chat_title({**(chat if isinstance(chat, dict) else {}), "id": chat_id})
        try:
            self._core.import_bot(token, chat_id, title)
        except CoreRefused as err:
            self._log(f"telegram import refused: {err.status}")
            return
        except CoreDown as err:
            self._log(f"telegram import failed: {type(err).__name__}")
            return
        self._log("telegram bot imported from the env")

    def _verify(self, token, bot_id, version) -> tuple | None:
        """`(ok, username, error, topics)` from getMe, or None when Telegram did not answer."""
        try:
            me = self._make(token).get_me()
        except urllib.error.HTTPError as err:  # a URLError: first
            if err.code in _REFUSING_CODES:
                self._log(f"telegram token refused (version {version}): {type(err).__name__}")
                return False, None, REFUSED, False
            self._log(f"telegram getMe failed: {type(err).__name__} {err.code}")
            return None
        except _TRANSPORT as err:
            self._log(f"telegram getMe failed: {type(err).__name__}")
            return None
        if not isinstance(me, dict) or me.get("id") != bot_id:
            return False, None, OTHER_BOT, False
        username = me.get("username")
        topics = me.get("has_topics_enabled") is True
        return True, username if isinstance(username, str) else None, None, topics

    def _report(self, ok: bool, username, error, version) -> None:
        try:
            self._core.report_status(ok, username, error, version)
        except (CoreDown, CoreRefused) as err:
            self._log(f"telegram status report failed: {type(err).__name__}")

    def _idle(self) -> None:
        if self._holder.client() is not None or self._holder.version is not None:
            self._holder.clear()
        self._checked = None
        if not self._idle_logged:
            self._log("no bot configured")
            self._idle_logged = True
