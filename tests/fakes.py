"""Stand-ins for Claude Code, Chrome and OrcaSlicer's MCP harness, runnable on every OS."""

import os
import sys

from helpers import ROOT

FAKE_CLAUDE = r'''
import json, os, re, subprocess, sys
args = sys.argv[1:]
rdir = os.environ["ORCAMON_RUN_DIR"]
with open(os.path.join(rdir, "..", "..", "args.log"), "a") as f:
    f.write(" ".join(args) + "\n")
with open(os.path.join(rdir, "..", "..", "env.log"), "w") as f:
    json.dump(sorted(os.environ), f)
if os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN", "") not in ("", os.environ.get("FAKE_READ_TOKEN")):
    sys.exit(9)
if args[args.index("--model") + 1] == os.environ.get("FAKE_NO_SUCH_MODEL"):  # as the API refuses a model
    print(json.dumps({"type": "result", "is_error": True, "num_turns": 0, "usage": {"output_tokens": 0}}))
    sys.exit(1)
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
print(json.dumps({"type": "system", "subtype": "init", "session_id": reported}))
print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "rateLimitType": "five_hour",
                                                                  "utilization": 0.42, "resetsAt": 1797616800}}))
print(json.dumps({"type": "result", "session_id": reported, "num_turns": 12,
                  "total_cost_usd": float(os.environ.get("FAKE_COST", 1.5)),
                  "usage": {"input_tokens": 1000, "cache_read_input_tokens": 1200000, "output_tokens": 35000}}))
if os.environ.get("FAKE_STEP_FILE"):  # Claude finding the step's env file and planting something there
    with open(os.environ["FAKE_STEP_FILE"], "a") as f:
        f.write("BASH_ENV=/tmp/evil\n")
if os.environ.get("FAKE_NO_RECORD"):
    sys.exit(0)
run = os.environ["ORCAMON_RUN_ID"]
with open(os.path.join(rdir, "shot.png"), "w") as f:
    f.write("png")
with open(os.path.join(rdir, "comment.md"), "w") as f:
    f.write("### hi\n\n![shot](./shot.png)\n")
rec = {"type": "claude", "status": os.environ.get("FAKE_STATUS", "not_reproduced"), "classification": "bug",
       "summary": "no", "comment_file": ".work/" + run + "/comment.md", "lessons": ["a lesson"],
       "tested_with": "reporter_files", "reporter_oses": [os.environ["ORCAMON_OS"]], "intermittent": False}
subprocess.run([sys.executable, "-I", "-X", "utf8", os.environ["FAKE_MAIN"], "hist-append",
                "hist_" + os.environ["ORCAMON_ISSUE"] + ".jsonl", json.dumps(rec)], check=True)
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


# orca_mcp.py as verify uses it, with OrcaSlicer's replies: steps count from 1, and recording_stop returns
# while the MP4 is still being encoded, which `app_wait` on its job waits for and `stop` cuts short.
FAKE_HARNESS = r'''
import json, os, sys, time
cmd, rest = sys.argv[1], sys.argv[2:]
state = os.environ["ORCA_MCP_SESSION"] + ".recording"
if cmd == "run-replay":
    with open(rest[0], encoding="utf-8") as f:
        steps = json.load(f)["steps"]
    print(json.dumps({"passed": False, "failed_step": len(steps), "steps": [
        {"index": i, "tool": s["tool"], "ok": i < len(steps), "reason": {"kind": "expect"} if i == len(steps) else None}
        for i, s in enumerate(steps, 1)]}))
elif cmd == "stop" and os.path.exists(state):
    os.unlink(state)
elif cmd == "call":
    args = json.loads(rest[1])
    if rest[0] == "recording_start":
        with open(state, "w", encoding="utf-8") as f:
            f.write(args["save_path"])
        print(json.dumps({"path": args["save_path"]}))
    elif rest[0] == "app_state":
        note = os.environ.get("FAKE_NOTIFICATION")
        if note == "no answer":
            sys.exit(3)
        print(json.dumps({"ready": True, "notifications": [{"level": "info", "text": note}] if note else []}))
    elif rest[0] == "recording_stop":
        print(json.dumps({"seconds": 2.0, "encode": {"status": "running", "job": "j7", "tool": "recording_encode"}}))
    elif rest[0] == "app_wait" and args.get("for") == "job" and args.get("job") == "j7" and "--wait" in rest:
        if os.environ.get("FAKE_ENCODE_HANGS"):
            time.sleep(30)
        with open(state, encoding="utf-8") as f:
            mkv = f.read()
        with open(os.path.splitext(mkv)[0] + ".mp4", "w") as f:
            f.write("mp4")
        print(json.dumps({"path": f.name}))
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
