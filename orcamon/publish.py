"""publish: post the run's result on the issue. The work job's last step, with the job's GitHub token.

It first checks that nothing it relies on changed while Claude ran: this action's files must match the
digest prepare took before Claude started, and what it handles (the requests, the build) comes from
prepare's step outputs, never from a file Claude could edit. Then:

- Claude's record (verdict and comment) is checked and its text cleaned: no @mentions, links only to
  OrcaSlicer's GitHub, nothing that looks like a credential (texts.py);
- whether the issue will close on the result is decided again here, not taken from Claude;
- one comment is posted with the run's screenshots and recording, uploaded with ORCAMON_UPLOAD_TOKEN, the
  labels for the outcome are set, and each handled /bot orcamon command gets a 👍. The files a replay
  uses, which GitHub's attachment storage doesn't take, and any screenshot or recording it failed to take
  are kept with the run, and the comment links to it;
- when a merged fix is in the nightly the bot tested, the comment points to the nightly;
- a published record lists what was posted and the requests it handled;
- the conversation is packed for the next run, whatever happened;
- the job summary says what happened (report.py).

With ORCAMON_DRY_RUN the comment and its files go to <home>/out/ instead, and nothing is posted; the
summary shows the comment, and a preview page shows it with its files.
"""

import json
import os
import re
import shutil
import tempfile
import time
import zipfile

from . import builds, common, conversation, gate, github, hist, labels, prepare, report, sanitize, texts
from .texts import clean_text, leaks

STATUSES = ("out_of_scope", "cannot_test_here", "needs_info", "reproduced", "not_reproduced", "answered", "error")
# What a file of each kind has near its start, and where.
MAGIC = {".png": (0, b"\x89PNG\r\n"), ".jpg": (0, b"\xff\xd8\xff"), ".jpeg": (0, b"\xff\xd8\xff"), ".gif": (0, b"GIF8"),
         ".webp": (8, b"WEBP"), ".webm": (0, b"\x1aE\xdf\xa3"), ".mp4": (4, b"ftyp"), ".mov": (4, b"ftyp")}
MAX_MEDIA = 50 << 20  # well over what a recording of a replay takes
OWN_MEDIA = ("repro.mp4", "verify-final.png")  # the replay check's, which only its verdict may post
# How a reference to a file starts, "![label](./" or "[label](./", with a label that ends within its paragraph.
REFERENCE = r"(!?\[((?:[^\]\n]|\n(?!\s*\n))*)\])\(\./"
MAX_BODY = 60_000
REPLAY_MARK = "<!-- replay -->"
# The files a replay loads that are zipped with it: models, projects and presets.
INPUT_EXT = (".stl", ".3mf", ".step", ".stp", ".obj", ".amf", ".ply", ".svg", ".json", ".ini")
MAX_INPUTS = 20 << 20
RECORDING = "**Recording** of the replay in a fresh OrcaSlicer:"
RECORDING_END = f"\n\n{RECORDING}\n"  # how a comment ends that the recording goes after
UPLOAD_PAUSE_S = 5
UPLOAD_BUDGET_S = 600  # no second try once the uploads have taken this long: the job's token expires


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
        said = record.get("comment") or ""
        if not isinstance(said, str) or (status != "answered" and not said.strip()):
            problems.append("comment must hold the comment to post")
    return problems


def is_media(path):
    """Whether path may be posted as a screenshot or a recording. Claude names these files and could have put
    anything under the name, so: a file of its own, no link; a kind its name says, by how it starts; and nothing
    that reads like a credential in its name or anywhere in its bytes. What a picture shows, or packs, isn't looked
    at. One that can't be read isn't posted, and doesn't keep the comment from going up."""
    kind = MAGIC.get(os.path.splitext(path)[1].lower())
    try:
        if not kind or os.path.islink(path) or not os.path.isfile(path) or leaks(os.path.basename(path)):
            return False
        with open(path, "rb") as f:
            content = f.read(MAX_MEDIA + 1)
    except OSError as e:
        common.log(f"not posting a picture or a video that can't be read: {type(e).__name__}")
        return False
    if len(content) > MAX_MEDIA:
        return False
    at, magic = kind
    return content[at:at + len(magic)] == magic and not leaks(content.decode("latin-1"))


