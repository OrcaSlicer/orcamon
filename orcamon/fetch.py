"""The issue thread and its attachments, into the issue's folder.

prepare calls fetch_thread() at the start of a run; Claude calls `orcamon-fetch --url <link>` to take a
file from a related issue. Each writes into <home>/<N>/:

  issue.md             the issue and every comment, oldest first, NEW / EDITED since the last run marked;
                       then the issues and PRs the thread refers to, and its links to other sites
  inputs/              every attachment ready to load: archives unpacked, post-processing scripts removed
  inputs/.originals/   the attachments as uploaded (inputs/.index.jsonl lists them)
  .work/issue.json     the raw issue and comments, for the scripts

An attachment is downloaded once per machine, into the cache (downloads/<hash of its link>/), anonymously:
the repository is public, so no token travels with it.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.parse
import urllib.request
import zipfile

from . import cache, common, github, hist, sanitize

ATTACHMENT_RE = re.compile(
    r"https://(?:github\.com/user-attachments/(?:assets|files)/[^\s)\"'<>\]]+"
    r"|github\.com/[\w.-]+/[\w.-]+/files/\d+/[^\s)\"'<>\]]+"
    r"|user-images\.githubusercontent\.com/[^\s)\"'<>\]]+)")
LINK_RE = re.compile(r"https?://[^\s)\"'<>\]]+")
EXT_BY_TYPE = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp",
               "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm", "application/zip": ".zip",
               "text/plain": ".txt", "application/pdf": ".pdf"}
MAX_LINKED = 5
MAX_ROLE_CHECKS = 40  # commenters a run asks GitHub about, to tell the repository's people among them
# A zip's folder is named after the zip; one named like a file (bracket.3mf.zip) gets "-unzipped", so
# the folder is never mistaken for the file inside it.
FILE_SUFFIXES = sanitize.ZIP_SUFFIXES + sanitize.TEXT_SUFFIXES + (".stl", ".step", ".stp", ".obj", ".amf", ".svg")
BOT_PREFIXES = ("### 🤖 orcamon", "Orca bot:")


# ---- reading the thread --------------------------------------------------------------------------

def attachment_urls(text):
    out = []
    for m in ATTACHMENT_RE.finditer(text or ""):
        url = m.group(0).rstrip(".,;:!?")
        if url not in out:
            out.append(url)
    return out


def other_links(text):
    atts = set(attachment_urls(text))
    out = []
    for m in LINK_RE.finditer(text or ""):
        url = m.group(0).rstrip(".,;:!?")
        if url not in atts and url not in out:
            out.append(url)
    return out


def linked_numbers(text, repo, self_number):
    """Issue and PR numbers of this repo the text refers to: #123, owner/repo#123 or a URL."""
    owner_repo = re.escape(repo)
    found = []
    pats = [rf"(?<![\w/&])#(\d{{3,6}})\b", rf"\b{owner_repo}#(\d+)\b",
            rf"github\.com/{owner_repo}/(?:issues|pull)/(\d+)"]
    for pat in pats:
        for m in re.finditer(pat, text or ""):
            n = int(m.group(1))
            if n != self_number and n not in found:
                found.append(n)
    return found


def mark(created, updated, since):
    if since is None:
        return ""
    if common.parse_iso(created) > since:
        return " · NEW"
    if updated and common.parse_iso(updated) > since:
        return " · EDITED"
    return ""


def maintainers(repo, items):
    """The logins, among those who wrote items (the issue and its comments), of the repository's people
    (github.maintains). Each person is asked about once; those GitHub marks as contributors come first, as a member
    with a private membership shows as one, and after MAX_ROLE_CHECKS the rest go by GitHub's mark alone. So do
    all of them without a token, which the question takes, and once GitHub refuses to answer."""
    found, asked = set(), {}
    for item in items:
        u = item.get("user") or {}
        login, association = u.get("login"), item.get("author_association")
        if not login or u.get("type") == "Bot":
            continue
        if association in ("OWNER", "MEMBER", "COLLABORATOR"):
            found.add(login)
        else:
            asked.setdefault(login, association)
    by_mark = sorted((login for login in asked if login not in found), key=lambda login: asked[login] != "CONTRIBUTOR")
    for login in by_mark[:MAX_ROLE_CHECKS] if github.token() else ():
        try:
            if github.permission(repo, login) in github.WRITERS:
                found.add(login)
        except (github.GitHubError, OSError) as e:
            common.log(f"couldn't ask who can write to the repository ({str(e)[:120]}): going by GitHub's marks")
            break
    return found


