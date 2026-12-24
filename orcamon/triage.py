"""triage: Claude works on the issue. The work job's second step: the Claude token is here, and no
GitHub token is.

1. run_start; then Claude, in the issue's folder, in the issue's own session: every run resumes the one
   before, so Claude remembers what it tried and saw. "start over" in a request, or a session that is
   gone or can't be resumed, begins a new one.
2. Everything Claude started is ended. The step's own GITHUB_ENV, GITHUB_PATH, GITHUB_OUTPUT and
   GITHUB_STATE files are emptied: the runner reads them after the step, so whatever Claude wrote
   there (BASH_ENV for the next step, say) would otherwise reach publish, which holds a token.
3. A reproduced bug's replay is checked and filmed in a fresh app (verify.py).
4. What the run produced goes to evidence/; run_end records the session, the run time, the cost, the
   tokens used and the subscription's limit. Those and the model go to the log in one line.
"""

import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid

from . import app, builds, common, conversation, gate, hist, procs, tools, verify

FALLBACK_MODEL = "claude-opus-5-6"  # when ORCAMON_MODEL names none, or one Claude does nothing with
NO_START_S = 120  # a run that ends sooner, having written nothing, never got to work
START_OVER = re.compile(r"\b(?:start (?:over|afresh|from scratch)|new session|fresh session)\b", re.I)
RESUME_FAILED = re.compile(r"no conversation found|session[^\n]{0,40}not found|could not (?:find|resume)[^\n]{0,40}session", re.I)
AUTH_FAILURE = re.compile(r"authentication_error|authentication_failed|invalid (?:x-)?api.?key|invalid bearer token"
                          r"|oauth token (?:has )?(?:expired|been revoked)|please run /login"
                          r"|token (?:is )?(?:expired|invalid|revoked)|not logged in", re.I)
SCRATCH = {"stream.jsonl", "claude.stderr", "comment.md"}  # the run's working files, not evidence


def model():
    """(the model of the run, its effort level), as ORCAMON_MODEL and ORCAMON_EFFORT set them: the repository's
    variables of those names. Unset, empty or not usable, they fall back to FALLBACK_MODEL and
    common.FALLBACK_EFFORT."""
    return common.model("ORCAMON_MODEL", FALLBACK_MODEL), common.effort("ORCAMON_EFFORT")


# ---- the session ---------------------------------------------------------------------------------

def choose_session(idir, triggers):
    """(session id, resume?, why a new one) for this run."""
    current = conversation.read_session_id(idir)
    if any(START_OVER.search(t.get("instructions") or "") for t in triggers):
        return str(uuid.uuid4()), False, "a maintainer asked to start over"
    if not current:
        return str(uuid.uuid4()), False, "no session yet"
    if not conversation.session_file(idir, current):
        return str(uuid.uuid4()), False, "the last session's file is gone"
    return current, True, None


# ---- Claude --------------------------------------------------------------------------------------

def claude_env(issue, run, rdir, build):
    # Never CLAUDE_CODE_SUBPROCESS_ENV_SCRUB: it turns Claude Code's command sandbox on whatever the
    # settings say, and OrcaSlicer's headless screen and Chrome can't start in that sandbox.
    read_token = os.environ.get("ORCAMON_READ_TOKEN")
    env = common.without(os.environ, common.GITHUB_SECRETS + common.STEP_FILES + ("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB",))
    if app.display_args():
        for var in ("DISPLAY", "WAYLAND_DISPLAY"):
            env.pop(var, None)  # the app runs on a private headless screen, never on a desktop
    # Temporary files stay in the run's folder, which the runner empties after the job. Short, because
    # programs put sockets in it (a socket's path may not exceed about 100 characters).
    tmp = os.path.join(common.home(), "tmp")
    os.makedirs(tmp, exist_ok=True)
    env.update(TMPDIR=tmp, TEMP=tmp, TMP=tmp)
    # GitHub, for Claude: the App's read-only token when there is one, which gh and `gh api` use, and a gh
    # configuration of its own, so gh never finds a login saved under the runner's account.
    gh_config = os.path.join(common.home(), "gh")
    os.makedirs(gh_config, exist_ok=True)
    env["GH_CONFIG_DIR"] = gh_config
    if read_token:
        env["GH_TOKEN"] = read_token
    gh_dirs = [os.path.dirname(os.environ["ORCAMON_GH"])] if os.environ.get("ORCAMON_GH") else []
    env.update(ORCAMON_ISSUE=str(issue), ORCAMON_RUN_ID=str(run), ORCAMON_RUN_DIR=rdir, ORCAMON_MARK=str(run),
               ORCAMON_BUILD=build.name, ORCAMON_HOME=common.home(), CLAUDE_CONFIG_DIR=common.claude_dir(),
               ORCA_MCP_SESSION=os.path.join(rdir, "orca", "session.json"), ORCAMON_OS=common.this_os(),
               ORCAMON_PYTHON=tools.python(),
               PYTHONUTF8="1",  # Claude's own scripts read and write UTF-8 too
               PATH=os.pathsep.join([common.bin_dir()] + gh_dirs + [env.get("PATH", "")]))
    # Claude Code runs commands in the account's own shell. One shell on every runner, bash as on Windows, so
    # a command that works on one works on all: zsh refuses `gh api …?ref=x` without quotes, for one.
    bash = shutil.which("bash") if common.this_os() != "Windows" else None
    if bash:
        env["CLAUDE_CODE_SHELL"] = bash
    return env


