"""Paths, settings and helpers shared by every orcamon command.

A run lives in one folder, ORCAMON_HOME (in Actions: <RUNNER_TEMP>/om, which the runner empties after
each job):

    <home>/bin/          the commands Claude uses (orcamon-app, orcamon-fetch, hist-append, …)
    <home>/claude/       Claude Code's config for this run (CLAUDE_CONFIG_DIR): settings, skills, the session
    <home>/<N>/          the issue's folder, Claude's working folder: hist_<N>.jsonl, issue.md, inputs/, .work/
    <home>/out/          what publish posts, and the dry run's artifact
    <home>/conversation/ what the next run continues from, uploaded as an artifact

What outlives a job is in the machine's cache (cache.py) and in the issue's conversation artifact.
"""

import datetime as dt
import json
import os
import platform
import re
import shutil
import stat
import sys
import tempfile

USER_AGENT = "orcamon (OrcaSlicer issue bot; +https://github.com/OrcaSlicer/orcamon)"
# Claude's credentials: only Claude's own process gets them, never the app, a browser or a comment.
CLAUDE_SECRETS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
# GitHub's: never in Claude's step as they come. ORCAMON_READ_TOKEN, a GitHub App token that can only
# read, reaches Claude as GH_TOKEN (triage.claude_env), and is kept out of everything else.
# ORCAMON_UPLOAD_TOKEN, a person's token for uploading attachments, is publish's alone.
GITHUB_SECRETS = ("GH_TOKEN", "GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
                  "ACTIONS_ID_TOKEN_REQUEST_URL", "ACTIONS_RESULTS_URL", "ACTIONS_CACHE_URL", "ORCAMON_READ_TOKEN",
                  "ORCAMON_UPLOAD_TOKEN")
# Files the runner reads after a step: what is written there reaches the next steps.
STEP_FILES = ("GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "GITHUB_STATE", "GITHUB_STEP_SUMMARY")
# Anthropic keys and tokens (sk-ant-api03-, sk-ant-oat01-, …) and GitHub tokens.
SECRET_RE = re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}")
OSES = ("Linux", "macOS", "Windows")


# ---- where things are ----------------------------------------------------------------------------

def action_dir():
    """This repository: the code, skills, prompts and knowledge (in Actions, the action's folder)."""
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def home():
    """This run's folder."""
    if os.environ.get("ORCAMON_HOME"):
        return os.path.abspath(os.environ["ORCAMON_HOME"])
    base = os.environ.get("RUNNER_TEMP") or os.path.join(tempfile.gettempdir(), "orcamon-" + str(os.getpid()))
    return os.path.join(os.path.abspath(base), "om")


def issue_dir(issue):
    """The issue's folder, Claude's working folder. Short on purpose: Claude Code names its session
    folder after this path."""
    return os.path.join(home(), str(int(issue)))


def work_dir(issue):
    """<issue>/.work: scratch the scripts and Claude use during the run. Holds issue.json, the raw issue."""
    return os.path.join(issue_dir(issue), ".work")


def run_dir(issue, run):
    """<issue>/.work/<run>: Claude's scratch for this run: its replay, screenshots and comment."""
    return os.path.join(work_dir(issue), str(run))


def evidence_dir(issue):
    """<issue>/evidence: the files of this run worth posting, <run>-<name>."""
    return os.path.join(issue_dir(issue), "evidence")


def issue_json(issue):
    return os.path.join(work_dir(issue), "issue.json")


def bin_dir():
    return os.path.join(home(), "bin")


def claude_dir():
    """CLAUDE_CONFIG_DIR for the run: its own settings, skills and sessions, apart from the account's."""
    return os.path.join(home(), "claude")


def out_dir():
    return os.path.join(home(), "out")


def conversation_dir():
    return os.path.join(home(), "conversation")


def knowledge_dir():
    return os.path.join(action_dir(), "knowledge")


# ---- the run -------------------------------------------------------------------------------------

def repo():
    """The repository the bot works on."""
    return os.environ.get("ORCAMON_REPO") or os.environ.get("GITHUB_REPOSITORY") or "OrcaSlicer/OrcaSlicer"


def event():
    """The event that started the workflow (GITHUB_EVENT_PATH), or {} outside Actions."""
    return read_json(os.environ.get("GITHUB_EVENT_PATH") or "", {}) or {}