def author(item, maintainers=()):
    u = item.get("user") or {}
    who = u.get("login", "?")
    tags = [item.get("author_association", "").lower() or "none"]
    if who in maintainers:
        tags.append("maintainer")
    if u.get("type") == "Bot":
        tags.append("bot")
    if (item.get("body") or "").lstrip().startswith(BOT_PREFIXES):
        tags.append("orcamon")
    return f"{who} ({', '.join(tags)})"


def render_issue(issue, comments, since, linked=(), links=(), maintainers=()):
    labels = ", ".join(lbl["name"] for lbl in issue.get("labels", [])) or "none"
    lines = [f"# #{issue['number']}: {issue['title']}", "",
             f"State: {issue['state']}{' (locked)' if issue.get('locked') else ''} · Labels: {labels} · "
             f"Author: {author(issue, maintainers)} · Opened: {issue['created_at']}"
             f"{mark(issue['created_at'], None, since)}", ""]
    if since is not None:
        lines += [f"NEW / EDITED marks what changed since the last run ({common.iso(since)}).", ""]
    lines += [(issue.get("body") or "(no description)").strip(), "", "---", f"## Comments ({len(comments)})", ""]
    for c in comments:
        lines += [f"### {author(c, maintainers)} · {c['created_at']}{mark(c['created_at'], c.get('updated_at'), since)}"
                  f" · comment {c['id']}", "", (c.get("body") or "").strip(), ""]
    if linked:
        lines += ["---", "## Issues and pull requests this thread refers to", ""]
        lines += [render_linked(item) for item in linked]
    lines += ["---", "## Links to other sites (not fetched)", ""]
    lines += [f"- {u}" for u in links] or ["(none)"]
    return "\n".join(lines).rstrip() + "\n"


def render_linked(item):
    kind = "Pull request" if item.get("pull_request") else "Issue"
    labels = ", ".join(lbl["name"] for lbl in item.get("labels", [])) or "none"
    body = (item.get("body") or "").strip()
    if len(body) > 6000:
        body = body[:6000] + "\n…(truncated)"
    body = re.sub(r"^(#+ )", r"#\1", body, flags=re.M)  # keep its headings below ours
    return (f"### {kind} #{item['number']}: {item['title']}\n\nState: {item['state']}"
            f"{' (' + item['state_reason'] + ')' if item.get('state_reason') else ''} · Labels: {labels}\n\n{body}\n")


# ---- attachments ---------------------------------------------------------------------------------

def safe_name(name):
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", urllib.parse.unquote(name)).strip(" .") or "file"
    return name[-120:]


def guess_name(url, content_type=None):
    """A file name for an attachment: the uploaded name for files, asset-<id>.<ext> for images and videos."""
    path = urllib.parse.urlparse(url).path
    parts = [p for p in path.split("/") if p]
    if "files" in parts and parts[-1] != parts[parts.index("files")]:
        return safe_name(parts[-1])
    stem = "asset-" + re.sub(r"[^A-Za-z0-9]", "", parts[-1] if parts else "x")[:12]
    ext = os.path.splitext(parts[-1])[1] if parts and "." in parts[-1] else ""
    if not ext and content_type:
        ext = EXT_BY_TYPE.get(content_type.split(";")[0].strip(), ".bin")
    return safe_name(stem + (ext or ""))


class Index:
    """inputs/.index.jsonl: one line per downloaded file, so a later run downloads only what is new.
    The files themselves, as uploaded, are in inputs/.originals/."""

    def __init__(self, inputs):
        self.inputs = inputs
        self.originals = os.path.join(inputs, ".originals")
        self.path = os.path.join(inputs, ".index.jsonl")
        self.entries = {}
        for rec in hist.read(self.path):
            if rec.get("url"):
                self.entries[rec["url"]] = rec

    def have(self, url):
        """The entry for url when its original is still there, unchanged."""
        e = self.entries.get(url)
        if not e or not e.get("file"):
            return None
        p = os.path.join(self.originals, e["file"])
        return e if os.path.isfile(p) and sha256_file(p) == e.get("sha256") else None

    def names(self, but=None):
        """File names taken by other URLs' downloads."""
        return {e.get("file") for u, e in self.entries.items() if u != but}

    def add(self, entry):
        self.entries[entry["url"]] = entry
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def download_one(url, folder, taken, max_bytes):
    """An attachment into folder, from the machine's cache, which downloads it the first time."""
    os.makedirs(folder, exist_ok=True)
    key = hashlib.sha1(url.encode()).hexdigest()[:16]
    cached = cache.path("downloads", key)
    with cache.lock(f"download-{key}"):
        meta = common.read_json(os.path.join(cached, "meta.json"))
        if not (meta and os.path.isfile(os.path.join(cached, meta.get("file", ""))) and meta.get("size", 0) <= max_bytes):
            shutil.rmtree(cached, ignore_errors=True)
            meta = _download(url, cached, max_bytes)
            common.write_json(os.path.join(cached, "meta.json"), meta)
    cache.touch(cached)
    name = meta["file"]
    if name in taken:
        stem, ext = os.path.splitext(name)
        name = f"{stem}-{key[:6]}{ext}"
    dest = os.path.join(folder, name)
    shutil.copyfile(os.path.join(cached, meta["file"]), dest)
    os.chmod(dest, 0o444)  # kept as uploaded
    return dict(meta, file=name)


