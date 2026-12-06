"""The cut copy of a transcript for a fork from a chosen prompt. The fixtures have the line
types a Claude Code 2.1.332 transcript holds (session-owner, a queue-operation enqueue and
dequeue pair before each prompt, user, attachment, assistant, data-flow-records, atis-latch,
last-prompt, api-request-shape, api-request-blob, api-request, cost-state, mode), with neutral
text."""
import json
import os
import stat
from pathlib import Path
from uuid import uuid4

import pytest

from wm_agent import forkcut
from wm_agent.forkcut import CutRefused, is_prompt

OLD = "0d844ea9-a82f-4645-a662-f425b9bc831a"
NEW = "369f9fa2-13ca-4389-9f28-14f54f87c3dc"


class Transcript:
    """A source transcript built line by line; `tag` names each line for the assertions and is
    kept in the line, so a copy can be read back by tags."""

    def __init__(self):
        self.lines: list[dict | str] = []
        self.ids: dict[str, str] = {}

    def add(self, tag: str, entry: dict) -> str:
        entry = {"tag": tag, **entry, "sessionId": OLD}
        if entry.get("type") in ("user", "assistant", "attachment"):
            entry.setdefault("uuid", str(uuid4()))
            self.ids[tag] = entry["uuid"]
        self.lines.append(entry)
        return tag

    def raw(self, text: str) -> None:
        self.lines.append(text)

    def prompt(self, tag: str, text: str, **extra) -> str:
        self.add(f"{tag}.enqueue", {"type": "queue-operation", "operation": "enqueue",
                                    "content": text})
        self.add(f"{tag}.dequeue", {"type": "queue-operation", "operation": "dequeue"})
        return self.add(tag, {"type": "user", "isSidechain": False, "promptSource": "typed",
                              "origin": {"kind": "human"},
                              "message": {"role": "user", "content": text}, **extra})

    def turn(self, tag: str, text: str) -> None:
        self.prompt(tag, text)
        self.add(f"{tag}.attachment", {"type": "attachment", "attachment": {"type": "model"}})
        self.add(f"{tag}.answer", {"type": "assistant", "message": {
            "id": f"msg_{tag}", "role": "assistant",
            "content": [{"type": "text", "text": f"{text} noted"}]}})
        for kind in ("api-request-shape", "api-request-blob", "api-request", "data-flow-records",
                     "atis-latch", "cost-state", "mode"):
            self.add(f"{tag}.{kind}", {"type": kind})
        self.add(f"{tag}.last-prompt", {"type": "last-prompt", "lastPrompt": text,
                                        "leafUuid": self.ids[f"{tag}.answer"]})

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        body = "".join((line if isinstance(line, str) else json.dumps(line)) + "\n"
                       for line in self.lines)
        path.write_text(body)
        return path


def three_turns() -> Transcript:
    t = Transcript()
    t.add("owner", {"type": "session-owner"})
    t.turn("apple", "APPLE")
    t.turn("banana", "BANANA")
    t.turn("cherry", "CHERRY")
    return t


def tags(path: Path) -> list[str]:
    return [json.loads(line)["tag"] for line in path.read_text().splitlines()]


def all_tags(t: Transcript) -> list[str]:
    return [line["tag"] for line in t.lines if isinstance(line, dict)]


def upto(t: Transcript, last: str) -> list[str]:
    names = all_tags(t)
    return names[:names.index(last) + 1]


@pytest.fixture
def dirs(tmp_path) -> tuple[Path, Path]:
    return tmp_path / "projects" / "-src", tmp_path / "projects" / "-dest"


def test_cut_keeps_the_chosen_turn_and_drops_the_next_prompt_with_its_queue_lines(dirs):
    src_dir, dest = dirs
    t = three_turns()
    source = t.write(src_dir / f"{OLD}.jsonl")
    before = source.read_bytes()
    out = forkcut.cut(source, dest, NEW, t.ids["apple"])
    assert out.path == dest / f"{NEW}.jsonl" and out.malformed == 0
    assert tags(out.path) == upto(t, "apple.last-prompt")
    assert out.lines == len(upto(t, "apple.last-prompt"))
    assert "banana.enqueue" not in tags(out.path)
    # the queue lines of the chosen prompt itself stay
    assert tags(out.path)[1:4] == ["apple.enqueue", "apple.dequeue", "apple"]
    assert source.read_bytes() == before


