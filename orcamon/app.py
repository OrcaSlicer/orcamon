"""orcamon-app: Claude's handle on OrcaSlicer during a run, a wrapper around orca_mcp.py (vendor/).

    orcamon-app launch [--build NAME] [--fresh] [--cad]
    orcamon-app stop
    orcamon-app call TOOL ['<json args>'] [--wait]
    orcamon-app screenshot /abs/out.png [--target main|canvas|dialog]
    orcamon-app run-replay /abs/replay.json [--out /abs/dir]
    orcamon-app cli [--build NAME] [--timeout S] -- --slice 0 /abs/inputs/project.3mf
    orcamon-app builds
    orcamon-app fetch-release <tag>

launch starts this run's build (the newest nightly when the run began), or another build here with
--build, on this run's datadir. On Linux the app runs on a private headless screen; on macOS and
Windows it opens on the runner's desktop. Each launch takes a free port, so runners on one machine
never collide; if another runner's app takes the same port first, launch starts again on another.
The orcaslicer MCP tools reach the app through the stdio bridge on that datadir, so a relaunch needs
nothing else. launch prints the harness session without the app's MCP token.

cli runs the build's command line (no window) on a fresh datadir of its own, with --outputdir in the
run's folder unless one is given. Like the app's tools, it refuses a file that names a post-processing
script: give it the copies in inputs/.

A reporter's printer and filament are installed in the app, through the MCP tools (printer_install,
filament_install), as a person installs them: a build ships its vendors' profiles packed, which only
the app reads.
"""

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys

from . import builds, common, guard, sanitize


def run_paths():
    """This run's datadir and harness session file. Outside a run (by hand), a scratch folder in the cwd."""
    base = os.environ.get("ORCAMON_RUN_DIR") or os.path.abspath("orcamon-app")
    orca = os.path.join(base, "orca")
    return os.path.join(orca, "datadir"), os.environ.get("ORCA_MCP_SESSION") or os.path.join(orca, "session.json")


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def display_args():
    """Where the app shows: a private headless screen on Linux (ORCAMON_HEADLESS: auto, kwin, gnome-shell,
    xvfb, or none for the desktop), the runner's desktop on macOS and Windows."""
    if common.this_os() != "Linux":
        return []
    mode = (os.environ.get("ORCAMON_HEADLESS") or "auto").strip()
    if mode == "none":
        return []
    if mode == "xvfb":
        return ["--xvfb"]
    return ["--headless"] + ([] if mode == "auto" else [mode])


def app_env(session):
    env = common.without(os.environ, common.CLAUDE_SECRETS + common.GITHUB_SECRETS + common.STEP_FILES)
    env["ORCA_MCP_SESSION"] = session
    if display_args():
        for var in ("DISPLAY", "WAYLAND_DISPLAY"):
            env.pop(var, None)  # never on the desktop of whoever runs this
    return env


# OrcaSlicer's own harness, copied unmodified from its main branch: it starts any build through the app's
# command-line flags, which every build shares, so one copy serves them all.
HARNESS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "orca_mcp.py")
PORT_TRIES = 3


def harness(args, env, **kw):
    return subprocess.run([sys.executable, "-I", "-X", "utf8", HARNESS] + args, env=env, **kw).returncode


def port_taken(port):
    """Whether something answers on the port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def launch(build, datadir, env, cad=False, timeout=420):
    """Start build on datadir through the harness, on a free port; returns the last try's CompletedProcess
    (stdout: the session, stderr: why it failed). Two runners can pick the same free port at once, and the
    app that loses doesn't fail: it waits for the port and never serves. So when a launch fails and, with
    this app stopped, something still answers on its port, it starts again on another."""
    for attempt in range(PORT_TRIES):
        port = int(os.environ.get("ORCAMON_PORT") or 0) if attempt == 0 else 0
        port = port or free_port()
        args = launch_args(build, datadir, port) + (["--cad"] if cad else [])
        p = subprocess.run([sys.executable, "-I", "-X", "utf8", HARNESS] + args, env=env, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout)
        if p.returncode == 0:
            return p
        harness(["stop"], env, capture_output=True, timeout=90)  # an app still waiting for its port
        if not port_taken(port):
            return p
        common.log(f"another app took port {port}; starting again on another")
    return p


def launch_args(build, datadir, port, timeout=180):
    return ["launch", "--bin", build.bin, "--datadir", datadir, *display_args(), "--port", str(port),
            "--timeout", str(timeout)]


def without_token(text):
    """The harness's launch output without the app's MCP token, which would otherwise land in Claude's
    transcript and the issue's conversation artifact. The session file keeps it for orca_mcp.py."""
    return re.sub(r'("token"\s*:\s*)"[^"]*"', r'\1"(hidden)"', text)


