"""The six commands core sends this agent: `start`, `stop`, `resume`,
`switch_account`, `list_dir` and `worktree_remove`. Each handler takes the command's args
and answers a `CommandResult`; the claim loop runs each one in its own thread.

A start or resume never writes `~/.claude.json` and never accepts folder trust: a
trust dialog is answered by the owner, after the startup notice.
"""
import logging
import os
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psutil

from wm_agent import argv, folders, forkcut, pane, paths, procs, tmux, worktrees
from wm_agent.claude_paths import project_dir_for, transcript_for
from wm_agent.config import AgentConfig
from wm_agent.cswap import Cswap, CswapError
from wm_agent.install import launchd_path_env
from wm_agent.session_map import Entry, SessionMap
from wm_agent.types import CommandResult

log = logging.getLogger("wm.commands")

STOP_INTERRUPT_GAP_SECONDS = 0.5
STOP_POLL_SECONDS = 0.5
STOP_TERM_AFTER_SECONDS = 5.0
STOP_KILL_AFTER_SECONDS = 15.0
STOP_GIVE_UP_AFTER_SECONDS = 17.0


@dataclass(frozen=True)
class CommandContext:
    config: AgentConfig
    session_map: SessionMap
    cswap: Cswap
    spool_dir: Path


def _done(detail: str | None = None, data: dict | None = None) -> CommandResult:
    return CommandResult("done", detail, data)


def _failed(detail: str, data: dict | None = None) -> CommandResult:
    return CommandResult("failed", detail, data)


def attachments_folder(session_id: int) -> Path:
    """`paths.attachments_dir`, made 0700 (and its parent) before claude starts, so the
    folder its `--settings` grant names exists. A link there is refused: uploads must not
    land through one."""
    folder = paths.attachments_dir(session_id)
    for path in (folder.parent, folder):
        if path.is_symlink():
            raise OSError("attachments folder is a link")
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)
    return folder


def _find(panes, session_id: int):
    return next((p for p in panes if p.session_id == session_id), None)