def mcp_config(rdir, build):
    """The orcaslicer MCP server: the build's stdio bridge on this run's datadir. It answers tools/list
    before the app runs, and finds the app on that datadir at every connect, so relaunches just work."""
    path = os.path.join(rdir, "orca", "mcp.json")
    common.write_json(path, {"mcpServers": {"orcaslicer": {
        "type": "stdio", "command": build.bin,
        "args": ["--mcp-stdio", "--datadir", os.path.join(rdir, "orca", "datadir")],
        "env": {k: "" for k in common.CLAUDE_SECRETS + ("GH_TOKEN",)}}}})  # the bridge is the app: no credentials
    return path


def run_claude(claude, issue, run, idir, rdir, build, session_id, resume, name, effort):
    os.makedirs(os.path.join(rdir, "orca", "datadir"), exist_ok=True)
    cmd = [claude, "-p", f"/orcamon {issue} .work/{run}",
           *(["--resume", session_id] if resume else ["--session-id", session_id]),
           "--output-format", "stream-json", "--verbose",
           "--mcp-config", mcp_config(rdir, build), "--strict-mcp-config", "--model", name, "--effort", effort]
    if os.environ.get("ORCAMON_MAX_BUDGET_USD"):
        cmd += ["--max-budget-usd", os.environ["ORCAMON_MAX_BUDGET_USD"]]
    timeout = common.env_int("ORCAMON_CLAUDE_TIMEOUT_S", 2400)
    with open(os.path.join(rdir, "stream.jsonl"), "ab") as out, open(os.path.join(rdir, "claude.stderr"), "ab") as err:
        proc = subprocess.Popen(cmd, cwd=idir, env=claude_env(issue, run, rdir, build), stdout=out, stderr=err,
                                stdin=subprocess.DEVNULL, **procs.group_kwargs())
        try:
            return proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            common.log(f"Claude ran past {timeout} s; stopping it")
            procs.kill_tree(proc)
            return proc.returncode if proc.returncode is not None else -1
        finally:
            procs.kill_tree(proc, grace=5)  # whatever it left in its group


def _tail(rdir):
    return common.tail(os.path.join(rdir, "claude.stderr")) + common.tail(os.path.join(rdir, "stream.jsonl"))


def auth_failed(rdir):
    return AUTH_FAILURE.search(_tail(rdir)) is not None


def resume_failed(rdir):
    return RESUME_FAILED.search(_tail(rdir)) is not None


def never_started(hpath, run, rdir, seconds):
    """Whether Claude ended within NO_START_S without a record and without having written anything. A model that
    doesn't exist ends a run like that, and so does a token that is refused."""
    _, result, _ = read_stream(rdir)
    wrote = ((result or {}).get("usage") or {}).get("output_tokens")
    return seconds < NO_START_S and not wrote and not hist.last(hist.read(hpath), "claude", run)


