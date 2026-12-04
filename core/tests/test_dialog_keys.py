"""The dialog key table against `docs/reference/dialog-keys.md`, the record of what each key did."""

import re
from pathlib import Path

import pytest

from wm_core import dialog_keys
from wm_core.dialog_keys import form_expect, form_keys, free_text_keys, keys_for, permission_labels

KEYS_DOC = Path(__file__).resolve().parents[2] / "docs" / "reference" / "dialog-keys.md"
DOWN = "\x1b[B"
KEY = re.compile(r"\\x1b(\[[A-D])?|\\r|[0-9]| ")

# The doc's choice names -> the platform's choice; the rest are dialog rows no button offers.
PERMISSION_CHOICE = {
    "Yes": "allow", "Yes + auto mode": "allow",
    "Always allow dir": "always", "Don't ask again": "always", "Accept edits": "always",
    "No": "deny", "Esc": "deny",
}
PERMISSION_NOT_OFFERED = {"Switch to auto mode", "Yes, manual", "Feedback"}
QUESTION_NOT_OFFERED = {"Esc", "Chat about this", "to the review screen directly",
                        "free text in multi"}
ELICITATION_NOT_OFFERED = {"decline", "cancel"}


def _rows():
    """(section, dialog, tool, labels, choice, sends, verified) per table row with a choice;
    a blank dialog or tool cell continues the row above."""
    section = dialog = tool = None
    for line in KEYS_DOC.read_text().splitlines():
        if line.startswith(("## ", "### ")):
            section, dialog, tool = line.lstrip("#").strip(), None, None
            continue
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]]
        if len(cells) != 7 or cells[0] == "dialog" or set(cells[0]) <= {"-"} and cells[0]:
            continue
        dialog = cells[0] or dialog
        tool = cells[1] or tool
        if not cells[3]:
            continue  # a payload note, not a key
        # keys only: the cell also quotes screen text and typed text in backticks
        sends = [s.encode().decode("unicode_escape") for s in re.findall(r"`([^`]*)`", cells[4])
                 if KEY.fullmatch(s)]
        yield section, dialog, tool, cells[2], cells[3], sends, not re.match(r"no\b", cells[6])


def _menu_keys(sends: list[str]) -> str:
    """A digit selects and confirms at once, and Enter confirms the highlighted row, which is
    row 1 when the menu opens: Down k times then Enter is the digit k + 1."""
    if sends and sends[-1] == "\r" and all(s == DOWN for s in sends[:-1]):
        return str(len(sends))
    return "".join(sends)


def test_every_verified_row_of_the_dialog_keys_doc_maps():
    verified: dict[str, dict[str, set[str]]] = {}
    alias: dict[str, str] = {}
    checked = {"question": 0, "free text": 0, "multi": 0, "elicitation": 0}
    for section, dialog, tool, labels, choice, sends, ok in _rows():
        if not ok:
            continue  # left out: that dialog is answered in the panel
        if section == "Permission dialogs":
            same = re.search(r"same \d+ options as (\w+)", labels)
            if same:
                alias[tool] = same.group(1)
            if choice in PERMISSION_NOT_OFFERED:
                continue
            assert choice in PERMISSION_CHOICE, f"unmapped doc choice {choice!r} ({dialog})"
            ours = PERMISSION_CHOICE[choice]
            verified.setdefault(tool, {}).setdefault(ours, set()).add(_menu_keys(sends))
        elif section == "AskUserQuestion":
            if choice in QUESTION_NOT_OFFERED:
                continue
            if dialog.startswith("multi-select"):
                # no one key answers it: `form_keys` types the whole dialog
                assert keys_for("question", "AskUserQuestion", "0", ()) is None
                assert free_text_keys(()) is None
                checked["multi"] += 1
            elif choice == "free text":
                row = int(re.search(r"`(\d+)\. Type something\.`", labels).group(1))
                options = [f"option {i}" for i in range(row - 1)]
                assert free_text_keys(options) == sends[0]
                assert keys_for("question", "AskUserQuestion", "other", options) == sends[0]
                checked["free text"] += 1
            else:
                numbered = re.findall(r"`(\d+)\. ([^`]+)`", labels)
                options = [text for _, text in numbered]
                options = options[: options.index("Type something.")]
                index = options.index(choice)
                assert keys_for("question", "AskUserQuestion", str(index), options) == "".join(
                    sends), dialog
                checked["question"] += 1
        elif section.startswith("Elicitation"):
            if choice in ELICITATION_NOT_OFFERED:
                continue
            if tool.endswith("ask_flag"):
                values, value = ["true", "false"], choice
                kind = "boolean"
            else:
                values = re.findall(r"`◯ (\w+)`", labels)
                value, kind = choice.split(",")[0].strip(), "enum"
            assert keys_for("elicitation", kind, str(values.index(value)), values) == "".join(
                sends), dialog
            checked["elicitation"] += 1
    assert set(verified) == {"Bash", "Edit", "Write", "mcp__probe__echo_text", "ExitPlanMode"}
    assert checked == {"question": 1, "free text": 1, "multi": 1, "elicitation": 3}
    for tool, choices in verified.items():
        merged = {c: set(k) for c, k in choices.items()}
        for c, k in verified.get(alias.get(tool), {}).items():
            merged.setdefault(c, set()).update(k)
        assert set(permission_labels(tool)) == set(merged), tool
        for choice, keys in merged.items():
            assert keys_for("permission", tool, choice, ()) in keys, (tool, choice, keys)


