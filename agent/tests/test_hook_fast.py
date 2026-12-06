"""The sh fast path in front of `wm hook`: a `PostToolUse` with no waiting marker
anywhere must cost one sh and no python."""
import os
import subprocess
import time
from pathlib import Path

import pytest

import wm_agent
from wm_agent import install

TEMPLATE = Path(wm_agent.__file__).parent / "templates" / "hook_fast.sh"


@pytest.fixture
def fast(tmp_path, monkeypatch):
    """Render the template with a recorder as `__WM__`; return (script, spool, record)."""
    record = tmp_path / "recorder.out"
    recorder = tmp_path / "wm"
    recorder.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{record}"\n')
    recorder.chmod(0o755)
    spool = tmp_path / "spool"
    spool.mkdir()
    text = install.render_fast_hook(TEMPLATE.read_text(), str(recorder), str(tmp_path / "unused"))
    script = tmp_path / "hook_fast.sh"
    script.write_text(text)
    monkeypatch.setenv("WM_SPOOL", str(spool))
    monkeypatch.delenv("WM_BRIDGED", raising=False)
    return script, spool, record


def _run(script, *argv, stdin=b"{}"):
    return subprocess.run(["sh", str(script), *argv], input=stdin, capture_output=True,
                          timeout=10, check=False)


def test_template_is_posix_sh_with_both_placeholders():
    text = TEMPLATE.read_text()
    assert text.startswith("#!/bin/sh\n")
    assert "__WM__" in text and "__SPOOL__" in text
    assert "[[" not in text and "function " not in text


def test_fast_path_exits_without_python_when_no_marker(fast):
    script, _, record = fast
    t0 = time.monotonic()
    done = _run(script, "PostToolUse")
    elapsed = time.monotonic() - t0
    assert done.returncode == 0 and done.stdout == b"" and done.stderr == b""
    assert not record.exists()
    assert elapsed < 0.05
    assert _run(script, "PostToolUseFailure").returncode == 0 and not record.exists()


def test_fast_path_runs_the_hook_when_a_marker_exists(fast, tmp_path):
    script, spool, record = fast
    mine = spool / f"{os.getpid()}.waiting.permission.k"
    mine.write_text("{}")
    assert _run(script, "PostToolUse").returncode == 0
    assert record.read_text().splitlines() == ["hook", "PostToolUse"]
    record.unlink()
    mine.unlink()

    # a marker of another pid, and the parent is not claude: the claude may be above it
    (spool / "999999.waiting.question.k").write_text("{}")
    assert _run(script, "PostToolUseFailure").returncode == 0
    assert record.read_text().splitlines() == ["hook", "PostToolUseFailure"]
    record.unlink()

    # the same marker, but the parent IS a claude: the marker is another claude's
    claude = tmp_path / "claudebin" / "claude"
    claude.parent.mkdir()
    claude.symlink_to("/bin/sh")
    done = subprocess.run([str(claude), "-c", f'sh "{script}" PostToolUse; exit $?'],
                          input=b"{}", capture_output=True, timeout=10, check=False)
    assert done.returncode == 0 and not record.exists()


def test_fast_path_always_runs_the_hook_for_other_events(fast):
    script, _, record = fast
    assert _run(script, "SessionStart").returncode == 0
    assert record.read_text().splitlines() == ["hook", "SessionStart"]


def test_fast_path_keeps_the_entrypoint_for_the_hook(fast, tmp_path, monkeypatch):
    # the hook reads `runs_in` from the environment it inherits through the sh script
    script, _, record = fast
    seen = tmp_path / "seen.out"
    (tmp_path / "wm").write_text(
        f'#!/bin/sh\nprintf "%s" "$CLAUDE_CODE_ENTRYPOINT" > "{seen}"\n'
        f'printf "%s\\n" "$@" > "{record}"\n')
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "claude-desktop")
    assert _run(script, "SessionStart").returncode == 0
    assert seen.read_text() == "claude-desktop"
    assert record.read_text().splitlines() == ["hook", "SessionStart"]


