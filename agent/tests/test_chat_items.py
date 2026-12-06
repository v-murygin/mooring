"""The neutral chat item format: what an update may carry and how text is cut."""
import pytest

from wm_agent import chat_items
from wm_agent.chat_items import TEXT_MAX_CHARS, check, cut

T0 = "2026-05-01T10:00:00Z"
T1 = "2026-05-01T10:00:03+00:00"

ONE_OF_EACH = [
    {"op": "started", "id": "u1", "kind": "user", "turn": "u1", "parent": None, "text": "hi",
     "images": [{"mime": "image/png"}], "fork_at": "u1", "started_at": T0},
    {"op": "started", "id": "m1/0", "kind": "message", "turn": "u1", "text": "ok",
     "truncated": False, "status": "done", "started_at": T0, "ended_at": T1},
    {"op": "started", "id": "m1/1", "kind": "thinking", "turn": "u1", "text": "hm",
     "truncated": True},
    {"op": "started", "id": "t1", "kind": "tool", "turn": "u1", "parent": "s1",
     "status": "running", "name": "Bash", "tool_kind": "command", "title": "ls",
     "input": {"command": "ls"}, "detail": {"command": "ls"}, "output": None,
     "request_id": "r1"},
    {"op": "started", "id": "p1", "kind": "plan", "turn": "u1", "text": "1. look",
     "request_id": "r2"},
    {"op": "started", "id": "d1", "kind": "todo", "turn": "u1",
     "todos": [{"text": "write", "status": "in_progress", "active": "Writing"},
               {"text": "ship", "status": "pending", "active": None}]},
    {"op": "started", "id": "s1", "kind": "subagent", "turn": "u1", "agent_type": "Explore",
     "title": "look around", "output": {"text": "done", "truncated": False, "is_error": False}},
    {"op": "started", "id": "n1", "kind": "notice", "turn": None, "notice_kind": "divider",
     "text": "Compacted"},
    {"op": "delta", "id": "m1/0", "text": " more"},
    {"op": "completed", "id": "t1", "status": "done", "ended_at": T1, "request_id": None,
     "output": {"text": "a\nb", "truncated": False, "is_error": False}},
    {"op": "completed", "id": "m1/0", "text": "ok, done", "ended_at": None},
]


@pytest.mark.parametrize("update", ONE_OF_EACH, ids=lambda u: f"{u['op']}-{u['id']}")
def test_check_accepts_one_update_of_each_kind(update):
    check(update)


@pytest.mark.parametrize("update, field", [
    ({"op": "started", "id": "x", "kind": "image"}, "kind"),
    ({"op": "started", "id": "x"}, "kind"),
    ({"op": "begin", "id": "x", "kind": "user"}, "op"),
    ({"id": "x", "kind": "user"}, "op"),
    ({"op": "started", "id": "", "kind": "user"}, "id"),
    ({"op": "started", "id": 7, "kind": "user"}, "id"),
    ({"op": "started", "id": "x", "kind": "tool", "tool_kind": "shell"}, "tool_kind"),
    ({"op": "completed", "id": "x", "tool_kind": "shell"}, "tool_kind"),
    ({"op": "started", "id": "x", "kind": "message", "status": "paused"}, "status"),
    ({"op": "completed", "id": "x", "status": "finished"}, "status"),
    ({"op": "started", "id": "x", "kind": "notice", "notice_kind": "banner"}, "notice_kind"),
    ({"op": "started", "id": "x", "kind": "todo",
      "todos": [{"text": "a", "status": "blocked", "active": None}]}, "todos"),
    ({"op": "started", "id": "x", "kind": "user", "started_at": "yesterday"}, "started_at"),
    ({"op": "started", "id": "x", "kind": "message", "colour": "red"}, "colour"),
    ({"op": "started", "id": "x", "kind": "message", "text": 5}, "text"),
    ({"op": "started", "id": "x", "kind": "message", "text": "a" * (TEXT_MAX_CHARS + 1)}, "text"),
    ({"op": "started", "id": "x", "kind": "message", "name": "Bash"}, "name"),
    ({"op": "started", "id": "x", "kind": "user", "images": [{"mime": 1}]}, "images"),
    ({"op": "started", "id": "x", "kind": "tool", "output": {"text": "x"}}, "output"),
])
def test_check_refuses_unknown_kind_op_tool_kind_and_status(update, field):
    with pytest.raises(ValueError, match=field):
        check(update)


@pytest.mark.parametrize("kind, fields", [
    ("user", {"text": "hi"}), ("plan", {"text": "p"}),
    ("notice", {"notice_kind": "other", "text": "n"}), ("tool", {"input": {"a": "b"}}),
])
def test_every_kind_with_text_or_input_can_be_marked_truncated(kind, fields):
    check({"op": "started", "id": "x", "kind": kind, "truncated": True, **fields})


def test_a_kind_without_text_has_no_truncated():
    for kind in ("todo", "subagent"):
        with pytest.raises(ValueError, match="truncated"):
            check({"op": "started", "id": "x", "kind": kind, "truncated": True})


def test_check_refuses_what_is_not_an_update():
    for bad in (None, "started", ["started"]):
        with pytest.raises(ValueError, match="update"):
            check(bad)


def test_delta_carries_only_text():
    check({"op": "delta", "id": "m1/0", "text": "x"})
    for extra in ({"status": "done"}, {"kind": "message"}, {"turn": "u1"}):
        with pytest.raises(ValueError, match=next(iter(extra))):
            check({"op": "delta", "id": "m1/0", "text": "x", **extra})
    with pytest.raises(ValueError, match="text"):
        check({"op": "delta", "id": "m1/0"})
    with pytest.raises(ValueError, match="text"):
        check({"op": "delta", "id": "m1/0", "text": None})


def test_cut_marks_truncated_at_the_limit():
    assert cut("abc", 3) == ("abc", False)
    assert cut("abcd", 3) == ("abc", True)
    assert cut("") == ("", False)
    assert cut("a" * TEXT_MAX_CHARS) == ("a" * TEXT_MAX_CHARS, False)
    out, truncated = cut("a" * (TEXT_MAX_CHARS + 1))
    assert (len(out), truncated) == (TEXT_MAX_CHARS, True)
    assert TEXT_MAX_CHARS == 32 * 1024


def test_cut_never_splits_a_surrogate_pair():
    out, truncated = cut("ab\U0001F600cd", 3)
    assert (out, truncated) == ("ab\U0001F600", True)
    out.encode("utf-8")
    # a pair held as two code points, as a lax decoder leaves it
    high, low = chr(0xD83D), chr(0xDE00)
    pair = f"ab{high}{low}cd"
    assert cut(pair, 3) == ("ab", True)
    assert cut(pair, 4) == (f"ab{high}{low}", True)


def test_the_constants_name_what_the_doc_names():
    assert chat_items.KINDS == ("user", "message", "thinking", "tool", "plan", "todo",
                                "subagent", "notice")
    assert chat_items.OPS == ("started", "delta", "completed")
    assert chat_items.FACT_KEYS == ("title", "model", "context_tokens")
