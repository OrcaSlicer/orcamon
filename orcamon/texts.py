"""The texts the bot adds of its own, and the checks on any text it posts.

What Claude and Haiku write comes after reading untrusted issues, so it is cleaned and checked here
before it goes up, whichever job posts it.
"""

import html
import os
import re

from . import builds, common, labels

ALLOWED_LINK = re.compile(r"^https://github\.com/(OrcaSlicer/|user-attachments/)")
# What GitHub turns into a link: an address with a scheme, without one (//host) or starting with www.
ADDRESS = re.compile(r"(?:(?:https?:)?//|www\.)[^\s)<>\]]+", re.I)
MAX_REASON = 300


# ---- checks --------------------------------------------------------------------------------------

def _spelled_out(text):
    """text with the HTML entities for @ : / and . replaced by the characters: GitHub reads a mention or a link
    in them all the same."""
    def char(m):
        c = html.unescape(m.group(0).rstrip(";") + ";")
        return c if c in "@:/." else m.group(0)
    return re.sub(r"&(?:#\d+|#[xX][0-9a-fA-F]+|commat|colon|sol|period);?", char, text)


MENTION = re.compile(r"(?<![A-Za-z0-9])@(?=[A-Za-z0-9])")
CODE = re.compile(r"(?<![`\\])(`+)(?!`)([^\n]*?[^`\n])\1(?!`)")
FENCE = re.compile(r"^(`{3,}|~{3,})[^`\n]*\n(.*?)\n\1[`~]*[ \t]*$", re.M | re.S)
# Code written as an element of nothing but plain characters and entities: whatever Markdown is around it, it
# stays one element, and GitHub reads no mention in it.
ELEMENT = re.compile(r"((?<!\\)<code>(?:[ @&#;:/.0-9A-Za-z]|[^\x00-\x7f])*</code>"
                     r"|^<pre>(?:[ \n@&#;:/.0-9A-Za-z]|[^\x00-\x7f])*</pre>$)", re.M)
PLAIN_HTML = re.compile(r"</?(?:details|summary|code|pre|sub|sup|kbd|br)\s*/?>|<!-- replay -->")


def without_mentions(text):
    """text in which GitHub finds nobody to notify: an invisible character goes into each @mention. In code, the
    @ stays as it is, so that a preset's name ("CR-ABS @K2-all") still matches when it is copied, and the code
    becomes an HTML element: what backticks enclose depends on the Markdown around them, which can be made to
    look like code to this check and not to GitHub. HTML other than PLAIN_HTML could end or swallow such an
    element, so with any of it every @ is broken up."""
    text = _spelled_out(text)
    if re.search(r"<[A-Za-z/!?]", PLAIN_HTML.sub("", text)):
        return MENTION.sub("@\u200b", text)

    def element(tag, code):
        return f"<{tag}>" + "".join(c if c.isalnum() or c in " \n@:/." else f"&#{ord(c)};" for c in code) + f"</{tag}>"
    text = FENCE.sub(lambda m: element("pre", m[2]) if MENTION.search(m[2]) else m[0], text)
    text = CODE.sub(lambda m: element("code", m[2].strip()) if MENTION.search(m[2]) else m[0], text)
    parts = ELEMENT.split(text)  # what is between two elements, then an element, and so on
    return "".join(part if i % 2 else MENTION.sub("@\u200b", part) for i, part in enumerate(parts))


def clean_text(text):
    """No @mentions (nobody gets pinged by the bot), links only to OrcaSlicer's GitHub, and none of the
    bot's own hidden marks, which decide whether an issue closes."""
    text = re.sub(r"<!--\s*orcamon:.*?-->", "", _spelled_out(text), flags=re.S)

    def md_link(m):
        return m.group(0) if ALLOWED_LINK.match(m.group(2)) else m.group(1)
    text = re.sub(r"\[([^\]\n]*)\]\((https?://[^)\s]+)\)", md_link, text)

    def bare(m):
        url = m.group(0).rstrip(".,;:!?")
        return m.group(0) if ALLOWED_LINK.match(url) else "(link removed)" + m.group(0)[len(url):]
    # Last, as taking a link out changes what the Markdown around it means.
    return without_mentions(ADDRESS.sub(bare, text))


def leaks(text):
    """Why text must not be posted: it holds something that looks like a credential, as it is or written with
    HTML entities."""
    text += "\n" + html.unescape(text)
    m = common.SECRET_RE.search(text)
    if m:
        return f"it contains something that looks like a credential ({m.group(0)[:10]}…)"
    for var in common.CLAUDE_SECRETS + common.GITHUB_SECRETS:
        value = os.environ.get(var) or ""
        if len(value) >= 8 and value in text:
            return f"it contains the value of {var}"
    return None


# ---- the bot's own texts -------------------------------------------------------------------------

def fit_reason(text):
    """The reason Haiku or Claude gave, as one clean line that can be shown to anyone: its whole sentences
    within MAX_REASON characters. Empty when it has none, or holds something like a credential."""
    text = " ".join(str(text or "").split())
    if leaks(text):
        return ""
    if len(text) > MAX_REASON:
        text = text[:max((m.end() for m in re.finditer(r"[.!?](?=\s)", text[:MAX_REASON + 1])), default=0)]
    return clean_text(text)


def out_of_scope(reason, stays_open=True):
    """The comment on an issue that isn't an app bug: why, in the one sentence Haiku or Claude gave, and
    what the reporter can do if it is one after all. stays_open: false on an issue that is closed."""
    reason = fit_reason(reason) or "This doesn't look like a bug in the OrcaSlicer app."
    if reason[-1] not in ".!?…":
        reason += "."
    return (f"{labels.RESULT_MARK}\n### 🤖 orcamon: not a bug the bot can test\n\n{reason}\n\n"
            "The bot only tests bugs in the OrcaSlicer app, so it didn't run this one. "
            + ("The issue stays open for the maintainers. " if stays_open else "") +
            "If something in the app is misbehaving, reply with what goes wrong, and a maintainer can run the bot "
            "again.")


def fixed_in_nightly(fix):
    """What a comment says when the merged pull request fix, which the tested nightly has, fixes the bug."""
    nightly = f"https://github.com/{builds.app_repo()}/releases/tag/{builds.TAG}"
    return (f"**This should be fixed in the [latest nightly build]({nightly})** by #{fix}. Please try it and tell us if "
            "it still happens.")


def ending(status, closes):
    """What follows Claude's comment for a result: the hidden mark, and the notice when the issue will
    close unless someone objects or answers."""
    if not closes:
        return labels.RESULT_MARK
    if status == "needs_info":
        return (f"{labels.NEEDS_INFO_MARK}\nThis issue will be closed automatically in {labels.NEEDS_INFO_DAYS} days "
                "if there is no reply.\n\n"
                "- To keep it open, reply or edit the issue, ideally with what's asked for above.\n"
                "- If you can't provide it, say so, and the issue stays open.")
    return (f"{labels.CLOSE_MARK}\nThis issue will be closed automatically in {labels.CLOSE_DAYS} days.\n\n"
            "- If you agree, 👍 this comment.\n"
            "- To keep it open, 👎 this comment or reply, ideally with a project file or the steps that show "
            "the problem.")
