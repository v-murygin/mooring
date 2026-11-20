"""Every entry module loads with a `sessions` that builds its route table at module top, as the
real one does: `ROUTES = [http.Route(...)]`, and that calls `commands` from its functions."""

import subprocess
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]

# Installed as `wm_core.sessions` in place of the file on disk, before anything is imported.
_STUB = '''
import re
from . import commands, http

ROUTES = [http.Route("GET", re.compile(r"/api/sessions"), "read", lambda ctx: (200, {}))]


def insert():
    return commands.insert


def reconcile(conn, machine_id, snapshot, boot_time, now):
    return None


def on_command_result(conn, command, now):
    return None


def on_command_expired(conn, command, now):
    return None


def on_command_timeout(conn, command, now):
    return None
'''

_PROBE = '''
import importlib.abc
import importlib.machinery
import sys

STUB = {stub!r}


class Loader(importlib.abc.Loader):
    def create_module(self, spec):
        return None

    def exec_module(self, module):
        exec(compile(STUB, "<sessions stub>", "exec"), module.__dict__)


class Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name == "wm_core.sessions":
            return importlib.machinery.ModuleSpec(name, Loader())
        return None


sys.meta_path.insert(0, Finder())
module = importlib.import_module({target!r})
import wm_core.api
import wm_core.sessions
assert wm_core.sessions.insert() is wm_core.commands.insert
assert any(r.pattern.pattern == "/api/sessions" for r in wm_core.api.ROUTES)
assert len([r for r in wm_core.api.ROUTES if r.pattern.pattern == "/api/machines"]) == 2
print("ok")
'''


@pytest.mark.parametrize("target", ["wm_core.main", "wm_core.api", "wm_core.http"])
def test_entry_modules_load_with_a_module_top_sessions_table(target):
    done = subprocess.run(
        [sys.executable, "-c", _PROBE.format(stub=_STUB, target=target)],
        cwd=CORE, capture_output=True, text=True, timeout=60, check=False,
    )
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr[-2000:]