def issue_number():
    """The issue of this run: ORCAMON_ISSUE, else the event's issue, else the issue a run started from
    the Actions page was given (workflow_dispatch's `issue` input)."""
    ev = event()
    n = (os.environ.get("ORCAMON_ISSUE") or str((ev.get("issue") or {}).get("number") or "")
         or str((ev.get("inputs") or {}).get("issue") or "")).strip()
    if not n.isdigit():
        die("no issue number: set ORCAMON_ISSUE, or run from an issue, a comment or the Actions page")
    return int(n)


def current_run():
    """The run id: ORCAMON_RUN_ID inside a run, GitHub's run id (with the attempt when it was re-run)
    in Actions, else a local one."""
    if os.environ.get("ORCAMON_RUN_ID"):
        return os.environ["ORCAMON_RUN_ID"]
    rid = os.environ.get("GITHUB_RUN_ID")
    if rid:
        attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
        return rid if attempt in ("", "1") else f"{rid}-{attempt}"
    return "local-" + utcnow().strftime("%Y%m%d-%H%M%S")


def dry_run():
    return env_flag("ORCAMON_DRY_RUN")


def this_os():
    """Linux, macOS or Windows: GitHub's names, the labels every self-hosted runner carries."""
    return {"linux": "Linux", "darwin": "macOS", "win32": "Windows"}.get(sys.platform, sys.platform)


def this_arch():
    m = platform.machine().lower()
    return "ARM64" if m in ("arm64", "aarch64") else "X64"


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def env_flag(name):
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


def without(env, names):
    return {k: v for k, v in env.items() if k not in names}


def names_machine(text):
    """Whether text holds a path in this run's folder or in the account's, however it is written: with either
    slash, doubled as in code or JSON, or in another case."""
    def plain(s):
        return re.sub(r"[\\/]+", "/", s).casefold()
    own = (home(), os.path.realpath(home()), os.path.expanduser("~"))
    return any(len(p) > 1 and plain(p) in plain(text) for p in own)


# ---- time ----------------------------------------------------------------------------------------

def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---- output --------------------------------------------------------------------------------------

def log(msg):
    """A short status line. The workflow runs in a public repo, so its log is public: never print issue
    text, transcripts or tokens here."""
    print(f"orcamon: {msg}", flush=True)


def die(msg, code=1):
    log(msg)
    sys.exit(code)


def warn(msg):
    """A status line that the run's page also shows as a warning; public like the log."""
    print(f"::warning::orcamon: {msg}", flush=True)


EFFORTS = ("low", "medium", "high", "xhigh", "max")
FALLBACK_EFFORT = "medium"
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]*")


def effort(variable):
    """The effort level the environment variable sets; FALLBACK_EFFORT when it is unset, empty or no level."""
    value = (os.environ.get(variable) or "").strip().lower()
    if value in EFFORTS:
        return value
    if value:  # the value itself stays out of the public log
        warn(f"{variable} is no effort level ({', '.join(EFFORTS)}): using {FALLBACK_EFFORT}")
    return FALLBACK_EFFORT


def model(variable, fallback):
    """The model the environment variable names; fallback when it is unset, empty or can't be a model's name.
    Whether there is such a model shows only when it is asked."""
    value = (os.environ.get(variable) or "").strip()
    if MODEL_NAME.fullmatch(value):
        return value
    if value:
        warn(f"{variable} can't be a model's name: using {fallback}")
    return fallback


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def rmtree(path):
    """Delete a folder and everything in it, read-only files included (an issue's original attachments
    are kept read-only, and Windows refuses to delete a read-only file). What can't be deleted stays."""
    def clear_read_only(func, p, _exc):
        try:
            os.chmod(p, stat.S_IREAD | stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=clear_read_only)
    else:
        shutil.rmtree(path, onerror=clear_read_only)


def write_text(path, text):
    """Write a file atomically: readers never see half of it."""
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def set_output(name, value):
    """A step output (GITHUB_OUTPUT), when running in Actions."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def summary(markdown):
    """A line in the job's summary page (GITHUB_STEP_SUMMARY), public like the log."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(markdown.rstrip() + "\n")


def tail(path, size=20000):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - size))
            return f.read()
    except OSError:
        return ""
