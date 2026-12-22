"""publish: post the run's result on the issue. The work job's last step, with the job's GitHub token.

It first checks that nothing it relies on changed while Claude ran: this action's files and gh must
match the digests prepare took before Claude started, and what it handles (the requests, the build)
comes from prepare's step outputs, never from a file Claude could edit. Then:

- Claude's record (verdict and comment) is checked and its text cleaned: no @mentions, links only to
  OrcaSlicer's GitHub, nothing that looks like a credential;
- one comment is posted with the run's screenshots and recording (gh issue comment --attach), the
  labels for the outcome are set, and each handled /bot orcamon command gets a 👍;
- a published record lists what was posted and the requests it handled;
- the conversation is packed for the next run, whatever happened;
- the job summary says what happened (report.py).

With ORCAMON_DRY_RUN the comment and its files go to <home>/out/ instead, and nothing is posted; the
summary shows the comment, and a preview page shows it with its files.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import zipfile

from . import common, conversation, github, hist, labels, prepare, report, sanitize

STATUSES = ("out_of_scope", "cannot_test_here", "needs_info", "reproduced", "not_reproduced", "error")
OUT_OF_SCOPE_TEXT = "Orca bot: not orcamon's business"
ATTACH_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".mov", ".webm")
ALLOWED_LINK = re.compile(r"^https://github\.com/(OrcaSlicer/|user-attachments/)")
MAX_BODY = 60_000
REPLAY_MARK = "<!-- replay -->"
# The files a replay loads that are zipped with it: models, projects and presets.
INPUT_EXT = (".stl", ".3mf", ".step", ".stp", ".obj", ".amf", ".ply", ".svg", ".json", ".ini")
MAX_INPUTS = 20 << 20  # GitHub takes attachments up to 25 MB


def validate(record):
    """Problems with Claude's record; empty when it can be published."""
    if not isinstance(record, dict):
        return ["Claude wrote no record for this run"]
    problems = []
    status = record.get("status")
    if status not in STATUSES:
        problems.append(f"status must be one of {', '.join(STATUSES)}")
    if status == "out_of_scope" and not record.get("scope_reason"):
        problems.append("an out_of_scope record needs a scope_reason")
    if status not in ("out_of_scope", "error"):
        if not isinstance(record.get("summary"), str):
            problems.append("summary must be a string")
        if not isinstance(record.get("comment"), str) or not record["comment"].strip():
            problems.append("comment must hold the comment to post")
    return problems


def clean_text(text):
    """No @mentions (nobody gets pinged by the bot) and links only to OrcaSlicer's GitHub."""
    text = re.sub(r"(?<![\w`/])@(?=[A-Za-z0-9])", "@​", text)

    def md_link(m):
        return m.group(0) if ALLOWED_LINK.match(m.group(2)) else m.group(1)
    text = re.sub(r"\[([^\]\n]*)\]\((https?://[^)\s]+)\)", md_link, text)

    def bare(m):
        url = m.group(0).rstrip(".,;:!?")
        return m.group(0) if ALLOWED_LINK.match(url) else "(link removed)" + m.group(0)[len(url):]
    return re.sub(r"(?<![(\w])https?://[^\s)<>\]]+", bare, text)


def local_refs(body, edir, run):
    """Media the body references as ./name: (kept, dropped) by whether evidence/<run>-name exists."""
    kept, dropped = [], []
    for m in re.finditer(r"\]\(\./([^)\s#]+)\)", body):
        name = m.group(1)
        ok = name.lower().endswith(ATTACH_EXT) and "/" not in name and os.path.isfile(os.path.join(edir, f"{run}-{name}"))
        (kept if ok else dropped).append(name)
    return kept, dropped


def outcome(result):
    """(post a comment?, labels to add, labels to take off) for a result. A reproduction is labelled
    whether or not the replay check confirms it: the screenshots and Claude's account are the evidence,
    and the replay is a bonus."""
    if result["status"] == "error":
        return False, [], []
    return (True,) + labels.for_status(result["status"])


def close_notice():
    """The end of a not-reproduced comment: the issue closes unless someone objects. The mark is what
    OrcaSlicer's auto-close workflow looks for."""
    return (f"{labels.CLOSE_MARK}\nThis issue will be closed automatically in {labels.CLOSE_DAYS} days.\n\n"
            "- If you agree, 👍 this comment.\n"
            "- To keep it open, 👎 this comment or reply, ideally with a project file or the steps that show "
            "the problem.")


