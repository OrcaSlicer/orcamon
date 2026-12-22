"""orcamon's commands: python -I -B -X utf8 main.py <command> [args]

The workflow's steps (the action runs these):
  gate                     whether the event gets a run, and on which OS
  prepare                  the conversation, the requests, the thread, the tools, the build
  triage                   Claude works on the issue (the Claude token, no GitHub token)
  publish                  the comment, the labels, the conversation for the next run
  summary                  the job summary, with links to the artifacts uploaded after publish

Claude's commands during a run (<home>/bin wraps them):
  app                      orcamon-app: launch and drive OrcaSlicer
  fetch                    orcamon-fetch --url: a file from a related issue
  browse                   orcamon-browse: a web page in headless Chrome
  hist-append              add Claude's record to the issue's history
  guard-hook, stop-hook    Claude Code's hooks

For people:
  try <issue> [--instructions TEXT] [--fresh]
                           prepare, triage and publish on this machine as a dry run, posting nothing.
                           Needs CLAUDE_CODE_OAUTH_TOKEN; GH_TOKEN helps with GitHub's rate limit. The
                           issue's conversation is kept in the cache (try/conversations), so the next try
                           continues it; --fresh starts over.
  builds [--fetch]         the builds in this machine's cache; --fetch gets the newest nightly now
  lessons [--days 7]       what recent runs learned, into lessons.md, for the orcamon-retro skill
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile


def _main_py():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "main.py")


def run_step(step, env):
    """Run a step as the action does, in its own Python; returns (exit code, its outputs)."""
    fd, out = tempfile.mkstemp(prefix="orcamon-out-")
    os.close(fd)
    try:
        rc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", _main_py(), step], env=dict(env, GITHUB_OUTPUT=out)).returncode
        outputs = {}
        with open(out, encoding="utf-8") as f:
            for line in f:
                if "=" in line:
                    k, v = line.rstrip("\n").split("=", 1)
                    outputs[k] = v
        return rc, outputs
    finally:
        os.unlink(out)


def try_run(argv):
    from . import cache, common
    ap = argparse.ArgumentParser(prog="orcamon try")
    ap.add_argument("issue", type=int)
    ap.add_argument("--instructions", default="", help="as a maintainer's /bot orcamon would give them")
    ap.add_argument("--fresh", action="store_true", help="forget this issue's earlier tries")
    a = ap.parse_args(argv)
    if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        common.die("set CLAUDE_CODE_OAUTH_TOKEN (claude setup-token): each run has a Claude config of its own, "
                   "so your own login isn't there")
    conversations = cache.path("try", "conversations")
    if a.fresh:
        shutil.rmtree(os.path.join(conversations, str(a.issue)), ignore_errors=True)
    home = cache.path("try", "home")
    with tempfile.TemporaryDirectory() as tmp:
        event = os.path.join(tmp, "event.json")
        with open(event, "w", encoding="utf-8") as f:
            json.dump({"inputs": {"issue": str(a.issue), "instructions": a.instructions},
                       "sender": {"login": os.environ.get("USER") or "local"}}, f)
        run = "local-" + common.utcnow().strftime("%Y%m%d-%H%M%S")
        base = dict(os.environ, ORCAMON_HOME=home, ORCAMON_ISSUE=str(a.issue), ORCAMON_DRY_RUN="1",
                    ORCAMON_CONVERSATIONS=conversations, ORCAMON_RUN_ID=run, GITHUB_EVENT_NAME="workflow_dispatch",
                    GITHUB_EVENT_PATH=event)
        claude_token = base.pop("CLAUDE_CODE_OAUTH_TOKEN")
        rc, out = run_step("prepare", base)
        if rc != 0 or out.get("skip") == "true":
            common.log(f"prepare: {out.get('reason') or f'exit {rc}'}")
            return rc
        triage_env = common.without(base, common.GITHUB_SECRETS)
        triage_env.update(CLAUDE_CODE_OAUTH_TOKEN=claude_token, ORCAMON_BUILD=out["build"],
                          ORCAMON_CLAUDE_BIN=out["claude"])
        run_step("triage", triage_env)
        rc, _ = run_step("publish", dict(base, ORCAMON_BUILD=out["build"], ORCAMON_REQUESTS=out.get("requests", ""),
                                         ORCAMON_GH=out["gh"], ORCAMON_GH_SHA256=out["gh_sha256"],
                                         ORCAMON_ACTION_DIGEST=out["digest"]))
    comment = os.path.join(home, "out", "comment.md")
    common.log(f"the comment it would post: {comment}" if os.path.isfile(comment) else "no comment this time")
    common.log(f"the issue's folder: {os.path.join(home, str(a.issue))}")
    return rc


def builds_cmd(argv):
    from . import builds
    ap = argparse.ArgumentParser(prog="orcamon builds")
    ap.add_argument("--fetch", action="store_true", help="fetch the newest nightly now")
    a = ap.parse_args(argv)
    if a.fetch:
        b = builds.nightly()
        print(f"newest: {b.name} ({b.bin})")
    for name in builds.available():
        print(name)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "gate":
        from . import gate
        return gate.main(rest)
    if cmd == "prepare":
        from . import prepare
        return prepare.main(rest)
    if cmd == "triage":
        from . import triage
        return triage.main(rest)
    if cmd == "publish":
        from . import publish
        return publish.main(rest)
    if cmd == "summary":
        from . import report
        return report.main(rest)
    if cmd == "app":
        from . import app
        return app.main(rest)
    if cmd == "fetch":
        from . import fetch
        return fetch.main(rest)
    if cmd == "browse":
        from . import browse
        return browse.main(rest)
    if cmd == "hist-append":
        from . import hist
        return hist.cli_append(rest)
    if cmd == "guard-hook":
        from . import guard
        return guard.pretool_hook()
    if cmd == "stop-hook":
        from . import hist
        return hist.stop_hook()
    if cmd == "try":
        return try_run(rest)
    if cmd == "builds":
        return builds_cmd(rest)
    if cmd == "lessons":
        from . import lessons
        return lessons.main(rest)
    print(f"unknown command {cmd!r}\n\n{__doc__}", file=sys.stderr)
    return 2
