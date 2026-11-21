"""The keys that answer a Claude Code TUI dialog (spike row 20, `docs/spike/dialog-keys.md`).

Key strings are literal bytes, as the terminal sends them (`"\\r"` Enter, `"\\x1b"` Esc,
`"\\x1b[B"` Down, `"\\x1b[C"` Right, digits). A string holding several keys is typed one key per
send. In every numbered permission, plan and single-select menu a digit selects and confirms at
once; Esc on a permission dialog acts as No. No and Esc fire no hook.

`expect` is text the screen shows while the dialog is open (at most `EXPECT_CHARS` characters of
the chosen option's label); the agent refuses to type when it is not on the screen.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

PERMISSION_CHOICES = ("allow", "always", "deny")
OTHER = "other"
EXPECT_CHARS = 24
FREE_TEXT_LABEL = "Type something."
ELICITATION_EXPECT = "Decline"
BOOLEAN_LABELS = ("Yes", "No")

_ESC = "\x1b"
_DOWN = "\x1b[B"
_RIGHT = "\x1b[C"
_ENTER = "\r"
_SPACE = " "

# tool -> choice -> (button label, keys, expect). "default" is every tool the spike did not
# single out: `1. Yes` first and Esc as No held on every permission dialog it drew.
_EDIT = {
    "allow": ("Yes", "1", "Yes"),
    "always": ("Yes, accept edits this session", "2", "Yes, and switch to accept"),
    "deny": ("No", "3", "No"),
}
_PERMISSION = {
    # option 2 is "always allow access to <cwd> from this project" or "don't ask again for:
    # <prefix> *", whichever the dialog shows; option 3 switches to auto mode; option 4 is No
    "Bash": {
        "allow": ("Yes", "1", "Yes"),
        "always": ("Yes, always (option 2)", "2", "Yes, and "),
        "deny": ("No", "4", "No"),
    },
    "Edit": _EDIT,
    "Write": _EDIT,
    "mcp": {
        "allow": ("Yes", "1", "Yes"),
        "always": ("Yes, don't ask again here", "2", "Yes, and don't ask again"),
        "deny": ("No", "3", "No"),
    },
    # option 2 ("manually approve edits") is not offered; option 3 is a text row
    "ExitPlanMode": {
        "allow": ("Yes, and use auto mode", "1", "Yes, and use auto mode"),
        "deny": ("No, keep planning", _ESC, "Tell Claude what to change"),
    },
    "default": {
        "allow": ("Yes", "1", "Yes"),
        "deny": ("No", _ESC, "No"),
    },
}

# A digit is one key: menus past row 9 are not answered by buttons.
_MAX_DIGIT = 9
_INDEX = re.compile(r"0|[1-9][0-9]*")


def _permission_entry(tool_name: str | None) -> dict | None:
    if tool_name is None or tool_name == "AskUserQuestion":
        return None
    if tool_name.startswith("mcp__"):
        return _PERMISSION["mcp"]
    return _PERMISSION.get(tool_name, _PERMISSION["default"])


def permission_labels(tool_name: str | None) -> dict[str, str] | None:
    """choice -> button label for this tool's permission dialog, in `PERMISSION_CHOICES` order;
    None when the tool has no permission dialog the buttons can answer."""
    entry = _permission_entry(tool_name)
    if entry is None:
        return None
    return {c: entry[c][0] for c in PERMISSION_CHOICES if c in entry}


def _index(choice: str, options: Sequence[str]) -> int | None:
    if not _INDEX.fullmatch(choice):
        return None
    index = int(choice)
    return index if index < len(options) else None


def free_text_keys(options: Sequence[str]) -> str | None:
    """The digit of AskUserQuestion's `Type something.` row, which follows the n options. It only
    moves the cursor into the text row: the caller types the text and `\\r` after it."""
    digit = len(options) + 1
    return str(digit) if options and digit <= _MAX_DIGIT else None


def _question_keys(choice: str, options: Sequence[str]) -> str | None:
    if free_text_keys(options) is None:
        return None
    if choice == OTHER:
        return free_text_keys(options)
    index = _index(choice, options)
    return None if index is None else str(index + 1)


def _elicitation_keys(field_kind: str | None, choice: str, options: Sequence[str]) -> str | None:
    index = _index(choice, options)
    if index is None:
        return None
    if field_kind == "enum":
        # expand, down to the value, select, down to Accept, confirm
        return _RIGHT + _DOWN * index + _SPACE + _DOWN + _ENTER
    if field_kind == "boolean" and len(options) == 2:
        # an untouched box counts as unset, so false is toggled on and off again
        toggles = _SPACE if index == 0 else _SPACE * 2
        return toggles + _DOWN + _ENTER
    return None


def keys_for(kind: str, tool_name: str | None, choice: str, options: Sequence[str]) -> str | None:
    """The keys that answer one dialog with `choice`, or None when the platform does not map it.

    `tool_name` is the marker's: the tool for a permission, `AskUserQuestion` for a question,
    the field kind (`enum` / `boolean`) for an elicitation. A multi-select question has no
    options in its marker, so it maps to None.
    """
    if kind == "permission":
        entry = _permission_entry(tool_name)
        return entry[choice][1] if entry and choice in entry else None
    if kind == "question":
        return _question_keys(choice, options)
    if kind == "elicitation":
        return _elicitation_keys(tool_name, choice, options)
    return None


def label_for(kind: str, tool_name: str | None, choice: str, options: Sequence[str]) -> str | None:
    """The button label of a choice `keys_for` maps, else None."""
    if keys_for(kind, tool_name, choice, options) is None:
        return None
    if kind == "permission":
        return permission_labels(tool_name)[choice]
    if kind == "question" and choice == OTHER:
        return "Other..."
    if kind == "elicitation" and tool_name == "boolean":
        return BOOLEAN_LABELS[int(choice)]
    return options[int(choice)]


def expect_for(kind: str, tool_name: str | None, choice: str, options: Sequence[str]) -> str | None:
    """The screen text that proves the dialog is still the one this choice answers."""
    if keys_for(kind, tool_name, choice, options) is None:
        return None
    if kind == "permission":
        text = _permission_entry(tool_name)[choice][2]
    elif kind == "question":
        text = FREE_TEXT_LABEL if choice == OTHER else options[int(choice)]
    else:
        # the values stay hidden until the list is expanded; Decline is drawn under every form
        text = ELICITATION_EXPECT
    return text[:EXPECT_CHARS]
