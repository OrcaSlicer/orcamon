"""The issue's conversation, carried from run to run as an Actions artifact, orcamon-conversation-<N>:

    hist_<N>.jsonl      the issue's history
    session-id.txt      the id of the issue's Claude Code session
    session/<id>.jsonl  the session, and session/<id>/ (its subagents and tool results)

No attachments (the next run downloads them again, from the machine's cache when it can) and no
screenshots or recordings (they are in the bot's comments). Any runner can continue any issue.

Dry runs keep a conversation of their own, orcamon-dry-conversation-<N>, which starts from the real one
when there is no dry one yet. So a run that posts never continues what a dry run did, or remembers a
comment nobody saw.

Anyone signed in to GitHub can download a public repository's artifacts, so every text file is
redacted (credential-like strings become [redacted]) before upload, and the upload is refused if one is
still there. With ORCAMON_CONVERSATIONS set (orcamon try), conversations are kept in that local folder
instead, one subfolder per issue.
"""

import glob
import os
import re
import shutil
import tempfile
import zipfile

from . import common, github, hist

SESSION_ID_FILE = "session-id.txt"
SESSION_ID = re.compile(r"[0-9A-Fa-f-]{8,64}")
REDACTED = "[redacted]"


def artifact_name(number, dry=False):
    return f"orcamon-{'dry-' if dry else ''}conversation-{int(number)}"


def only_dry_runs(folder, number):
    """Whether a conversation's history has dry runs' publishes and no real one: a dry run's conversation,
    saved under the real name before dry runs had their own."""
    published = [r for r in hist.read(os.path.join(folder, f"hist_{int(number)}.jsonl")) if r.get("type") == "published"]
    return bool(published) and all(r.get("dry_run") for r in published)


def local_store():
    return os.environ.get("ORCAMON_CONVERSATIONS") or None


# ---- the session ---------------------------------------------------------------------------------

def projects_dir():
    """Where this run's Claude Code keeps sessions, one folder per working folder."""
    return os.path.join(common.claude_dir(), "projects")


def project_key(path):
    """Claude Code's folder name for a working folder: each character that isn't a letter or a digit
    becomes '-' (/tmp/om/18460 → -tmp-om-18460)."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def session_file(idir, sid):
    """The session's file, or None. If Claude Code named its folder its own way, look in every folder."""
    path = os.path.join(projects_dir(), project_key(os.path.realpath(idir)), f"{sid}.jsonl")
    if os.path.isfile(path):
        return path
    found = glob.glob(os.path.join(glob.escape(projects_dir()), "*", f"{sid}.jsonl"))
    return found[0] if found else None


def read_session_id(idir):
    try:
        with open(os.path.join(idir, SESSION_ID_FILE), encoding="utf-8") as f:
            sid = f.read().strip()
    except OSError:
        return None
    return sid if SESSION_ID.fullmatch(sid) else None


def write_session_id(idir, sid):
    common.write_text(os.path.join(idir, SESSION_ID_FILE), sid + "\n")


# ---- restore -------------------------------------------------------------------------------------

def _safe_extract(zip_path, dest):
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            parts = name.replace("\\", "/").split("/")
            if name.startswith(("/", "\\")) or ".." in parts or ":" in parts[0]:
                raise OSError(f"unsafe path in the conversation: {name}")
        z.extractall(dest)


def _place(src, number, idir):
    """Put a conversation folder's files where the run uses them. Returns the session id, or None."""
    os.makedirs(idir, exist_ok=True)
    for name in (f"hist_{int(number)}.jsonl", SESSION_ID_FILE):
        if os.path.isfile(os.path.join(src, name)):
            shutil.copyfile(os.path.join(src, name), os.path.join(idir, name))
    sid = read_session_id(idir)
    if sid and os.path.isfile(os.path.join(src, "session", f"{sid}.jsonl")):
        folder = os.path.join(projects_dir(), project_key(os.path.realpath(idir)))
        os.makedirs(folder, exist_ok=True)
        shutil.copyfile(os.path.join(src, "session", f"{sid}.jsonl"), os.path.join(folder, f"{sid}.jsonl"))
        if os.path.isdir(os.path.join(src, "session", sid)):
            shutil.copytree(os.path.join(src, "session", sid), os.path.join(folder, sid), dirs_exist_ok=True)
    return sid