def place_media(parts, edir, run):
    """The parts of Claude's cleaned text with each ./name they reference as ./<run>-name, the file's name in
    evidence/, and those files in order. A reference to a file that can't be posted would show as a broken image, so
    a space goes in its place, which can't join the text around it. No other reference is left, so with_media
    changes only these."""
    kept = []

    def place(m):
        name = m.group(3)
        path = os.path.join(edir, f"{run}-{name}")
        if ("/" in name or "\\" in name or name.lower() in OWN_MEDIA
                or not (path in kept or is_media(path))):
            return " "
        if path not in kept:
            kept.append(path)
        return f"{m.group(1)}(./{run}-{name})"
    return [re.sub(REFERENCE + r"([^)\s#]+)\)", place, part) for part in parts], kept


def issue_now(repo, number):
    """The issue as GitHub has it, or None when it can't say."""
    try:
        return github.get(f"repos/{repo}/issues/{number}")
    except (github.GitHubError, OSError):
        return None


def is_open(issue):
    return isinstance(issue, dict) and issue.get("state") == "open"


def will_close(record, issue, repo, number, fix=None, not_downloaded=()):
    """Whether the issue closes on this result unless someone objects or answers. It is decided here, not
    on Claude's word alone. When in doubt, no: the result is posted and the issue stays open. fix: the pull
    request that fixes the bug in the tested build (confirmed_fix), or True when the reporter has said that the
    problem is gone (confirmed_resolution).

    A response that leaves the last verdict standing (answered) closes the issue when it is to the reporter
    and that verdict was a request for information the issue still waits for. After a maintainer's request
    it closes nothing: they have taken the issue up.

    No result counts when the bot missed something the reporter gave: an attachment it couldn't download
    (not_downloaded), or a comment or an edit made while the run was going."""
    status = record["status"]
    if not is_open(issue) or status not in ("needs_info", "not_reproduced", "answered") or not_downloaded:
        return False
    if status == "not_reproduced":
        settled = not_reproduced_counts(record, issue, fix)
    else:
        # A question about a bug the bot has reproduced doesn't put the bug in doubt. `bug` says nothing
        # here: the issue form sets it on every report.
        names = [lbl.get("name") for lbl in issue.get("labels") or []]
        settled = labels.VERIFIED not in names and (
            status == "needs_info" or to_the_reporter() and waits_for_info(repo, number, names))
    return settled and not changed_since_read(repo, number, issue)


def to_the_reporter():
    """Whether the reporter's replies alone started this run, and no maintainer's command or run from the
    Actions page."""
    handled = requests_handled()
    return bool(handled) and all(r.startswith("reply-") for r in handled)


def waits_for_info(repo, number, names):
    """Whether the bot's last result asked the reporter for information, on an issue with the labels names
    that still carries that request's label."""
    if labels.NEEDS_INFO not in names:
        return False
    try:
        comments = github.get_all(f"repos/{repo}/issues/{number}/comments?per_page=100")
    except (github.GitHubError, OSError):
        return False
    at = labels.last_result(comments)
    return at is not None and labels.ANY_MARK.findall(comments[at].get("body") or "") == [labels.NEEDS_INFO_MARK]


def changed_since_read(repo, number, issue):
    """Whether a person commented, or the issue's text was edited, after the run read them for Claude.
    The auto-close workflow counts only what comes after the bot's comment, so it would miss these."""
    seen = common.read_json(common.issue_json(number))
    if not isinstance(seen, dict) or (seen.get("issue") or {}).get("body") != issue.get("body"):
        return True
    before = {c["id"]: c.get("body") for c in seen.get("comments") or []}
    try:
        comments = github.get_all(f"repos/{repo}/issues/{number}/comments?per_page=100")
    except (github.GitHubError, OSError):
        return True
    return any((c.get("user") or {}).get("type") != "Bot" and (c["id"] not in before or before[c["id"]] != c.get("body"))
               for c in comments)


