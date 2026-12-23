"""What a run shows on its Actions page: the job summary, and for a dry run a preview of its comment.

publish writes the summary to <home>/summary.md as it ends, since only it knows what was posted. The
summary step, once the artifacts are up, puts their links in and hands it to the runner: a summary
shows images only from public addresses, and a dry run's files have none, so they are reached through
the preview, a page holding the comment with its screenshots and recording, uploaded as an unzipped
artifact that opens in the browser.

The summary is public like the comment, so what Claude wrote in it goes through publish's checks first.
"""

import base64
import html
import os
import re

from . import common, github

PLACEHOLDER = "https://orcamon.invalid/"  # where the comment's files are while GitHub renders it
LINKS_MARK = "<!-- orcamon-links -->"
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
        ".webp": "image/webp", ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
MAX_EMBED = 40 << 20
MAX_NOTE = 3000
STYLE = ("body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;max-width:920px;"
         "margin:2em auto;padding:0 1em;line-height:1.5;color:#1f2328}img,video{max-width:100%}"
         "pre{background:#f6f8fa;padding:1em;overflow:auto}header{color:#59636e;font-size:90%}")


def summary_path():
    return os.path.join(common.home(), "summary.md")


# ---- the preview ---------------------------------------------------------------------------------

def _data_uri(path):
    mime = MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
    with open(path, "rb") as f:
        return f"data:{mime};base64," + base64.b64encode(f.read()).decode("ascii")


def _media(path, alt=""):
    name = os.path.basename(path)
    if os.path.getsize(path) > MAX_EMBED:
        return f"<p><em>{html.escape(name)}: too large to show here</em></p>"
    kind = MIME.get(os.path.splitext(path)[1].lower(), "")
    if kind.startswith("video/"):
        return f'<video controls preload="metadata" src="{_data_uri(path)}"></video>'
    if not kind:  # a file to download, such as the replay's inputs
        return f'<p><a download="{html.escape(name)}" href="{_data_uri(path)}">{html.escape(name)}</a></p>'
    return f'<img alt="{html.escape(alt or name)}" src="{_data_uri(path)}">'


def render(markdown, repo):
    """The comment as GitHub shows it, through GitHub's Markdown API; plain text when that fails."""
    try:
        content, _ = github.request("POST", "markdown", {"text": markdown, "mode": "gfm", "context": repo},
                                    accept="text/html", raw=True)
        return content.decode("utf-8", "replace")
    except (github.GitHubError, OSError) as e:
        common.log(f"preview: GitHub couldn't render the comment ({str(e)[:120]}); showing it as text")
        return f"<pre>{html.escape(markdown)}</pre>"


def preview_html(body, attachments, repo, number):
    """A page with the comment as it would be posted and its files in place: the screenshots and the
    recording are embedded, so the page needs nothing else."""
    files = {os.path.basename(a): a for a in attachments}
    text = body
    for name in files:
        text = text.replace(f"](./{name})", f"]({PLACEHOLDER}{name})")
    page = render(text, repo)
    shown = set()

    def image(m):
        tag = m.group(0)
        name = next((n for n in files if f'data-canonical-src="{PLACEHOLDER}{n}"' in tag
                     or f'src="{PLACEHOLDER}{n}"' in tag), None)
        if not name:
            return tag
        shown.add(name)
        alt = re.search(r'alt="([^"]*)"', tag)
        return _media(files[name], html.unescape(alt.group(1)) if alt else "")

    # GitHub wraps each image in a link to its image proxy, which can't reach these files.
    page = re.sub(r'<a [^>]*href="https://camo\.githubusercontent\.com/[^"]*"[^>]*>\s*(<img [^>]*>)\s*</a>',
                  lambda m: m.group(1) if PLACEHOLDER in m.group(1) else m.group(0), page)
    page = re.sub(r"<img [^>]*>", image, page)
    page = re.sub(r'<a href="' + re.escape(PLACEHOLDER) + r'([^"]+)"[^>]*>(.*?)</a>',
                  lambda m: m.group(2), page)
    # Files the comment doesn't place, such as the recording, come after it, as publish posts them.
    rest = "".join(_media(path) for name, path in files.items() if name not in shown)
    title = f"orcamon #{number}: the comment it would post"
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            f"<style>{STYLE}</style></head><body>\n<header>orcamon · dry run · "
            f'<a href="https://github.com/{html.escape(repo)}/issues/{number}">#{number}</a> · '
            f"the comment it would post</header><hr>\n{page}\n{rest}\n</body></html>\n")


# ---- the summary ---------------------------------------------------------------------------------

def _plain_refs(body, run):
    """The comment for the summary: its ./ files can't show there, so each is named instead."""
    body = re.sub(r"!\[[^\]]*\]\(\./(?:" + re.escape(str(run)) + r"-)?([^)\s]+)\)", r"*[\1 is in the preview]*", body)
    return re.sub(r"\[([^\]]*)\]\(\./[^)\s]+\)", r"\1", body)


def summary_markdown(number, run, dry, outcome, usage_line):
    """The job summary. outcome is publish's: status, note, body, labels, url, claude_summary."""
    status = outcome.get("status") or "no result"
    lines = [f"### orcamon · #{number}" + (" · dry run" if dry else ""), ""]
    head = f"**{status}**"
    labels = outcome.get("labels") or []
    if outcome.get("url"):
        head += f": [posted]({outcome['url']})" + (f", labels added: {', '.join(labels)}" if labels else "")
    elif outcome.get("body") is not None:
        head += ": the comment below would be posted" + (f", with the labels {', '.join(labels)}" if labels else "")
    if outcome.get("note"):
        head += f". {outcome['note']}"
    lines += [head, "", LINKS_MARK, ""]
    if usage_line:
        lines += [usage_line, ""]
    if outcome.get("body") is not None and not outcome.get("url"):
        lines += ["---", "", _plain_refs(outcome["body"], run), "", "---", ""]
    if outcome.get("claude_summary"):
        lines += ["<details><summary>What Claude found</summary>", "", outcome["claude_summary"], "", "</details>", ""]
    return "\n".join(lines)


def links_line(preview_url, files_url):
    parts = []
    if preview_url:
        parts.append(f"**[Open the comment with its screenshots and recording]({preview_url})**")
    if files_url:
        parts.append(f"[all its files, zipped]({files_url})")
    return " · ".join(parts)


def main(argv=None):
    """The summary step: publish's summary, with the links to the artifacts uploaded since."""
    from . import publish
    reason = publish.tampered()
    if reason:
        common.summary(f"**orcamon**: nothing to show, {reason}")
        return 1
    try:
        with open(summary_path(), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        common.summary("**orcamon**: no result to show; the publish step's log says why")
        return 0
    links = links_line(os.environ.get("ORCAMON_PREVIEW_URL"), os.environ.get("ORCAMON_FILES_URL"))
    text = text.replace(LINKS_MARK + "\n\n", links + "\n\n" if links else "").replace(LINKS_MARK, links)
    common.summary(text)
    return 0
