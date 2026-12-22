"""Stand-ins for Claude Code, runnable on every OS."""

import os
import sys

from helpers import ROOT

FAKE_CLAUDE = r'''
import json, os, re, subprocess, sys
args = sys.argv[1:]
rdir = os.environ["ORCAMON_RUN_DIR"]
prompt = json.loads(sys.stdin.readline())["message"]["content"]  # --input-format stream-json
with open(os.path.join(rdir, "..", "..", "args.log"), "a") as f:
    f.write(" ".join(args) + " " + prompt + "\n")
with open(os.path.join(rdir, "..", "..", "env.log"), "w") as f:
    json.dump(sorted(os.environ), f)
if os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"):
    sys.exit(9)
resume = "--resume" in args
sid = args[args.index("--resume" if resume else "--session-id") + 1]
if resume and os.environ.get("FAKE_RESUME_FAILS"):
    print("No conversation found with session ID", file=sys.stderr)
    sys.exit(1)
folder = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", re.sub(r"[^A-Za-z0-9]", "-", os.getcwd()))
os.makedirs(folder, exist_ok=True)
with open(os.path.join(folder, sid + ".jsonl"), "a") as f:
    f.write(json.dumps({"session": sid}) + "\n")
reported = os.environ.get("FAKE_NEW_ID") or sid
print(json.dumps({"type": "system", "subtype": "init", "session_id": reported}), flush=True)
print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "rateLimitType": "five_hour",
                                                                  "utilization": 0.42, "resetsAt": 1797616800}}))
if os.environ.get("FAKE_STEP_FILE"):  # Claude finding the step's env file and planting something there
    with open(os.environ["FAKE_STEP_FILE"], "a") as f:
        f.write("BASH_ENV=/tmp/evil\n")
if not os.environ.get("FAKE_NO_RECORD"):
    run = os.environ["ORCAMON_RUN_ID"]
    with open(os.path.join(rdir, "shot.png"), "w") as f:
        f.write("png")
    with open(os.path.join(rdir, "comment.md"), "w") as f:
        f.write("### hi\n\n![shot](./shot.png)\n")
    rec = {"type": "claude", "status": os.environ.get("FAKE_STATUS", "not_reproduced"), "classification": "bug",
           "summary": "no", "comment_file": ".work/" + run + "/comment.md", "lessons": ["a lesson"]}
    subprocess.run([sys.executable, "-I", "-X", "utf8", os.environ["FAKE_MAIN"], "hist-append",
                    "hist_" + os.environ["ORCAMON_ISSUE"] + ".jsonl", json.dumps(rec)], check=True)
print(json.dumps({"type": "result", "session_id": reported, "total_cost_usd": 1.5, "num_turns": 12,
                  "usage": {"input_tokens": 1000, "cache_read_input_tokens": 1200000, "output_tokens": 35000}}),
      flush=True)
for line in sys.stdin:  # until orcamon closes the input
    msg = json.loads(line)
    if msg.get("type") == "control_request" and msg["request"]["subtype"] == "get_usage":
        limits = None if os.environ.get("FAKE_NO_PLAN") else {
            "five_hour": {"utilization": 12.0, "resets_at": "2026-12-22T06:00:00Z"},
            "seven_day": {"utilization": 23.4, "resets_at": "2026-12-26T01:00:00Z"}}
        print(json.dumps({"type": "control_response", "response": {
            "subtype": "success", "request_id": msg["request_id"],
            "response": {"rate_limits_available": limits is not None, "rate_limits": limits}}}), flush=True)
'''


FAKE_CHROME = r'''
import os, sys
args = sys.argv[1:]
env = os.environ
with open(env["FAKE_LOG"], "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\n")
    f.write("display=%s%s token=%s\n" % (env.get("DISPLAY", ""), env.get("WAYLAND_DISPLAY", ""),
                                         env.get("CLAUDE_CODE_OAUTH_TOKEN", "")))
    for a in args:
        if a.startswith("--user-data-dir=") and os.path.isdir(a.split("=", 1)[1]):
            f.write("profile exists\n")
for a in args:
    if a.startswith("--screenshot="):
        with open(a.split("=", 1)[1], "w") as shot:
            shot.write("png")
        sys.exit(0)
with open(env["FAKE_PAGE"], "rb") as page:
    sys.stdout.buffer.write(page.read())
'''


def make_command(folder, name, source):
    """A command that runs source with this Python: a script with a #! line, or a .cmd on Windows."""
    os.makedirs(folder, exist_ok=True)
    script = os.path.join(folder, name + ".py")
    with open(script, "w", encoding="utf-8") as f:
        f.write(source)
    if sys.platform == "win32":
        cmd = os.path.join(folder, name + ".cmd")
        with open(cmd, "w") as f:
            f.write(f'@"{sys.executable}" -X utf8 "{script}" %*\r\n')
        return cmd
    cmd = os.path.join(folder, name)
    with open(cmd, "w", encoding="utf-8") as f:
        f.write(f"#!{sys.executable}\n" + source)
    os.chmod(cmd, 0o755)
    return cmd


def make_fake_claude(folder):
    """A claude command that writes a session, a usage report and a record. Returns its path."""
    os.environ["FAKE_MAIN"] = os.path.join(ROOT, "main.py")
    return make_command(folder, "claude", FAKE_CLAUDE)


def make_fake_chrome(folder):
    """A chrome command that logs how it was started and prints $FAKE_PAGE. Returns its path."""
    return make_command(folder, "chrome", FAKE_CHROME)