def not_reproduced_counts(record, issue, fix):
    """Whether "could not reproduce" settles the report, checked again with what Claude has no say in: the
    issue form's own OS answer, and GitHub on what stands in for the file and the OS (fix: the merged fix, or
    True for the reporter's word that the problem is gone)."""
    here, listed = common.this_os(), gate.issue_oses(issue.get("body"))
    if not hist.not_reproduced_problems(record, here, fixed=False) and (not listed or here in listed):
        return True
    return fix is not None and not hist.not_reproduced_problems(record, here, fixed=True)


def confirmed_resolution(record, repo, number):
    """Whether the reporter has said that the problem no longer happens, in the comment Claude names (resolved_in)
    and GitHub confirms is theirs. That the comment says so is Claude's word: GitHub can't say."""
    return (record.get("status") == "not_reproduced" and bool(record.get("resolved_in"))
            and github.by_reporter(repo, record["resolved_in"], number))


def confirmed_fix(record, repo, build):
    """The pull request Claude names as the bug's fix (fixed_by), when GitHub confirms that it is merged and in
    the build the bot tested; else None. A bug that showed on that build isn't fixed by it. That the pull
    request is about this bug is Claude's word: GitHub can't say."""
    fix, commit = record.get("fixed_by"), builds.commit_of(build)
    if type(fix) is not int or fix < 1 or not commit or record.get("status") not in hist.FIXABLE:
        return None
    return fix if github.merged_into(repo, fix, commit) else None


def moved_on_from_request(records, run, status):
    """Whether this run's verdict replaces the bot's own request for information: its last posted result asked the
    reporter for something, and this one is a verdict that asks for nothing. Then the label that request put on
    comes off, so that the issue no longer reads as waiting for the reporter. A response that leaves the request
    standing (answered) changes nothing."""
    if status not in ("reproduced", "not_reproduced", "cannot_test_here", "out_of_scope"):
        return False
    verdicts = [r.get("status") for r in records if r.get("type") == "published" and not r.get("dry_run")
                and r.get("run") != str(run) and r.get("status") != "answered"]
    return bool(verdicts) and verdicts[-1] == "needs_info"


def design(record, repo):
    """Whether a reproduced bug works as designed: "ruled" when a maintainer's comment says so, "possible" when
    Claude thinks so or that comment can't be confirmed, else None."""
    if record.get("status") != "reproduced" or record.get("by_design") not in ("possible", "ruled"):
        return None
    return "ruled" if record["by_design"] == "ruled" and github.by_maintainer(repo, record.get("ruled_in")) else "possible"


def published_replay(path, idir, run):
    """(replay.json for others, the files it names by their name in it), or (None, {}) when there is none to post.
    Paths into the issue folder become ${replay_dir}/<file>, as a reader puts the files next to the replay."""
    replay = common.read_json(path)
    if replay is None:
        return None, {}
    root, files = os.path.realpath(idir), {}
    rdir = os.path.join(root, ".work", str(run))

    def inside(p):
        return os.path.normcase(os.path.realpath(p)).startswith(os.path.normcase(root) + os.sep)

    def fix(v):
        if isinstance(v, list):
            return [fix(x) for x in v]
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        full = v.replace("${replay_dir}", rdir) if isinstance(v, str) else ""
        if not os.path.isabs(full) or not inside(full):
            return v
        name = os.path.basename(full)
        # Triage has moved what lay at the top of the run's folder.
        for file in (full, os.path.join(root, "evidence", f"{run}-{name}")):
            if os.path.isfile(file) and inside(file):
                files.setdefault(name, os.path.realpath(file))
        return "${replay_dir}/" + name
    text = json.dumps(fix(replay), indent=2, ensure_ascii=False)
    if common.names_machine(text):  # in a script, say: it would tell where the bot runs, and run nowhere else
        common.log("the replay names a path of this machine, so it isn't posted")
        return None, {}
    # Nothing in it may read as one of the bot's marks or as a picture's place in the comment. Both can only be in
    # a JSON string, where the escape means the same character.
    return text.replace("<!--", "\\u003c!--").replace("](", "]\\u0028"), files


