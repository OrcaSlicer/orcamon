"""triage: Claude works on the issue. The work job's second step: the Claude token is here, and no
GitHub token is.

1. run_start; then Claude, in the issue's folder, in the issue's own session: every run resumes the one
   before, so Claude remembers what it tried and saw. "start over" in a request, or a session that is
   gone or can't be resumed, begins a new one.
2. Everything Claude started is ended. The step's own GITHUB_ENV, GITHUB_PATH, GITHUB_OUTPUT and
   GITHUB_STATE files are emptied: the runner reads them after the step, so whatever Claude wrote
   there (BASH_ENV for the next step, say) would otherwise reach publish, which holds a token.
3. A reproduced bug's replay is checked and filmed in a fresh app (verify.py).
4. What the run produced goes to evidence/; run_end records the session, the tokens used and the
   subscription's limit, which also go to the log in one line.
"""

import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

from . import app, builds, common, conversation, hist, procs, verify

MODEL, EFFORT = "claude-opus-5-5", "medium"
START_OVER = re.compile(r"\b(?:start (?:over|afresh|from scratch)|new session|fresh session)\b", re.I)
RESUME_FAILED = re.compile(r"no conversation found|session[^\n]{0,40}not found|could not (?:find|resume)[^\n]{0,40}session", re.I)
AUTH_FAILURE = re.compile(r"authentication_error|authentication_failed|invalid (?:x-)?api.?key|invalid bearer token"
                          r"|oauth token (?:has )?(?:expired|been revoked)|please run /login"
                          r"|token (?:is )?(?:expired|invalid|revoked)|not logged in", re.I)
