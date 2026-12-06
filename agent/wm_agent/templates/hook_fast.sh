#!/bin/sh
# The hook command for every hooked event. PostToolUse and PostToolUseFailure fire
# on every tool call, and only matter while a waiting marker is open, so for those
# two the hook runs only when a marker may belong to this claude. Every other event
# goes straight to `wm hook`. The hook always runs through `exec`: its parent must
# stay the claude process. Exit 0 whenever `wm` is missing (mid-upgrade). Every early
# exit reads stdin to its end first: claude writes the whole payload, and a hook that
# leaves it unread breaks claude's pipe. `wm install` fills both placeholders already
# shell-quoted. A claude the bridge started (`WM_BRIDGED` set) is a platform session the
# agent reads from its protocol: no event of it runs the hook.
[ -z "${WM_BRIDGED:-}" ] || { cat >/dev/null; exit 0; }
wm=__WM__
[ -x "$wm" ] || { cat >/dev/null; exit 0; }
case "$1" in
    PostToolUse|PostToolUseFailure) ;;
    *) exec "$wm" hook "$@" ;;
esac
spool=${WM_SPOOL:-}
[ -n "$spool" ] || spool=__SPOOL__
for marker in "$spool"/*.waiting.*; do
    [ -e "$marker" ] || { cat >/dev/null; exit 0; }
    break
done
for marker in "$spool"/"$PPID".waiting.*; do
    [ -e "$marker" ] && exec "$wm" hook "$@"
    break
done
# A marker exists, but not for the parent: if the parent is a wrapper, the claude
# above it may own one.
case "$(ps -o comm= -p "$PPID")" in
    *claude) cat >/dev/null; exit 0 ;;
esac
exec "$wm" hook "$@"