def issue_closed(repo, number):
    """Whether the issue is closed now, as when a maintainer reruns the bot on one; False when GitHub
    can't say."""
    try:
        issue = github.get(f"repos/{repo}/issues/{number}")
    except (github.GitHubError, OSError):
        return False
    return isinstance(issue, dict) and issue.get("state") == "closed"


def leaks(text):
    """Why text must not be posted: it holds something that looks like a credential. Claude's text comes
    after reading untrusted issues, so this is checked, not trusted."""
    m = common.SECRET_RE.search(text)
    if m:
        return f"it contains something that looks like a credential ({m.group(0)[:10]}…)"
    for var in common.CLAUDE_SECRETS + common.GITHUB_SECRETS:
        value = os.environ.get(var) or ""
        if len(value) >= 8 and value in text:
            return f"it contains the value of {var}"
    return None


def published_replay(path, idir):
    """replay.json for others: paths into the issue folder become ${replay_dir}/<file>."""
    replay = common.read_json(path)
    if replay is None:
        return None
    root = os.path.normcase(os.path.realpath(idir))

    def fix(v):
        if isinstance(v, str) and os.path.isabs(v) and os.path.normcase(os.path.realpath(v)).startswith(root + os.sep):
            return "${replay_dir}/" + os.path.basename(v)
        if isinstance(v, list):
            return [fix(x) for x in v]
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        return v
    return json.dumps(fix(replay), indent=2, ensure_ascii=False)


def replay_files(path, idir):
    """The files in the issue folder that the replay at path names, in order."""
    replay = common.read_json(path)
    root = os.path.normcase(os.path.realpath(idir))
    found = []

    def walk(v):
        if isinstance(v, str) and os.path.isabs(v) and os.path.isfile(v):
            real = os.path.realpath(v)
            if os.path.normcase(real).startswith(root + os.sep) and real not in found:
                found.append(real)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
    walk(replay)
    return found


def file_leaks(path):
    """Why a file can't be posted because it holds something like a credential, or None. A 3MF is a zip,
    so its entries are read one by one."""
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                texts = (zf.read(i).decode("latin-1") for i in zf.infolist() if i.file_size <= MAX_INPUTS)
                return next((r for r in map(leaks, texts) if r), None)
        with open(path, "rb") as f:
            return leaks(f.read(MAX_INPUTS + 1).decode("latin-1"))
    except (OSError, zipfile.BadZipFile, RuntimeError) as e:
        return f"it can't be read ({e.__class__.__name__})"


def pack_inputs(files, idir, dest):
    """Zip the models, projects and presets a posted replay loads, so a reader can run it: (the zip or
    None, whether the issue's own files were left out). The issue's own files are already on the issue,
    so they are the first to go when the zip would be too large. Never a reporter's original (it may run
    a script), anything in the app's folders, or a file that names a post-processing script or holds
    something like a credential."""
    root = os.path.realpath(idir)
    own = os.path.join(root, "inputs") + os.sep
    usable = []
    for path in files:
        parts = os.path.relpath(path, root).split(os.sep)
        if not path.lower().endswith(INPUT_EXT) or ".originals" in parts or "orca" in parts:
            continue
        reason = sanitize.file_has_script(path) or file_leaks(path)
        if reason:
            common.log(f"not attaching {os.path.basename(path)}: {reason}")
            continue
        usable.append(path)
    left_out = False
    if sum(map(os.path.getsize, usable)) > MAX_INPUTS:
        left_out = any(p.startswith(own) for p in usable)
        usable = [p for p in usable if not p.startswith(own)]
    if not usable or sum(map(os.path.getsize, usable)) > MAX_INPUTS:
        return None, left_out
    names = {}
    for path in usable:  # the replay names each file by its base name, so the first of a name wins
        names.setdefault(os.path.basename(path), path)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, path in names.items():
            zf.write(path, name)
    return dest, left_out


def comment_link(repo, number, request_id):
    return f"https://github.com/{repo}/issues/{number}#issuecomment-{request_id}"


