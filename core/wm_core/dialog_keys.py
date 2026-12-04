"""The keys that answer a Claude Code TUI dialog.

Key strings are literal terminal bytes; a string of several keys is typed one key per send. In a
numbered menu a digit selects and confirms at once; Esc on a permission dialog acts as No, and
neither fires a hook. `expect` is text the open dialog shows; the agent types only while it is on
the screen.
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
# `1. Submit answers` on the review screen a tabbed AskUserQuestion ends on
REVIEW_SUBMIT = "1"

_ESC = "\x1b"
_DOWN = "\x1b[B"
_RIGHT = "\x1b[C"
_ENTER = "\r"
_SPACE = " "

# tool -> choice -> (button label, keys, expect). "default": `1. Yes` first and Esc as No hold on
# every other permission dialog.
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


def form_keys(questions: Sequence[tuple[Sequence[str], bool]],
              answers: Sequence[tuple[Sequence[int], str | None]]) -> str | None:
    """The keys that answer a whole AskUserQuestion dialog, or None when they cannot be typed.

    `questions` are `(options, multi)` in the dialog's order, `answers` one `(picks, other)` per
    question: the picked option indexes and the free text, or None. A single-select question
    takes one pick or the text; a multi-select one any picks and the text. The free text is
    typed inside the keys, one character per send like every key. A dialog of more than one
    question or with a multi-select one shows tabs and a review screen at the end, where `1`
    submits. In a tab, a single-select digit selects and moves on; free text is its row's digit,
    the text and Enter. In a multi-select tab each digit toggles a row and the cursor stays on
    row 1; Down past the n options and the text row reaches Next (Submit on the last tab), and
    free text is typed on the text row, n Downs from row 1."""
    if len(questions) != len(answers) or not questions:
        return None
    tabbed = len(questions) > 1 or any(multi for _, multi in questions)
    keys = []
    for (options, multi), (picks, other) in zip(questions, answers, strict=True):
        text_row = free_text_keys(options)
        if text_row is None or any(not 0 <= p < len(options) for p in picks):
            return None
        if multi:
            if len(set(picks)) != len(picks) or not (picks or other):
                return None
            keys += [str(p + 1) for p in sorted(picks)]
            if other:
                keys += [_DOWN * len(options), other, _DOWN, _ENTER]
            else:
                keys += [_DOWN * (len(options) + 1), _ENTER]
        elif other and not picks:
            keys += [text_row, other, _ENTER]
        elif len(picks) == 1 and not other:
            keys.append(str(picks[0] + 1))
        else:
            return None
    if tabbed:
        keys.append(REVIEW_SUBMIT)
    return "".join(keys)


def form_expect(questions: Sequence[str]) -> str:
    """The screen text of a dialog `form_keys` answers: its first question, drawn when it opens."""
    return questions[0][:EXPECT_CHARS]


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
    the field kind (`enum` / `boolean`) for an elicitation. A dialog of several questions or a
    multi-select one has no `options` on its marker and maps to None: `form_keys` answers it.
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