def test_an_unverified_dialog_maps_to_none():
    assert permission_labels(None) is None
    assert permission_labels("AskUserQuestion") is None
    assert keys_for("permission", "AskUserQuestion", "allow", ()) is None
    # multi-select and several questions keep their options in `questions`, not `options`
    assert keys_for("question", "AskUserQuestion", "0", ()) is None
    assert keys_for("question", "AskUserQuestion", "other", ()) is None
    # a form that is not one enum or boolean field
    assert keys_for("elicitation", None, "0", ()) is None
    assert keys_for("elicitation", "string", "0", ("a",)) is None
    for kind in ("notify", "ask", "startup", "quota"):
        assert keys_for(kind, None, "0", ("a",)) is None
    # a choice the dialog does not draw, or one past the options
    assert keys_for("permission", "ExitPlanMode", "always", ()) is None
    assert keys_for("permission", "WebFetch", "always", ()) is None
    assert keys_for("question", "AskUserQuestion", "3", ("a", "b", "c")) is None
    assert keys_for("question", "AskUserQuestion", "01", ("a", "b", "c")) is None
    assert keys_for("elicitation", "enum", "-1", ("a", "b")) is None
    # menus past row 9 take two keys a digit cannot be
    assert keys_for("question", "AskUserQuestion", "0", [str(i) for i in range(9)]) is None


@pytest.mark.parametrize(("tool", "deny"), [
    ("Bash", "4"), ("Edit", "3"), ("Write", "3"), ("mcp__probe__echo_text", "3"),
    ("ExitPlanMode", "\x1b"), ("WebFetch", "\x1b"),
])
def test_exit_plan_mode_and_bash_have_their_own_labels(tool, deny):
    assert keys_for("permission", tool, "deny", ()) == deny
    assert keys_for("permission", tool, "allow", ()) == "1"
    labels = permission_labels(tool)
    if tool == "ExitPlanMode":
        assert labels == {"allow": "Yes, and use auto mode", "deny": "No, keep planning"}
        assert dialog_keys.expect_for("permission", tool, "deny", ()) == "Tell Claude what to chan"
    elif tool == "WebFetch":
        assert labels == {"allow": "Yes", "deny": "No"}
    else:
        assert list(labels) == ["allow", "always", "deny"]
        assert keys_for("permission", tool, "always", ()) == "2"
    if tool == "Bash":
        assert labels["always"] == "Yes, always (option 2)"
        assert dialog_keys.expect_for("permission", tool, "always", ()) == "Yes, and "


def _form_rows():
    """(questions, answers, sends) per row of the doc's "Several questions" table: the questions
    from the dialog cell, the answers from the choice cell, every backticked send of the bytes
    cell outside parentheses (they quote the screen), the typed text included."""
    section = None
    for line in KEYS_DOC.read_text().splitlines():
        if line.startswith("#"):
            section = line.lstrip("#").strip()
            continue
        if section != "Several questions" or not line.startswith("|"):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]]
        if len(cells) != 7 or cells[0] == "dialog" or set(cells[0]) <= {"-"}:
            continue
        questions = [(o.split(", "), kind == "multi") for kind, _, o in
                     re.findall(r"(single|multi) `([^`]+)` \(([^)]+)\)", cells[0])]
        bytes_cell = re.sub(r"\([^)]*\)", "", cells[4])
        sends = [x.encode().decode("unicode_escape") for x in re.findall(r"`([^`]*)`", bytes_cell)]
        texts = iter(x for x in sends if len(x) > 1 and not x.startswith("\x1b"))
        answers = []
        for (options, _), choice in zip(questions, cells[3].split(", by ")[0].split("; "),
                                        strict=True):
            picks = [options.index(c) for c in choice.split(" + ") if c != "free text"]
            answers.append((picks, next(texts) if "free text" in choice else None))
        yield questions, answers, sends, "right arrow" in cells[3]


def test_several_questions_rows_of_the_doc_map():
    rows = list(_form_rows())
    assert len(rows) == 3
    for questions, answers, sends, right_arrow in rows:
        keys = form_keys(questions, answers)
        if right_arrow:
            # the doc's other way off a multi-select tab: Down past the rows and Enter on Submit
            options = questions[-1][0]
            arrow = sends.index("\x1b[C")
            sends = sends[:arrow] + [DOWN * (len(options) + 1), "\r"] + sends[arrow + 1:]
        assert keys == "".join(sends), (questions, answers)


def test_a_single_multi_select_question_matches_the_doc_rows():
    # `1`, `3`, Down x4 to Submit, Enter, then `1` on the review screen
    assert form_keys([(["Cat", "Dog", "Fish"], True)], [([0, 2], None)]) == (
        "13" + DOWN * 4 + "\r1")
    assert form_keys([(["Saw", "Drill", "File"], True)], [([0], "Hammer")]) == (
        "1" + DOWN * 3 + "Hammer" + DOWN + "\r1")


def test_a_whole_answer_that_does_not_fit_maps_to_none():
    single, multi = (["a", "b"], False), (["a", "b"], True)
    assert form_keys([single], [([0, 1], None)]) is None  # two picks on single-select
    assert form_keys([single], [([0], "x")]) is None  # a pick and text on single-select
    assert form_keys([single], [([], None)]) is None
    assert form_keys([multi], [([], None)]) is None
    assert form_keys([multi], [([1, 1], None)]) is None
    assert form_keys([single], [([2], None)]) is None
    assert form_keys([single, single], [([0], None)]) is None
    assert form_keys([], []) is None
    assert form_keys([([str(i) for i in range(9)], False)], [([0], None)]) is None
    # one single-select question needs no review screen: the digit submits
    assert form_keys([single], [([1], None)]) == "2"
    assert form_keys([single], [([], "x")]) == "3x\r"


def test_a_whole_answer_expects_its_first_question():
    assert form_expect(["Which fruit is the best of them all?", "Two?"]) == (
        "Which fruit is the best "[:dialog_keys.EXPECT_CHARS])