def file_leaks(path):
    """Why a file can't be posted because it holds something like a credential or a path of this machine, or None.
    A 3MF is a zip, so its entries are read one by one."""
    def why(content):
        text = content.decode("utf-8", "replace")
        return leaks(text) or ("it names a path of this machine" if common.names_machine(text) else None)
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                if any(i.file_size > MAX_INPUTS for i in zf.infolist()):
                    return "it is too large to check"
                return next((r for r in (why(zf.read(i)) for i in zf.infolist()) if r), None)
        with open(path, "rb") as f:
            return why(f.read(MAX_INPUTS + 1))
    except (OSError, zipfile.BadZipFile, RuntimeError) as e:
        return f"it can't be read ({e.__class__.__name__})"


def pack_inputs(files, idir, dest):
    """Zip the models, projects and presets a posted replay loads (files, by name), so a reader can run it: (the zip or
    None, whether the issue's own files were left out). The issue's own files are already on the issue,
    so they are the first to go when the zip would be too large. Never a reporter's original (it may run
    a script), anything in the app's folders, or a file that names a post-processing script or holds
    something like a credential."""
    root = os.path.realpath(idir)
    own = os.path.join(root, "inputs") + os.sep
    usable = {}
    for name, path in files.items():
        parts = os.path.relpath(path, root).split(os.sep)
        in_app = parts[0] == ".work" and "orca" in parts[2:3]  # .work/<run>/orca
        if not name.lower().endswith(INPUT_EXT) or ".originals" in parts or in_app:
            continue
        reason = sanitize.file_has_script(path) or file_leaks(path)
        if reason:
            common.log(f"not attaching {name}: {reason}")
            continue
        usable[name] = path
    if sum(map(os.path.getsize, usable.values())) > MAX_INPUTS:
        usable = {n: p for n, p in usable.items() if not p.startswith(own)}
    left_out = any(p.startswith(own) for n, p in files.items() if n not in usable)
    if not usable or sum(map(os.path.getsize, usable.values())) > MAX_INPUTS:
        return None, left_out
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, path in usable.items():
            zf.write(path, name)
    return dest, left_out


def artifacts_link(repo, run):
    """The files kept with the run. The run's id may carry its attempt (123-2), which its page doesn't."""
    return f"[this run's artifacts](https://github.com/{repo}/actions/runs/{str(run).split('-')[0]}#artifacts)"


def comment_link(repo, number, request_id):
    return f"https://github.com/{repo}/issues/{number}#issuecomment-{request_id}"


