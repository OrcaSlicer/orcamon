"""The guard: OrcaSlicer must not load a reporter's file that names a post-processing script.

A project, preset or G-code can carry post_process, a program OrcaSlicer runs on the next G-code
export, so a reporter's file could run anything on this machine just by being opened and sliced.
orcamon-fetch keeps the originals in inputs/.originals/ and puts copies without it in inputs/; the guard
refuses the originals:

  - the Claude Code PreToolUse hook (orcamon-guard) checks every orcaslicer MCP call,
  - orcamon-app checks `call` and `run-replay`,
  - verify checks Claude's replay before the bot runs it.

It checks files only. Claude has an open shell (a deliberate choice), so refusing tools Claude could
replace with a shell command (script_run, plugins, setting a script itself) would add nothing.
"""

import json
import os
import re
import sys

from . import hist, sanitize

PREFIX = "mcp__orcaslicer__"
LOADS = {"project_open": "path", "project_import": "paths", "preset_import": "path", "part_add": "path",
         "part_replace": "path"}
MAX_DEPTH = 4


def action_key(action_id):
    """The command an action_run id runs, as OrcaSlicer's command_action_key() reads it
    ("orca_command:<key>:orca", or a bare key); "" for any other action (plugin scripts, settings, pages)."""
    if ":" not in action_id:
        return action_id
    m = re.fullmatch(r"orca_command:(.+):orca", action_id)
    return m.group(1) if m else ""


def _expand(value, replay_dir, variables):
    """A replay step's arguments with ${replay_dir} and ${vars.NAME} filled in, as the engine will."""
    if isinstance(value, str):
        if replay_dir:
            value = value.replace("${replay_dir}", replay_dir)
        return re.sub(r"\$\{vars\.([A-Za-z0-9_]+)\}",
                      lambda m: str(variables.get(m.group(1), m.group(0))), value)
    if isinstance(value, list):
        return [_expand(v, replay_dir, variables) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v, replay_dir, variables) for k, v in value.items()}
    return value


def check_replay(replay, replay_dir=None, variables=None, depth=0):
    """Why a replay may not run (a step loads a file that sets a script), or None."""
    if not isinstance(replay, dict) or not isinstance(replay.get("steps"), list):
        return None  # not a replay: the engine refuses it
    v = {k: _expand(val, replay_dir, {}) for k, val in (replay.get("vars") or {}).items()} \
        if isinstance(replay.get("vars"), dict) else {}
    v.update(variables or {})
    for i, step in enumerate(replay["steps"]):
        if not isinstance(step, dict):
            continue
        reason = check_call(str(step.get("tool", "")), _expand(step.get("args") or {}, replay_dir, v),
                            replay_dir, depth + 1)
        if reason:
            return f"replay step {i}: {reason}"
    return None


def _load_replay(args, base):
    replay, rdir = args.get("replay"), base
    if isinstance(replay, str):
        try:
            replay = json.loads(replay)
        except ValueError:
            return None, rdir
    if replay is None and isinstance(args.get("path"), str):
        rdir = os.path.dirname(os.path.abspath(args["path"]))
        try:
            with open(args["path"], encoding="utf-8") as f:
                replay = json.load(f)
        except (OSError, ValueError):
            return None, rdir
    return replay, rdir


def check_call(tool, args, base=None, depth=0):
    """Why this orcaslicer call may not run, or None: it loads a file that sets a post-processing
    script, directly or through tool_call, action_run or a replay."""
    tool = str(tool).removeprefix(PREFIX)
    args = args if isinstance(args, dict) else {}
    if depth > MAX_DEPTH:
        return "calls nested too deep to check"
    if tool == "tool_call":
        return check_call(args.get("tool", ""), args.get("args"), base, depth + 1)
    if tool == "action_run":
        key = action_key(str(args.get("id", "")))
        return check_call(key, args.get("args"), base, depth + 1) if key else None
    if tool == "replay_run":
        replay, rdir = _load_replay(args, base)
        extra = args.get("vars") if isinstance(args.get("vars"), dict) else None
        return check_replay(replay, rdir, extra, depth)
    if tool in LOADS:
        paths = args.get(LOADS[tool])
        for path in [paths] if isinstance(paths, str) else paths if isinstance(paths, list) else []:
            if isinstance(path, str):
                full = path if os.path.isabs(path) or not base else os.path.join(base, path)
                if os.path.isdir(full):
                    return f"{tool}: {os.path.basename(full)} is a folder; pass a file inside it"
                reason = sanitize.file_has_script(full)
                if reason:
                    return (f"{tool}: {reason}; load its copy in inputs/ instead, which has post_process removed "
                            "(for a GitHub attachment you found yourself, orcamon-fetch --url <link> makes one)")
    return None


def refusal(reason):
    return (f"orcamon guard refused this call: {reason}. A reporter's post-processing script would run on the "
            "next G-code export.")


def note(tool, reason):
    """Record each refusal in the issue's history (during a run only)."""
    issue, run = os.environ.get("ORCAMON_ISSUE", ""), os.environ.get("ORCAMON_RUN_ID")
    if issue.isdigit() and run:
        try:
            hist.append(hist.path_for(issue), {"type": "guard", "tool": tool, "reason": reason}, run)
        except (OSError, ValueError):
            pass


def pretool_hook(stdin=None):
    """The Claude Code PreToolUse hook for orcaslicer tools. Exit 2 refuses the call; stderr goes to Claude."""
    try:
        data = json.load(stdin or sys.stdin)
    except ValueError:
        data = {}
    tool = str(data.get("tool_name", ""))
    if not tool.startswith(PREFIX):
        return 0
    args = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    reason = check_call(tool, args)
    if not reason:
        return 0
    note(tool.removeprefix(PREFIX), reason)
    print(refusal(reason), file=sys.stderr)
    return 2