def test_cut_of_the_second_turn_and_of_the_last(dirs):
    src_dir, dest = dirs
    t = three_turns()
    source = t.write(src_dir / f"{OLD}.jsonl")
    assert tags(forkcut.cut(source, dest, NEW, t.ids["banana"]).path) == \
        upto(t, "banana.last-prompt")
    other = str(uuid4())
    assert tags(forkcut.cut(source, dest, other, t.ids["cherry"]).path) == all_tags(t)


def test_queue_lines_at_the_end_belong_to_a_prompt_not_written_yet(dirs):
    src_dir, dest = dirs
    t = three_turns()
    t.add("next.enqueue", {"type": "queue-operation", "operation": "enqueue", "content": "x"})
    source = t.write(src_dir / f"{OLD}.jsonl")
    assert tags(forkcut.cut(source, dest, NEW, t.ids["cherry"]).path) == \
        upto(t, "cherry.last-prompt")


def test_lines_that_are_no_prompt_stay_inside_the_turn(dirs):
    t = Transcript()
    t.turn("apple", "APPLE")
    t.add("tool", {"type": "assistant", "message": {"id": "m2", "content": [
        {"type": "tool_use", "id": "toolu_1", "name": "Task", "input": {}}]}})
    t.add("sidechain", {"type": "user", "isSidechain": True,
                        "message": {"content": "a subagent's prompt"}})
    t.add("meta", {"type": "user", "isMeta": True,
                   "message": {"content": "<system-reminder>x</system-reminder>"}})
    t.add("result", {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "done"},
        {"type": "text", "text": "more"}]}})
    t.add("note.enqueue", {"type": "queue-operation", "operation": "enqueue"})
    t.add("note.dequeue", {"type": "queue-operation", "operation": "dequeue"})
    t.add("notice", {"type": "user", "message": {
        "content": "<task-notification>\n<task-id>a1</task-id>\n</task-notification>"}})
    t.add("notice2", {"type": "user", "promptSource": "system",
                      "origin": {"kind": "task-notification"}, "message": {"content": "text"}})
    t.add("interrupt", {"type": "user", "message": {"content": [
        {"type": "text", "text": "[Request interrupted by user for tool use]"}]}})
    t.add("stdout", {"type": "user", "message": {
        "content": "<local-command-stdout>ok</local-command-stdout>"}})
    t.add("summary", {"type": "user", "isCompactSummary": True, "message": {"content": "s"}})
    t.add("empty", {"type": "user", "message": {"content": "  "}})
    t.add("end", {"type": "system", "subtype": "turn_duration"})
    t.turn("banana", "BANANA")
    src_dir, dest = dirs
    source = t.write(src_dir / f"{OLD}.jsonl")
    assert tags(forkcut.cut(source, dest, NEW, t.ids["apple"]).path) == upto(t, "end")


