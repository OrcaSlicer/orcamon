"""The GitHub REST API, with the standard library.

The token (GH_TOKEN, else GITHUB_TOKEN) goes as an "unredirected" header, so urllib never forwards it
when GitHub redirects a download to its storage host. Public data needs no token (60 requests an hour
without one), which keeps `orcamon try` by hand simple.
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import common

API = "https://api.github.com/"


class GitHubError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status


def token():
    return os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""


def _url(path):
    return path if path.startswith("https://") else API + path.lstrip("/")


def request(method, path, data=None, *, accept="application/vnd.github+json", timeout=60, raw=False):
    """(parsed JSON or bytes, response headers). Raises GitHubError for an HTTP error."""
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(_url(path), data=body, method=method,
                                 headers={"User-Agent": common.USER_AGENT, "Accept": accept,
                                          "X-GitHub-Api-Version": "2022-11-28"})
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if token():
        req.add_unredirected_header("Authorization", f"Bearer {token()}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            content = r.read()
            headers = r.headers
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "replace")
        raise GitHubError(e.code, detail) from None
    if raw:
        return content, headers
    return (json.loads(content) if content.strip() else None), headers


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


def latest_artifact(repo, name):
    """The newest unexpired artifact called name, or None."""
    data = get(f"repos/{repo}/actions/artifacts?name={quote(name)}&per_page=20")
    found = [a for a in (data or {}).get("artifacts", []) if not a.get("expired")]
    found.sort(key=lambda a: a.get("created_at") or "", reverse=True)
    return found[0] if found else None


def download_artifact(repo, artifact_id, dest):
    """The artifact's zip into dest. GitHub answers with a redirect to its storage, which gets no token."""
    content, _ = request("GET", f"repos/{repo}/actions/artifacts/{int(artifact_id)}/zip", raw=True, timeout=300)
    with open(dest, "wb") as f:
        f.write(content)
    return dest
