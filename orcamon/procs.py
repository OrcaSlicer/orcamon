"""Starting and stopping process trees, on Linux, macOS and Windows.

A process started here leads a group of its own (a new session on Linux and macOS, a new process group
on Windows), so it and everything it starts can be ended together. On Linux, processes that left the
group are found by the mark in their environment (ORCAMON_MARK=<run>). Whatever is still left when the
job ends, the runner ends.
"""

import os
import signal
import subprocess
import sys
import time

WINDOWS = sys.platform == "win32"


def group_kwargs():
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(proc, grace=10):
    """End proc and its descendants: politely first, then for good."""
    if proc.poll() is not None and WINDOWS:
        return
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except OSError:
                return
            deadline = time.time() + grace
            while time.time() < deadline and proc.poll() is None:
                time.sleep(0.2)
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass


def marked_pids(mark):
    """Linux: processes whose environment carries ORCAMON_MARK=<mark>, even in sessions of their own."""
    if not os.path.isdir("/proc"):
        return []
    needle = f"ORCAMON_MARK={mark}".encode()
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            with open(f"/proc/{pid}/environ", "rb") as f:
                if needle in f.read().split(b"\0"):
                    out.append(int(pid))
        except OSError:
            continue
    return out


def kill_marked(mark, grace=10):
    pids = marked_pids(mark)
    if not pids:  # marks are found on Linux only, and Windows has no SIGKILL
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        deadline = time.time() + grace
        while time.time() < deadline and (pids := [p for p in pids if os.path.exists(f"/proc/{p}")]):
            time.sleep(0.5)
        if not pids:
            return