def test_bridged_child_writes_nothing(fast, monkeypatch):
    # a bridge's child is a platform session: no event of it runs the hook, marker or not
    script, spool, record = fast
    (spool / f"{os.getpid()}.waiting.permission.k").write_text("{}")
    monkeypatch.setenv("WM_BRIDGED", "1")
    for event in ("SessionStart", "PermissionRequest", "PostToolUse", "PostToolUseFailure"):
        done = _run(script, event)
        assert done.returncode == 0 and done.stdout == b"" and done.stderr == b""
    assert _write_all(["sh", str(script), "SessionStart"]) == (0, False)
    assert not record.exists()


def test_fast_path_exits_zero_when_wm_is_missing(fast, tmp_path):
    script, spool, _ = fast
    (spool / f"{os.getpid()}.waiting.permission.k").write_text("{}")
    gone = tmp_path / "gone.sh"
    gone.write_text(script.read_text().replace(str(tmp_path / "wm"), str(tmp_path / "nope")))
    for event in ("SessionStart", "PostToolUse"):
        done = _run(gone, event)
        assert done.returncode == 0 and done.stdout == b"" and done.stderr == b""


def test_spool_placeholder_is_the_default(fast, tmp_path, monkeypatch):
    script, spool, record = fast
    baked = tmp_path / "baked.sh"
    baked.write_text(script.read_text().replace(str(tmp_path / "unused"), str(spool)))
    monkeypatch.delenv("WM_SPOOL")
    (spool / f"{os.getpid()}.waiting.notify.notify").write_text("{}")
    assert _run(baked, "PostToolUse").returncode == 0
    assert record.read_text().splitlines() == ["hook", "PostToolUse"]


def test_paths_with_shell_characters_are_quoted(tmp_path, monkeypatch):
    odd = tmp_path / 'a "b" $HOME `c` \\d} \'e\''
    odd.mkdir()
    record = tmp_path / "recorder.out"
    recorder = odd / "wm"
    recorder.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{record}"\n')
    recorder.chmod(0o755)
    spool = odd / "spool"
    spool.mkdir()
    script = tmp_path / "odd.sh"
    script.write_text(install.render_fast_hook(TEMPLATE.read_text(), str(recorder), str(spool)))
    monkeypatch.delenv("WM_SPOOL", raising=False)
    done = _run(script, "PostToolUse")
    assert done.returncode == 0 and done.stderr == b"" and not record.exists()
    (spool / f"{os.getpid()}.waiting.permission.k").write_text("{}")
    done = _run(script, "PostToolUse")
    assert done.returncode == 0 and done.stderr == b""
    assert record.read_text().splitlines() == ["hook", "PostToolUse"]


BIG = b'{"tool_response": "' + b"x" * (300 * 1024) + b'"}'


def _write_all(argv) -> tuple[int, bool]:
    """Write a 300 KB payload as claude does; return (exit status, writer saw EPIPE)."""
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    broken = False
    try:
        proc.stdin.write(BIG)
        proc.stdin.close()
    except BrokenPipeError:
        broken = True
    return proc.wait(timeout=10), broken


def test_every_early_exit_reads_a_large_payload_to_its_end(fast, tmp_path):
    script, spool, record = fast
    # no marker anywhere
    assert _write_all(["sh", str(script), "PostToolUse"]) == (0, False)
    # `wm` missing, for a tool event and for any other event
    gone = tmp_path / "gone.sh"
    gone.write_text(script.read_text().replace(str(tmp_path / "wm"), str(tmp_path / "nope")))
    for event in ("PostToolUse", "SessionStart"):
        assert _write_all(["sh", str(gone), event]) == (0, False)
    # a marker of another claude, and the parent is a claude
    (spool / "999999.waiting.question.k").write_text("{}")
    claude = tmp_path / "claudebin" / "claude"
    claude.parent.mkdir()
    claude.symlink_to("/bin/sh")
    argv = [str(claude), "-c", f'sh "{script}" PostToolUse; exit $?']
    assert _write_all(argv) == (0, False)
    assert not record.exists()
