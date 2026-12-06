import itertools
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import transcript
from wm_agent.transcript import FileCursor, Tailer, describe, discover, file_key, message_start

SID = "0b8e7c52-4f0e-4b5e-9a39-2f1d6c3a7e10"
SID2 = "5d2a9f61-0c3b-4e7a-8d14-7b9e2c6f0a31"
FIXTURES = Path(__file__).parent / "fixtures" / "claude" / "transcripts"
# Every `jl` line's time: a subagent file written since then belongs to a replay's lines.
OLD = "2000-01-01T00:00:00.000Z"


def ANY(path: Path) -> bool:
    return True


def jl(i: int) -> str:
    return json.dumps({"type": "user", "uuid": f"u{i}", "timestamp": OLD,
                       "message": {"role": "user", "content": f"m{i}"}}) + "\n"


def write_lines(path: Path, first: int, count: int, mode: str = "w") -> None:
    with path.open(mode + "b") as f:
        f.write("".join(jl(i) for i in range(first, first + count)).encode())


def line_ends(path: Path) -> list[int]:
    data = path.read_bytes()
    return [i + 1 for i, b in enumerate(data) if b == 0x0A]


def uuids(entries) -> list[str]:
    return [json.loads(e.line)["uuid"] for e in entries]


def test_partial_lines_are_held(tmp_path):
    p = tmp_path / f"{SID}.jsonl"
    whole = '{"type":"user","uuid":"a"}\n'
    p.write_bytes(whole.encode() + b'{"type":"assis')
    cur = FileCursor(p)
    got = cur.read(1 << 20)
    assert [(e.start, e.end) for e in got] == [(0, len(whole))]
    assert cur.offset == len(whole)
    with p.open("ab") as f:
        f.write(b'tant","uuid":"b"}\n')
    got = cur.read(1 << 20)
    assert [json.loads(e.line)["uuid"] for e in got] == ["b"]
    assert got[0].start == len(whole)


def test_bytes_before_the_cursor_are_never_read_again(tmp_path, monkeypatch):
    p = tmp_path / f"{SID}.jsonl"
    write_lines(p, 0, 3)
    with p.open("ab") as f:
        f.write(b'{"partial":')
    calls = []
    real = transcript._read_at
    monkeypatch.setattr(transcript, "_read_at", lambda path, off, size: calls.append(off) or real(path, off, size))
    cur = FileCursor(p)
    cur.read(1 << 20)
    size_after_first = p.stat().st_size
    with p.open("ab") as f:
        f.write(b'1}\n')
    calls.clear()
    cur.read(1 << 20)
    assert calls and min(calls) >= size_after_first


def test_truncation_resets_the_cursor(tmp_path):
    p = tmp_path / f"{SID}.jsonl"
    write_lines(p, 0, 3)
    cur = FileCursor(p)
    cur.read(1 << 20)
    write_lines(p, 10, 1)            # rewritten shorter
    got = cur.read(1 << 20)
    assert got[0].start == 0 and json.loads(got[0].line)["uuid"] == "u10"