def compose(record, verify, edir, idir, run, build, repo=None, number=None, commands=(), closed=False):
    """(body, attachments) of the comment. Its ./name references become ./<run>-name, the files in
    evidence/, so the body file must be written there. A closed issue gets no auto-close notice: it
    would promise to close what is closed already."""
    status = record["status"]
    if status == "out_of_scope":
        return OUT_OF_SCOPE_TEXT, []
    body = clean_text(record["comment"].strip())
    kept, dropped = local_refs(body, edir, run)
    for name in dropped:  # a reference to a file that isn't there would show as a broken image
        body = re.sub(r"!?\[[^\]]*\]\(\./" + re.escape(name) + r"\)\n?", "", body)
    for name in kept:
        body = body.replace(f"](./{name})", f"](./{run}-{name})")
    # The replay and its recording are posted only when the check confirms them: one that doesn't show
    # the bug would mislead whoever runs or watches it.
    confirmed = status == "reproduced" and bool((verify or {}).get("verified"))
    replay_path = os.path.join(edir, f"{run}-replay.json")
    replay = published_replay(replay_path, idir) if confirmed else None
    block, inputs = "", None
    if replay and len(replay) < 30_000:
        inputs, left_out = pack_inputs(replay_files(replay_path, idir), idir,
                                       os.path.join(edir, f"{run}-replay-inputs.zip"))
        files = ("put the files from the attached replay-inputs zip" + (" and the issue's own files" if left_out else "")
                 if inputs else "save the issue's files")
        block = ("<details><summary>replay.json (Action Replay, or <code>orca-slicer --run replay.json</code>; "
                 f"{files} next to it)</summary>\n\n```json\n" + replay.strip() + "\n```\n</details>")
    body = body.replace(REPLAY_MARK, block) if REPLAY_MARK in body else (body + ("\n\n" + block if block else ""))
    handled = ""
    if commands and repo and number:
        links = ", ".join(f"[{i + 1}]({comment_link(repo, number, c)})" for i, c in enumerate(commands))
        handled = f"handled: {'request' if len(commands) == 1 else 'requests'} {links} · "
    footer = (f"<sub>orcamon · {build or 'nightly'} · {common.this_os()} {common.this_arch()} · {handled}"
              f"maintainers can rerun it with <code>/bot orcamon &lt;instructions&gt;</code></sub>")
    notice = "\n\n" + close_notice() if status == "not_reproduced" and not closed else ""
    body = body[:MAX_BODY - 2000] + notice + "\n\n" + footer
    attachments = [os.path.join(edir, f"{run}-{n}") for n in dict.fromkeys(kept)]
    video = os.path.join(edir, f"{run}-repro.mp4")
    video = video if confirmed and os.path.isfile(video) else None
    # gh appends the attachments the text doesn't show after its last line, in this order.
    if video and inputs:
        body += "\n\n**Recording** of the replay in a fresh OrcaSlicer, and the files the replay uses:\n"
    elif video:
        body += "\n\n**Recording** of the replay in a fresh OrcaSlicer:\n"
    elif inputs:
        body += "\n\n**The files the replay uses:**\n"
    attachments += [f for f in (video, inputs) if f]
    return body, attachments


# ---- GitHub --------------------------------------------------------------------------------------

def post_comment(gh, repo, number, body_file, attachments):
    """Post with gh, which uploads the attachments; the comment's URL. If GitHub refuses the attachments,
    post the text alone through the API, so the result still reaches the issue."""
    cmd = [gh, "issue", "comment", str(number), "-R", repo, "--body-file", body_file]
    for a in attachments:
        cmd += ["--attach", a]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode == 0:
        return p.stdout.strip().splitlines()[-1] if p.stdout.strip() else None
    common.log(f"gh could not post with attachments ({(p.stderr or p.stdout).strip()[:200]}); posting the text alone")
    with open(body_file, encoding="utf-8") as f:
        body = f.read()
    body = re.sub(r"!?\[[^\]]*\]\(\./[^)\s]+\)\n?", "", body)
    if attachments:
        body += "\n\n<sub>The bot's screenshots, recording and files could not be attached this time.</sub>"
    return github.comment(repo, number, body).get("html_url")


# ---- integrity ---------------------------------------------------------------------------------------

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def tampered():
    """Why the files publish relies on can't be trusted after Claude's step, or None."""
    want = os.environ.get("ORCAMON_ACTION_DIGEST")
    if want and prepare.action_digest() != want:
        return "this action's files changed while Claude ran"
    gh, gh_sha = os.environ.get("ORCAMON_GH"), os.environ.get("ORCAMON_GH_SHA256")
    if gh and gh_sha and (not os.path.isfile(gh) or sha256_file(gh) != gh_sha):
        return "gh changed while Claude ran"
    return None


# ---- the step ------------------------------------------------------------------------------------

def requests_handled():
    return [r for r in (os.environ.get("ORCAMON_REQUESTS") or "").split(",") if r]


def checked_note(text):
    """Claude's summary of its run, cleaned and checked like the comment, for the job summary; None when
    there is none or it can't be shown."""
    if not isinstance(text, str) or not text.strip():
        return None
    text = clean_text(text.strip())[:report.MAX_NOTE]
    return None if leaks(text) else text


