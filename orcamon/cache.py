"""The machine's cache, shared by every runner on it: builds, tools and downloads, each fetched once.

    <cache>/builds/<date>-<commit>/        a nightly, unpacked (builds.py)
    <cache>/tools/                         gh, at a pinned version; the Python for Claude's scripts
    <cache>/source/<commit>/               OrcaSlicer's source at a nightly's commit
    <cache>/downloads/<hash of url>/       issue attachments, as uploaded
    <cache>/skills/                        the orcaslicer-mcp-skills skill, by commit
    <cache>/locks/                         one lock file per thing being fetched

Several runners may want the same thing at once. The first takes the thing's lock and fetches it; the
others wait on the lock, then find it there. The locks are the OS's own (flock on Linux and macOS,
LockFileEx through msvcrt on Windows), so the OS lets go of them when a process dies: a killed job
never leaves a stale lock. A download goes to a temporary name first and is renamed into place once
checked, so nothing half-written is ever under its final name.
"""

import contextlib
import hashlib
import os
import sys
import time
import urllib.request

from . import common

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl


def root():
    if os.environ.get("ORCAMON_CACHE"):
        return os.path.abspath(os.path.expanduser(os.environ["ORCAMON_CACHE"]))
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        return os.path.join(base, "orcamon")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Caches/orcamon")
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "orcamon")


def path(*parts):
    return os.path.join(root(), *parts)


# ---- locks ---------------------------------------------------------------------------------------

class LockTimeout(OSError):
    pass


@contextlib.contextmanager
def file_lock(lock_path, timeout=1800, poll=0.5):
    """Hold an exclusive lock on lock_path (created if needed) for the with block."""
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    f = open(lock_path, "a+b")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                if sys.platform == "win32":
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise LockTimeout(f"waited {timeout} s for {os.path.basename(lock_path)}")
                time.sleep(poll)
        yield
    finally:
        try:
            if sys.platform == "win32":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        f.close()


def lock(name, timeout=1800):
    """The machine-wide lock called name."""
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)[:120]
    return file_lock(path("locks", safe + ".lock"), timeout)


# ---- downloads -----------------------------------------------------------------------------------

class DownloadError(OSError):
    pass


def fetch(url, dest, *, size=None, sha256=None, max_bytes=None, headers=None, timeout=120):
    """Download url to dest unless it is there: to a temporary name first, checked against size and
    sha256 (hex), then renamed. Holds dest's lock throughout, so two runners never fetch it twice.
    Returns dest."""
    if os.path.isfile(dest):
        return dest
    with lock("fetch-" + hashlib.sha1(os.path.abspath(dest).encode()).hexdigest()):
        if os.path.isfile(dest):  # another runner fetched it while this one waited
            return dest
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        part = f"{dest}.part-{os.getpid()}"
        h, got = hashlib.sha256(), 0
        req = urllib.request.Request(url, headers={"User-Agent": common.USER_AGENT, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
                length = int(r.headers.get("Content-Length") or 0)
                if max_bytes and length > max_bytes:
                    raise DownloadError(f"too large ({length} bytes)")
                while chunk := r.read(1 << 20):
                    got += len(chunk)
                    if max_bytes and got > max_bytes:
                        raise DownloadError(f"too large (over {max_bytes} bytes)")
                    f.write(chunk)
                    h.update(chunk)
            if size is not None and got != size:
                raise DownloadError(f"got {got} bytes, expected {size}")
            if sha256 and h.hexdigest() != sha256.lower():
                raise DownloadError("sha256 mismatch")
            os.replace(part, dest)
        finally:
            if os.path.exists(part):
                os.unlink(part)
    return dest


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


# ---- keeping it small ----------------------------------------------------------------------------

USED = ".last-used"


def touch(folder):
    """Note that folder was just used, for cleanup()."""
    try:
        with open(os.path.join(folder, USED), "w", encoding="utf-8") as f:
            f.write(common.iso(common.utcnow()) + "\n")
    except OSError:
        pass


def last_used(folder):
    try:
        return os.path.getmtime(os.path.join(folder, USED))
    except OSError:
        try:
            return os.path.getmtime(folder)
        except OSError:
            return 0


def cleanup(kind, keep_days, keep=(), now=None):
    """Remove the folders under <cache>/<kind> unused for keep_days days, but for those named in keep.
    A folder in use is skipped: each removal holds that folder's lock, which users take while they
    start it, and Windows refuses to delete a running program anyway. Its last use is read again under the
    lock, as another runner may have taken the folder up meanwhile. Returns the names removed."""
    base = path(kind)
    if keep_days <= 0 or not os.path.isdir(base):
        return []
    cutoff = (now or time.time()) - keep_days * 86400
    gone = []
    for name in sorted(os.listdir(base)):
        folder = os.path.join(base, name)
        if name in keep or not os.path.isdir(folder) or last_used(folder) >= cutoff:
            continue
        try:
            with lock(f"{kind}-{name}", timeout=1):
                if last_used(folder) >= cutoff:
                    continue
                common.rmtree(folder)
        except OSError:
            continue
        if not os.path.exists(folder):  # a running program's files stay on Windows
            gone.append(name)
    return gone