def test_lines_leave_as_written_with_true_offsets(tmp_path):
    big = "x" * (40 * 1024)
    first = (json.dumps({"type": "user", "uuid": "a", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": big}]}}) + "\n").encode()
    second = b'{"type":"user","uuid":"b"}\n'
    p = tmp_path / f"{SID}.jsonl"
    p.write_bytes(first + second)
    [(desc, entries)] = Tailer(lambda: p, ANY).replay(None)
    assert desc == {"main": SID}
    assert [(e.start, e.end) for e in entries] == [(0, len(first)), (len(first), len(first) + len(second))]
    assert [e.line.encode() + b"\n" for e in entries] == [first, second]


def test_positions_follow_reads(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    write_lines(main, 0, 3)
    subdir = tmp_path / SID / "subagents"
    subdir.mkdir(parents=True)
    sub = subdir / "agent-abc.jsonl"
    write_lines(sub, 0, 2)
    tailer = Tailer(lambda: main, ANY)
    assert tailer.positions() == {}
    tailer.replay(None)
    assert tailer.positions() == {f"main:{SID}": main.stat().st_size,
                                  "subagent:abc": sub.stat().st_size}
    with main.open("ab") as f:
        f.write(jl(3).encode() + b'{"type":"us')          # a partial line is not a position
    tailer.poll(1 << 20)
    assert tailer.positions()[f"main:{SID}"] == line_ends(main)[-1]
    with main.open("ab") as f:
        f.write(b'er"}\n')
    read = main.stat().st_size
    write_lines(main, 4, 1, mode="a")
    p2 = tmp_path / f"{SID2}.jsonl"                         # `/clear`: the old file drains
    write_lines(p2, 0, 1)
    current = main
    tailer = Tailer(lambda: current, ANY)
    tailer.replay(None)
    write_lines(main, 5, 1, mode="a")
    current = p2
    tailer.poll(10)                                         # too little for a whole line
    assert tailer.positions() == {f"main:{SID}": main.stat().st_size - len(jl(5)),
                                  f"main:{SID2}": 0}         # a file read whole is let go
    assert read < main.stat().st_size


def text_line(msg: str, uuid: str, text: str) -> str:
    return json.dumps({"type": "assistant", "uuid": uuid, "timestamp": OLD, "message": {
        "id": msg, "role": "assistant", "content": [{"type": "text", "text": text}]}}) + "\n"


def test_a_replay_starts_at_the_first_line_of_the_message_its_start_falls_in(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    lines = [jl(0), text_line("m1", "a1", "one"), json.dumps({"type": "system", "uuid": "s"}) + "\n",
             text_line("m1", "a2", "two"), text_line("m1", "a3", "three"), jl(1),
             text_line("m2", "b1", "four")]
    main.write_text("".join(lines))
    ends = line_ends(main)
    assert message_start(main, ends[3])[0] == ends[0]       # inside m1, past a system line
    assert message_start(main, ends[0])[0] == ends[0]       # a user line before it
    assert message_start(main, ends[4])[0] == ends[4]       # the next line is a user line
    assert message_start(main, ends[6])[0] == ends[5]       # at the end, inside m2
    assert message_start(main, ends[0] + 3)[0] == ends[0] + 3  # no line start
    assert message_start(main, 0) == (0, 0)
    got = Tailer(lambda: main, ANY).replay({f"main:{SID}": ends[3]})
    assert uuids(got[0][1]) == ["a1", "s", "a2", "a3", "u1", "b1"]
    assert got[0][1][0].start == ends[0]


def test_a_message_that_began_beyond_the_window_keeps_the_offset(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    main.write_text(jl(0) + "".join(text_line("m1", f"a{i}", "x" * 1000) for i in range(6)))
    ends = line_ends(main)
    assert message_start(main, ends[-1])[0] == ends[0]       # the whole message in reach
    # its first line lies more than `limit` bytes back: no line inside it is its start
    assert message_start(main, ends[-1], limit=ends[-1] - ends[1])[0] == ends[-1]
    # a message that starts the file is bounded by the file's start
    head = tmp_path / f"{SID2}.jsonl"
    head.write_text("".join(text_line("m1", f"a{i}", "y") for i in range(3)))
    assert message_start(head, line_ends(head)[-1])[0] == 0


def test_message_start_reads_small_first(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    main.write_text(jl(0) * 2000 + text_line("m1", "a1", "one") + text_line("m1", "a2", "two"))
    ends = line_ends(main)
    start, used = message_start(main, ends[-1])
    assert start == ends[-3]
    assert used < 2 * transcript.BACK_BLOCK + 64 < transcript.TAIL_BLOCK


def test_a_replay_charges_the_message_search_to_its_pass_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(transcript, "PASS_MAX_BYTES", 100_000)
    main = tmp_path / f"{SID}.jsonl"
    main.write_text(jl(0) + "".join(text_line("m1", f"a{i}", "x" * 30_000) for i in range(10)))
    read = []
    real = transcript._read_at
    monkeypatch.setattr(transcript, "_read_at",
                        lambda path, offset, size: read.append(size) or real(path, offset, size))
    Tailer(lambda: main, ANY).replay({f"main:{SID}": line_ends(main)[-2]})
    assert sum(read) <= 100_000 + transcript.TAIL_BLOCK


def test_a_resume_at_the_end_of_a_turn_sends_its_last_message_not_again(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    main.write_text(jl(0) + text_line("m1", "a1", "one") + json.dumps(
        {"type": "system", "subtype": "turn_duration", "uuid": "s1"}) + "\n")
    size = main.stat().st_size
    assert message_start(main, size)[0] == size
    assert Tailer(lambda: main, ANY).replay({f"main:{SID}": size}) == []
    # without the end of its turn the message may go on: its blocks come again
    main.write_text(jl(0) + text_line("m1", "a1", "one"))
    assert message_start(main, main.stat().st_size)[0] == line_ends(main)[0]


def test_subagent_files_are_found_with_their_descriptor(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    write_lines(main, 0, 1)
    subdir = tmp_path / SID / "subagents"
    subdir.mkdir(parents=True)
    sub = subdir / "agent-abc.jsonl"
    write_lines(sub, 0, 1)
    (subdir / "agent-abc.meta.json").write_text(
        json.dumps({"toolUseId": "toolu_1", "agentType": "general-purpose"}))
    bare = subdir / "agent-def.jsonl"
    write_lines(bare, 0, 1)
    assert discover(main) == {f"main:{SID}": main, "subagent:abc": sub, "subagent:def": bare}
    assert next(iter(discover(main))) == f"main:{SID}"
    assert describe(main) == {"main": SID}
    assert describe(sub) == {"subagent": "abc", "tool_use_id": "toolu_1", "agent_type": "general-purpose"}
    assert describe(bare) == {"subagent": "def", "tool_use_id": None, "agent_type": None}
    (subdir / "agent-def.meta.json").write_text("{not json")
    assert describe(bare) == {"subagent": "def", "tool_use_id": None, "agent_type": None}
    assert file_key(describe(main)) == f"main:{SID}"
    assert file_key(describe(sub)) == "subagent:abc"
    # the recorded layout
    rec = FIXTURES / "full-session.jsonl"
    rec_sub = FIXTURES / "full-session" / "subagents" / "agent-aa07fe221f11cd0c4.jsonl"
    assert discover(rec) == {"main:full-session": rec, "subagent:aa07fe221f11cd0c4": rec_sub}
    assert describe(rec_sub) == {"subagent": "aa07fe221f11cd0c4",
                                   "tool_use_id": "toolu_013bMowjhoFXkgagxaYfqknx",
                                   "agent_type": "general-purpose"}


def test_the_newest_file_is_followed_after_clear(tmp_path):
    p1 = tmp_path / f"{SID}.jsonl"
    p2 = tmp_path / f"{SID2}.jsonl"
    write_lines(p1, 0, 2)
    subdir = tmp_path / SID / "subagents"
    subdir.mkdir(parents=True)
    sub = subdir / "agent-abc.jsonl"
    write_lines(sub, 100, 1)
    current = [p1]
    tailer = Tailer(lambda: current[0], ANY)
    first = tailer.replay(None)
    assert [(d, uuids(e)) for d, e in first] == [
        ({"main": SID}, ["u0", "u1"]),
        ({"subagent": "abc", "tool_use_id": None, "agent_type": None}, ["u100"]),
    ]
    write_lines(p1, 2, 1, mode="a")         # the last reply before /clear
    write_lines(sub, 101, 1, mode="a")
    write_lines(p2, 50, 2)
    current[0] = p2
    got = tailer.poll(1 << 20)
    assert [(d, uuids(e)) for d, e in got] == [
        ({"main": SID}, ["u2"]),
        ({"subagent": "abc", "tool_use_id": None, "agent_type": None}, ["u101"]),
        ({"main": SID2}, ["u50", "u51"]),
    ]
    assert got[2][1][0].start == 0
    write_lines(p1, 3, 1, mode="a")
    write_lines(sub, 102, 1, mode="a")
    assert tailer.poll(1 << 20) == []
    write_lines(p2, 52, 1, mode="a")
    assert [(d, uuids(e)) for d, e in tailer.poll(1 << 20)] == [({"main": SID2}, ["u52"])]


def test_replay_without_since_is_the_last_200_per_file(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    write_lines(main, 0, 250)
    subdir = tmp_path / SID / "subagents"
    subdir.mkdir(parents=True)
    write_lines(subdir / "agent-abc.jsonl", 0, 5)
    ends = line_ends(main)
    tailer = Tailer(lambda: main, ANY)
    [(mdesc, mentries), (sdesc, sentries)] = tailer.replay(None)
    assert mdesc == {"main": SID} and sdesc["subagent"] == "abc"
    assert len(mentries) == transcript.REPLAY_ENTRIES == 200
    assert mentries[0].start == ends[49] and uuids(mentries)[0] == "u50"
    assert mentries[-1].end == ends[-1]
    assert len(sentries) == 5 and sentries[0].start == 0
    write_lines(main, 250, 1, mode="a")
    [(desc, entries)] = tailer.poll(1 << 20)
    assert desc == {"main": SID} and uuids(entries) == ["u250"]
    assert entries[0].start == mentries[-1].end


def test_replay_with_since_continues_after_the_offsets(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    write_lines(main, 0, 250)
    subdir = tmp_path / SID / "subagents"
    subdir.mkdir(parents=True)
    sub = subdir / "agent-abc.jsonl"
    write_lines(sub, 0, 5)
    other = subdir / "agent-def.jsonl"
    write_lines(other, 0, 3)
    ends = line_ends(main)
    got = {file_key(d): e for d, e in Tailer(lambda: main, ANY).replay(
        {f"main:{SID}": ends[239], "subagent:abc": sub.stat().st_size + 10})}
    assert uuids(got[f"main:{SID}"]) == [f"u{i}" for i in range(240, 250)]
    assert got[f"main:{SID}"][0].start == ends[239]
    assert uuids(got["subagent:abc"]) == ["u0", "u1", "u2", "u3", "u4"]     # past the size: from 0
    assert got["subagent:abc"][0].start == 0
    assert uuids(got["subagent:def"]) == ["u0", "u1", "u2"]                 # absent: its last 200


def test_replay_with_since_drains_an_older_main_it_names(tmp_path):
    p1 = tmp_path / f"{SID}.jsonl"
    p2 = tmp_path / f"{SID2}.jsonl"
    write_lines(p1, 0, 3)
    seen_end = line_ends(p1)[0]
    write_lines(p2, 50, 2)
    since = {f"main:{SID}": seen_end, "main:../../escape": 0}
    tailer = Tailer(lambda: p2, ANY)
    got = tailer.replay(since)
    assert [(d, uuids(e)) for d, e in got] == [
        ({"main": SID}, ["u1", "u2"]),
        ({"main": SID2}, ["u50", "u51"]),
    ]
    assert got[0][1][0].start == seen_end
    write_lines(p1, 3, 1, mode="a")
    assert tailer.poll(1 << 20) == []


def test_replay_is_bounded_and_poll_carries_the_rest(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    pad = "p" * 1000
    with main.open("wb") as f:
        for i in range(3100):
            f.write((json.dumps({"type": "user", "uuid": f"u{i}", "pad": pad}) + "\n").encode())
    size = main.stat().st_size
    assert size > 3 * 1024 * 1024
    tailer = Tailer(lambda: main, ANY)
    [(_, entries)] = tailer.replay({f"main:{SID}": 0})
    assert entries and sum(e.end - e.start for e in entries) <= transcript.REPLAY_MAX_BYTES
    seen = list(entries)
    for _ in range(10):
        got = tailer.poll(1 << 20)
        if not got:
            break
        for _, more in got:
            seen.extend(more)
    starts = [e.start for e in seen]
    assert starts[0] == 0 and len(set(starts)) == len(starts) == 3100
    assert all(a.end == b.start for a, b in itertools.pairwise(seen))
    assert seen[-1].end == size


def spy_reads(monkeypatch) -> list[tuple[Path, int, int]]:
    calls = []
    real = transcript._read_at
    monkeypatch.setattr(transcript, "_read_at",
                        lambda path, off, size: calls.append((Path(path), off, size))
                        or real(path, off, size))
    return calls


def test_replay_and_poll_are_bounded_across_files(tmp_path, monkeypatch):
    budget = 64 * 1024
    monkeypatch.setattr(transcript, "PASS_MAX_BYTES", budget)
    main = tmp_path / f"{SID}.jsonl"
    write_lines(main, 0, 50)
    subdir = tmp_path / SID / "subagents"
    subdir.mkdir(parents=True)
    pad = "p" * 200
    subs = []
    for n in range(40):                                 # ~8 MB in all, 40 files of ~200 KB
        sub = subdir / f"agent-a{n:02d}.jsonl"
        with sub.open("wb") as f:
            for i in range(800):
                f.write((json.dumps({"type": "user", "uuid": f"s{n}-{i}", "pad": pad})
                         + "\n").encode())
        os.utime(sub, (1_700_000_000 + n, 1_700_000_000 + n))  # a39 is the newest
        subs.append(sub)
    reads = spy_reads(monkeypatch)
    tailer = Tailer(lambda: main, ANY)
    first = tailer.replay(None)
    assert sum(e.end - e.start for _, entries in first for e in entries) <= budget
    assert first[0][0] == {"main": SID} and len(first[0][1]) == 50   # the main file first
    assert first[1][0]["subagent"] == "a39"                            # then the newest
    seen: dict[str, list] = {}
    for desc, entries in first:
        seen.setdefault(file_key(desc), []).extend(entries)
    passes = 0
    while True:
        reads.clear()
        got = tailer.poll(1 << 20)
        if not got:
            break
        passes += 1
        assert sum(size for path, _, size in reads if path.suffix == ".jsonl") <= budget
        # plus the partial lines earlier passes read and held
        assert sum(e.end - e.start for _, entries in got for e in entries) <= budget + 1024
        for desc, entries in got:
            seen.setdefault(file_key(desc), []).extend(entries)
    assert passes > 20                                  # the rest came over many passes
    assert len(seen) == 41
    for n, sub in enumerate(subs):
        entries = seen[f"subagent:a{n:02d}"]
        assert len(entries) == transcript.REPLAY_ENTRIES          # each file's last 200
        assert entries[-1].end == sub.stat().st_size
        assert all(a.end == b.start for a, b in itertools.pairwise(entries))
    write_lines(main, 50, 1, mode="a")                  # live lines still come through
    assert [(d, uuids(e)) for d, e in tailer.poll(1 << 20)] == [({"main": SID}, ["u50"])]


def test_a_file_readable_refuses_is_never_opened(tmp_path, monkeypatch):
    p1 = tmp_path / f"{SID}.jsonl"
    p2 = tmp_path / f"{SID2}.jsonl"
    write_lines(p1, 0, 2)
    write_lines(p2, 10, 2)
    subdir = tmp_path / SID2 / "subagents"
    subdir.mkdir(parents=True)
    good, bad = subdir / "agent-good.jsonl", subdir / "agent-bad.jsonl"
    write_lines(good, 20, 1)
    write_lines(bad, 30, 1)
    (subdir / "agent-good.meta.json").write_text(json.dumps({"toolUseId": "toolu_1"}))
    refused = {p1, bad, subdir / "agent-good.meta.json"}
    asked = []

    def readable(path):
        asked.append(path)
        return path not in refused

    reads = spy_reads(monkeypatch)
    tailer = Tailer(lambda: p2, readable)
    got = tailer.replay({f"main:{SID}": 0})             # names p1 as an older main
    write_lines(bad, 31, 1, mode="a")
    got += tailer.poll(1 << 20)
    assert {file_key(d) for d, _ in got} == {f"main:{SID2}", "subagent:good"}
    assert {"subagent": "good", "tool_use_id": None, "agent_type": None} in [d for d, _ in got]
    assert refused <= set(asked)
    assert not {path for path, _, _ in reads} & refused


def test_a_file_swapped_for_a_symlink_after_it_was_found_is_not_read(tmp_path):
    secret = tmp_path / "secret.json"
    secret.write_text('{"token": "x"}\n')
    main = tmp_path / f"{SID}.jsonl"
    write_lines(main, 0, 2)
    tailer = Tailer(lambda: main, ANY)
    assert len(tailer.replay(None)[0][1]) == 2
    main.unlink()
    main.symlink_to(secret)                             # the cursor's path, now a link
    assert tailer.poll(1 << 20) == []
    fifo = tmp_path / f"{SID2}.jsonl"
    os.mkfifo(fifo)
    assert Tailer(lambda: fifo, ANY).replay(None) == []  # never blocks on a FIFO


def test_poll_reads_a_meta_file_only_with_new_lines_and_until_it_names_the_call(
        tmp_path, monkeypatch):
    main = tmp_path / f"{SID}.jsonl"
    write_lines(main, 0, 1)
    subdir = tmp_path / SID / "subagents"
    subdir.mkdir(parents=True)
    sub = subdir / "agent-abc.jsonl"
    write_lines(sub, 0, 1)
    meta = subdir / "agent-abc.meta.json"
    reads = spy_reads(monkeypatch)
    tailer = Tailer(lambda: main, ANY)
    first = {file_key(d): d for d, _ in tailer.replay(None)}
    assert first["subagent:abc"]["tool_use_id"] is None            # no meta file yet
    meta.write_text(json.dumps({"toolUseId": "toolu_9", "agentType": "Explore"}))
    reads.clear()
    for _ in range(5):
        assert tailer.poll(1 << 20) == []
    assert not [r for r in reads if r[0] == meta]                   # nothing new: not read
    write_lines(sub, 1, 1, mode="a")
    [(desc, _)] = tailer.poll(1 << 20)
    assert desc == {"subagent": "abc", "tool_use_id": "toolu_9", "agent_type": "Explore"}
    reads.clear()
    write_lines(sub, 2, 1, mode="a")
    [(desc, _)] = tailer.poll(1 << 20)
    assert desc["tool_use_id"] == "toolu_9"
    assert not [r for r in reads if r[0] == meta]                   # kept once complete


# --- which subagent files a replay sends ---------------------------------------

T0 = 1_763_632_800.0                                    # 2025-11-20T10:00:00Z


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")


def call_line(i: int, name: str, call: str, t: float = T0, agent: str | None = None) -> str:
    """A tool call; `agent` is the `input.name` an Agent call gives a teammate."""
    given = {"description": "d"} if agent is None else {"description": "d", "name": agent}
    return json.dumps({"type": "assistant", "uuid": f"u{i}", "timestamp": iso(t), "message": {
        "role": "assistant", "content": [{"type": "tool_use", "id": call, "name": name,
                                          "input": given}]}}) + "\n"


def result_line(i: int, call: str, t: float = T0) -> str:
    return json.dumps({"type": "user", "uuid": f"u{i}", "timestamp": iso(t), "message": {
        "role": "user", "content": [{"type": "tool_result", "tool_use_id": call,
                                     "content": "done"}]}}) + "\n"


def timed_line(i: int, t: float = T0) -> str:
    return json.dumps({"type": "user", "uuid": f"u{i}", "timestamp": iso(t),
                       "message": {"role": "user", "content": f"m{i}"}}) + "\n"


def subagent(main: Path, agent_id: str, call: str | None = None, mtime: float | None = None,
             count: int = 3) -> Path:
    subdir = main.parent / main.stem / "subagents"
    subdir.mkdir(parents=True, exist_ok=True)
    path = subdir / f"agent-{agent_id}.jsonl"
    write_lines(path, 1000, count)
    if call is not None:
        (subdir / f"agent-{agent_id}.meta.json").write_text(json.dumps({"toolUseId": call}))
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def teammate(main: Path, agent_id: str, name: str, mtime: float | None = None,
             start: float | None = None) -> Path:
    """A teammate's file: its meta names no `toolUseId`, only the name its Agent call gave.
    `start` is the time of its first line."""
    path = subagent(main, agent_id, mtime=mtime)
    if start is not None:
        path.write_text("".join(timed_line(1000 + i, start + i) for i in range(3)))
    path.with_name(f"agent-{agent_id}.meta.json").write_text(json.dumps(
        {"agentType": name, "name": name, "taskKind": "in_process_teammate",
         "teamName": "team"}))
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def append(path: Path, *lines: str, mtime: float | None = None) -> None:
    with path.open("a") as f:
        f.write("".join(lines))
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def keys(batch) -> list[str]:
    return [file_key(d) for d, _ in batch]


def poll_until_sent(tailer: Tailer) -> list:
    """The first batch a dormant file's change brings: its stat is checked every
    DORMANT_CHECK_POLLS polls."""
    for _ in range(transcript.DORMANT_CHECK_POLLS):
        if got := tailer.poll(1 << 20):
            return got
    return []


def test_replay_sends_only_the_subagents_whose_call_is_in_the_tail(tmp_path, monkeypatch):
    main = tmp_path / f"{SID}.jsonl"
    lines = [timed_line(i) for i in range(250)]
    lines[10] = call_line(10, "Task", "toolu_old")          # before the last 200 lines
    lines[100] = call_line(100, "Agent", "toolu_new")
    lines[120] = call_line(120, "Task", "toolu_task")
    lines[130] = call_line(130, "Bash", "toolu_bash")       # not a subagent call
    main.write_text("".join(lines))
    old = subagent(main, "old", "toolu_old")
    subagent(main, "new", "toolu_new")
    subagent(main, "task", "toolu_task")
    bash = subagent(main, "bash", "toolu_bash")
    reads = spy_reads(monkeypatch)
    tailer = Tailer(lambda: main, ANY)
    got = tailer.replay(None)
    assert keys(got)[0] == f"main:{SID}" and len(got[0][1]) == 200
    assert sorted(keys(got)[1:]) == ["subagent:new", "subagent:task"]
    assert {d["tool_use_id"] for d, _ in got[1:]} == {"toolu_new", "toolu_task"}
    for _ in range(3):
        assert tailer.poll(1 << 20) == []                    # never sent later
    assert not {path for path, _, _ in reads} & {old, bash}  # and never read


def test_a_subagent_without_a_call_is_replayed_when_written_since_the_tail_began(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    # The first lines of a transcript carry no timestamp; the first one that does counts.
    main.write_text(json.dumps({"type": "mode", "mode": "normal"}) + "\n"
                    + "".join(timed_line(i, T0 + i) for i in range(5)))
    subagent(main, "before", mtime=T0 - 60)
    subagent(main, "at", mtime=T0)
    subagent(main, "after", mtime=T0 + 60)
    subagent(main, "called", call="toolu_elsewhere", mtime=T0 + 60)   # a call decides alone
    got = Tailer(lambda: main, ANY).replay(None)
    assert keys(got)[0] == f"main:{SID}"
    assert sorted(keys(got)[1:]) == ["subagent:after", "subagent:at"]


def test_no_subagent_without_a_call_is_replayed_when_the_tail_has_no_time(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    main.write_text(json.dumps({"type": "mode", "mode": "normal"}) + "\n")
    subagent(main, "bare", mtime=T0)
    assert keys(Tailer(lambda: main, ANY).replay(None)) == [f"main:{SID}"]
    empty = tmp_path / f"{SID2}.jsonl"
    empty.touch()
    subagent(empty, "bare", mtime=T0)
    assert Tailer(lambda: empty, ANY).replay(None) == []


def test_a_left_out_subagent_streams_once_it_changes_and_a_new_one_from_its_start(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    main.write_text("".join(timed_line(i) for i in range(3)))
    old = subagent(main, "old", "toolu_old", count=250)
    tailer = Tailer(lambda: main, ANY)
    assert keys(tailer.replay(None)) == [f"main:{SID}"]
    assert tailer.poll(1 << 20) == []
    write_lines(old, 2000, 1, mode="a")                     # the subagent writes again
    [(desc, entries)] = poll_until_sent(tailer)
    assert desc["subagent"] == "old" and len(entries) == transcript.REPLAY_ENTRIES
    assert uuids(entries)[-1] == "u2000" and entries[-1].end == old.stat().st_size
    new = subagent(main, "new", "toolu_new", count=2)       # a subagent started after the attach
    [(desc, entries)] = tailer.poll(1 << 20)
    assert desc["subagent"] == "new" and entries[0].start == 0 and len(entries) == 2
    write_lines(new, 3000, 1, mode="a")
    write_lines(old, 2001, 1, mode="a")
    got = {file_key(d): uuids(e) for d, e in tailer.poll(1 << 20)}
    assert got == {"subagent:new": ["u3000"], "subagent:old": ["u2001"]}


def test_a_call_the_replay_budget_did_not_reach_brings_its_subagent(tmp_path, monkeypatch):
    monkeypatch.setattr(transcript, "REPLAY_MAX_BYTES", 4096)
    main = tmp_path / f"{SID}.jsonl"
    lines = [timed_line(i) for i in range(100)]
    lines[90] = call_line(90, "Task", "toolu_late")
    main.write_text("".join(lines))
    assert line_ends(main)[89] > 2 * 4096                   # the call lies past the first read
    subagent(main, "late", "toolu_late", mtime=T0 - 60)
    tailer = Tailer(lambda: main, ANY)
    first = tailer.replay(None)
    assert keys(first) == [f"main:{SID}"]
    seen = {}
    for _ in range(10):
        for desc, entries in tailer.poll(4096):
            seen.setdefault(file_key(desc), []).extend(entries)
    assert len(first[0][1]) + len(seen[f"main:{SID}"]) == 100
    assert uuids(seen["subagent:late"]) == ["u1000", "u1001", "u1002"]


def test_a_resume_replays_a_subagent_whose_result_it_sends(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    main.write_text(call_line(0, "Task", "toolu_r") + timed_line(1))
    seen_end = line_ends(main)[-1]
    with main.open("a") as f:
        f.write(result_line(2, "toolu_r"))
    subagent(main, "r", "toolu_r")
    assert keys(Tailer(lambda: main, ANY).replay({f"main:{SID}": seen_end})) == [
        f"main:{SID}", "subagent:r"]
    fresh = tmp_path / f"{SID2}.jsonl"
    fresh.write_text(timed_line(0) + result_line(1, "toolu_r"))   # its call is not shown
    subagent(fresh, "r", "toolu_r")
    assert keys(Tailer(lambda: fresh, ANY).replay(None)) == [f"main:{SID2}"]


def test_a_replay_follows_calls_made_inside_the_subagents_it_sends(tmp_path, monkeypatch):
    main = tmp_path / f"{SID}.jsonl"
    old = T0 - 3600                                         # older than the tail: calls decide
    main.write_text(timed_line(0) + call_line(1, "Agent", "toolu_a"))
    # A deeper run is newer, so the newest-first order meets it before its caller.
    append(subagent(main, "a", "toolu_a"), call_line(2, "Agent", "toolu_b"), mtime=old + 10)
    append(subagent(main, "b", "toolu_b"), call_line(3, "Task", "toolu_c"), mtime=old + 20)
    subagent(main, "c", "toolu_c", mtime=old + 30)          # three levels down
    other = subagent(main, "other", "toolu_other", mtime=old)
    reads = spy_reads(monkeypatch)
    tailer = Tailer(lambda: main, ANY)
    got = tailer.replay(None)
    assert keys(got)[0] == f"main:{SID}"
    assert sorted(keys(got)[1:]) == ["subagent:a", "subagent:b", "subagent:c"]
    assert other not in {path for path, _, _ in reads}
    for _ in range(transcript.DORMANT_CHECK_POLLS):
        assert tailer.poll(1 << 20) == []


def test_a_call_a_subagent_makes_later_wakes_its_subagent(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    old = T0 - 3600
    main.write_text(timed_line(0) + call_line(1, "Agent", "toolu_a"))
    parent = subagent(main, "a", "toolu_a", mtime=old)
    nested = subagent(main, "n", "toolu_n", count=250, mtime=old)   # its call is not written yet
    stamp = nested.stat()
    tailer = Tailer(lambda: main, ANY)
    assert keys(tailer.replay(None)) == [f"main:{SID}", "subagent:a"]
    append(parent, call_line(2, "Agent", "toolu_n"))
    [(desc, entries)] = tailer.poll(1 << 20)                # the parent's line, read
    assert desc["subagent"] == "a" and uuids(entries) == ["u2"]
    [(desc, entries)] = tailer.poll(1 << 20)                # the run it names, from its tail
    assert desc == {"subagent": "n", "tool_use_id": "toolu_n", "agent_type": None}
    assert len(entries) == transcript.REPLAY_ENTRIES
    assert nested.stat().st_mtime_ns == stamp.st_mtime_ns   # woken by the call, not a change


def test_a_teammate_takes_the_call_that_gave_it_its_name(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    old = T0 - 3600
    main.write_text(timed_line(0) + call_line(1, "Agent", "toolu_lead", agent="lead-a")
                    + call_line(2, "Agent", "toolu_gone", agent="renamed"))
    # Each run's first line comes after the call that started it.
    append(teammate(main, "alead-a-1f", "lead-a", start=T0 + 1),
           call_line(3, "Agent", "toolu_inner", T0 + 4, agent="inner-b"), mtime=old)
    teammate(main, "ainner-b-2e", "inner-b", mtime=old, start=T0 + 5)   # spawned by a teammate
    teammate(main, "aidle-3d", "idle", mtime=old, start=T0 + 9)         # its call not read yet
    tailer = Tailer(lambda: main, ANY)
    got = {file_key(d): d for d, _ in tailer.replay(None)}
    assert sorted(got) == [f"main:{SID}", "subagent:ainner-b-2e", "subagent:alead-a-1f"]
    assert got["subagent:alead-a-1f"]["tool_use_id"] == "toolu_lead"
    assert got["subagent:ainner-b-2e"] == {"subagent": "ainner-b-2e",
                                           "tool_use_id": "toolu_inner", "agent_type": "inner-b"}
    append(main, call_line(4, "Agent", "toolu_idle", T0 + 8, agent="idle"))
    got = {file_key(d): d for d, _ in tailer.poll(1 << 20)}
    assert got["subagent:aidle-3d"]["tool_use_id"] == "toolu_idle"   # woken by its call


def test_a_teammate_whose_call_is_not_shown_keeps_the_time_rule(tmp_path):
    main = tmp_path / f"{SID}.jsonl"
    main.write_text(timed_line(0))
    teammate(main, "anew-1", "new", mtime=T0 + 60)
    teammate(main, "aold-2", "old", mtime=T0 - 60)
    got = Tailer(lambda: main, ANY).replay(None)
    assert keys(got) == [f"main:{SID}", "subagent:anew-1"]
    assert got[1][0]["tool_use_id"] is None


def test_dormant_files_are_checked_every_few_polls_only(tmp_path, monkeypatch):
    main = tmp_path / f"{SID}.jsonl"
    main.write_text(timed_line(0))
    for i in range(20):
        subagent(main, f"d{i}", f"toolu_{i}", mtime=T0 - 60)
    stats = []
    real = transcript._stamp
    monkeypatch.setattr(transcript, "_stamp", lambda path: stats.append(path) or real(path))
    tailer = Tailer(lambda: main, ANY)
    assert keys(tailer.replay(None)) == [f"main:{SID}"]
    stats.clear()
    polls = 3 * transcript.DORMANT_CHECK_POLLS
    for _ in range(polls):
        assert tailer.poll(1 << 20) == []
    assert len(stats) == 20 * (polls // transcript.DORMANT_CHECK_POLLS)


def test_a_name_given_more_than_once_pairs_each_run_with_its_own_call(tmp_path):
    # Three Agent calls named "rev" (the third made by a teammate, so read after main) and
    # two runs of it: each run takes the nearest free call at or before its first line,
    # whichever run the newest-first replay order meets first.
    for case, (early, late) in enumerate((("arev-1", "arev-2"), ("arev-2", "arev-1"))):
        main = tmp_path / str(case) / f"{SID}.jsonl"
        main.parent.mkdir()
        main.write_text(call_line(0, "Agent", "toolu_rev1", T0, agent="rev")
                        + call_line(1, "Agent", "toolu_rev2", T0 + 100, agent="rev")
                        + call_line(2, "Agent", "toolu_lead", T0 + 150, agent="lead"))
        lead = teammate(main, "alead-1", "lead", start=T0 + 151)
        append(lead, call_line(3, "Agent", "toolu_rev3", T0 + 200, agent="rev"), mtime=T0 - 10)
        teammate(main, early, "rev", start=T0 + 101, mtime=T0 - 3600 + case)
        teammate(main, late, "rev", start=T0 + 201, mtime=T0 - 3600 + 1 - case)
        tailer = Tailer(lambda m=main: m, ANY)
        got = {file_key(d): d.get("tool_use_id") for d, _ in tailer.replay(None)}
        assert got[f"subagent:{early}"] == "toolu_rev2"
        assert got[f"subagent:{late}"] == "toolu_rev3"
        assert got["subagent:alead-1"] == "toolu_lead"
        append(main.parent / SID / "subagents" / f"agent-{early}.jsonl",
               timed_line(3000, T0 + 300))
        [(desc, _)] = poll_until_sent(tailer)
        assert desc["tool_use_id"] == "toolu_rev2"


def test_an_ambiguous_pairing_leaves_the_run_unlinked():
    calls = {"c1": T0, "c2": T0 + 100}
    a, b, c = Path("a"), Path("b"), Path("c")
    # Two runs started at once, a run older than every call, and a run with no time.
    assert transcript.pair_runs(calls, {a: T0 + 150, b: T0 + 150}) == {}
    assert transcript.pair_runs(calls, {a: T0 - 1, b: T0 + 101}) == {b: "c2"}
    assert transcript.pair_runs(calls, {a: None, b: T0 + 101}) == {b: "c2"}
    # Two calls at the same time: neither is the nearest.
    assert transcript.pair_runs({"c1": T0, "c2": T0}, {a: T0 + 1, c: T0 + 2}) == {}
    # One run past two calls takes the nearer; the order of the dicts does not matter.
    assert transcript.pair_runs(calls, {a: T0 + 101}) == {a: "c2"}
    assert transcript.pair_runs(dict(reversed(calls.items())), {a: T0 + 101}) == {a: "c2"}
    # Two runs after one call: the earlier takes it, in either order of the dict.
    assert transcript.pair_runs({"c1": T0}, {a: T0 + 1, b: T0 + 50}) == {a: "c1"}
    assert transcript.pair_runs({"c1": T0}, {b: T0 + 50, a: T0 + 1}) == {a: "c1"}
    # One call and one run: never a call made after the run started; untimed only when a
    # time is missing.
    assert transcript.pair_runs({"c1": T0 + 100}, {a: T0 + 1}) == {}
    assert transcript.pair_runs({"c1": T0 + 100}, {a: T0 + 101}) == {a: "c1"}
    assert transcript.pair_runs({"c1": None}, {a: T0 + 1}) == {a: "c1"}
    assert transcript.pair_runs({"c1": T0 + 100}, {a: None}) == {a: "c1"}


def test_a_name_given_again_never_wakes_or_links_its_old_run(tmp_path):
    # The first "rev" call is older than the tail; its run sleeps. The lead gives the name
    # again: the old run, which started before that call, stays dormant and unlinked, and
    # the new run takes the call.
    main = tmp_path / f"{SID}.jsonl"
    main.write_text("".join(timed_line(i, T0 + 50 + i) for i in range(3)))
    teammate(main, "arev-1", "rev", start=T0 + 1, mtime=T0 + 10)
    tailer = Tailer(lambda: main, ANY)
    assert keys(tailer.replay(None)) == [f"main:{SID}"]
    append(main, call_line(3, "Agent", "toolu_rev2", T0 + 100, agent="rev"))
    sent = {}
    for _ in range(transcript.DORMANT_CHECK_POLLS):
        for desc, _ in tailer.poll(1 << 20):
            sent.setdefault(file_key(desc), []).append(desc.get("tool_use_id"))
    assert list(sent) == [f"main:{SID}"]                    # the old run is not woken
    teammate(main, "arev-2", "rev", start=T0 + 101)
    for _ in range(transcript.DORMANT_CHECK_POLLS):
        for desc, _ in tailer.poll(1 << 20):
            sent.setdefault(file_key(desc), []).append(desc.get("tool_use_id"))
    assert sent["subagent:arev-2"] == ["toolu_rev2"]
    assert "subagent:arev-1" not in sent
