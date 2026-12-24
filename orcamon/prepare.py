"""prepare: everything a run needs before Claude starts. The work job's first step; it has the job's
GitHub token, and Claude hasn't run yet.

1. A fresh run folder (<home>), and the issue's conversation restored into it.
2. The requests no earlier run handled (pending.py). None: "nothing new to do", and the job ends.
3. The thread and its attachments (fetch.py), a trigger record per request, a fetch record.
4. Claude Code, gh, this OS's newest nightly and its source, the OrcaSlicer MCP skill, each fetched once per
   machine.
5. Claude's config for the run: its settings, the orcamon skill with the knowledge base, the MCP skill,
   and the commands Claude uses (<home>/bin).

Its step outputs reach the later steps through the runner, so Claude can't change them: the issue,
the requests, the build, the paths of gh and the source, and the digest of this action's files. publish trusts
those, never a file Claude could have edited.
"""

import hashlib
import os
import pathlib
import re
import shutil
import sys

from . import builds, common, conversation, fetch, github, hist, pending, tools

COMMANDS = {  # what Claude types → the orcamon command it runs
    "orcamon-app": "app",
    "orcamon-fetch": "fetch",
    "orcamon-browse": "browse",
    "hist-append": "hist-append",
}


def action_digest(root=None):
    """sha256 of this action's files (names and contents), bytecode caches aside."""
    root = root or common.action_dir()
    h = hashlib.sha256()
    for d, dirs, files in sorted(os.walk(root)):
        dirs[:] = sorted(x for x in dirs if x not in ("__pycache__", ".git"))
        for f in sorted(files):
            if f.endswith(".pyc"):
                continue
            p = os.path.join(d, f)
            h.update(os.path.relpath(p, root).replace(os.sep, "/").encode() + b"\0")
            with open(p, "rb") as fh:
                h.update(hashlib.sha256(fh.read()).digest())
    return h.hexdigest()


def shell_path(p):
    """A path as a shell script on this OS takes it (forward slashes on Windows, for Git Bash)."""
    return pathlib.Path(p).as_posix() if sys.platform == "win32" else p


def command_prefix():
    """How a hook or a wrapper starts an orcamon command."""
    main = os.path.join(common.action_dir(), "main.py")
    return f'"{shell_path(sys.executable)}" -I -B -X utf8 "{shell_path(main)}"'


def write_wrappers(folder):
    os.makedirs(folder, exist_ok=True)
    for name, sub in COMMANDS.items():
        p = os.path.join(folder, name)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"#!/usr/bin/env bash\nexec {command_prefix()} {sub} \"$@\"\n")
        os.chmod(p, 0o755)


def rule_path(path):
    """An absolute path as Claude Code's permission rules write one: //home/x, or //c/Users/x on Windows,
    where Claude Code matches paths in POSIX form. A rule written ./x is read against the shell's current
    folder, so after a cd into the work dir it stops matching."""
    p = os.path.abspath(path).replace("\\", "/")
    m = re.match(r"^([A-Za-z]):/(.*)$", p)
    if m:
        p = f"/{m.group(1).lower()}/{m.group(2)}"
    return "/" + p


def write_claude_config(mcp_skill, idir):
    """The settings, with the permission rules' ./ paths anchored at the issue's folder, and the skills."""
    cdir = common.claude_dir()
    os.makedirs(os.path.join(cdir, "skills"), exist_ok=True)
    with open(os.path.join(common.action_dir(), "claude", "settings.json"), encoding="utf-8") as f:
        settings = f.read().replace("{orcamon}", command_prefix().replace("\\", "\\\\").replace('"', '\\"'))
    settings = settings.replace("(./", f"({rule_path(idir)}/")
    common.write_text(os.path.join(cdir, "settings.json"), settings)
    skill = os.path.join(cdir, "skills", "orcamon")
    shutil.copytree(os.path.join(common.action_dir(), "skills", "orcamon"), skill)
    shutil.copytree(common.knowledge_dir(), os.path.join(skill, "knowledge"))
    if mcp_skill:
        shutil.copytree(mcp_skill, os.path.join(cdir, "skills", "orcaslicer-mcp-skills"))


def outputs(**kw):
    for k, v in kw.items():
        common.set_output(k, v)


def main(argv=None):
    repo, run, number = common.repo(), common.current_run(), common.issue_number()
    event_name, payload = os.environ.get("GITHUB_EVENT_NAME", ""), common.event()
    home, idir = common.home(), common.issue_dir(number)
    common.rmtree(home)
    os.makedirs(idir)
    outputs(issue=number, digest=action_digest())

    common.log(f"#{number}: conversation: {conversation.restore(repo, number, idir)}")
    records = conversation.records(idir, number)
    issue = github.get(f"repos/{repo}/issues/{number}")
    comments = github.get_all(f"repos/{repo}/issues/{number}/comments?per_page=100")
    requests = pending.gather(records, issue, comments, repo, event_name, payload, run)
    today = common.utcnow().strftime("%Y-%m-%d")
    skip = None
    if not requests:
        comment = payload.get("comment") or {}
        why = pending.by_reporter(issue, comment) and pending.reply_refused(records, issue, comment)
        skip = f"the reporter's comment starts no run: {why}" if why else \
            "nothing new to do: every request has been handled"
    elif "pull_request" in issue:
        skip = "a pull request"
    elif pending.runs_today(records, today) >= common.env_int("ORCAMON_MAX_RUNS_PER_ISSUE_DAY", 5):
        skip = "this issue's daily run cap"
    if skip:
        common.log(f"#{number}: {skip}")
        outputs(skip="true", reason=skip)
        common.summary(f"**orcamon** #{number}: {skip}")
        return 0

    pending.debounce(issue, requests)
    prev = hist.last(records, "run_start")
    since = common.parse_iso(prev["ts"]) if prev else None
    hpath = hist.path_for(number)
    for req in requests:
        hist.append(hpath, pending.trigger_record(req), run)
    hist.append(hpath, fetch.fetch_thread(number, repo, since), run)

    claude, gh = tools.claude(), tools.gh()
    build = builds.nightly()
    source = tools.source(build)  # before the cleanup, which spares what was just used
    builds.cleanup()
    write_claude_config(tools.mcp_skill(), idir)
    write_wrappers(common.bin_dir())
    outputs(skip="false", requests=",".join(r["id"] for r in requests), build=build.name,
            claude=claude, gh=gh, source=source or "")
    common.log(f"#{number}: {len(requests)} request(s) ({', '.join(r['kind'] for r in requests)}); "
               f"build {build.name}; {common.this_os()} {common.this_arch()}")
    return 0
