"""The texts the bot adds of its own, and the checks on any text it posts.

What Claude and Haiku write comes after reading untrusted issues, so it is cleaned and checked here
before it goes up, whichever job posts it.
"""

import os
import re
import textwrap

from . import builds, common, labels

ALLOWED_LINK = re.compile(r"^https://github\.com/(OrcaSlicer/|user-attachments/)")
# What GitHub turns into a link: an address with a scheme, without one (//host) or starting with www.
ADDRESS = re.compile(r"(?:(?:https?:)?//|www\.)[^\s)<>\]]+", re.I)
MAX_REASON = 300


# ---- checks --------------------------------------------------------------------------------------

def _line_code(line):
    """The inline code in a line, as (start, end) positions of what is between its backticks; None when the
    line leaves any doubt about what GitHub will show as code."""
    if "\\`" in line:
        return None
    runs, spans, i = [m.span() for m in re.finditer(r"`+", line)], [], 0
    while i < len(runs):
        size = runs[i][1] - runs[i][0]
        close = next((j for j in range(i + 1, len(runs)) if runs[j][1] - runs[j][0] == size), None)
        if close is None:
            return None
        spans.append((runs[i][1], runs[close][0]))
        i = close + 1
    outside = "".join(line[a:b] for a, b in zip([0] + [e for _, e in spans], [s for s, _ in spans] + [len(line)]))
    # A < may open an HTML tag that swallows a backtick, and a | splits a table's row before its code.
    return None if "<" in outside or any("|" in line[a:b] for a, b in spans) else spans


def without_mentions(text):
    """text with an invisible character in each @mention, so GitHub notifies nobody. An @ in inline code stays
    as it is: GitHub doesn't read a mention there, and the name of a preset ("CR-ABS @K2-all") must still
    match when it is copied. That takes a paragraph where every line's backticks pair up: a stray one only
    looks like the start of code. An email address isn't a mention."""
    def defuse(s):
        return re.sub(r"(?<![A-Za-z0-9])@(?=[A-Za-z0-9])", "@\u200b", s)

    def paragraph(lines):
        code = [_line_code(line) for line in lines]
        if None in code:
            return [defuse(line) for line in lines]
        out = []
        for line, spans in zip(lines, code):
            done, at = "", 0
            for start, end in spans:
                done += defuse(line[at:start]) + line[start:end]
                at = end
            out.append(done + defuse(line[at:]))
        return out

    out, block = [], []
    for line in text.split("\n"):
        if line.strip():
            block.append(line)
        else:
            out += paragraph(block) + [line]
            block = []
    return "\n".join(out + paragraph(block))


def clean_text(text):
    """No @mentions (nobody gets pinged by the bot), links only to OrcaSlicer's GitHub, and none of the
    bot's own hidden marks, which decide whether an issue closes."""
    text = without_mentions(re.sub(r"<!--\s*orcamon:.*?-->", "", text, flags=re.S))

    def md_link(m):
        return m.group(0) if ALLOWED_LINK.match(m.group(2)) else m.group(1)
    text = re.sub(r"\[([^\]\n]*)\]\((https?://[^)\s]+)\)", md_link, text)

    def bare(m):
        url = m.group(0).rstrip(".,;:!?")
        return m.group(0) if ALLOWED_LINK.match(url) else "(link removed)" + m.group(0)[len(url):]
    return ADDRESS.sub(bare, text)


def leaks(text):
    """Why text must not be posted: it holds something that looks like a credential."""
    m = common.SECRET_RE.search(text)
    if m:
        return f"it contains something that looks like a credential ({m.group(0)[:10]}…)"
    for var in common.CLAUDE_SECRETS + common.GITHUB_SECRETS:
        value = os.environ.get(var) or ""
        if len(value) >= 8 and value in text:
            return f"it contains the value of {var}"
    return None


# ---- the bot's own texts -------------------------------------------------------------------------

def out_of_scope(reason, stays_open=True):
    """The comment on an issue that isn't an app bug: why, in the one sentence Haiku or Claude gave, and
    what the reporter can do if it is one after all. stays_open: false on an issue that is closed."""
    reason = clean_text(textwrap.shorten(str(reason or ""), MAX_REASON, placeholder="…"))
    if not reason or leaks(reason):
        reason = "This doesn't look like a bug in the OrcaSlicer app."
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
