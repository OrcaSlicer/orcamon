"""The GitHub REST API, with the standard library.

The token (GH_TOKEN, else GITHUB_TOKEN) goes as an "unredirected" header, so urllib never forwards it
when GitHub redirects a download to its storage host. Public data needs no token (60 requests an hour
without one), which keeps `orcamon try` by hand simple.
"""

import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from . import common

API = "https://api.github.com/"
UPLOADS = "https://uploads.github.com/"
ATTACHMENT_RE = re.compile(r"https://github\.com/user-attachments/assets/[\w-]+")


class GitHubError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status


def token():
    return os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""


def _url(path):
    return path if path.startswith("https://") else API + path.lstrip("/")


def request(method, path, data=None, *, accept="application/vnd.github+json", timeout=60, raw=False, auth=None):
    """(parsed JSON or bytes, response headers). data goes as JSON, or as it is when it's bytes; auth is a
    token to use instead of the job's. Raises GitHubError for an HTTP error, and with status 0 for a reply
    that was cut short or isn't JSON; a connection that fails is an OSError."""
    body = data if data is None or isinstance(data, bytes) else json.dumps(data).encode()
    req = urllib.request.Request(_url(path), data=body, method=method,
                                 headers={"User-Agent": common.USER_AGENT, "Accept": accept,
                                          "X-GitHub-Api-Version": "2022-11-28"})
    if body is not None:
        req.add_header("Content-Type", "application/octet-stream" if isinstance(data, bytes) else "application/json")
    auth = auth or token()
    if auth:
        req.add_unredirected_header("Authorization", f"Bearer {auth}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            content = r.read()
            headers = r.headers
    except urllib.error.HTTPError as e:
        try:
            detail = e.read()[:300].decode("utf-8", "replace")
        except (http.client.HTTPException, OSError):
            detail = "(no details)"
        raise GitHubError(e.code, detail) from None
    except http.client.HTTPException as e:
        raise GitHubError(0, f"the reply was cut short ({type(e).__name__})") from None
    if raw:
        return content, headers
    try:
        return (json.loads(content) if content.strip() else None), headers
    except ValueError:
        raise GitHubError(0, "the reply isn't JSON") from None


def get(path, **kw):
    return request("GET", path, **kw)[0]


def get_optional(path):
    """get, or None when the thing doesn't exist (404, 410)."""
    try:
        return get(path)
    except GitHubError as e:
        if e.status in (404, 410):
            return None
        raise


def get_all(path, limit=3000):
    """Every item of a list, following the Link header."""
    url, out = _url(path), []
    while url and len(out) < limit:
        data, headers = request("GET", url)
        out.extend(data if isinstance(data, list) else [])
        link = headers.get("Link") or ""
        nxt = [p.split(";")[0].strip(" <>") for p in link.split(",") if 'rel="next"' in p]
        url = nxt[0] if nxt else None
    return out


def post(path, data):
    return request("POST", path, data)[0]


def delete(path):
    return request("DELETE", path)[0]


def quote(s):
    return urllib.parse.quote(s, safe="")


# ---- what orcamon does with it ------------------------------------------------------------------

WRITERS = ("admin", "maintain", "write")


def permission(repo, user):
    """The user's role on the repo: admin, maintain, write, triage, read or none."""
    try:
        data = get(f"repos/{repo}/collaborators/{quote(user)}/permission")
    except GitHubError as e:
        if e.status == 404:
            return "none"
        raise
    return (data or {}).get("role_name") or (data or {}).get("permission") or "none"


def comment(repo, number, body):
    return post(f"repos/{repo}/issues/{number}/comments", {"body": body})


def attach(repo_id, path, content_type, auth):
    """Upload an image or a video to GitHub's attachment storage, the request `gh issue comment --attach`
    makes; its address, for a comment to show. The storage takes nothing else (no zips), and only from a
    person's token whose account can write to the repository: a workflow's or an App's gets a 404. Until a
    comment shows the file, only people signed in can open it. A file takes a second or two, so a reply that
    takes minutes isn't worth waiting for."""
    query = urllib.parse.urlencode({"name": os.path.basename(path), "content_type": content_type,
                                    "repository_id": repo_id})
    with open(path, "rb") as f:
        reply, _ = request("POST", f"{UPLOADS}user-attachments/assets?{query}", f.read(), auth=auth, timeout=120)
    url = reply.get("url") if isinstance(reply, dict) else None
    if not isinstance(url, str) or not ATTACHMENT_RE.fullmatch(url):
        raise GitHubError(0, "the reply has no address for the file")
    return url


def react(repo, comment_id, content):
    """React to a comment; never fails the run."""
    try:
        post(f"repos/{repo}/issues/comments/{comment_id}/reactions", {"content": content})
    except (GitHubError, OSError) as e:
        common.log(f"could not react {content} ({e})")


def add_labels(repo, number, names):
    if names:
        post(f"repos/{repo}/issues/{number}/labels", {"labels": list(names)})


def remove_label(repo, number, name):
    try:
        delete(f"repos/{repo}/issues/{number}/labels/{quote(name)}")
    except GitHubError as e:
        if e.status != 404:
            raise


def linked_comment(repo, url):
    """(the issue's or pull request's number, the comment) that url links on repo: a person's comment that belongs to
    that issue, as GitHub has it. (None, None) when url isn't such a link, or GitHub can't say."""
    m = re.fullmatch(rf"https://github\.com/{re.escape(repo)}/(?:issues|pull)/(\d+)#issuecomment-(\d+)", str(url), re.I)
    if not m:
        return None, None
    try:
        data = get(f"repos/{repo}/issues/comments/{m.group(2)}") or {}
    except (GitHubError, OSError) as e:
        common.log(f"couldn't check who wrote comment {m.group(2)} ({str(e)[:120]})")
        return None, None
    if (data.get("user") or {}).get("type") != "User" or not str(data.get("issue_url")).endswith(f"/issues/{m.group(1)}"):
        return None, None
    return int(m.group(1)), data


def maintains(repo, user, association=None):
    """Whether user is one of repo's people. GitHub marks an owner, a member or a collaborator on what they write
    (association), but a member whose membership is private shows as a contributor to a token from outside the
    organization, as the bot's are. So the user's permission on the repo counts too: write and above. False when
    GitHub can't say."""
    if association in ("OWNER", "MEMBER", "COLLABORATOR"):
        return True
    try:
        return bool(user) and permission(repo, user) in WRITERS
    except (GitHubError, OSError) as e:
        common.log(f"couldn't check a commenter's permission ({str(e)[:120]})")
        return False


def by_maintainer(repo, url):
    """Whether url is a comment on an issue or a pull request of repo by one of its people (maintains). False when
    GitHub can't say."""
    _, data = linked_comment(repo, url)
    return bool(data) and maintains(repo, (data.get("user") or {}).get("login"), data.get("author_association"))


def by_reporter(repo, url, number):
    """Whether url is a comment on issue number of repo by the person who opened that issue. False when GitHub
    can't say."""
    linked, data = linked_comment(repo, url)
    if not data or linked != int(number):
        return False
    try:
        reporter = ((get(f"repos/{repo}/issues/{int(number)}") or {}).get("user") or {}).get("id")
    except (GitHubError, OSError) as e:
        common.log(f"couldn't check who opened #{number} ({str(e)[:120]})")
        return False
    return reporter is not None and (data.get("user") or {}).get("id") == reporter


def merged_into(repo, pull, commit):
    """Whether pull request pull is merged and commit contains it; False when GitHub can't say."""
    try:
        data = get(f"repos/{repo}/pulls/{int(pull)}")
        if not data.get("merged") or not data.get("merge_commit_sha"):
            return False
        compared = get(f"repos/{repo}/compare/{data['merge_commit_sha']}...{quote(commit)}?per_page=1")
        return compared.get("status") in ("ahead", "identical")
    except (GitHubError, OSError) as e:
        common.log(f"couldn't check whether #{pull} is in {commit} ({str(e)[:120]})")
        return False


def artifacts(repo, name):
    """The unexpired artifacts called name, newest first."""
    data = get(f"repos/{repo}/actions/artifacts?name={quote(name)}&per_page=100")
    found = [a for a in (data or {}).get("artifacts", []) if not a.get("expired")]
    found.sort(key=lambda a: a.get("created_at") or "", reverse=True)
    return found


ORCAMON_WORKFLOW = ".github/workflows/orcamon.yml"
ORCAMON_EVENTS = ("issues", "issue_comment", "workflow_dispatch")


def orcamon_workflow(repo):
    """(path, branch) of orcamon's workflow in repo: the one this job runs (GITHUB_WORKFLOW_REF), else
    orcamon.yml on main."""
    ref = os.environ.get("GITHUB_WORKFLOW_REF") or ""
    m = re.fullmatch(re.escape(repo) + r"/(.+)@refs/heads/(.+)", ref, re.I)
    return (m.group(1), m.group(2)) if m else (ORCAMON_WORKFLOW, "main")


def saved_by_orcamon(repo, artifact):
    """Whether orcamon's own workflow saved artifact: the run that made it ran that workflow, on the
    repository's own branch (not a fork's), for an issue, a comment or the Actions page. Any run in the
    repository can upload an artifact, a fork's pull request included, and a conversation planted under an
    issue's name would steer the bot's next run on that issue."""
    run_ref = artifact.get("workflow_run") or {}
    path, branch = orcamon_workflow(repo)
    if (not run_ref.get("id") or run_ref.get("head_repository_id") != run_ref.get("repository_id")
            or run_ref.get("head_branch") != branch):
        return False
    run = get_optional(f"repos/{repo}/actions/runs/{int(run_ref['id'])}")
    return (bool(run) and run.get("path") == path and run.get("event") in ORCAMON_EVENTS
            and ((run.get("head_repository") or {}).get("full_name") or "").lower() == repo.lower())


def download_artifact(repo, artifact_id, dest):
    """The artifact's zip into dest. GitHub answers with a redirect to its storage, which gets no token."""
    content, _ = request("GET", f"repos/{repo}/actions/artifacts/{int(artifact_id)}/zip", raw=True, timeout=300)
    with open(dest, "wb") as f:
        f.write(content)
    return dest
