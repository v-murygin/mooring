import json

import pytest

from wm_agent import session_cli, spool


@pytest.fixture(autouse=True)
def inside_claude(monkeypatch):
    monkeypatch.delenv("WM_SESSION_ID", raising=False)
    monkeypatch.delenv("WM_SPOOL", raising=False)
    monkeypatch.setattr(session_cli.procs, "claude_ancestor", lambda: 4242)
    monkeypatch.setattr(session_cli.procs, "start_time", lambda pid: None)


def _lines():
    return [json.loads(line) for f in sorted(spool.default_dir().glob("*.jsonl"))
            for line in f.read_text().splitlines()]


def _blobs():
    return list((spool.default_dir() / "blobs").glob("*.json"))


def test_report_writes_a_blob_and_one_spool_line(tmp_path):
    summary = tmp_path / "s.md"
    summary.write_text("all done")
    attach = tmp_path / "a.json"
    attach.write_text('{"k": [1, 2]}')
    assert session_cli.report_main(["--status", "done", "--summary-file", str(summary),
                                    "--attach", str(attach)]) == 0
    [line] = _lines()
    assert line["type"] == "wm.report"
    assert line["fields"] == {"status": "done", "blob": line["event_id"] + ".json"}
    [blob] = _blobs()
    assert blob.name == line["fields"]["blob"]
    assert json.loads(blob.read_text()) == {
        "summary": "all done", "attachments": [{"name": "a.json", "content": {"k": [1, 2]}}]}


def test_report_writes_the_blob_before_the_line(tmp_path, monkeypatch):
    summary = tmp_path / "s.md"
    summary.write_text("x")
    seen = []
    real = spool.append
    monkeypatch.setattr(session_cli.spool, "append",
                        lambda rec, d=None: (seen.append(bool(_blobs())), real(rec, d)))
    assert session_cli.report_main(["--status", "failed", "--summary-file", str(summary)]) == 0
    assert seen == [True]


def test_report_refuses_a_file_over_64kb(tmp_path):
    summary = tmp_path / "big.md"
    summary.write_text("x" * (64 * 1024 + 1))
    assert session_cli.report_main(["--status", "done", "--summary-file", str(summary)]) == 2
    assert _blobs() == [] and _lines() == []


def test_report_refuses_bad_json_attachment(tmp_path):
    summary = tmp_path / "s.md"
    summary.write_text("x")
    bad = tmp_path / "bad.json"
    bad.write_text("{nope")
    assert session_cli.report_main(["--status", "done", "--summary-file", str(summary),
                                    "--attach", str(bad)]) == 2
    assert _blobs() == [] and _lines() == []


def test_report_refuses_a_total_above_the_spool_cap(tmp_path):
    summary = tmp_path / "s.md"
    summary.write_text("x")
    args = ["--status", "done", "--summary-file", str(summary)]
    for i in range(14):
        f = tmp_path / f"a{i}.json"
        f.write_text(json.dumps("y" * 60000))
        args += ["--attach", str(f)]
    assert session_cli.report_main(args) == 2
    assert _blobs() == [] and _lines() == []


def test_report_measures_its_size_as_escaped_on_the_wire(tmp_path):
    # about 600 KB as UTF-8, about 1.8 MB once every Cyrillic character is a \uXXXX escape
    summary = tmp_path / "s.md"
    summary.write_text("x")
    args = ["--status", "done", "--summary-file", str(summary)]
    for i in range(10):
        f = tmp_path / f"a{i}.json"
        f.write_text(json.dumps("я" * 30000, ensure_ascii=False), encoding="utf-8")
        args += ["--attach", str(f)]
    assert session_cli.report_main(args) == 2
    assert _blobs() == [] and _lines() == []


def test_ask_and_meta_write_one_line_each(monkeypatch):
    assert session_cli.ask_main(["Deploy", "now?"]) == 0
    assert session_cli.meta_main(["label=api", "repo=api"]) == 0
    monkeypatch.setenv("WM_SESSION_ID", "5")
    assert session_cli.meta_main(["a=b"]) == 0
    ask, meta, meta5 = _lines()
    assert (ask["type"], ask["fields"]) == ("wm.ask", {"text": "Deploy now?"})
    assert (meta["type"], meta["fields"]) == ("wm.meta", {"meta": {"label": "api", "repo": "api"}})
    assert ask["wm_session_id"] is None and meta5["wm_session_id"] == 5
    assert ask["agent_pid"] == 4242
    assert session_cli.meta_main(["Label=x"]) == 2
    assert session_cli.meta_main(["k=" + "v" * 201]) == 2
    assert session_cli.meta_main([]) == 2
    assert len(_lines()) == 3


def test_ask_refuses_empty_and_long_text():
    assert session_cli.ask_main([]) == 2
    assert session_cli.ask_main(["x" * 4001]) == 2
    assert _lines() == []


def test_session_cli_refuses_outside_claude(monkeypatch, tmp_path):
    monkeypatch.setattr(session_cli.procs, "claude_ancestor", lambda: None)
    summary = tmp_path / "s.md"
    summary.write_text("x")
    assert session_cli.ask_main(["hi"]) == 1
    assert session_cli.meta_main(["a=b"]) == 1
    assert session_cli.report_main(["--status", "done", "--summary-file", str(summary)]) == 1
    assert _lines() == [] and _blobs() == []


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_prints_wm_usage_and_writes_nothing(flag, capsys):
    assert session_cli.ask_main([flag]) == 0
    assert capsys.readouterr().out.startswith("usage: mooring ask <text...>")
    assert session_cli.meta_main([flag]) == 0
    assert capsys.readouterr().out.startswith("usage: mooring meta key=value...")
    assert session_cli.report_main([flag]) == 0      # argparse's own help
    assert "usage: mooring report" in capsys.readouterr().out
    assert _lines() == [] and _blobs() == []
    assert not spool.default_dir().exists() or not any(spool.default_dir().iterdir())
    # only a leading flag is help: in a question it is text
    assert session_cli.ask_main(["what", "does", "--help", "print?"]) == 0
    assert _lines()[0]["fields"] == {"text": "what does --help print?"}
