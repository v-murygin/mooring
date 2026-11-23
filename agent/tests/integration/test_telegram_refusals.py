"""What Telegram's refusals do to the deliveries in a real core: the telegram service's own
delivery loop (in its own interpreter, see `telegram_driver.py`) against a real core, with one
healthy chat, one that blocked the bot and one Telegram no longer knows."""
import json
import os
import subprocess
from pathlib import Path

from tests.integration.conftest import REPO, TELEGRAM_TOKEN, sql

TELEGRAM_DIR = REPO / "telegram"
TELEGRAM_PYTHON = TELEGRAM_DIR / ".venv" / "bin" / "python"
DRIVER = Path(__file__).resolve().parent / "telegram_driver.py"
HEALTHY, BLOCKED, GONE = 2001, 2002, 2003
NOTICES = 5  # core shows a chat as refusing after this many refusals in a row
REVOKED = {"*": [401, "Unauthorized"]}
CHAT_REFUSALS = {str(BLOCKED): [403, "Forbidden: bot was blocked by the user"],
                 str(GONE): [400, "Bad Request: chat not found"]}


def drive(core_url: str, refusals: dict, turns: int) -> dict:
    assert TELEGRAM_PYTHON.exists(), f"{TELEGRAM_PYTHON} is missing: run uv sync in telegram/"
    result = subprocess.run(
        [str(TELEGRAM_PYTHON), str(DRIVER), core_url, TELEGRAM_TOKEN, json.dumps(refusals),
         str(turns)],
        cwd=TELEGRAM_DIR, env={"PATH": os.environ["PATH"], "PYTHONPATH": str(TELEGRAM_DIR)},
        capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def deliveries() -> dict[int, list[str]]:
    rows = sql("SELECT chat_id, delivered_at IS NOT NULL AS delivered, "
               "refused_at IS NOT NULL AS refused FROM notification_deliveries "
               "ORDER BY notification_id, chat_id")
    states: dict[int, list[str]] = {}
    for row in rows:
        state = "delivered" if row["delivered"] else "refused" if row["refused"] else "open"
        states.setdefault(row["chat_id"], []).append(state)
    return states


def refusing(owner) -> dict[int, bool]:
    return {c["chat_id"]: c["refusing"] for c in owner.get("/api/telegram/chats")["chats"]}


def test_a_revoked_bot_releases_while_a_refusing_chat_refuses_only_its_own(core_server,
                                                                           owner):
    for chat in (HEALTHY, BLOCKED, GONE):
        sql("INSERT INTO telegram_chats (chat_id, title, linked_by) VALUES (%s, 'Chat', 'panel')",
            [chat])
    for _ in range(NOTICES):
        assert owner.post("/api/telegram/test") == {"chats": 3}

    # A 401 is about the bot: every delivery is given back, none is counted against a chat.
    revoked = drive(core_server.url, REVOKED, turns=2 * NOTICES)
    assert len(revoked["asked"]) == 2 * NOTICES
    assert deliveries() == {chat: ["open"] * NOTICES for chat in (HEALTHY, BLOCKED, GONE)}
    assert refusing(owner) == {HEALTHY: False, BLOCKED: False, GONE: False}
    assert all("will retry" in line for line in revoked["log"])

    # A 403 or a 400 "chat not found" is about that chat: its delivery is refused at the first
    # answer, and the healthy chat gets every notice in between.
    sent = drive(core_server.url, CHAT_REFUSALS, turns=3 * NOTICES + 2)
    assert sent["asked"] == [HEALTHY, BLOCKED, GONE] * NOTICES
    assert deliveries() == {HEALTHY: ["delivered"] * NOTICES, BLOCKED: ["refused"] * NOTICES,
                            GONE: ["refused"] * NOTICES}
    assert refusing(owner) == {HEALTHY: False, BLOCKED: True, GONE: True}
    delivered = sql("SELECT telegram_message_id FROM notification_deliveries "
                    "WHERE chat_id = %s ORDER BY notification_id", [HEALTHY])
    assert [row["telegram_message_id"] for row in delivered] == [
        1001 + 3 * i for i in range(NOTICES)]
