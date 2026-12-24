"""orcamon lessons [--days 7] [--out lessons.md]: what recent runs learned, for the retrospective.

Reads the conversation artifacts of the issues that ran in the last days (OrcaSlicer's Actions
artifacts, orcamon-conversation-<N>) and writes, per issue, the outcome, the maintainers' requests and
Claude's lessons, into one Markdown file. The orcamon-retro skill folds them into knowledge/, and a
maintainer reviews that as a pull request. Needs GH_TOKEN (any token: the artifacts are public).
"""

import argparse
import datetime as dt
import os
import tempfile
import zipfile

from . import common, github, hist


def recent_artifacts(repo, days):
    cutoff = common.iso(common.utcnow() - dt.timedelta(days=days))
    recent = []
    for page in range(1, 20):
        data = github.get(f"repos/{repo}/actions/artifacts?per_page=100&page={page}")
        arts = (data or {}).get("artifacts") or []
        recent += [a for a in arts if (a.get("name") or "").startswith("orcamon-conversation-")
                   and not a.get("expired") and (a.get("created_at") or "") >= cutoff]
        if len(arts) < 100 or (arts and (arts[-1].get("created_at") or "") < cutoff):
            break
    newest = {}  # per issue, the newest that orcamon's own workflow saved
    for a in sorted(recent, key=lambda a: a["created_at"], reverse=True):
        if a["name"] not in newest and github.saved_by_orcamon(repo, a):
            newest[a["name"]] = a
    return sorted(newest.values(), key=lambda a: a["name"])


def summarize(number, records, since):
    lines = [f"## #{number}", ""]
    for r in records:
        if (r.get("ts") or "") < since:
            continue
        t = r.get("type")
        if t == "trigger" and r.get("kind") not in ("opened", "reply"):
            lines.append(f"- request ({r.get('kind')}, {r.get('by')}): {r.get('instructions')}")
        elif t == "claude":
            lines.append(f"- result: {r.get('status')}: {r.get('summary') or ''}")
            for lesson in r.get("lessons") or []:
                if isinstance(lesson, str) and not common.SECRET_RE.search(lesson):
                    lines.append(f"  - lesson: {lesson.strip()[:2000]}")
        elif t == "verify":
            lines.append(f"- replay check: {r.get('outcome')}: {r.get('detail')}")
        elif t == "run_end":
            lines.append(f"- run ended: {r.get('status')}, {r.get('duration_s')} s, {r.get('guard_refusals', 0)} guard refusal(s)")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="orcamon lessons")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--out", default="lessons.md")
    a = ap.parse_args(argv)
    repo = common.repo()
    since = common.iso(common.utcnow() - dt.timedelta(days=a.days))
    parts = [f"# What orcamon's runs learned since {since[:10]}\n"]
    arts = recent_artifacts(repo, a.days)
    with tempfile.TemporaryDirectory() as tmp:
        for art in arts:
            number = art["name"].rsplit("-", 1)[1]
            z = os.path.join(tmp, f"{number}.zip")
            try:
                github.download_artifact(repo, art["id"], z)
                with zipfile.ZipFile(z) as zf:
                    data = zf.read(f"hist_{number}.jsonl").decode("utf-8", "replace")
            except (github.GitHubError, OSError, KeyError, zipfile.BadZipFile) as e:
                parts.append(f"## #{number}\n\n(could not read its conversation: {e})\n")
                continue
            path = os.path.join(tmp, f"hist_{number}.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                f.write(data)
            parts.append(summarize(number, hist.read(path), since))
    common.write_text(a.out, "\n".join(parts))
    common.log(f"{len(arts)} issue(s) → {a.out}")
    return 0
