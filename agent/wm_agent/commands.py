"""The six commands core sends this agent: `start`, `stop`, `resume`,
`switch_account`, `list_dir` and `worktree_remove`. Each handler takes the command's args
and answers a `CommandResult`; the claim loop runs each one in its own thread.

A start or resume opens `cs-<id>` running the bridge, which runs what the command's agent
launches (`adapters.registry`: its argv, its environment and the names it removes from it), and
hands the session to the runtime, which writes the command's prompt or message as the agent's
first input. The pane names its agent, so the map an agent restart rebuilds keeps it. A start or
resume never writes `~/.claude.json` and never switches the Mac's active account. The result's
`data.account` is the chosen account, or null for one that follows the Mac's active account.

Only a resume takes `stop_external`; it first stops the hand-started claude
(`handoff.stop_external`). A stop with `handoff` stages the handoff record (`handoff.stage`). A
start or resume removes the session's handoff record once its pane is open; one that fails first
keeps it.
"""
import logging
import os
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import argv, bridge, carry, folders, forkcut, handoff, paths, procs, tmux, worktrees
from wm_agent.adapters import registry
from wm_agent.claude_paths import project_dir_for
from wm_agent.config import AgentConfig
from wm_agent.cswap import Cswap, CswapError
from wm_agent.runtime import Runtime
from wm_agent.session_map import Entry, SessionMap
from wm_agent.types import CommandResult

log = logging.getLogger("wm.commands")

STOP_POLL_SECONDS = 0.5
STOP_TERM_AFTER_SECONDS = 5.0
# After the bridge's own SIGKILL to its child at 15 s (`bridge.KILL_AFTER_SECONDS`).
STOP_KILL_AFTER_SECONDS = bridge.KILL_AFTER_SECONDS + 1.0
STOP_GIVE_UP_AFTER_SECONDS = STOP_KILL_AFTER_SECONDS + 2.0
# A start waits this long for the runtime to write its first lines to the new bridge.
FIRST_WRITE_SECONDS = 15.0
# A resume whose `stop_external` failed reads these.
STOP_EXTERNAL_FAILED = {"external_still_running": "the session in the terminal did not stop",
                        "dialog_open": "a dialog is open in the terminal"}


@dataclass(frozen=True)
class CommandContext:
    config: AgentConfig
    session_map: SessionMap
    cswap: Cswap
    spool_dir: Path
    runtime: Runtime
    catalog: argv.ModelCatalog
    # `registry.read_history` bound to the config, env and state folder: a carried
    # conversation's read (`carry`)
    read_history: Callable | None = None


def _done(detail: str | None = None, data: dict | None = None) -> CommandResult:
    return CommandResult("done", detail, data)


def _failed(detail: str, data: dict | None = None) -> CommandResult:
    return CommandResult("failed", detail, data)