def publish(number, run, repo, dry, result=None):
    """Post (or, in a dry run, write) the result. Returns 0 when it went up or there was nothing to post.
    What happened goes into result, for the job summary."""
    result = {} if result is None else result
    idir, edir, hpath = common.issue_dir(number), common.evidence_dir(number), hist.path_for(number)
    handled = requests_handled()
    commands = [r for r in handled if r.isdigit()]
    react = (lambda c: None) if dry else (lambda c: [github.react(repo, i, c) for i in commands])
    records = hist.read(hpath)
    record = hist.last(records, "claude", run)
    end = hist.last(records, "run_end", run) or {}
    result.update(status=(record or {}).get("status") if isinstance(record, dict) else None,
                  usage=end.get("usage"), claude_summary=checked_note((record or {}).get("summary")
                                                                      if isinstance(record, dict) else None))
    result["status"] = result["status"] or end.get("status")
    problems = validate(record)
    if problems:
        result["note"] = "Not posting: " + "; ".join(problems)
        common.log("not posting: " + "; ".join(problems))
        react("-1")
        return 1
    verify = hist.last(records, "verify", run) or {}
    post, add, remove = outcome(record)
    if not post:
        result["note"] = "Nothing to post"
        common.log(f"status {record['status']}: nothing to post")
        react("-1")
        return 0
    closed = record["status"] == "not_reproduced" and issue_closed(repo, number)
    body, attachments = compose(record, verify, edir, idir, run, os.environ.get("ORCAMON_BUILD"),
                                repo, number, commands, closed=closed)
    reason = leaks(body)
    if reason:
        result["note"] = f"Not posting: {reason}"
        common.log(f"not posting: {reason}")
        react("-1")
        return 1
    result.update(body=body, attachments=attachments, labels=add)
    if dry:
        out = common.out_dir()
        shutil.rmtree(out, ignore_errors=True)
        os.makedirs(out)
        common.write_text(os.path.join(out, "comment.md"), body + "\n")
        for a in attachments:
            shutil.copyfile(a, os.path.join(out, os.path.basename(a)))
        hist.append(hpath, {"type": "published", "dry_run": True, "status": record["status"], "labels": add,
                            "handled": handled, "body": body}, run)
        common.log(f"dry run: the comment is in out/comment.md with {len(attachments)} file(s); labels {add or 'none'}")
        return 0
    body_file = os.path.join(edir, f".post-{run}.md")  # in evidence/, where its ./ references point
    common.write_text(body_file, body + "\n")
    try:
        url = post_comment(os.environ.get("ORCAMON_GH") or "gh", repo, number, body_file, attachments)
        current = [lbl["name"] for lbl in github.get(f"repos/{repo}/issues/{number}").get("labels", [])]
        labels.apply(repo, number, current, add, remove)
    except (github.GitHubError, OSError) as e:
        result["note"] = "Posting failed; the publish step's log says why"
        common.log(f"posting failed: {str(e)[:300]}")
        react("-1")
        return 1
    finally:
        if os.path.exists(body_file):
            os.unlink(body_file)
    hist.append(hpath, {"type": "published", "status": record["status"], "comment_url": url, "labels": add,
                        "verified": bool(verify.get("verified")), "handled": handled, "body": body}, run)
    result["url"] = url
    react("+1")
    common.log(f"posted {url}; labels: {', '.join(add) or 'none'}")
    return 0


def write_report(number, run, repo, dry, result):
    """The job summary for the summary step, and a dry run's preview page; never stops publish."""
    from .triage import usage_line
    try:
        if dry and result.get("body") is not None:
            folder = os.path.join(common.home(), "preview")
            os.makedirs(folder, exist_ok=True)
            page = os.path.join(folder, f"orcamon-{number}-preview.html")
            common.write_text(page, report.preview_html(result["body"], result.get("attachments") or [], repo, number))
            common.set_output("preview", page)
        usage = usage_line(result["usage"]) if result.get("usage") else None
        common.write_text(report.summary_path(), report.summary_markdown(number, run, dry, result, usage))
    except (OSError, ValueError, KeyError) as e:
        common.log(f"no summary: {e}")


def main(argv=None):
    number, run, repo, dry = common.issue_number(), common.current_run(), common.repo(), common.dry_run()
    reason = tampered()
    if reason:
        common.die(f"not posting, and keeping nothing: {reason}")
    result = {}
    try:
        rc = publish(number, run, repo, dry, result)
    finally:
        write_report(number, run, repo, dry, result)
        packed = conversation.pack(number, common.issue_dir(number))
        common.set_output("conversation", packed or "")
        common.set_output("conversation_name", conversation.artifact_name(number, dry))
        if dry and os.path.isdir(common.out_dir()):
            common.set_output("out", common.out_dir())
    return rc