def _download(url, folder, max_bytes):
    """Download an attachment anonymously (the repo is public, so no token travels with it)."""
    os.makedirs(folder, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": common.USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        length = int(r.headers.get("Content-Length") or 0)
        if length > max_bytes:
            raise OSError(f"too large ({length} bytes)")
        ctype = r.headers.get("Content-Type")
        name = guess_name(url, ctype)
        dest = os.path.join(folder, name)
        part = dest + ".part"
        h, got = hashlib.sha256(), 0
        try:
            with open(part, "wb") as f:
                while chunk := r.read(1 << 20):
                    got += len(chunk)
                    if got > max_bytes:
                        raise OSError(f"too large (over {max_bytes} bytes)")
                    f.write(chunk)
                    h.update(chunk)
            os.replace(part, dest)
        finally:
            if os.path.exists(part):
                os.unlink(part)
    return {"file": name, "size": got, "sha256": h.hexdigest(), "content_type": ctype}


def _rel(path, inputs):
    """A path under inputs/ as Claude sees it in its shell: with forward slashes, on Windows too."""
    return os.path.relpath(path, inputs).replace(os.sep, "/")


def _link(src, dest):
    """dest as a copy of the read-only original src. On Linux and macOS a hard link, which costs no space.
    On Windows a plain copy: a hard link would share the original's read-only flag, and Windows refuses
    to delete a read-only file, so neither Claude nor the run's cleanup could remove it."""
    if os.path.lexists(dest):
        os.unlink(dest)
    if sys.platform != "win32":
        try:
            os.link(src, dest)
            return
        except OSError:
            pass
    shutil.copyfile(src, dest)


def unpack(inputs, entry):
    """The loadable copy of an original, in inputs/: a 3MF or settings bundle always rewritten, and a
    settings file or G-code rewritten when it names a post-processing script; a zip unpacked into a
    folder, its contents cleaned the same way; anything else as it is. Notes what it did in the entry."""
    name = entry["file"]
    src = os.path.join(inputs, ".originals", name)
    low = name.lower()
    try:
        if low.endswith(sanitize.ZIP_SUFFIXES):
            dest = os.path.join(inputs, name)
            entry["post_process_removed"] = sanitize.sanitize_3mf(src, dest)
        elif low.endswith(sanitize.TEXT_SUFFIXES):
            dest = os.path.join(inputs, name)
            entry["post_process_removed"] = sanitize.sanitize_text(src, dest)
            if not entry["post_process_removed"]:
                _link(src, dest)
        elif low.endswith(".zip"):
            stem = os.path.splitext(name)[0]
            dest = os.path.join(inputs, stem + ("-unzipped" if stem.lower().endswith(FILE_SUFFIXES) else ""))
            shutil.rmtree(dest, ignore_errors=True)
            sanitize.safe_extract(src, dest)
            removed = []
            for root, _, files in os.walk(dest):
                for f in files:
                    p = os.path.join(root, f)
                    lf = f.lower()
                    if (lf.endswith(sanitize.ZIP_SUFFIXES) and sanitize.sanitize_3mf(p, p)) or \
                            (lf.endswith(sanitize.TEXT_SUFFIXES) and sanitize.sanitize_text(p, p)):
                        removed.append(_rel(p, inputs))
            entry["post_process_removed_in"] = removed
        else:
            dest = os.path.join(inputs, name)
            _link(src, dest)
        entry["copy"] = _rel(dest, inputs)
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        entry["unpack_error"] = str(e)[:200]
    return entry


def fetch_attachments(inputs, items, no_download=False):
    """items: [(url, source)]. Returns (entries, skipped) for this run."""
    os.makedirs(inputs, exist_ok=True)
    index = Index(inputs)
    max_file = common.env_int("ORCAMON_MAX_FILE_MB", 200) << 20
    budget = common.env_int("ORCAMON_MAX_ISSUE_MB", 1000) << 20
    budget -= sum(e.get("size", 0) for e in index.entries.values())
    got, skipped = [], []
    for url, source in items:
        cached = index.have(url)
        if cached:
            if not cached.get("copy") or not os.path.lexists(os.path.join(inputs, cached["copy"])):
                unpack(inputs, cached)  # the loadable copy went missing: make it again
            continue
        if no_download:
            skipped.append(url)
            continue
        entry = {"url": url, "source": source, "ts": common.iso(common.utcnow())}
        try:
            entry.update(download_one(url, index.originals, index.names(but=url), min(max_file, max(budget, 0))))
            budget -= entry["size"]
            unpack(inputs, entry)
        except OSError as e:
            entry["error"] = str(e)[:200]
            skipped.append(url)
            common.log(f"an attachment could not be downloaded ({type(e).__name__})")
            continue
        index.add(entry)
        got.append(entry)
    return got, skipped


def fetch_urls(inputs, urls, source):
    """orcamon-fetch --url: GitHub attachment links into inputs/, the path of each loadable file printed
    (every file inside, for an unpacked zip)."""
    bad = [u for u in urls if attachment_urls(u) != [u]]
    if bad:
        common.die("--url takes GitHub attachment links only (github.com/user-attachments/…, "
                   "github.com/<owner>/<repo>/files/…, user-images.githubusercontent.com/…)")
    got, skipped = fetch_attachments(inputs, [(u, source) for u in urls])
    index = Index(inputs)
    for url in urls:
        entry = index.have(url)
        if entry:
            path = os.path.join(inputs, entry.get("copy") or entry["file"])
            for root, _, files in os.walk(path) if os.path.isdir(path) else [(os.path.dirname(path), [], [os.path.basename(path)])]:
                for f in sorted(files):
                    print(os.path.join(root, f))
    common.log(f"{len(got)} downloaded, {len(urls) - len(got) - len(skipped)} already there"
               f"{f', {len(skipped)} failed' if skipped else ''}")
    return 1 if skipped else 0


# ---- the run -------------------------------------------------------------------------------------

def fetch_thread(number, repo, since):
    """Fetch the issue, its comments and the issues they refer to, write issue.md and issue.json, and
    bring every attachment into inputs/. Returns the fetch record for the history."""
    idir = common.issue_dir(number)
    issue = github.get(f"repos/{repo}/issues/{number}")
    comments = github.get_all(f"repos/{repo}/issues/{number}/comments?per_page=100")
    texts = [(issue.get("body") or "", "issue")] + [(c.get("body") or "", f"comment {c['id']}") for c in comments]
    everything = "\n".join(t for t, _ in texts)
    own = re.compile(rf"^https://github\.com/{re.escape(repo)}/(?:issues|pull)/\d+/?$")
    links = [u for u in other_links(everything) if not own.match(u)]  # those are rendered in full
    linked = []
    for n in linked_numbers(everything, repo, number)[:MAX_LINKED]:
        item = github.get_optional(f"repos/{repo}/issues/{n}")
        if item and item.get("number") == n:
            linked.append(item)
    common.write_json(common.issue_json(number), {"fetched_at": common.iso(common.utcnow()),
                                                  "issue": issue, "comments": comments})
    common.write_text(os.path.join(idir, "issue.md"),
                      render_issue(issue, comments, since, linked, links, maintainers(repo, [issue] + comments)))
    items = [(u, src) for t, src in texts for u in attachment_urls(t)]
    got, skipped = fetch_attachments(os.path.join(idir, "inputs"), items)
    changed = [c["id"] for c in comments if since is None
               or common.parse_iso(c["created_at"]) > since or common.parse_iso(c.get("updated_at") or c["created_at"]) > since]
    common.log(f"issue #{number}: {len(comments)} comments, {len(got)} attachments"
               f"{f', {len(skipped)} not downloaded' if skipped else ''}")
    return {"type": "fetch", "comments": len(comments), "new_or_edited_comments": changed,
            "inputs": [e.get("copy") or e["file"] for e in got], "not_downloaded": skipped,
            "linked": [i["number"] for i in linked]}


def main(argv=None):
    """orcamon-fetch --url <GitHub attachment link> [--url …] [--source TEXT]: Claude, during a run."""
    ap = argparse.ArgumentParser(prog="orcamon-fetch", description="Download GitHub attachment links into inputs/.")
    ap.add_argument("--url", action="append", default=[], metavar="LINK", required=True,
                    help="a GitHub attachment link (repeatable)")
    ap.add_argument("--source", default="a related issue", help="where the link came from")
    args = ap.parse_args(argv)
    number = common.issue_number()
    return fetch_urls(os.path.join(common.issue_dir(number), "inputs"), args.url, args.source)