def compose(record, verify, edir, idir, run, build, repo=None, number=None, commands=(), closes=False,
            stays_open=True, fix=None, ruling=None, last_follow_up=False, resolved=False):
    """(body, attachments) of the comment. Its ./name references become ./<run>-name, the files in
    evidence/, until post_comment has their addresses. closes: the issue closes on this result unless
    someone objects or answers (will_close), so the comment says so. stays_open: the issue is open, so an
    out-of-scope comment may say that it stays so. fix: the merged pull request that fixes the bug in the
    tested nightly (confirmed_fix), so the comment asks the reporter to try the nightly. ruling: the maintainer's
    comment that says it works as designed (design), so this one opens with that. last_follow_up: the reporter's
    replies start no more runs after this one, so the comment says who takes it from here. resolved: the reporter
    has said that the problem is gone (confirmed_resolution), so the comment doesn't ask them to try the fix."""
    status = record["status"]
    if status == "out_of_scope":
        return texts.out_of_scope(record.get("scope_reason"), stays_open), []
    # The replay and its recording are posted only when the check confirms them: one that doesn't show
    # the bug would mislead whoever runs or watches it.
    confirmed = status == "reproduced" and bool((verify or {}).get("verified"))
    replay, used = published_replay(os.path.join(edir, f"{run}-replay.json"), idir, run) if confirmed else (None, {})
    block, inputs = "", None
    if replay and len(replay) < 30_000:
        inputs, left_out = pack_inputs(used, idir, os.path.join(edir, f"{run}-replay-inputs.zip"))
        files = ("put the files from the replay-inputs zip" + (" and the issue's own files" if left_out else "")
                 if inputs else "save the issue's files")
        block = ("<details><summary>replay.json (Action Replay, or <code>orca-slicer --run replay.json</code>; "
                 f"{files} next to it)</summary>\n\n```json\n" + replay.strip() + "\n```\n</details>")
    # Claude's text is cleaned in the two parts the replay goes between. Nothing is taken out of cleaned text without
    # a space in its place, as what is around it could join into a mention, a link or a mark.
    before, _, after = record["comment"].strip().partition(REPLAY_MARK)
    room = MAX_BODY - len(block) - 5000  # for the endings, and the pictures' addresses
    before = clean_text(before.rstrip())[:room]
    after = clean_text(after.replace(REPLAY_MARK, " ").strip())[:room - len(before)]
    (before, after), attachments = place_media((before, after), edir, run)
    if ruling:
        title, _, rest = before.partition("\n") if before.startswith("#") else ("", "", before)
        before = "\n\n".join(p for p in (title, texts.works_as_designed(ruling), rest.strip()) if p)
    body = "\n\n".join(p for p in (before, block, after) if p)
    handled = ""
    if commands and repo and number:
        links = ", ".join(f"[{i + 1}]({comment_link(repo, number, c)})" for i, c in enumerate(commands))
        handled = f"handled: {'request' if len(commands) == 1 else 'requests'} {links} · "
    footer = (f"<sub>orcamon · {build or 'nightly'} · {common.this_os()} {common.this_arch()} · {handled}"
              f"maintainers can rerun it with <code>/bot orcamon &lt;instructions&gt;</code></sub>")
    body += f"\n\n{texts.fixed_in_nightly(fix, confirmed=resolved)}" if fix else ""
    body += f"\n\n{texts.LAST_FOLLOW_UP}" if last_follow_up else ""
    body += "\n\n" + texts.ending(status, closes) + "\n\n" + footer
    # The check says whether its recording may be posted: a file of that name alone doesn't.
    video = os.path.join(edir, f"{run}-repro.mp4")
    video = video if confirmed and verify.get("video") and is_media(video) else None
    if inputs:
        body += (f"\n\n**The files the replay uses** are in {artifacts_link(repo, run)}, as "
                 f"`{os.path.basename(inputs)}` (GitHub asks you to sign in).")
    if video:  # the text doesn't show it, so it goes after the last line
        body += RECORDING_END
    attachments += [f for f in (video, inputs) if f]  # with_media looks for the recording after the pictures
    return body, attachments


# ---- GitHub --------------------------------------------------------------------------------------

def media_type(path):
    return report.MIME.get(os.path.splitext(path)[1].lower())


def twice(ask, deadline):
    """ask(), and once more after a pause when it fails for a reason that may pass, while there is time."""
    try:
        return ask()
    except (github.GitHubError, OSError) as e:
        status = getattr(e, "status", 0)
        if (400 <= status < 500 and status not in (408, 429)) or time.monotonic() + UPLOAD_PAUSE_S > deadline:
            raise
        common.log(f"trying again: {' '.join(str(e).split())[:200]}")
    time.sleep(UPLOAD_PAUSE_S)
    return ask()


