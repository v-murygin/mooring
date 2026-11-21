import base64
import itertools
import json
import os
from pathlib import Path

from wm_agent import transcript
from wm_agent.transcript import FileCursor, Tailer, describe, discover, file_key, shrink

SID = "0b8e7c52-4f0e-4b5e-9a39-2f1d6c3a7e10"
SID2 = "5d2a9f61-0c3b-4e7a-8d14-7b9e2c6f0a31"
FIXTURES = Path(__file__).parent / "fixtures" / "transcripts"


def ANY(path: Path) -> bool:
    return True


def jl(i: int) -> str:
    return json.dumps({"type": "user", "uuid": f"u{i}", "message": {"role": "user", "content": f"m{i}"}}) + "\n"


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


def test_cut_lines_report_true_offsets(tmp_path):
    big = "x" * (40 * 1024)
    first = (json.dumps({"type": "user", "uuid": "a", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": big}]}}) + "\n").encode()
    second = b'{"type":"user","uuid":"b"}\n'
    p = tmp_path / f"{SID}.jsonl"
    p.write_bytes(first + second)
    [(desc, entries)] = Tailer(lambda: p, ANY).replay(None)
    assert desc == {"main": SID}
    assert [(e.start, e.end) for e in entries] == [(0, len(first)), (len(first), len(first) + len(second))]
    block = json.loads(entries[0].line)["message"]["content"][0]
    assert block["truncated"] is True and block["length"] == len(big)
    assert len(block["content"]) <= 32 * 1024


def test_shrink_keeps_a_small_line_byte_identical():
    line = json.dumps({"type": "assistant", "uuid": "a", "message": {"role": "assistant", "content": [
        {"type": "text", "text": "été " + "y" * 1000}]}})
    assert shrink(line) is line


def test_an_unparsable_line_becomes_unparsed_with_its_first_64kb():
    line = "not json " + "z" * (100 * 1024)
    assert json.loads(shrink(line)) == {"unparsed": line[:65536]}
    multibyte = "{" + "é" * 40000          # 80001 bytes, cut inside a character
    out = json.loads(shrink(multibyte))["unparsed"]
    assert out == multibyte.encode()[:65536].decode(errors="replace")


def test_a_base64_image_becomes_a_placeholder_with_its_size():
    raw = os.urandom(300 * 1024 + 1)
    data = base64.b64encode(raw).decode()
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}
    line = json.dumps({"type": "user", "uuid": "a", "message": {"role": "user", "content": [
        dict(image),
        {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "shot"}, dict(image)]},
    ]}})
    out = shrink(line)
    assert '"data"' not in out
    content = json.loads(out)["message"]["content"]
    placeholder = {"type": "image", "placeholder": True, "media_type": "image/png", "size": len(raw)}
    assert content[0] == placeholder
    assert content[1]["content"] == [{"type": "text", "text": "shot"}, placeholder]
    assert "truncated" not in content[1]


def test_a_large_tool_use_result_is_cut():
    result = {"stdout": "o" * (50 * 1024), "stderr": "", "interrupted": False}
    line = json.dumps({"type": "user", "uuid": "a", "toolUseResult": result, "message": {
        "role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}})
    out = json.loads(shrink(line))
    compact = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    assert out["toolUseResult"] == {"truncated": True, "length": len(compact)}
    assert out["message"]["content"][0]["content"] == "ok"
    assert out["uuid"] == "a"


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
    # the layout the spike recorded
    spike = FIXTURES / "full-session.jsonl"
    spike_sub = FIXTURES / "full-session" / "subagents" / "agent-aa07fe221f11cd0c4.jsonl"
    assert discover(spike) == {"main:full-session": spike, "subagent:aa07fe221f11cd0c4": spike_sub}
    assert describe(spike_sub) == {"subagent": "aa07fe221f11cd0c4",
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
        os.utime(sub, (1_000_000 + n, 1_000_000 + n))  # a39 is the newest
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


def test_every_spike_fixture_line_survives_shrink():
    files = sorted(FIXTURES.rglob("*.jsonl"))
    assert len(files) >= 8
    count = 0
    for path in files:
        for line in path.read_text().splitlines():
            out = shrink(line)
            json.loads(out)
            assert out == line                  # every fixture line is under every limit
            count += 1
    assert count > 900