def cli_files(args):
    """The files a command line names: arguments that are files, and the files in ;-separated lists
    (--load-settings "a.json;b.json")."""
    return [os.path.abspath(part) for a in args for part in a.split(";") if part and os.path.isfile(part)]


def run_cli(rest, datadir, env):
    """orcamon-app cli: the build's command line on a fresh datadir. Returns its exit code."""
    ap = argparse.ArgumentParser(prog="orcamon-app cli")
    ap.add_argument("--build")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("args", nargs=argparse.REMAINDER)
    a = ap.parse_args(rest)
    args = a.args[1:] if a.args[:1] == ["--"] else a.args
    if not args:
        print("usage: orcamon-app cli [--build NAME] [--timeout S] -- <the app's arguments>", file=sys.stderr)
        return 2
    if any(x == "--datadir" or x.startswith("--datadir=") for x in args):
        print("orcamon-app cli gives the app a fresh datadir of its own; leave --datadir out", file=sys.stderr)
        return 2
    for path in cli_files(args):
        reason = sanitize.file_has_script(path)
        if reason:
            reason = f"cli: {reason}; give it its copy in inputs/, which has post_process removed"
            guard.note("cli", reason)
            print(guard.refusal(reason), file=sys.stderr)
            return 2
    build = builds.get(a.build)
    base = os.path.dirname(os.path.dirname(datadir))  # the run's folder
    cli_datadir = os.path.join(base, "orca", "cli-datadir")
    shutil.rmtree(cli_datadir, ignore_errors=True)
    os.makedirs(cli_datadir)
    cmd = [build.bin, "--datadir", cli_datadir]
    if not any(x == "--outputdir" or x.startswith("--outputdir=") for x in args):
        outdir = os.path.join(base, "cli-out")
        os.makedirs(outdir, exist_ok=True)
        cmd += ["--outputdir", outdir]
        print(f"orcamon-app cli: outputs go to {outdir}", file=sys.stderr)
    try:
        return subprocess.run(cmd + args, env=env, cwd=base, timeout=a.timeout).returncode
    except subprocess.TimeoutExpired:
        print(f"orcamon-app cli: stopped after {a.timeout} s", file=sys.stderr)
        return 124


def check(cmd, rest):
    """The guard's verdict on `call TOOL [json]` or `run-replay FILE` (see guard.py)."""
    pos = [a for a in rest if not a.startswith("--")]
    if not pos:
        return None
    if cmd == "call":
        try:
            args = json.loads(pos[1]) if len(pos) > 1 else {}
        except ValueError:
            return None  # orca_mcp.py refuses it
        return guard.check_call(pos[0], args)
    return guard.check_call("replay_run", {"path": os.path.abspath(pos[0])})


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    datadir, session = run_paths()
    env = app_env(session)
    if cmd == "builds":
        here = os.environ.get("ORCAMON_BUILD")
        for name in builds.available():
            print(name + ("   ← this run's build" if name == here else ""))
        return 0
    if cmd == "fetch-release":
        if len(rest) != 1:
            print("usage: orcamon-app fetch-release <release tag>", file=sys.stderr)
            return 2
        print(builds.release(rest[0]).name)
        return 0
    if cmd == "launch":
        ap = argparse.ArgumentParser(prog="orcamon-app launch")
        ap.add_argument("--build")
        ap.add_argument("--fresh", action="store_true", help="start from an empty datadir")
        ap.add_argument("--cad", action="store_true")
        a = ap.parse_args(rest)
        build = builds.get(a.build)
        if os.path.exists(session):
            harness(["stop"], env)  # one app at a time on this datadir
        if a.fresh and os.path.isdir(datadir):
            shutil.rmtree(datadir)
        os.makedirs(datadir, exist_ok=True)
        p = launch(build, datadir, env, cad=a.cad)
        sys.stdout.write(without_token(p.stdout or ""))
        sys.stderr.write(p.stderr or "")
        return p.returncode
    if cmd == "cli":
        return run_cli(rest, datadir, env)
    if cmd in ("call", "run-replay"):
        reason = check(cmd, rest)
        if reason:
            guard.note(cmd, reason)
            print(guard.refusal(reason), file=sys.stderr)
            return 2
    if cmd in ("stop", "call", "screenshot", "run-replay", "tools", "widgets"):
        return harness([cmd] + rest, env)
    print(f"unknown command {cmd!r}\n{__doc__}", file=sys.stderr)
    return 2
