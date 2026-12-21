"""orcamon-app: Claude's handle on OrcaSlicer during a run, a wrapper around the build's orca_mcp.py.

    orcamon-app launch [--build NAME] [--fresh] [--printer "<model>@<nozzle>" --vendor V] [--filament F] [--cad]
    orcamon-app stop
    orcamon-app call TOOL ['<json args>'] [--wait]
    orcamon-app screenshot /abs/out.png [--target main|canvas|dialog]
    orcamon-app run-replay /abs/replay.json [--out /abs/dir]
    orcamon-app builds
    orcamon-app fetch-release v2.5.4

launch starts this run's build (the newest nightly when the run began), or another build here with
--build, on this run's datadir. On Linux the app runs on a private headless screen; on macOS and
Windows it opens on the runner's desktop. Each launch takes a free port, so runners on one machine
never collide. The orcaslicer MCP tools reach the app through the stdio bridge on that datadir, so a
relaunch needs nothing else.
"""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys

from . import builds, common, guard


def run_paths():
    """This run's datadir and harness session file. Outside a run (by hand), a scratch folder in the cwd."""
    base = os.environ.get("ORCAMON_RUN_DIR") or os.path.abspath("orcamon-app")
    orca = os.path.join(base, "orca")
    return os.path.join(orca, "datadir"), os.environ.get("ORCA_MCP_SESSION") or os.path.join(orca, "session.json")


def launched_file(session):
    return os.path.join(os.path.dirname(session), "launched-build.txt")


def current_build(session):
    """The build last launched on this datadir, else the run's."""
    try:
        with open(launched_file(session), encoding="utf-8") as f:
            return builds.get(f.read().strip())
    except OSError:
        return builds.get()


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
    env = common.without(os.environ, common.CLAUDE_SECRETS + common.GITHUB_SECRETS)
    env["ORCA_MCP_SESSION"] = session
    if display_args():
        for var in ("DISPLAY", "WAYLAND_DISPLAY"):
            env.pop(var, None)  # never on the desktop of whoever runs this
    return env


def harness(build, args, env, **kw):
    return subprocess.run([sys.executable, "-I", "-X", "utf8", build.harness] + args, env=env, **kw).returncode


def launch_args(build, datadir, port, timeout=180):
    return ["launch", "--bin", build.bin, "--datadir", datadir, *display_args(), "--port", str(port),
            "--timeout", str(timeout)]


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
            print("usage: orcamon-app fetch-release v2.5.4", file=sys.stderr)
            return 2
        print(builds.release(rest[0]).name)
        return 0
    if cmd == "launch":
        ap = argparse.ArgumentParser(prog="orcamon-app launch")
        ap.add_argument("--build")
        ap.add_argument("--fresh", action="store_true", help="start from an empty datadir")
        ap.add_argument("--printer")
        ap.add_argument("--vendor")
        ap.add_argument("--filament")
        ap.add_argument("--cad", action="store_true")
        a = ap.parse_args(rest)
        build = builds.get(a.build)
        if os.path.exists(session):
            harness(current_build(session), ["stop"], env)  # one app at a time on this datadir
        if a.fresh and os.path.isdir(datadir):
            shutil.rmtree(datadir)
        os.makedirs(datadir, exist_ok=True)
        common.write_text(launched_file(session), build.name + "\n")
        args = launch_args(build, datadir, os.environ.get("ORCAMON_PORT") or free_port())
        for flag in ("printer", "vendor", "filament"):
            if getattr(a, flag):
                args += [f"--{flag}", getattr(a, flag)]
        if a.cad:
            args.append("--cad")
        return harness(build, args, env)
    if cmd in ("call", "run-replay"):
        reason = check(cmd, rest)
        if reason:
            guard.note(cmd, reason)
            print(guard.refusal(reason), file=sys.stderr)
            return 2
    if cmd in ("stop", "call", "screenshot", "run-replay", "tools", "widgets"):
        return harness(current_build(session), [cmd] + rest, env)
    print(f"unknown command {cmd!r}\n{__doc__}", file=sys.stderr)
    return 2