def upload(repo, media):
    """Upload the comment's screenshots and recordings: the address of each one GitHub took. A file that fails
    for a passing reason, such as a server error, gets a second try."""
    token = os.environ.get("ORCAMON_UPLOAD_TOKEN")
    if not media:
        return {}
    if not token:
        common.log("no ORCAMON_UPLOAD_TOKEN: posting without the screenshots and recording")
        return {}
    urls, deadline = {}, time.monotonic() + UPLOAD_BUDGET_S
    try:
        repo_id = twice(lambda: github.get(f"repos/{repo}"), deadline)["id"]
    except (github.GitHubError, OSError) as e:
        common.log(f"could not attach the files: {' '.join(str(e).split())[:200]}")
        return {}
    for path in media:
        if time.monotonic() > deadline:
            common.log("the uploads took too long; the other files aren't attached")
            break
        try:
            urls[path] = twice(lambda: github.attach(repo_id, path, media_type(path), token), deadline)
        except (github.GitHubError, OSError) as e:
            hint = "; the token's account must be able to write to the repository" if getattr(e, "status", 0) == 404 else ""
            common.log(f"could not attach {os.path.basename(path)}: {' '.join(str(e).split())[:200]}{hint}")
    return urls


def keep_unattached(media, urls):
    """Put the files GitHub didn't take in a folder of their own, which the action keeps as an artifact of
    the run: the runner's own copy goes with the job. The artifact is public and holds the whole folder, so it
    is a new one, which Claude can't have put anything in. Returns the folder, or None when there are none or
    they can't be kept: the comment goes up all the same."""
    try:
        missing = [path for path in media if path not in urls and is_media(path)]
        if not missing:
            return None
        folder = tempfile.mkdtemp(prefix="unattached-", dir=common.home())
        for path in missing:
            shutil.copyfile(path, os.path.join(folder, os.path.basename(path)))
        return folder
    except OSError as e:
        common.log(f"could not keep the files that weren't attached: {type(e).__name__}")
        return None


def with_media(body, media, urls, where=None):
    """The comment with each file's address in place of its ./name, and the files its text doesn't show
    after the last line. In place of what has no address goes a space, which can't join the text around it into
    something else, and at the end a line that says so, and where to find it."""
    if media and media[-1] not in urls:  # a body that ends for a recording has it as its last file (compose)
        body = body.removesuffix(RECORDING_END)
    for path in media:
        name, url = os.path.basename(path), urls.get(path)
        ref = REFERENCE + re.escape(name) + r"\)"
        video = media_type(path).startswith("video/")
        if not url:
            body = re.sub(ref, " ", body)
            continue
        shown = re.search(ref, body)
        if video:  # GitHub shows a player for an address that is a paragraph of its own
            body = re.sub(r"(?m)^[ \t]*" + ref + r"[ \t]*$", f"\n{url}\n", body)
            body = re.sub(ref, lambda m: f"[{m.group(2) or name}]({url})", body)
        else:
            body = re.sub(ref, lambda m: f"{m.group(1)}({url})", body)
        if not shown:
            body = body.rstrip() + "\n\n" + (url if video else f"![{name}]({url})") + "\n"
    if len(urls) < len(media):
        body = body.rstrip() + ("\n\n<sub>" + ("Some of the" if urls else "The") +
                                " bot's screenshots and recordings could not be attached this time"
                                + (f"; they are in {where} (GitHub asks you to sign in)" if where else "") + ".</sub>")
    return body


def attach_media(repo, attachments, run):
    """Upload the comment's screenshots and recordings, and keep with the run those GitHub doesn't take: (the
    files, their addresses, where the kept ones are)."""
    media = [a for a in attachments if media_type(a)]
    urls = upload(repo, media)
    folder = keep_unattached(media, urls)
    common.set_output("unattached", folder or "")
    return media, urls, artifacts_link(repo, run) if folder else None


