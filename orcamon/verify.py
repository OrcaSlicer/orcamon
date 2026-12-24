"""Verify and film: run Claude's replay.json in a fresh OrcaSlicer, independently of Claude.

The replay ends with an expect that asserts the correct behaviour, so on a build with the bug it must
fail exactly there, with an expect reason. That, and only that, is "verified". The run is recorded
(H.264 MP4, captions on) for the report.

The recording is public, and OrcaSlicer's pop-ups show full paths ("Exported successfully"). So the app's
data folder, where a replay exports to, is in a folder whose path names neither the machine's account nor
the runner, and a recording that shows such a path all the same is not kept.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

from . import app, common, guard

ENCODE_TIMEOUT_S = 600
# A replay of a few tool calls runs in under a second, so the recording pauses on the app as the replay
# finds it and as the replay leaves it, long enough for a viewer to see both.
LEAD_S = 1
HOLD_S = 3


def classify(replay, result):
    """(outcome, detail): verified, passed (the bug didn't show), broken (failed elsewhere) or error."""
    if not isinstance(result, dict):
        return "error", "the replay produced no result"
    if result.get("passed"):
        return "passed", "every step passed: the bug did not show"
    last = len(replay.get("steps") or [])  # OrcaSlicer counts steps from 1
    failed = result.get("failed_step")
    step = next((s for s in result.get("steps") or [] if s.get("index") == failed), {})
    kind = (step.get("reason") or {}).get("kind")
    if failed == last and kind == "expect":
        return "verified", f"the final assertion failed as expected (step {failed}, {step.get('tool')})"
    return "broken", f"step {failed} ({step.get('tool')}) failed with reason {kind!r}, not the final assertion"


def _harness(args, env, timeout):
    p = subprocess.run([sys.executable, "-I", "-X", "utf8", app.HARNESS] + args, env=env, capture_output=True,
                       text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def _json_prefix(text):
    """The JSON object a harness command prints first (call may print text blocks after it)."""
    try:
        return json.JSONDecoder().raw_decode(text.strip())[0]
    except ValueError:
        return None


def neutral_folder():
    """A new folder for the check's app, with a path that says nothing about this machine. The system's own
    temporary folder won't do: on Windows it is in the account's profile."""
    base = os.environ.get("ProgramData") or "C:\\ProgramData" if common.this_os() == "Windows" else "/tmp"
    return tempfile.mkdtemp(prefix="orcaslicer-", dir=base)


def writes_here(replay):
    """Whether a step that doesn't load a file names a path of this machine, or one the replay fills in. It may
    write there, and OrcaSlicer then shows the full path in a pop-up that can be gone again by the end."""
    text = json.dumps([s for s in replay.get("steps") or [] if isinstance(s, dict) and s.get("tool") not in guard.LOADS],
                      ensure_ascii=False)
    return "${replay_dir}" in text or "${vars." in text or common.names_machine(text)


def shows_machine_path(env):
    """Whether a pop-up on OrcaSlicer's screen shows a path of this machine; yes, too, when it can't say."""
    _, stdout, _ = _harness(["call", "app_state", "{}"], env, 60)
    notes = (_json_prefix(stdout) or {}).get("notifications")
    return not isinstance(notes, list) or common.names_machine(json.dumps(notes, ensure_ascii=False))


def finish_recording(env):
    """Stop the recording and wait for its MP4. recording_stop replies while the MP4 is still being encoded, as
    a job under "encode", and stopping OrcaSlicer would cut that short."""
    _, stdout, _ = _harness(["call", "recording_stop", '{"silent": true}'], env, 120)
    job = ((_json_prefix(stdout) or {}).get("encode") or {}).get("job")
    if not job:
        common.log("verify: the recording was not encoded")
        return
    wait = {"for": "job", "job": job, "timeout_s": 45}  # --wait asks again until the job ends
    _harness(["call", "app_wait", json.dumps(wait), "--wait"], env, ENCODE_TIMEOUT_S)


def run(rdir, build, mark):
    """Verify the replay in rdir/replay.json with build (a builds.Build); returns the outcome for the
    history. The recording (repro.mp4) and the final screenshot (verify-final.png) are left in rdir."""
    replay_path = os.path.join(rdir, "replay.json")
    out = {"ran": False, "build": build.name, "verified": False}
    replay = common.read_json(replay_path)
    if not isinstance(replay, dict):
        out.update(outcome="error", detail="no readable replay.json")
        return out
    reason = guard.check_replay(replay, rdir)
    if reason:  # Claude wrote this replay after reading untrusted text: never run what the guard refuses
        out.update(outcome="refused", detail=f"the guard refused the replay ({reason})")
        return out
    orca = os.path.join(rdir, "orca")
    neutral, kept = neutral_folder(), os.path.join(orca, "verify-datadir")
    datadir = os.path.join(neutral, "data")
    os.makedirs(datadir)
    os.makedirs(orca, exist_ok=True)
    env = dict(app.app_env(os.path.join(orca, "verify-session.json")), ORCAMON_MARK=mark)
    video = os.path.join(rdir, "repro.mp4")
    for path in (video, os.path.join(rdir, "verify-final.png")):  # only this check's own, never one Claude left
        if os.path.lexists(path):
            os.unlink(path)
    path_shown = writes_here(replay)
    try:
        p = app.launch(build, datadir, env)
        if p.returncode != 0:
            out.update(outcome="error", detail=f"launch failed: {(p.stderr or '').strip()[-300:]}")
            return out
        out["ran"] = True
        rec = {"target": "main", "captions": True, "fps": 10, "max_dim": 1600, "max_seconds": 900,
               "encode": True, "codec": "h264", "save_path": os.path.join(rdir, "repro.mkv"), "overwrite": True}
        _harness(["call", "recording_start", json.dumps(rec)], env, 60)
        time.sleep(LEAD_S)
        rc, stdout, _ = _harness(["run-replay", replay_path, "--out", os.path.join(rdir, "verify")], env, 1200)
        result = _json_prefix(stdout)
        outcome, detail = classify(replay, result)
        out.update(outcome=outcome, detail=detail, verified=outcome == "verified",
                   failed_step=(result or {}).get("failed_step"), steps=len(replay.get("steps") or []))
        path_shown = path_shown or shows_machine_path(env)
        time.sleep(HOLD_S)
        finish_recording(env)
        _harness(["screenshot", os.path.join(rdir, "verify-final.png"), "--target", "main"], env, 60)
    except subprocess.TimeoutExpired as e:
        what = f"timed out: {' '.join(map(str, e.cmd[5:7]))}"
        if "outcome" in out:  # the verdict stands without its recording or screenshot
            common.log(f"verify: {what}")
        else:
            out.update(outcome="error", detail=what)
    finally:
        try:
            _harness(["stop"], env, 90)
        except subprocess.TimeoutExpired:
            pass
        if path_shown:
            common.log("verify: the recording may show a path of this machine, so it isn't kept")
            for name in ("repro.mp4", "verify-final.png"):
                if os.path.exists(os.path.join(rdir, name)):
                    os.unlink(os.path.join(rdir, name))
        out["video"] = "repro.mp4" if os.path.isfile(video) else None  # publish posts it only when it is named here
        shutil.rmtree(kept, ignore_errors=True)
        try:
            shutil.copytree(os.path.join(datadir, "log"), os.path.join(kept, "log"))  # evidence
        except OSError as e:  # such as when the app never started; the verdict stands without it
            common.log(f"verify: no log of OrcaSlicer kept ({type(e).__name__})")
        shutil.rmtree(neutral, ignore_errors=True)
        out["screenshot"] = "verify-final.png" if os.path.isfile(os.path.join(rdir, "verify-final.png")) else None
    return out
