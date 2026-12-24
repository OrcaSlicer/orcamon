"""Verify and film: run Claude's replay.json in a fresh OrcaSlicer, independently of Claude.

The replay ends with an expect that asserts the correct behaviour, so on a build with the bug it must
fail exactly there, with an expect reason. That, and only that, is "verified". The run is recorded
(H.264 MP4, captions on) for the report.

The recording is public, and OrcaSlicer's pop-ups show full paths ("Exported successfully"). So the check runs
on copies: the app's data folder, the replay and the files it uses are in a folder whose path names neither the
machine's account nor the runner. A recording is not kept when the replay names such a path all the same, when a
pop-up shows one at its end, or when OrcaSlicer can't say.
"""

import json
import os
import re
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
    """A new folder for the check, with a path that says nothing about this machine. The system's own temporary
    folder won't do: on Windows it is in the account's profile."""
    base = os.environ.get("ProgramData") or "C:\\ProgramData" if common.this_os() == "Windows" else "/tmp"
    return tempfile.mkdtemp(prefix="orcaslicer-", dir=base)


def strings(value, change):
    """value with change applied to every string in it."""
    if isinstance(value, str):
        return change(value)
    if isinstance(value, list):
        return [strings(v, change) for v in value]
    if isinstance(value, dict):
        return {k: strings(v, change) for k, v in value.items()}
    return value


def move_replay(replay, rdir, folder):
    """Copy the replay into folder, with the files it uses and every path into the issue's folder pointing to
    the copies: OrcaSlicer shows the paths it is given. Returns the copy's path, and whether it can show a path of
    this machine all the same: in an argument, once its variables are filled in, or in a replay that it runs."""
    idir = os.path.dirname(os.path.dirname(rdir))
    moved = f"{folder}/issue".replace("\\", "/")  # a slash works on every OS, also inside a script's strings
    roots = {idir, os.path.realpath(idir)}
    roots |= {r.replace(os.sep, "/") for r in roots} | {r.replace("\\", "\\\\") for r in roots}
    roots = sorted(roots, key=len, reverse=True)
    others = []

    def change(text):
        for root in roots:
            text = text.replace(root, moved)
        return text

    def bring(text):
        """Make each path in text that is in the issue's folder exist in the copy: its file, or the folder the
        replay may write it to."""
        inside = "|".join(map(re.escape, roots))
        for path in {text} | set(re.findall(rf"(?:{inside})[^\"'\n]*", text)):
            there = change(path)
            if there == path or not os.path.normpath(there).startswith(os.path.normpath(moved) + os.sep):
                continue
            os.makedirs(there if os.path.isdir(path) else os.path.dirname(there), exist_ok=True)
            private = os.path.realpath(path).startswith(os.path.join(os.path.realpath(rdir), "orca") + os.sep)
            if os.path.isfile(path) and not private:  # orca/ holds the app's data and its session
                shutil.copyfile(path, there)
                if there.lower().endswith(".json"):
                    others.append(there)
        return text
    replay = guard.expand(replay, rdir, {})
    variables = replay["vars"] if isinstance(replay.get("vars"), dict) else {}
    strings(guard.expand(replay, None, variables), bring)
    path = f"{moved}/{os.path.relpath(rdir, idir)}/replay.json".replace("\\", "/")
    replay = strings(replay, change)
    common.write_json(path, replay)
    shown = [json.dumps(guard.expand(replay, None, strings(variables, change)), ensure_ascii=False)]
    for other in others:
        with open(other, encoding="utf-8", errors="replace") as f:
            shown.append(f.read())
    return path, any(map(common.names_machine, shown))


def shows_machine(env):
    """Whether a pop-up on OrcaSlicer's screen shows such a path; yes, too, when it can't say."""
    rc, stdout, _ = _harness(["call", "app_state", "{}"], env, 60)
    notes = (_json_prefix(stdout) or {}).get("notifications") if rc == 0 else None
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
    out = {"ran": False, "build": build.name, "verified": False, "video": None, "screenshot": None}
    replay = common.read_json(os.path.join(rdir, "replay.json"))
    if not isinstance(replay, dict):
        return dict(out, outcome="error", detail="no readable replay.json")
    reason = guard.check_replay(replay, rdir)
    if reason:  # Claude wrote this replay after reading untrusted text: never run what the guard refuses
        return dict(out, outcome="refused", detail=f"the guard refused the replay ({reason})")
    media = {"video": "repro.mp4", "screenshot": "verify-final.png"}
    for name in media.values():  # only this check's own, never one Claude left
        if os.path.lexists(os.path.join(rdir, name)):
            os.unlink(os.path.join(rdir, name))
    folder, may_post = None, False
    try:
        folder = neutral_folder()
        path, named = move_replay(replay, rdir, folder)
        # A pop-up can come and go during the replay, so a recording of one that names such a path isn't posted.
        may_post = _check(rdir, build, mark, replay, path, os.path.join(folder, "data"), out) and not named
    except (OSError, ValueError) as e:  # ValueError: a path no system takes
        out.setdefault("outcome", "error")
        out.setdefault("detail", f"{type(e).__name__}: {getattr(e, 'strerror', None) or e}")
    finally:
        for key, name in media.items():
            if os.path.isfile(os.path.join(rdir, name)):
                if may_post:
                    out[key] = name  # publish posts only what is named here
                else:
                    try:
                        os.unlink(os.path.join(rdir, name))
                    except OSError:
                        common.log(f"verify: {name} couldn't be removed; it isn't posted")
        if folder:
            log = os.path.join(rdir, "orca", "verify-datadir", "log")  # what triage keeps of the check's app
            shutil.rmtree(log, ignore_errors=True)
            try:
                shutil.copytree(os.path.join(folder, "data", "log"), log)
            except (OSError, shutil.Error):
                pass  # the app never started
            common.rmtree(folder)
    return out


def _check(rdir, build, mark, replay, path, datadir, out):
    """Run the replay at path in a fresh app on datadir and record it, with the verdict into out. Returns whether
    the recording and the screenshot may be posted: no pop-up names this machine at the end."""
    os.makedirs(datadir)
    orca = os.path.join(rdir, "orca")
    os.makedirs(orca, exist_ok=True)
    env = dict(app.app_env(os.path.join(orca, "verify-session.json")), ORCAMON_MARK=mark)
    clean = False
    try:
        p = app.launch(build, datadir, env)
        if p.returncode != 0:
            out.update(outcome="error", detail=f"launch failed: {(p.stderr or '').strip()[-300:]}")
            return False
        out["ran"] = True
        rec = {"target": "main", "captions": True, "fps": 10, "max_dim": 1600, "max_seconds": 900,
               "encode": True, "codec": "h264", "save_path": os.path.join(rdir, "repro.mkv"), "overwrite": True}
        _harness(["call", "recording_start", json.dumps(rec)], env, 60)
        time.sleep(LEAD_S)
        _, stdout, _ = _harness(["run-replay", path, "--out", os.path.join(rdir, "verify")], env, 1200)
        result = _json_prefix(stdout)
        outcome, detail = classify(replay, result)
        out.update(outcome=outcome, detail=detail, verified=outcome == "verified",
                   failed_step=(result or {}).get("failed_step"), steps=len(replay.get("steps") or []))
        clean = not shows_machine(env)
        time.sleep(HOLD_S)
        finish_recording(env)
        _harness(["screenshot", os.path.join(rdir, "verify-final.png"), "--target", "main"], env, 60)
        if not clean:
            common.log("verify: the recording may show a path of this machine, so it isn't kept")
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
    return clean