def restore(repo, number, idir):
    """Bring the issue's latest conversation into this run. Returns what was found, for the log."""
    store = local_store()
    if store:
        src = os.path.join(store, str(int(number)))
        if not os.path.isdir(src):
            return "none yet"
        sid = _place(src, number, idir)
        return f"from {src}" + ("" if sid else " (no session)")
    dry = common.dry_run()
    names = [artifact_name(number, dry=True), artifact_name(number)] if dry else [artifact_name(number)]
    art, ignored = None, 0
    try:
        for name in names:
            for candidate in github.artifacts(repo, name):
                if github.saved_by_orcamon(repo, candidate):
                    art = candidate
                    break
                ignored += 1
            if art:
                break
    except (github.GitHubError, OSError) as e:
        return f"none: the artifact list failed ({e})"
    note = f"; ignored {ignored} artifact(s) not saved by orcamon's workflow" if ignored else ""
    if not art:
        return "none yet" + note
    with tempfile.TemporaryDirectory() as tmp:
        try:
            github.download_artifact(repo, art["id"], os.path.join(tmp, "c.zip"))
            _safe_extract(os.path.join(tmp, "c.zip"), os.path.join(tmp, "x"))
        except (github.GitHubError, OSError, zipfile.BadZipFile) as e:
            return f"none: artifact {art['id']} could not be read ({e})"
        if not dry and only_dry_runs(os.path.join(tmp, "x"), number):
            return f"none: artifact {art['id']} holds dry runs only" + note
        sid = _place(os.path.join(tmp, "x"), number, idir)
    return f"artifact {art['id']} of {art.get('created_at', '?')}" + ("" if sid else " (no session)") + note


# ---- pack ----------------------------------------------------------------------------------------

def redact(text, extra=()):
    """text with credential-like strings, and any of the extra values, replaced."""
    text = common.SECRET_RE.sub(REDACTED, text)
    for value in extra:
        if value and len(value) >= 8:
            text = text.replace(value, REDACTED)
    return text


def _redact_file(path, extra):
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return True  # not text: checked as bytes below
    clean = redact(text, extra)
    if clean != text:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(clean)
    return True


def _leaks(path, extra):
    with open(path, "rb") as f:
        data = f.read()
    text = data.decode("utf-8", "replace")
    return bool(common.SECRET_RE.search(text)) or any(v and len(v) >= 8 and v in text for v in extra)


def pack(number, idir, max_mb=None):
    """Gather the conversation into <home>/conversation/, redacted and checked; with ORCAMON_CONVERSATIONS,
    copy it there too. Returns the folder, or None when it must not be uploaded."""
    out = common.conversation_dir()
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    for name in (f"hist_{int(number)}.jsonl", SESSION_ID_FILE):
        if os.path.isfile(os.path.join(idir, name)):
            shutil.copyfile(os.path.join(idir, name), os.path.join(out, name))
    sid = read_session_id(idir)
    path = session_file(idir, sid) if sid else None
    if path:
        os.makedirs(os.path.join(out, "session"))
        shutil.copyfile(path, os.path.join(out, "session", f"{sid}.jsonl"))
        sub = os.path.join(os.path.dirname(path), sid)
        if os.path.isdir(sub):
            shutil.copytree(sub, os.path.join(out, "session", sid))
    extra = [os.environ.get(v, "") for v in common.CLAUDE_SECRETS + common.GITHUB_SECRETS]
    files = [os.path.join(d, f) for d, _, fs in os.walk(out) for f in fs]
    for f in files:
        _redact_file(f, extra)
    leaking = [os.path.relpath(f, out) for f in files if _leaks(f, extra)]
    if leaking:
        common.log(f"not keeping the conversation: {leaking[0]} still holds a credential after redaction")
        shutil.rmtree(out, ignore_errors=True)
        return None
    size = sum(os.path.getsize(f) for f in files)
    limit = (max_mb or common.env_int("ORCAMON_MAX_CONVERSATION_MB", 300)) << 20
    if size > limit and os.path.isdir(os.path.join(out, "session")):
        common.log(f"the session is {size >> 20} MB, over {limit >> 20} MB: keeping only the history; "
                   "the next run starts a new session")
        shutil.rmtree(os.path.join(out, "session"))
        if os.path.exists(os.path.join(out, SESSION_ID_FILE)):
            os.unlink(os.path.join(out, SESSION_ID_FILE))
    store = local_store()
    if store:
        dest = os.path.join(store, str(int(number)))
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(out, dest)
    return out


def records(idir, number):
    return hist.read(os.path.join(idir, f"hist_{int(number)}.jsonl"))
