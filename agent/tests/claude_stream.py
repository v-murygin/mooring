"""Test support: a recorded transcript entry as `claude -p --output-format stream-json` writes the
same message on stdout. Only `user` and `assistant` messages go to stdout; the transcript-only
keys (`parentUuid`, `isSidechain`, `cwd`, `timestamp`, ...) are dropped, `toolUseResult` is named
`tool_use_result`, and a subagent's message names its call in `parent_tool_use_id`. A prompt is
echoed as `--replay-user-messages` writes it: with its uuid and `isReplay`."""

SESSION = "00000000-0000-0000-0000-000000000000"


def _is_prompt(message: dict) -> bool:
    content = message.get("content")
    if isinstance(content, str):
        return True
    return isinstance(content, list) and not any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content)


def as_stream(entry: dict, *, parent_tool_use_id: str | None = None,
              session_id: str = SESSION) -> dict | None:
    """The stream-json message for `entry`, or None for an entry Claude writes only to its
    transcript (metadata, attachments, system lines, Claude Code's own meta text)."""
    if entry.get("type") not in ("user", "assistant") or not isinstance(entry.get("message"), dict):
        return None
    if entry.get("isMeta") or entry.get("isCompactSummary"):
        return None
    out = {"type": entry["type"], "message": entry["message"],
           "parent_tool_use_id": parent_tool_use_id, "session_id": session_id}
    if isinstance(entry.get("uuid"), str):
        out["uuid"] = entry["uuid"]
    if "toolUseResult" in entry:
        out["tool_use_result"] = entry["toolUseResult"]
    if entry["type"] == "user" and _is_prompt(entry["message"]):
        out["isReplay"] = True
    return out