def make_handlers(ctx: CommandContext, *, sleep: Callable[[float], None] = time.sleep,
                  monotonic: Callable[[], float] = time.monotonic,
                  kill: Callable[[int, int], None] = os.kill
                  ) -> dict[str, Callable[[dict], CommandResult]]:

    def switch_first(args: dict) -> str | None:
        """`cswap switch <switch_to>` unless that account is already active; the
        failure detail, or None."""
        target = args.get("switch_to")
        if target is None:
            return None
        try:
            if target != ctx.cswap.list().active:
                ctx.cswap.switch(target)
        except CswapError as error:
            return f"account switch failed: {error}"
        return None

    def env(session_id: int) -> dict[str, str]:
        """The launch spec's environment. The todo tools are off on the 5.x models unless
        `CLAUDE_CODE_ENABLE_TODO_TOOLS=1`; the panel's todo bar reads them."""
        return {"WM_SESSION_ID": str(session_id), "WM_SPOOL": str(ctx.spool_dir),
                "PATH": launchd_path_env(), "CLAUDE_CODE_ENABLE_TODO_TOOLS": "1"}

    def conversation_running(claude_session_id: str) -> bool:
        """A live `claude` has the id in its argv, or a live pane of this agent runs it
        (after `/clear` the map knows an id the argv does not)."""
        for proc in psutil.process_iter():
            try:
                if procs.is_claude(proc) and claude_session_id in proc.cmdline():
                    return True
            except (psutil.Error, OSError):
                continue
        panes = tmux.list_panes()
        for entry in ctx.session_map.entries():
            if entry.claude_session_id != claude_session_id:
                continue
            current = None if panes is None else _find(panes, entry.session_id)
            if panes is None or (current is not None and not current.dead):
                return True
        return False

    def opened(args: dict, pane_pid: int, origin: str, prompted: bool,
               claude_session_id: str, tree: worktrees.WorktreeInfo | None = None
               ) -> CommandResult:
        """Put the map entry first: claude already runs, and its first hook must find
        its pane pid there, not fall through to an external registration."""
        session_id = args["session_id"]
        ctx.session_map.put(Entry(session_id=session_id, generation=args["generation"],
                                  pane_pid=pane_pid, origin=origin,
                                  started_at=datetime.now(UTC), prompted=prompted,
                                  saw_hook=False, claude_session_id=claude_session_id,
                                  transcript_path=None))
        if not pane.start_capture(tmux.session_name(session_id), pane.log_path(session_id)):
            log.warning("pane capture did not start for session %s", session_id)
        data: dict = {"pane_pid": pane_pid}
        if tree is not None:
            data["cwd"] = str(tree.cwd)
            data["worktree"] = {"path": str(tree.path), "branch": tree.branch,
                                "repo": str(tree.repo), "base": tree.base}
        return _done(data=data)

    def options(args: dict) -> dict:
        return {"model": args["model"], "effort": args["effort"],
                "permission_mode": args["permission_mode"]}

    def start_command(args: dict, dirs: list[str]) -> list[str]:
        resume_from, fork_from = args.get("resume_from"), args.get("fork_from")
        if args.get("origin") == "local":
            return argv.local_argv(args.get("extra_args") or [], dirs)
        if args.get("fork_at") is not None:
            # the cut copy is already the fork's own conversation, and a resume keeps its id
            return argv.resume_argv(message=args.get("prompt"),
                                    claude_session_id=args["claude_session_id"],
                                    title=args.get("title"), add_dirs=dirs, **options(args))
        if fork_from is not None:
            return argv.fork_argv(prompt=args.get("prompt"), source_id=fork_from,
                                  claude_session_id=args["claude_session_id"],
                                  title=args.get("title"), add_dirs=dirs, **options(args))
        if resume_from is not None:
            return argv.resume_argv(message=args.get("prompt"), claude_session_id=resume_from,
                                    title=args.get("title"), add_dirs=dirs, **options(args))
        return argv.start_argv(prompt=args.get("prompt"), title=args.get("title"),
                               claude_session_id=args["claude_session_id"], add_dirs=dirs,
                               **options(args))

    def cut_fork(args: dict, source: str, run_cwd: Path) -> forkcut.Cut:
        """The source's transcript, cut after the chosen prompt's turn, as the fork's own
        conversation in the folder claude runs in (a new worktree's for a worktree fork), so
        its resume and the chat find it there. Only counts are logged."""
        try:
            copy = forkcut.cut(project_dir_for(str(args["cwd"])) / f"{source}.jsonl",
                               project_dir_for(str(run_cwd)), args["claude_session_id"],
                               args["fork_at"])
        except OSError as error:
            raise forkcut.CutRefused(
                f"fork copy: {error.strerror or type(error).__name__}") from None
        log.info("session %s: fork copy of %d lines, %d malformed left out",
                 args["session_id"], copy.lines, copy.malformed)
        return copy

    def start(args: dict) -> CommandResult:
        try:
            args = argv.validate(args, ctx.config)
        except argv.Refused as refused:
            return _failed(refused.reason)
        session_id, resume_from = args["session_id"], args.get("resume_from")
        origin = args.get("origin") or "platform"
        with ctx.session_map.lock_for(session_id):
            if tmux.has_session(tmux.session_name(session_id)):
                return _failed("tmux session already exists")
            # The source of a resume or a fork is looked up in the folder core named, also
            # for a worktree start: claude, started in the new worktree, finds it there
            # through the repository's worktree list.
            source = resume_from or args.get("fork_from")
            if source is not None:
                if not (project_dir_for(str(args["cwd"])) / f"{source}.jsonl").exists():
                    return _failed("conversation not found in this folder")
                # a fork copies the conversation and never writes the source's file
                if resume_from is not None and conversation_running(resume_from):
                    return _failed("conversation is running")
            try:
                dirs = [str(attachments_folder(session_id))]
            except OSError as error:
                return _failed(f"attachments folder: {error.strerror or error}")
            failure = switch_first(args)
            if failure is not None:
                return _failed(failure)
            tree = None
            if args.get("worktree"):
                try:
                    tree = worktrees.create(args["cwd"], session_id)
                except worktrees.WorktreeRefused as refused:
                    return _failed(refused.reason)
            run_cwd = tree.cwd if tree else args["cwd"]
            copy = None
            if args.get("fork_at") is not None:
                try:
                    copy = cut_fork(args, source, run_cwd)
                except forkcut.CutRefused as refused:
                    if tree is not None:
                        worktrees.discard(tree)
                    return _failed(refused.reason)
            try:
                pane_pid = tmux.new_session(session_id, run_cwd, start_command(args, dirs),
                                            env(session_id), args["generation"])
            except tmux.TmuxRefused as refused:
                if tree is not None:
                    worktrees.discard(tree)
                if copy is not None:
                    copy.path.unlink(missing_ok=True)
                return _failed(str(refused))
            return opened(args, pane_pid, origin, bool(args.get("prompt")),
                          resume_from or args["claude_session_id"], tree)

    def resume(args: dict) -> CommandResult:
        try:
            args = argv.validate(args, ctx.config)
        except argv.Refused as refused:
            return _failed(refused.reason)
        session_id = args["session_id"]
        with ctx.session_map.lock_for(session_id):
            panes = tmux.list_panes()
            if panes is None:
                return _failed("tmux cannot be read")
            current = _find(panes, session_id)
            if current is not None and not current.dead:
                return _failed("session is running")
            try:
                dirs = [str(attachments_folder(session_id))]
            except OSError as error:
                return _failed(f"attachments folder: {error.strerror or error}")
            failure = switch_first(args)
            if failure is not None:
                return _failed(failure)
            command, prompted = resume_command(args, dirs)
            try:
                if current is not None:
                    pane_pid = tmux.respawn(session_id, command, env(session_id),
                                            args["generation"], args["cwd"])
                else:
                    pane_pid = tmux.new_session(session_id, args["cwd"], command,
                                                env(session_id), args["generation"])
            except tmux.TmuxRefused as refused:
                if current is not None:
                    kill_a_half_respawn(session_id)
                return _failed(str(refused))
            previous = ctx.session_map.get(session_id)
            return opened(args, pane_pid, previous.origin if previous else "platform",
                          prompted, args["claude_session_id"])

    def resume_command(args: dict, dirs: list[str]) -> tuple[list[str], bool]:
        """`--resume` when the conversation's transcript exists. A conversation never
        written - a start that failed before claude ran, or a session stopped before its
        first input - has nothing to resume (`claude --resume` would exit 1), so it starts
        fresh under the same id with the message, else the first prompt core sent."""
        claude_session_id = args["claude_session_id"]
        if transcript_for(str(args["cwd"]), claude_session_id).exists():
            message = args.get("message")
            return argv.resume_argv(message=message, claude_session_id=claude_session_id,
                                    title=args.get("title"), add_dirs=dirs,
                                    **options(args)), bool(message)
        text = args.get("message") or args.get("prompt")
        return argv.start_argv(prompt=text, title=args.get("title"),
                               claude_session_id=claude_session_id, add_dirs=dirs,
                               **options(args)), bool(text)

    def kill_a_half_respawn(session_id: int) -> None:
        """A chained command failed after `respawn-pane` ran: claude runs under the
        old generation and no pid was printed. The session goes, so a refused
        resume never leaves a claude running."""
        after = _find(tmux.list_panes() or (), session_id)
        if after is not None and not after.dead:
            log.warning("refused respawn left session %s running; killing it", session_id)
            tmux.kill_session(tmux.session_name(session_id))

    def signal_pid(pid: int, sig: int) -> None:
        try:
            kill(pid, sig)
        except ProcessLookupError:
            pass
        except OSError as error:
            log.warning("signal %s to pane pid failed: %s", sig, type(error).__name__)

    def stop(args: dict) -> CommandResult:
        """Ctrl-C twice, SIGTERM to the pane pid at 5 s, SIGKILL at 15 s, give up at
        17 s. The pane stays; once it is seen dead here it is marked stopped, and the monitor
        reports the end and then kills it. A stop that gives up marks nothing, so a later
        crash keeps its linger."""
        session_id = args.get("session_id")
        if type(session_id) is not int or session_id < 0:
            return _failed("session_id is not a valid int")
        if not tmux.has_session(tmux.session_name(session_id)):
            return _done("not running")
        first = _find(tmux.list_panes() or (), session_id)
        if first is None or first.dead:
            return _done("not running")
        pid, began = first.pane_pid, monotonic()
        tmux.interrupt(session_id)
        sleep(STOP_INTERRUPT_GAP_SECONDS)
        tmux.interrupt(session_id)
        step, termed, killed = "interrupt", False, False
        while True:
            panes = tmux.list_panes()
            if panes is not None:
                now = _find(panes, session_id)
                if now is not None and now.dead and now.pane_pid in (pid, None) \
                        and first.generation is not None:
                    tmux.mark_stopped(session_id, first.generation)
                if now is None or now.dead or now.pane_pid != pid:
                    return _done(f"stopped after {step}")
            elapsed = monotonic() - began
            if elapsed >= STOP_GIVE_UP_AFTER_SECONDS:
                return _failed("still running")
            if elapsed >= STOP_KILL_AFTER_SECONDS and not killed:
                signal_pid(pid, signal.SIGKILL)
                step, killed = "SIGKILL", True
            elif elapsed >= STOP_TERM_AFTER_SECONDS and not termed:
                signal_pid(pid, signal.SIGTERM)
                step, termed = "SIGTERM", True
            sleep(STOP_POLL_SECONDS)

    def switch_account(args: dict) -> CommandResult:
        account = args.get("account")
        if type(account) is not int:
            return _failed("account is not a valid int")
        try:
            ctx.cswap.switch(account)
        except CswapError as error:
            return _failed(str(error))
        return _done()

    def list_dir(args: dict) -> CommandResult:
        try:
            entries = folders.list_dir(args.get("path"), ctx.config.roots)
        except argv.Refused as refused:
            return _failed(refused.reason)
        return _done(data={"entries": entries})

    def worktree_remove(args: dict) -> CommandResult:
        """The worktree of an ended session goes; its branch stays. `auto` (queued by core's
        cleanup) removes it only when it is clean and its branch has no
        commit beyond `base`, and answers `has_changes` when that is why it refused. The
        owner's removal deletes ignored files as git does, and its detail names those no
        tool makes again."""
        session_id = args.get("session_id")
        if type(session_id) is not int or session_id < 0:
            return _failed("session_id is not a valid int")
        try:
            repo = argv.resolve_cwd(args.get("repo"), ctx.config.roots)
        except argv.Refused as refused:
            return _failed(f"repo {refused.reason}")
        path = args.get("path")
        if not isinstance(path, str) or Path(path) != worktrees.path_for(repo, session_id):
            return _failed("path is not this session's worktree")
        with ctx.session_map.lock_for(session_id):
            panes = tmux.list_panes()
            if panes is None:
                return _failed("tmux cannot be read")
            current = _find(panes, session_id)
            if current is not None and not current.dead:
                return _failed("session is running")
            lost: list[str] = []
            try:
                if args.get("auto") is True:
                    if args.get("branch") != worktrees.branch_for(session_id):
                        return _failed("branch is not this session's")
                    if os.path.lexists(path):
                        worktrees.check_unchanged(Path(path), args["branch"], args.get("base"))
                elif os.path.isdir(path):
                    lost = worktrees.ignored_work(Path(path))
                worktrees.remove(repo, Path(path), session_id)
            except worktrees.WorktreeRefused as refused:
                also = f"; it would also delete ignored files: {worktrees.name_list(lost)}"
                return _failed(refused.reason + (also if lost else ""),
                               {"has_changes": True} if refused.has_changes else None)
        return _done(f"removed; deleted ignored files: {worktrees.name_list(lost)}"
                     if lost else "removed")

    def logged(name: str, handler: Callable[[dict], CommandResult]):
        def run(args: dict) -> CommandResult:
            result = handler(args)
            log.info("%s session=%s -> %s", name, args.get("session_id"), result.status)
            return result
        return run

    handlers = {"start": start, "stop": stop, "resume": resume,
                "switch_account": switch_account, "list_dir": list_dir,
                "worktree_remove": worktree_remove}
    return {name: logged(name, handler) for name, handler in handlers.items()}