def read_stream(rdir):
    """(session id, result message, latest rate-limit info) from Claude Code's stream-json output."""
    sid, result, limit = None, None, None
    try:
        with open(os.path.join(rdir, "stream.jsonl"), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                sid = msg.get("session_id") or sid
                if msg.get("type") == "result":
                    result = msg
                elif msg.get("type") == "rate_limit_event" and isinstance(msg.get("rate_limit_info"), dict):
                    limit = msg["rate_limit_info"]
    except OSError:
        pass
    return sid, result, limit


def usage_of(result, limit):
    """The run's tokens, the session's cost so far and the subscription's limit, for run_end and the log line."""
    u = (result or {}).get("usage") or {}
    out = {"input_tokens": (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
           + (u.get("cache_read_input_tokens") or 0),
           "cached_tokens": u.get("cache_read_input_tokens") or 0, "output_tokens": u.get("output_tokens") or 0,
           "cost_usd": (result or {}).get("total_cost_usd"), "turns": (result or {}).get("num_turns")}
    if limit:
        out["limit"] = {k: limit.get(k) for k in ("status", "rateLimitType", "utilization", "resetsAt",
                                                  "isUsingOverage") if limit.get(k) is not None}
    return out


def own_cost(total, session, records):
    """What the run cost by itself, from the total Claude Code reports. That total covers the whole session,
    so for a resumed session (its id; None for a new one) what it came to before is taken off."""
    if total is None or not session:
        return total
    before = max(((r.get("usage") or {}).get("cost_usd") or 0 for r in records
                  if r.get("type") == "run_end" and r.get("session_id") == session), default=0)
    # A total below the earlier one didn't carry the earlier runs over, so it is this run's alone.
    return total - before if total >= before else total


def _count(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


def usage_line(start, end):
    """What a run used, from its run_start and run_end: <model>, <effort> effort, 3 min; estimated cost
    $1.28; tokens 1.2M in (1.1M cached), 35k out; limit five_hour: allowed, 42% used, resets 18:00 UTC.
    The run's end names the model and effort when they aren't the ones it started with."""
    usage, seconds = end.get("usage") or {}, end.get("duration_s") or 0
    cost = usage.get("run_cost_usd")
    line = (f"{end.get('model') or start.get('model')}, {end.get('effort') or start.get('effort')} effort, "
            f"{f'{seconds / 60:.0f} min' if seconds >= 60 else f'{seconds} s'}; "
            f"estimated cost {'unknown' if cost is None else f'${cost:.2f}'}; "
            f"tokens {_count(usage.get('input_tokens', 0))} in ({_count(usage.get('cached_tokens', 0))} cached), "
            f"{_count(usage.get('output_tokens', 0))} out")
    lim = usage.get("limit")
    if lim:
        parts = [str(lim.get("status", "?"))]
        if isinstance(lim.get("utilization"), (int, float)):
            u = lim["utilization"]
            parts.append(f"{u * 100 if u <= 1 else u:.0f}% used")
        if lim.get("resetsAt"):
            try:
                t = lim["resetsAt"]
                when = (dt.datetime.fromtimestamp(float(t), tz=dt.timezone.utc) if isinstance(t, (int, float))
                        or str(t).replace(".", "", 1).isdigit() else common.parse_iso(str(t)))
                parts.append(f"resets {when.astimezone(dt.timezone.utc):%Y-%m-%d %H:%M} UTC")
            except (ValueError, OverflowError, OSError):
                pass
        if lim.get("isUsingOverage"):
            parts.append("using overage")
        line += f"; limit {lim.get('rateLimitType') or 'window'}: " + ", ".join(parts)
    else:
        line += "; no limit reported"
    return line


# ---- after Claude --------------------------------------------------------------------------------

def clear_step_files():
    """Empty the step's command files, so nothing Claude wrote there reaches later steps."""
    for var in common.STEP_FILES:
        p = os.environ.get(var)
        if p and os.path.isfile(p):
            open(p, "wb").close()


def stop_apps(rdir):
    """Stop the apps of this run the polite way first: orca_mcp.py stop also ends their private display."""
    for name in ("session.json", "verify-session.json"):
        session = os.path.join(rdir, "orca", name)
        if os.path.exists(session):
            try:
                app.harness(["stop"], app.app_env(session), timeout=90, capture_output=True)
            except (OSError, subprocess.TimeoutExpired):
                pass


def keep_evidence(rdir, edir, run, keep_output=False):
    """Move what's worth posting from the run's scratch folder into evidence/, as <run>-<name>: the files
    Claude left at the top of its folder (replay.json, screenshots, …), the bot's recording, OrcaSlicer's
    log; Claude's raw output only when it never wrote its record. Returns the names kept."""
    kept = []
    if not os.path.isdir(rdir):
        return kept
    os.makedirs(edir, exist_ok=True)

    def put(src, name):
        dest = os.path.join(edir, f"{run}-{name}")
        shutil.move(src, dest)
        kept.append(os.path.basename(dest))

    for name in sorted(os.listdir(rdir)):
        src = os.path.join(rdir, name)
        if not os.path.isfile(src) or name.startswith("."):
            continue
        if name in SCRATCH:
            if keep_output and name != "comment.md" and os.path.getsize(src) > 0:
                put(src, name)
            continue
        put(src, name)
    for datadir, label in (("datadir", "app.log"), ("verify-datadir", "verify-app.log")):
        logs = sorted(glob.glob(os.path.join(rdir, "orca", datadir, "log", "*")))
        if logs:
            dest = os.path.join(edir, f"{run}-{label}")
            with open(dest, "wb") as out:
                for log in logs:
                    with open(log, "rb") as f:
                        shutil.copyfileobj(f, out)
            kept.append(os.path.basename(dest))
    return kept


# ---- the step ------------------------------------------------------------------------------------

def main(argv=None):
    number, run = common.issue_number(), common.current_run()
    if any(os.environ.get(v) for v in ("GH_TOKEN", "GITHUB_TOKEN")):
        common.die("triage must not see a GitHub token: Claude reads untrusted issue text")
    claude = os.environ.get("ORCAMON_CLAUDE_BIN") or os.environ.get("ORCAMON_CLAUDE")
    if not claude:
        claude = tools.claude()
    build = builds.get(os.environ.get("ORCAMON_BUILD"))
    idir, rdir, edir = common.issue_dir(number), common.run_dir(number, run), common.evidence_dir(number)
    shutil.rmtree(rdir, ignore_errors=True)
    os.makedirs(rdir)
    hpath = hist.path_for(number)
    name, effort = model()
    hist.append(hpath, {"type": "run_start", "build": build.name, "os": common.this_os(), "arch": common.this_arch(),
                        "runner_oses": gate.available_oses(), "model": name, "effort": effort}, run)
    started, end, record = time.time(), {"status": "error"}, None
    try:
        triggers = [r for r in hist.read(hpath) if r.get("type") == "trigger" and r.get("run") == str(run)]
        sid, resume, why = choose_session(idir, triggers)
        if not resume:
            conversation.write_session_id(idir, sid)

        def attempt():
            """Run Claude with the model and session chosen so far; when that session can't be resumed, once
            more in a new one."""
            nonlocal sid, resume, why
            rc = run_claude(claude, number, run, idir, rdir, build, sid, resume, name, effort)
            if resume and not hist.last(hist.read(hpath), "claude", run) and resume_failed(rdir):
                sid, resume, why = str(uuid.uuid4()), False, "the last session could not be resumed"
                conversation.write_session_id(idir, sid)
                rc = run_claude(claude, number, run, idir, rdir, build, sid, False, name, effort)
            return rc
        rc = attempt()
        fallback = FALLBACK_MODEL, common.FALLBACK_EFFORT
        if (name, effort) != fallback and never_started(hpath, run, rdir, time.time() - started):
            common.warn(f"Claude did nothing with {name} at {effort} effort: running {' at '.join(fallback)} effort")
            name, effort = fallback
            if not resume:  # the id may be taken by the session that never started
                sid = str(uuid.uuid4())
                conversation.write_session_id(idir, sid)
            rc = attempt()
            end.update(model=name, effort=effort)
        reported, result, limit = read_stream(rdir)
        usage = usage_of(result, limit)
        usage["run_cost_usd"] = own_cost(usage["cost_usd"], sid if resume else None, hist.read(hpath))
        if reported and reported != sid:  # Claude Code moved the conversation to a new id: follow it
            sid, why = reported, why or "Claude Code gave the resumed conversation a new id"
            conversation.write_session_id(idir, sid)
        end.update(session_id=sid, resumed=resume, usage=usage)
        if why:
            end["new_session"] = why
        stop_apps(rdir)
        procs.kill_marked(str(run))

        record = hist.last(hist.read(hpath), "claude", run)
        if record and record.get("status") == "reproduced" and os.path.isfile(os.path.join(rdir, "replay.json")):
            v = verify.run(rdir, build, str(run))
            for key in ("video", "screenshot"):
                if v.get(key):
                    v[key] = f"{run}-{v[key]}"  # their names once in evidence/
            hist.append(hpath, {"type": "verify", **v}, run)
            common.log(f"verify: {v.get('outcome')}")
        if record:
            end["status"] = record.get("status") or "no_status"
        elif auth_failed(rdir):
            end["status"] = "auth_failed"
            common.log("Claude could not log in: make a new token with `claude setup-token` and put it in the "
                       "CLAUDE_CODE_OAUTH_TOKEN_ORCAMON secret")
        else:
            end["status"] = "no_record"
        common.log(f"Claude exited {rc}; {'resumed' if resume else 'new'} session; result: {end['status']}")
        end["duration_s"] = round(time.time() - started)
        common.log(usage_line({"model": name, "effort": effort}, end))
        return 0
    finally:
        stop_apps(rdir)
        procs.kill_marked(str(run))
        clear_step_files()
        end["evidence"] = keep_evidence(rdir, edir, run, keep_output=record is None)
        end["guard_refusals"] = sum(1 for r in hist.read(hpath) if r.get("type") == "guard" and r.get("run") == str(run))
        hist.append(hpath, {"type": "run_end", **end, "duration_s": round(time.time() - started)}, run)