def drop_attachments_folder(session_id: int) -> None:
    """The folder `attachments_folder` made for a launch that was refused: removed while it is
    empty, so a resume's earlier uploads stay."""
    try:
        paths.attachments_dir(session_id).rmdir()
    except OSError:
        pass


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

    def conversation_running(kind: registry.AgentKind, agent_session_id: str) -> bool:
        """A process of the agent outside Mooring runs it (`AgentKind.conversations`), or a live
        pane of this agent runs it (after `/clear` the map knows an id the argv does not)."""
        if kind.conversations is not None and kind.conversations.running(agent_session_id):
            return True
        panes = tmux.list_panes()
        for entry in ctx.session_map.entries():
            if entry.agent_session_id != agent_session_id:
                continue
            current = None if panes is None else _find(panes, entry.session_id)
            if panes is None or (current is not None and not current.dead):
                return True
        return False

    def opened(args: dict, pane_pid: int, origin: str, text: str | None,
               agent_session_id: str, account: int | None,
               tree: worktrees.WorktreeInfo | None = None, *, opening: dict) -> CommandResult:
        """Put the map entry first, then hand the session to the runtime with `text`, the
        first input, if any. The start fails, and its session goes, when the runtime cannot
        write `initialize` and the input to the bridge in time while the pane still lives:
        Mooring keeps that input nowhere else. A Claude that exited first, or a pane that went,
        is a start whose end the pane monitor reports with the pane's status and output."""
        session_id = args["session_id"]
        entry = Entry(session_id=session_id, generation=args["generation"], pane_pid=pane_pid,
                      origin=origin, started_at=datetime.now(UTC), prompted=bool(text),
                      identified=False, agent_session_id=agent_session_id, transcript_path=None,
                      agent=args["agent"])
        ctx.session_map.put(entry)
        if text and not tmux.mark_prompted(session_id, entry.generation):
            log.warning("session %s: the prompt flag was not set on the pane", session_id)
        written = ctx.runtime.attach(entry, mode=args["permission_mode"], model=args["model"],
                                     effort=args["effort"], prompt=text or None, fresh=True,
                                     opening=opening)
        outcome = written.wait(FIRST_WRITE_SECONDS)
        if outcome == "gone":
            log.info("session %s: claude exited before its first input", session_id)
        elif outcome is None and pane_lives(session_id):
            log.warning("session %s: the bridge did not take the first input; killing it",
                        session_id)
            if not tmux.kill_session(tmux.session_name(session_id)) and pane_lives(session_id):
                # a failed start would end a session whose pane still runs; it stays, and
                # the startup check and the pane monitor take it up
                log.warning("session %s: the kill failed; the pane is left to the monitor",
                            session_id)
                return _done(data=opened_data(pane_pid, account, tree))
            ctx.session_map.remove(session_id)
            if tree is not None:
                worktrees.discard(tree)
            return _failed("the session's bridge did not take its first input")
        return _done(data=opened_data(pane_pid, account, tree))

    def opened_data(pane_pid: int, account: int | None,
                    tree: worktrees.WorktreeInfo | None) -> dict:
        data: dict = {"pane_pid": pane_pid, "account": account}
        if tree is not None:
            data["cwd"] = str(tree.cwd)
            data["worktree"] = {"path": str(tree.path), "branch": tree.branch,
                                "repo": str(tree.repo), "base": tree.base}
        return data

    def pane_lives(session_id: int) -> bool:
        """Whether the pane runs; a tmux that cannot be read counts as running."""
        panes = tmux.list_panes()
        if panes is None:
            return True
        current = _find(panes, session_id)
        return current is not None and not current.dead

    def command(args: dict, dirs: tuple[Path, ...], *, resume_from: str | None = None,
                fork: bool = False) -> registry.Launch:
        """The agent's launch for the validated `args` (`AgentKind.launch` names the spec's
        keys). The effort only for a model with effort levels of its own."""
        effort = args["effort"] if ctx.catalog.efforts(args["agent"], args["model"]) else None
        spec = {"session_id": args["session_id"], "permission_mode": args["permission_mode"],
                "model": args["model"], "effort": effort,
                "agent_session_id": args["agent_session_id"], "account": args["account"],
                "resume_from": resume_from, "fork": fork, "add_dirs": dirs,
                "spool_dir": ctx.spool_dir, "cswap": ctx.cswap.binary}
        return registry.kind(args["agent"]).launch(spec, ctx.config)

    def start_command(args: dict, dirs: tuple[Path, ...]) -> registry.Launch:
        resume_from, fork_from = args.get("resume_from"), args.get("fork_from")
        if args.get("fork_at") is not None:
            # the cut copy is already the fork's own conversation, and a resume keeps its id
            return command(args, dirs, resume_from=args["agent_session_id"])
        if fork_from is not None:
            return command(args, dirs, resume_from=fork_from, fork=True)
        return command(args, dirs, resume_from=resume_from)

    def cut_fork(args: dict, source: str, run_cwd: Path) -> forkcut.Cut:
        """The source's transcript, cut after the chosen prompt's turn, as the fork's own
        conversation in the folder claude runs in (a new worktree's for a worktree fork), so
        its resume and the chat find it there. Only counts are logged."""
        try:
            copy = forkcut.cut(project_dir_for(str(args["cwd"])) / f"{source}.jsonl",
                               project_dir_for(str(run_cwd)), args["agent_session_id"],
                               args["fork_at"])
        except OSError as error:
            raise forkcut.CutRefused(
                f"fork copy: {error.strerror or type(error).__name__}") from None
        log.info("session %s: fork copy of %d lines, %d malformed left out",
                 args["session_id"], copy.lines, copy.malformed)
        return copy

    def start(args: dict) -> CommandResult:
        try:
            args = argv.validate(args, ctx.config, ctx.catalog)
        except argv.Refused as refused:
            return _failed(refused.reason)
        session_id, resume_from = args["session_id"], args.get("resume_from")
        origin = args.get("origin")
        if origin != "platform":
            return _failed(f"origin {origin!r} is not platform")
        try:
            bridge.check_socket_path(session_id)
        except argv.Refused as refused:
            return _failed(refused.reason)
        kind = registry.kind(args["agent"])
        with ctx.session_map.lock_for(session_id):
            if tmux.has_session(tmux.session_name(session_id)):
                return _failed("tmux session already exists")
            # The source of a resume or a fork is looked up in the folder core named, also
            # for a worktree start: claude, started in the new worktree, finds it there
            # through the repository's worktree list. An agent without conversation files
            # finds the source by its id itself.
            source = resume_from or args.get("fork_from")
            if source is not None:
                if kind.conversations is not None and \
                        not kind.conversations.exists(args["cwd"], source):
                    return _failed("conversation not found in this folder")
                # a fork copies the conversation and never writes the source's file
                if resume_from is not None and conversation_running(kind, resume_from):
                    return _failed("conversation is running")
            try:
                dirs = (attachments_folder(session_id),)
            except OSError as error:
                return _failed(f"attachments folder: {error.strerror or error}")
            if args.get("carry_from") is not None:
                args["prompt"] = carried_prompt(args, dirs[0])
            try:
                launch = start_command(args, dirs)
            except argv.Refused as refused:
                drop_attachments_folder(session_id)
                return _failed(refused.reason)
            account = args["account"]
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
                pane_pid = tmux.new_session(session_id, run_cwd, launch.argv, launch.env,
                                            args["generation"], launch.unset,
                                            agent=args["agent"])
            except tmux.TmuxRefused as refused:
                if tree is not None:
                    worktrees.discard(tree)
                if copy is not None:
                    copy.path.unlink(missing_ok=True)
                return _failed(str(refused))
            handoff.remove(session_id)  # the new run owns the conversation now
            fork_from = args.get("fork_from")
            opening = {"start": "fork" if fork_from else "resume" if resume_from else "new",
                       "source": fork_from or resume_from, "cwd": str(run_cwd)}
            return opened(args, pane_pid, origin, args.get("prompt"),
                          resume_from or args["agent_session_id"], account, tree,
                          opening=opening)

    def carried_prompt(args: dict, folder: Path) -> str:
        """The first prompt of a start that continues another agent's conversation, after its
        file is written (`carry`)."""
        source = args["carry_from"]
        label = registry.label(source["agent"])
        read = ctx.read_history
        path = None if read is None else carry.write(
            folder, label, lambda: read(source["agent"], source["account"],
                                        source["conversation"], 0, str(args["cwd"])))
        return carry.prompt(label, path, args.get("prompt"))

    def resume(args: dict) -> CommandResult:
        """A resume with `stop_external` reports `data.external_stopped` on every outcome: true
        once the hand-started claude is known gone (stopped here, or gone or reused before),
        also when the headless start fails after that; false when it was not stopped."""
        if args.get("stop_external") is None:
            return resume_session(args, {})
        state = {"external_stopped": False}
        result = resume_session(args, state)
        return CommandResult(result.status, result.detail,
                             {**(result.data or {}), "external_stopped": state["external_stopped"]})

    def resume_session(args: dict, state: dict) -> CommandResult:
        try:
            args = argv.validate(args, ctx.config, ctx.catalog, resume=True)
        except argv.Refused as refused:
            return _failed(refused.reason)
        session_id = args["session_id"]
        try:
            bridge.check_socket_path(session_id)
        except argv.Refused as refused:
            return _failed(refused.reason)
        with ctx.session_map.lock_for(session_id):
            panes = tmux.list_panes()
            if panes is None:
                return _failed("tmux cannot be read")
            current = _find(panes, session_id)
            if current is not None and not current.dead:
                return _failed("session is running")
            external = args.get("stop_external")
            if external is not None:
                try:
                    handoff.stop_external(external["agent_pid"], external["agent_pid_start"],
                                          kill=kill, sleep=sleep, monotonic=monotonic,
                                          spool_dir=ctx.spool_dir)
                except argv.Refused as refused:
                    return _failed(STOP_EXTERNAL_FAILED.get(refused.reason, refused.reason))
                state["external_stopped"] = True
            try:
                dirs = (attachments_folder(session_id),)
            except OSError as error:
                return _failed(f"attachments folder: {error.strerror or error}")
            account = args["account"]
            try:
                launch, text, opening = resume_command(args, dirs)
            except argv.Refused as refused:
                drop_attachments_folder(session_id)
                return _failed(refused.reason)
            try:
                if current is not None:
                    pane_pid = tmux.respawn(session_id, launch.argv, launch.env,
                                            args["generation"], args["cwd"], launch.unset,
                                            agent=args["agent"])
                else:
                    pane_pid = tmux.new_session(session_id, args["cwd"], launch.argv,
                                                launch.env, args["generation"], launch.unset,
                                                agent=args["agent"])
            except tmux.TmuxRefused as refused:
                if current is not None and not kill_a_half_respawn(session_id):
                    return _failed(f"{refused}; {tmux.session_name(session_id)} could not be "
                                   "killed and is left to the pane monitor")
                return _failed(str(refused))
            handoff.remove(session_id)  # the new run owns the conversation now
            previous = ctx.session_map.get(session_id)
            return opened(args, pane_pid, previous.origin if previous else "platform",
                          text, args["agent_session_id"], account, opening=opening)

    def resume_command(args: dict, dirs: tuple[Path, ...]
                       ) -> tuple[registry.Launch, str | None, dict]:
        """A resume of the session's conversation when there is one to resume: for an agent
        with conversation files, when its file exists (a conversation never written - a start
        that failed before claude ran, or a session stopped before its first input - has
        nothing to resume, and `claude --resume` would exit 1, so it starts fresh under the
        same id); for any other agent, when it named the session (`agent.identified`). Either
        way the text is the message, else the first prompt core sent (for a session whose start
        never got a result); the runtime writes it as the first input. The opening says the
        same to an agent that opens its conversation itself."""
        agent_session_id = args["agent_session_id"]
        text = args.get("message") or args.get("prompt")
        conversations = registry.kind(args["agent"]).conversations
        if agent_session_id is not None and (
                conversations is None or conversations.written(args["cwd"], agent_session_id)):
            return (command(args, dirs, resume_from=agent_session_id), text,
                    {"start": "resume", "source": agent_session_id, "cwd": str(args["cwd"])})
        return command(args, dirs), text, {"start": "new", "source": None,
                                           "cwd": str(args["cwd"])}

    def kill_a_half_respawn(session_id: int) -> bool:
        """A chained command failed after `respawn-pane` ran: claude runs under the
        old generation and no pid was printed. The session goes, so a refused
        resume never leaves a claude running. False when the kill failed and the
        pane still runs."""
        after = _find(tmux.list_panes() or (), session_id)
        if after is None or after.dead:
            return True
        log.warning("refused respawn left session %s running; killing it", session_id)
        return tmux.kill_session(tmux.session_name(session_id)) or not pane_lives(session_id)

    def signal_pid(pid: int, sig: int) -> None:
        try:
            kill(pid, sig)
        except ProcessLookupError:
            pass
        except OSError as error:
            log.warning("signal %s to pid failed: %s", sig, type(error).__name__)

    def agent_process(session_id: int, generation: int | None) -> int | None:
        """The bridge's child as the runtime last saw it, while that pid still runs the process
        that started then (a reused pid is never hit)."""
        entry = ctx.session_map.get(session_id)
        if entry is None or entry.generation != generation or entry.agent_pid is None \
                or entry.agent_start is None:
            return None
        if not procs.is_alive(entry.agent_pid, datetime.fromtimestamp(entry.agent_start, UTC)):
            return None
        return entry.agent_pid

    def stop(args: dict) -> CommandResult:
        """The runtime closes the agent's input, and the bridge sends its child's process group
        SIGTERM at 5 s and SIGKILL at 15 s. The last resort here: SIGTERM to the pane pid (the
        bridge) at 5 s, which the bridge passes to the group, then at 16 s, after the bridge's own
        SIGKILL had its chance, SIGKILL to the child's group (the child's pid and start time
        checked; the bridge starts the child as the group's leader, so a `claude` behind
        `cswap run` goes too) and then to the bridge, so no child that ignores SIGTERM outlives
        a killed bridge; give up at 18 s. The pane stays; once it is seen dead here it is marked
        stopped, and the monitor reports the end and then kills it. A stop that gives up marks
        nothing, so a later crash keeps its linger.

        A stop with `handoff` (Continue on the Mac) stages the handoff record once the pane is
        seen dead, before it is marked stopped; the pane monitor publishes it once core has the
        pane's `wm.ended`. With no pane left (its end reached core before the monitor reaped it)
        the record is written at once. A stop that gives up writes none."""
        session_id = args.get("session_id")
        if type(session_id) is not int or session_id < 0:
            return _failed("session_id is not a valid int")
        handover = None
        if args.get("handoff") is not None:
            try:
                handover = argv.validate_handoff(args["handoff"])
            except argv.Refused as refused:
                return _failed(refused.reason)

        def record(generation: int | None) -> None:
            """Staged for a dead pane's generation; written at once (None) for no pane."""
            if handover is None:
                return
            ids = (handover["agent"], handover["agent_session_id"], handover["cwd"],
                   handover["account"], datetime.now(UTC))
            try:
                if generation is None:
                    handoff.write(session_id, *ids)
                else:
                    handoff.stage(session_id, generation, *ids)
                    # a pane reaped since the list is one whose end core has acknowledged
                    after = tmux.list_panes()
                    if after is not None and _find(after, session_id) is None:
                        handoff.publish(session_id, generation)
            except OSError as error:
                log.warning("session %s: the handoff record was not written (%s)",
                            session_id, type(error).__name__)

        if not tmux.has_session(tmux.session_name(session_id)):
            record(None)
            return _done("not running")
        listed = tmux.list_panes()
        first = _find(listed or (), session_id)
        if first is None or first.dead:
            if listed is None:
                log.warning("session %s: tmux cannot be read; no handoff record", session_id)
            else:
                record(None if first is None else first.generation or 0)
            return _done("not running")
        pid, began = first.pane_pid, monotonic()
        ctx.runtime.stop(session_id)
        step, termed, killed = "close", False, False
        while True:
            panes = tmux.list_panes()
            if panes is not None:
                now = _find(panes, session_id)
                if now is None:
                    record(None)
                elif now.dead and now.pane_pid in (pid, None):
                    # staged before the mark, which lets the monitor reap the pane at the ack
                    record(first.generation or 0)
                    if first.generation is not None:
                        tmux.mark_stopped(session_id, first.generation)
                if now is None or now.dead or now.pane_pid != pid:
                    return _done(f"stopped after {step}")
            elapsed = monotonic() - began
            if elapsed >= STOP_GIVE_UP_AFTER_SECONDS:
                return _failed("still running")
            if elapsed >= STOP_KILL_AFTER_SECONDS and not killed:
                child = agent_process(session_id, first.generation)
                if child is not None:
                    signal_pid(-child, signal.SIGKILL)  # the child's process group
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