@pytest.mark.parametrize(("entry", "prompt"), [
    ({"type": "user", "message": {"content": "hi"}}, True),
    ({"type": "user", "message": {"content": [{"type": "text", "text": "hi"},
                                              {"type": "image"}]}}, True),
    ({"type": "user", "message": {"content": [{"type": "image"}]}}, True),
    ({"type": "user", "message": {"content": "<command-name>/compact</command-name>"}}, True),
    ({"type": "user", "isSidechain": False, "message": {"content": "hi"}}, True),
    ({"type": "user", "isSidechain": True, "message": {"content": "hi"}}, False),
    ({"type": "user", "isMeta": True, "message": {"content": "hi"}}, False),
    ({"type": "user", "isCompactSummary": True, "message": {"content": "hi"}}, False),
    ({"type": "user", "promptSource": "system", "message": {"content": "hi"}}, False),
    ({"type": "user", "origin": {"kind": "task-notification"}, "message": {"content": "hi"}},
     False),
    ({"type": "user", "message": {"content": "  <task-notification>x"}}, False),
    ({"type": "user", "message": {"content": "<local-command-stderr>x"}}, False),
    ({"type": "user", "message": {"content": "<bash-stdout>x</bash-stdout>"}}, False),
    ({"type": "user", "message": {"content": "<bash-stderr>x</bash-stderr>"}}, False),
    ({"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}}, False),
    ({"type": "user", "message": {"content": ""}}, False),
    ({"type": "user", "message": {"content": []}}, False),
    ({"type": "user", "message": {"content": None}}, False),
    ({"type": "user", "message": "hi"}, False),
    ({"type": "user"}, False),
    ({"type": "assistant", "message": {"content": "hi"}}, False),
    ({"type": "queue-operation", "content": "hi"}, False),
    ("hi", False),
])
def test_is_prompt(entry, prompt):
    assert is_prompt(entry) is prompt


def test_every_kept_line_has_the_new_session_id_and_the_rest_is_unchanged(dirs):
    src_dir, dest = dirs
    t = Transcript()
    t.prompt("apple", "Grüße, 日本 \U0001f600")
    t.lines.append({"tag": "bare", "type": "summary", "summary": "no session id"})
    t.lines.append({"tag": "other", "type": "mode", "sessionId": "an-older-id"})
    source = t.write(src_dir / f"{OLD}.jsonl")
    source.write_text(source.read_text() + '{"tag":"surrogate","sessionId":"x","t":"\\ud800"}\n')
    out = forkcut.cut(source, dest, NEW, t.ids["apple"]).path
    src_lines = source.read_text().splitlines()
    out_lines = out.read_text(encoding="utf-8").splitlines()
    assert len(out_lines) == len(src_lines)
    for before, after in zip(src_lines, out_lines, strict=True):
        old, new = json.loads(before), json.loads(after)
        if "sessionId" in old:
            assert new.pop("sessionId") == NEW
            old.pop("sessionId")
        else:
            assert after == before
        assert new == old
    assert json.loads(out_lines[2])["message"]["content"] == "Grüße, 日本 \U0001f600"
    assert json.loads(out_lines[-1])["t"] == "\ud800"


def test_malformed_lines_are_left_out_and_counted(dirs):
    src_dir, dest = dirs
    t = Transcript()
    t.turn("apple", "APPLE")
    t.raw("{not json")
    t.raw("[1, 2]")
    t.raw("")
    t.raw('"a string"')
    t.turn("banana", "BANANA")
    source = t.write(src_dir / f"{OLD}.jsonl")
    with source.open("ab") as handle:
        handle.write(b'{"type": "user", "uuid": "half-writ')
    out = forkcut.cut(source, dest, NEW, t.ids["apple"])
    assert out.malformed == 3 and tags(out.path) == upto(t, "apple.last-prompt")
    whole = forkcut.cut(source, dest, str(uuid4()), t.ids["banana"])
    assert whole.malformed == 4 and tags(whole.path) == all_tags(t)
    assert b"half-writ" not in whole.path.read_bytes()


def test_a_missing_message_refuses_and_leaves_nothing(dirs):
    src_dir, dest = dirs
    source = three_turns().write(src_dir / f"{OLD}.jsonl")
    with pytest.raises(CutRefused) as refused:
        forkcut.cut(source, dest, NEW, str(uuid4()))
    assert refused.value.reason == "message not found in this conversation"
    assert sorted(p.name for p in dest.iterdir()) == []


def test_a_message_that_is_no_prompt_refuses_and_leaves_nothing(dirs):
    src_dir, dest = dirs
    t = three_turns()
    source = t.write(src_dir / f"{OLD}.jsonl")
    for tag in ("apple.answer", "apple.attachment"):
        with pytest.raises(CutRefused) as refused:
            forkcut.cut(source, dest, NEW, t.ids[tag])
        assert refused.value.reason == "message is not a prompt"
    assert list(dest.iterdir()) == []


def test_a_missing_or_linked_source_refuses(dirs, tmp_path):
    src_dir, dest = dirs
    with pytest.raises(CutRefused) as refused:
        forkcut.cut(src_dir / f"{OLD}.jsonl", dest, NEW, OLD)
    assert refused.value.reason == "conversation not found in this folder"
    real = three_turns().write(tmp_path / "elsewhere.jsonl")
    src_dir.mkdir(parents=True)
    (src_dir / f"{OLD}.jsonl").symlink_to(real)
    with pytest.raises(CutRefused):
        forkcut.cut(src_dir / f"{OLD}.jsonl", dest, NEW, OLD)
    (src_dir / "folder.jsonl").mkdir()
    with pytest.raises(CutRefused):
        forkcut.cut(src_dir / "folder.jsonl", dest, NEW, OLD)
    assert not dest.exists()


def test_an_existing_copy_is_never_replaced(dirs):
    src_dir, dest = dirs
    t = three_turns()
    source = t.write(src_dir / f"{OLD}.jsonl")
    dest.mkdir(parents=True)
    (dest / f"{NEW}.jsonl").write_text("mine\n")
    with pytest.raises(CutRefused) as refused:
        forkcut.cut(source, dest, NEW, t.ids["apple"])
    assert refused.value.reason == "conversation already exists"
    assert (dest / f"{NEW}.jsonl").read_text() == "mine\n"


def test_the_copy_is_0600_in_a_0700_folder_whatever_the_umask(dirs):
    src_dir, dest = dirs
    t = three_turns()
    source = t.write(src_dir / f"{OLD}.jsonl")
    old = os.umask(0)
    try:
        out = forkcut.cut(source, dest, NEW, t.ids["apple"]).path
    finally:
        os.umask(old)
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert stat.S_IMODE(dest.stat().st_mode) == 0o700


def test_the_copy_appears_whole_by_one_link_from_a_tmp_beside_it(dirs, monkeypatch):
    src_dir, dest = dirs
    t = three_turns()
    source = t.write(src_dir / f"{OLD}.jsonl")
    seen = []
    real_link = os.link

    def link(src, dst):
        seen.append((Path(src).name, Path(dst).name, Path(dst).exists(),
                     stat.S_IMODE(os.stat(src).st_mode), tags(Path(src))))
        real_link(src, dst)

    monkeypatch.setattr(os, "link", link)
    forkcut.cut(source, dest, NEW, t.ids["apple"])
    assert seen == [(f"{NEW}.jsonl.tmp", f"{NEW}.jsonl", False, 0o600,
                     upto(t, "apple.last-prompt"))]
    assert sorted(p.name for p in dest.iterdir()) == [f"{NEW}.jsonl"]


def test_a_copy_that_appears_during_the_cut_is_not_replaced(dirs, monkeypatch):
    src_dir, dest = dirs
    t = three_turns()
    source = t.write(src_dir / f"{OLD}.jsonl")
    real_fsync = os.fsync

    def racing(fd):
        (dest / f"{NEW}.jsonl").write_text("theirs\n")
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", racing)
    with pytest.raises(CutRefused) as refused:
        forkcut.cut(source, dest, NEW, t.ids["apple"])
    assert refused.value.reason == "conversation already exists"
    assert (dest / f"{NEW}.jsonl").read_text() == "theirs\n"
    assert sorted(p.name for p in dest.iterdir()) == [f"{NEW}.jsonl"]


def test_a_failed_write_leaves_no_tmp_and_no_copy(dirs, monkeypatch):
    src_dir, dest = dirs
    t = three_turns()
    source = t.write(src_dir / f"{OLD}.jsonl")

    def full(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        forkcut.cut(source, dest, NEW, t.ids["apple"])
    assert list(dest.iterdir()) == []


def test_a_compact_after_the_chosen_turn_stays_out_and_one_inside_it_stays(dirs):
    src_dir, dest = dirs
    t = Transcript()
    t.turn("apple", "APPLE")
    # an auto-compaction inside the turn: the answer goes on after it
    t.add("auto.boundary", {"type": "system", "subtype": "compact_boundary"})
    t.add("auto.summary", {"type": "user", "isCompactSummary": True,
                           "message": {"content": "summary"}})
    t.add("auto.answer", {"type": "assistant", "message": {"content": []}})
    t.add("done", {"type": "system", "subtype": "turn_duration"})
    # `/compact` typed after the turn: what Claude Code writes ahead of its command line
    t.add("snapshot", {"type": "file-history-snapshot", "messageId": "the-command",
                       "isSnapshotUpdate": False})
    t.add("ai-title", {"type": "ai-title"})
    t.add("compact.boundary", {"type": "system", "subtype": "compact_boundary"})
    t.add("compact.summary", {"type": "user", "isCompactSummary": True,
                              "message": {"content": "summary"}})
    t.add("compact.caveat", {"type": "user", "isMeta": True,
                             "message": {"content": "<local-command-caveat>x"}})
    t.add("compact", {"type": "user", "uuid": "the-command",
                      "message": {"content": "<command-name>/compact</command-name>"}})
    source = t.write(src_dir / f"{OLD}.jsonl")
    assert tags(forkcut.cut(source, dest, NEW, t.ids["apple"]).path) == \
        upto(t, "done") + ["ai-title"]


def test_the_next_prompts_snapshot_goes_with_it_and_a_kept_messages_snapshot_stays(dirs):
    src_dir, dest = dirs
    t = Transcript()
    t.turn("apple", "APPLE")
    t.add("update", {"type": "file-history-snapshot", "messageId": t.ids["apple"],
                     "isSnapshotUpdate": True})
    t.add("ahead", {"type": "file-history-snapshot", "messageId": "banana-to-be",
                    "isSnapshotUpdate": False})
    t.add("mode", {"type": "mode"})
    t.prompt("banana", "BANANA", uuid="banana-to-be")
    source = t.write(src_dir / f"{OLD}.jsonl")
    assert tags(forkcut.cut(source, dest, NEW, t.ids["apple"]).path) == \
        upto(t, "update") + ["mode"]


def test_a_snake_case_session_id_of_the_source_is_rewritten_too(dirs):
    src_dir, dest = dirs
    t = Transcript()
    t.prompt("apple", "APPLE", session_id=OLD)
    t.lines.append({"tag": "other", "type": "attachment", "session_id": "someone-else"})
    t.lines.append({"tag": "bare", "type": "summary", "session_id": OLD})
    source = t.write(src_dir / f"{OLD}.jsonl")
    out = [json.loads(line) for line in
           forkcut.cut(source, dest, NEW, t.ids["apple"]).path.read_text().splitlines()]
    assert [line.get("session_id") for line in out] == [None, None, NEW, "someone-else", NEW]


RECORDED = sorted((Path(__file__).parent / "fixtures" / "claude" / "transcripts").glob("*.jsonl"))
_REFS = ("parentUuid", "leafUuid", "messageId", "logicalParentUuid")


def _entries(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _dangling(entries: list[dict]) -> set[tuple[str, str]]:
    uuids = {e["uuid"] for e in entries if isinstance(e.get("uuid"), str)}
    return {(key, e[key]) for e in entries for key in _REFS
            if isinstance(e.get(key), str) and e[key] not in uuids}


@pytest.mark.parametrize("fixture", RECORDED, ids=lambda p: p.name)
def test_every_cut_of_a_recorded_session_is_whole_and_names_only_the_new_id(fixture, tmp_path):
    entries = _entries(fixture)
    old_ids = {e[key] for e in entries for key in ("sessionId", "session_id")
               if isinstance(e.get(key), str)}
    prompts = [e["uuid"] for e in entries if is_prompt(e)]
    assert prompts, fixture.name
    for n, at in enumerate(prompts):
        new = str(uuid4())
        out = _entries(forkcut.cut(fixture, tmp_path / str(n), new, at).path)
        # nothing of the source's id in any top-level field
        assert not [k for e in out for k, v in e.items()
                    if isinstance(v, str) and v in old_ids], (fixture.name, at)
        # every reference a kept line makes is to a kept line, unless the source's own was not
        assert _dangling(out) <= _dangling(entries), (fixture.name, at)
        # it ends inside the chosen turn: no line of a later prompt's
        later = prompts[n + 1] if n + 1 < len(prompts) else None
        assert later is None or all(e.get("messageId") != later for e in out), (fixture.name, at)


def test_a_recorded_compact_after_the_turn_stays_out_of_its_copy(tmp_path):
    source = Path(__file__).parent / "fixtures" / "claude" / "transcripts" / "full-session.jsonl"
    entries = _entries(source)
    [at] = [e["uuid"] for e in entries if is_prompt(e)
            and str(e["message"]["content"]).startswith("Think carefully")]
    assert at.startswith("dbd6093f")
    out = _entries(forkcut.cut(source, tmp_path, NEW, at).path)
    kept = [e for e in out if e.get("uuid")]
    answer = next(e for e in kept if e["type"] == "assistant" and e["parentUuid"] == at)
    leaf = kept[-1]
    assert (leaf["type"], leaf.get("subtype")) == ("system", "turn_duration")
    assert [e["uuid"] for e in kept[-3:]] == [answer["uuid"], kept[-2]["uuid"], leaf["uuid"]]
    assert not [e for e in out if e.get("subtype") == "compact_boundary"
                or e.get("isCompactSummary") or e.get("isMeta")
                and "local-command-caveat" in str(e["message"]["content"])]
    assert all(e.get("leafUuid") in {k["uuid"] for k in kept} for e in out
               if e["type"] == "last-prompt" and e.get("leafUuid"))


def test_nothing_of_a_line_is_logged(dirs, caplog):
    src_dir, dest = dirs
    t = three_turns()
    source = t.write(src_dir / f"{OLD}.jsonl")
    caplog.set_level("DEBUG")
    forkcut.cut(source, dest, NEW, t.ids["banana"])
    assert caplog.records == []