def post_comment(repo, number, body, media, urls, where):
    """Post the comment with what attach_media uploaded; (its URL, whether all files are in it). It goes up
    without the ones GitHub didn't take, so the result still reaches the issue."""
    body = with_media(body, media, urls, where)
    return github.comment(repo, number, body).get("html_url"), len(urls) == len(media)


# ---- integrity ---------------------------------------------------------------------------------------

def tampered():
    """Why the files publish relies on can't be trusted after Claude's step, or None."""
    want = os.environ.get("ORCAMON_ACTION_DIGEST")
    if want and prepare.action_digest() != want:
        return "this action's files changed while Claude ran"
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
                  claude_summary=checked_note((record or {}).get("summary") if isinstance(record, dict) else None))
    result["status"] = result["status"] or end.get("status")
    problems = validate(record)
    if problems:
        result["note"] = "Not posting: " + "; ".join(problems)
        common.log("not posting: " + "; ".join(problems))
        react("-1")
        return 1
    verify = hist.last(records, "verify", run) or {}
    if record["status"] == "error":
        result["note"] = "Nothing to post"
        common.log("status error: nothing to post")
        react("-1")
        return 0
    if not str(record.get("comment") or record.get("scope_reason") or "").strip():
        # An answer with nothing worth saying is this run's result, so its requests are handled.
        result["note"] = "Nothing to post"
        common.log(f"status {record['status']}: nothing to post")
        hist.append(hpath, {"type": "published", **({"dry_run": True} if dry else {}), "status": record["status"],
                            "labels": [], "handled": handled, "body": ""}, run)
        return 0
    build = os.environ.get("ORCAMON_BUILD")
    issue = issue_now(repo, number)
    missed = (hist.last(records, "fetch", run) or {}).get("not_downloaded") or ()
    fix = confirmed_fix(record, repo, build)  # asked once: the notice, the label and the advice go together
    by_design = design(record, repo)
    last = any(r.get("type") == "trigger" and r.get("run") == str(run) and r.get("last") for r in records)

    answered_request = [labels.NEEDS_INFO] if moved_on_from_request(records, run, record["status"]) else []

    def result_text(closes):
        """(the comment, its files, the labels to add and to take off)"""
        add, remove = labels.for_status(record["status"], closes, by_design)
        return (*compose(record, verify, edir, idir, run, build, repo, number, commands, closes=closes,
                         stays_open=is_open(issue), fix=fix, ruling=record["ruled_in"] if by_design == "ruled" else None,
                         last_follow_up=last, resolved=resolved),
                add, remove + answered_request)
    resolved = confirmed_resolution(record, repo, number)
    settled = fix or resolved or None
    closes = will_close(record, issue, repo, number, settled, missed)
    body, attachments, add, remove = result_text(closes)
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
    # The replay's files go up as an artifact of the run, which the comment links to.
    common.set_output("replay_inputs", next((a for a in attachments if not media_type(a)), ""))
    try:
        uploaded = attach_media(repo, attachments, run)
        # The uploads can take minutes, in which the issue may have moved on.
        if closes and not will_close(record, issue_now(repo, number), repo, number, settled, missed):
            body, attachments, add, remove = result_text(False)
            result.update(body=body, labels=add)
        url, complete = post_comment(repo, number, body, *uploaded)
        current = [lbl["name"] for lbl in github.get(f"repos/{repo}/issues/{number}").get("labels", [])]
        labels.apply(repo, number, current, add, remove)
    except (github.GitHubError, OSError) as e:
        result["note"] = "Posting failed; the publish step's log says why"
        common.log(f"posting failed: {str(e)[:300]}")
        react("-1")
        return 1
    if not complete:
        result["note"] = "Some screenshots or recordings are missing from it; the publish step's log says why"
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
        records = hist.read(hist.path_for(number))
        start, end = hist.last(records, "run_start", run) or {}, hist.last(records, "run_end", run) or {}
        usage = usage_line(start, end) if end.get("usage") else None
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