SCRATCH = {"stream.jsonl", "claude.stderr", "comment.md"}  # the run's working files, not evidence
STEP_FILES = ("GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "GITHUB_STATE", "GITHUB_STEP_SUMMARY")
USAGE_REQUEST = "orcamon-usage"  # the id of the get_usage request in Claude's stream
USAGE_WINDOWS = ("five_hour", "seven_day")


def model():
    return os.environ.get("ORCAMON_MODEL") or MODEL, os.environ.get("ORCAMON_EFFORT") or EFFORT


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
    env = common.without(os.environ, common.GITHUB_SECRETS + STEP_FILES + ("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB",))
    if app.display_args():
        for var in ("DISPLAY", "WAYLAND_DISPLAY"):
            env.pop(var, None)  # the app runs on a private headless screen, never on a desktop
    env.update(ORCAMON_ISSUE=str(issue), ORCAMON_RUN_ID=str(run), ORCAMON_RUN_DIR=rdir, ORCAMON_MARK=str(run),
               ORCAMON_BUILD=build.name, ORCAMON_HOME=common.home(), CLAUDE_CONFIG_DIR=common.claude_dir(),
               ORCA_MCP_SESSION=os.path.join(rdir, "orca", "session.json"), ORCAMON_OS=common.this_os(),
               ORCAMON_PYTHON=sys.executable, PYTHONUTF8="1",  # Claude's own scripts read and write UTF-8 too
               PATH=common.bin_dir() + os.pathsep + env.get("PATH", ""))
    return env


def mcp_config(rdir, build):
    """The orcaslicer MCP server: the build's stdio bridge on this run's datadir. It answers tools/list
    before the app runs, and finds the app on that datadir at every connect, so relaunches just work."""
    path = os.path.join(rdir, "orca", "mcp.json")
    common.write_json(path, {"mcpServers": {"orcaslicer": {
        "type": "stdio", "command": build.bin,
        "args": ["--mcp-stdio", "--datadir", os.path.join(rdir, "orca", "datadir")],
        "env": {k: "" for k in common.CLAUDE_SECRETS}}}})  # the bridge is the app: no credentials
    return path


class Stream:
    """Claude's stream-json output, copied line by line to stream.jsonl as it comes, watched for the
    turn's result and for the answer to the usage request."""

    def __init__(self, pipe, out):
        self.pipe, self.out = pipe, out
        self.result, self.usage, self.ended = threading.Event(), threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        try:
            for line in self.pipe:
                self.out.write(line)
                self.out.flush()
                if not line.startswith(b"{"):
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("type") == "result":
                    self.result.set()
                elif msg.get("type") == "control_response" and \
                        (msg.get("response") or {}).get("request_id") == USAGE_REQUEST:
                    self.usage.set()
        except (OSError, ValueError):
            pass
        finally:
            self.ended.set()

    def wait(self, event, timeout):
        """Until event or the end of the output; whether event came."""
        deadline = time.time() + timeout
        while not (event.is_set() or self.ended.is_set()) and time.time() < deadline:
            event.wait(0.5)
        return event.is_set()


def send(proc, msg):
    try:
        proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        proc.stdin.flush()
        return True
    except (OSError, ValueError):  # Claude already ended
        return False


def run_claude(claude, issue, run, idir, rdir, build, session_id, resume):
    """Claude works on the issue. The prompt goes in as a stream-json message, so that once Claude is done
    the same process can be asked for the plan's usage (get_usage): Claude Code learns it from the API's
    answers, and the bot's token, being inference-only, can't read it anywhere else. Closing Claude's
    input then ends it."""
    os.makedirs(os.path.join(rdir, "orca", "datadir"), exist_ok=True)
    name, effort = model()
    cmd = [claude, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
           *(["--resume", session_id] if resume else ["--session-id", session_id]),
           "--mcp-config", mcp_config(rdir, build), "--strict-mcp-config", "--model", name, "--effort", effort]
    if os.environ.get("ORCAMON_MAX_BUDGET_USD"):
        cmd += ["--max-budget-usd", os.environ["ORCAMON_MAX_BUDGET_USD"]]
    timeout = common.env_int("ORCAMON_CLAUDE_TIMEOUT_S", 2400)
    prompt = {"type": "user", "message": {"role": "user", "content": f"/orcamon {issue} .work/{run}"}}
    with open(os.path.join(rdir, "stream.jsonl"), "ab") as out, open(os.path.join(rdir, "claude.stderr"), "ab") as err:
        proc = subprocess.Popen(cmd, cwd=idir, env=claude_env(issue, run, rdir, build), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=err, **procs.group_kwargs())
        stream = Stream(proc.stdout, out)
        try:
            if send(proc, prompt) and not stream.wait(stream.result, timeout) and not stream.ended.is_set():
                common.log(f"Claude ran past {timeout} s; stopping it")
                procs.kill_tree(proc)
            elif stream.result.is_set() and send(proc, {"type": "control_request", "request_id": USAGE_REQUEST,
                                                        "request": {"subtype": "get_usage", "skip_behaviors": True}}):
                stream.wait(stream.usage, 60)
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                return proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                common.log("Claude didn't end after its work was done; stopping it")
                procs.kill_tree(proc)
                return proc.returncode if proc.returncode is not None else -1
        finally:
            procs.kill_tree(proc, grace=5)  # whatever it left in its group
            stream.thread.join(10)
            if not stream.thread.is_alive():  # else something outside the group still holds the pipe
                proc.stdout.close()


def _tail(rdir):
    return common.tail(os.path.join(rdir, "claude.stderr")) + common.tail(os.path.join(rdir, "stream.jsonl"))


def auth_failed(rdir):
    return AUTH_FAILURE.search(_tail(rdir)) is not None


def resume_failed(rdir):
    return RESUME_FAILED.search(_tail(rdir)) is not None


def read_stream(rdir):
    """(session id, result message, latest rate-limit info, the plan's usage) from Claude Code's
    stream-json output. The usage is get_usage's answer, None when Claude Code gave none."""
    sid, result, limit, plan = None, None, None, None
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
                elif msg.get("type") == "control_response":
                    r = msg.get("response") or {}
                    if r.get("request_id") == USAGE_REQUEST and r.get("subtype") == "success":
                        plan = r.get("response") if isinstance(r.get("response"), dict) else None
    except OSError:
        pass
    return sid, result, limit, plan


def usage_of(result, limit, plan=None):
    """The run's tokens, the subscription's limit and the plan's usage windows, for run_end and the log
    line."""
    u = (result or {}).get("usage") or {}
    out = {"input_tokens": (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
           + (u.get("cache_read_input_tokens") or 0),
           "cached_tokens": u.get("cache_read_input_tokens") or 0, "output_tokens": u.get("output_tokens") or 0,
           "cost_usd": (result or {}).get("total_cost_usd"), "turns": (result or {}).get("num_turns")}
    if limit:
        out["limit"] = {k: limit.get(k) for k in ("status", "rateLimitType", "utilization", "resetsAt",
                                                  "isUsingOverage") if limit.get(k) is not None}
    windows = (plan or {}).get("rate_limits") or {}
    out["plan"] = {w: {"utilization": windows[w].get("utilization"), "resets_at": windows[w].get("resets_at")}
                   for w in USAGE_WINDOWS if isinstance(windows.get(w), dict)
                   and isinstance(windows[w].get("utilization"), (int, float))}
    return out


def _count(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


def _resets(t):
    """ ", resets 2026-12-26 01:00 UTC" for an epoch time or an ISO one, else ""."""
    if not t:
        return ""
    try:
        when = (dt.datetime.fromtimestamp(float(t), tz=dt.timezone.utc) if isinstance(t, (int, float))
                or str(t).replace(".", "", 1).isdigit() else common.parse_iso(str(t)))
        return f", resets {when.astimezone(dt.timezone.utc):%Y-%m-%d %H:%M} UTC"
    except (ValueError, OverflowError, OSError, TypeError):
        return ""


def usage_line(usage):
    """tokens 1.2M in (1.1M cached), 35k out; this week 23% used, resets 2026-12-26 01:00 UTC

    The week's usage is the plan's (get_usage). The limit Claude Code reported is added when it says
    more: a limit hit or close, overage in use, or no week's usage to show."""
    line = (f"tokens {_count(usage.get('input_tokens', 0))} in ({_count(usage.get('cached_tokens', 0))} cached), "
            f"{_count(usage.get('output_tokens', 0))} out")
    week = (usage.get("plan") or {}).get("seven_day")
    if week:
        line += f"; this week {week['utilization']:.0f}% used{_resets(week.get('resets_at'))}"
    lim = usage.get("limit")
    if lim and (not week or lim.get("status") != "allowed" or lim.get("isUsingOverage")):
        parts = [str(lim.get("status", "?"))]
        if isinstance(lim.get("utilization"), (int, float)):
            u = lim["utilization"]
            parts.append(f"{u * 100 if u <= 1 else u:.0f}% used")
        resets = _resets(lim.get("resetsAt"))
        if resets:
            parts.append(resets[2:])
        if lim.get("isUsingOverage"):
            parts.append("using overage")
        line += f"; limit {lim.get('rateLimitType') or 'window'}: " + ", ".join(parts)
    elif not lim and not week:
        line += "; no limit reported"
    return line


# ---- after Claude --------------------------------------------------------------------------------

def clear_step_files():
    """Empty the step's command files, so nothing Claude wrote there reaches later steps."""
    for var in STEP_FILES:
        p = os.environ.get(var)
        if p and os.path.isfile(p):
            open(p, "wb").close()


def stop_apps(rdir):
    """Stop the apps of this run the polite way first: orca_mcp.py stop also ends their private display."""
    for name in ("session.json", "verify-session.json"):
        session = os.path.join(rdir, "orca", name)
        if os.path.exists(session):
            try:
                b = app.current_build(session)
                subprocess.run([sys.executable, "-I", "-X", "utf8", b.harness, "stop"], timeout=90,
                               env=app.app_env(session), capture_output=True)
            except (OSError, SystemExit, subprocess.TimeoutExpired):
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
        from . import tools
        claude = tools.claude()
    build = builds.get(os.environ.get("ORCAMON_BUILD"))
    idir, rdir, edir = common.issue_dir(number), common.run_dir(number, run), common.evidence_dir(number)
    shutil.rmtree(rdir, ignore_errors=True)
    os.makedirs(rdir)
    hpath = hist.path_for(number)
    name, effort = model()
    hist.append(hpath, {"type": "run_start", "build": build.name, "os": common.this_os(), "arch": common.this_arch(),
                        "model": name, "effort": effort}, run)
    started, end, record = time.time(), {"status": "error"}, None
    try:
        triggers = [r for r in hist.read(hpath) if r.get("type") == "trigger" and r.get("run") == str(run)]
        sid, resume, why = choose_session(idir, triggers)
        if not resume:
            conversation.write_session_id(idir, sid)
        rc = run_claude(claude, number, run, idir, rdir, build, sid, resume)
        if resume and not hist.last(hist.read(hpath), "claude", run) and resume_failed(rdir):
            sid, resume, why = str(uuid.uuid4()), False, "the last session could not be resumed"
            conversation.write_session_id(idir, sid)
            rc = run_claude(claude, number, run, idir, rdir, build, sid, False)
        reported, result, limit, plan = read_stream(rdir)
        if reported and reported != sid:  # Claude Code moved the conversation to a new id: follow it
            sid, why = reported, why or "Claude Code gave the resumed conversation a new id"
            conversation.write_session_id(idir, sid)
        end.update(session_id=sid, resumed=resume, usage=usage_of(result, limit, plan))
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
        common.log(usage_line(end["usage"]))
        if not end["usage"]["plan"]:
            common.log("no plan usage: " + ("Claude Code didn't answer get_usage" if plan is None else
                                            f"get_usage had none (rate_limits_available: {plan.get('rate_limits_available')})"))
        return 0
    finally:
        stop_apps(rdir)
        procs.kill_marked(str(run))
        clear_step_files()
        end["evidence"] = keep_evidence(rdir, edir, run, keep_output=record is None)
        end["guard_refusals"] = sum(1 for r in hist.read(hpath) if r.get("type") == "guard" and r.get("run") == str(run))
        hist.append(hpath, {"type": "run_end", **end, "duration_s": round(time.time() - started)}, run)
