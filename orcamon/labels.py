"""The labels the bot sets on an issue.

The bot's own labels (bot_*) say what its latest run found, so a run adds its own and takes the
others off. `bug` and `Need more information` are the maintainers' labels: the bot adds them and
never takes them off.

Each result comment carries one hidden mark, for OrcaSlicer's auto-close workflow
(scripts/auto-close-issues.ts there), which goes by the bot's latest result. With CLOSE_MARK, it
closes an issue labelled bot_cant_reproduce after CLOSE_DAYS, unless someone objects; with
NEEDS_INFO_MARK, one labelled `Need more information` after NEEDS_INFO_DAYS without what the bot asked
for; RESULT_MARK is any result that closes nothing. The reporter's reply that the gate reacted
READ_REACTION to brought nothing, so it doesn't keep a waiting issue open: the days count from it. The
marks, labels, days and reactions must change in both places together.
"""

import re

from . import github

VERIFIED = "bot_verified"
CANT_REPRODUCE = "bot_cant_reproduce"
CANT_TEST = "bot_cant_test"
OUT_OF_SCOPE = "bot_out_of_scope"
MAY_BE_INTENDED = "bot_may_be_intended"
BUG = "bug"
NEEDS_INFO = "Need more information"

# Colour and description of each label the bot creates when the repository doesn't have it yet.
OWN = {
    VERIFIED: ("0e8a16", "orcamon reproduced this on a nightly"),
    CANT_REPRODUCE: ("fbca04", "orcamon could not reproduce this on a nightly"),
    CANT_TEST: ("c5def5", "orcamon can't test this on its machines (another OS, or a printer)"),
    OUT_OF_SCOPE: ("ededed", "orcamon found this isn't an app bug it can reproduce"),
    MAY_BE_INTENDED: ("d4c5f9", "orcamon reproduced this, but it may work as designed"),
}

# Hidden in the bot's result comments, for the auto-close workflow.
CLOSE_MARK = "<!-- orcamon:not_reproduced -->"
CLOSE_DAYS = 3
NEEDS_INFO_MARK = "<!-- orcamon:needs_info -->"
NEEDS_INFO_DAYS = 7
RESULT_MARK = "<!-- orcamon:result -->"
ANY_MARK = re.compile(r"<!-- orcamon:\w+ -->")

# The gate's reaction to a comment: 🚀 on one that starts a run, 👀 on the reporter's reply that starts none.
# The auto-close workflow reads the 👀.
RUN_REACTION = "rocket"
READ_REACTION = "eyes"


def last_result(comments):
    """The index of the bot's latest result among an issue's comments, oldest first; None without one."""
    return max((i for i, c in enumerate(comments) if (c.get("user") or {}).get("type") == "Bot"
                and ANY_MARK.search(c.get("body") or "")), default=None)


def for_status(status, closes=False, by_design=None):
    """(labels to add, labels to take off) for a run that ends with status. closes: the issue closes on
    the result unless someone objects or answers. bot_cant_reproduce goes only with such a result: the
    auto-close workflow acts on that label, and an earlier comment may still carry CLOSE_MARK. A
    reproduction is labelled whether or not the replay check confirms it: the screenshots and Claude's
    account are the evidence, and the replay is a bonus. by_design, for a reproduction: "possible" when it may
    work as designed, "ruled" when a maintainer has said that it does, so the bot doesn't call it a bug."""
    if status == "not_reproduced" and not closes:
        return [], list(OWN)
    reproduced = {"possible": [BUG, VERIFIED, MAY_BE_INTENDED], "ruled": [VERIFIED, MAY_BE_INTENDED]}
    add = {"reproduced": reproduced.get(by_design, [BUG, VERIFIED]), "not_reproduced": [CANT_REPRODUCE],
           "cannot_test_here": [CANT_TEST], "out_of_scope": [OUT_OF_SCOPE], "needs_info": [NEEDS_INFO]}.get(status, [])
    if status == "needs_info":  # the bot is asking for more, so the issue mustn't close meanwhile
        return add, [CANT_REPRODUCE]
    if not add:
        return [], []
    return add, [name for name in OWN if name not in add]


def ensure(repo, name):
    """Create one of the bot's own labels if the repository doesn't have it; the maintainers' labels
    are left to them."""
    spec = OWN.get(name)
    if not spec or github.get_optional(f"repos/{repo}/labels/{github.quote(name)}"):
        return
    try:
        github.post(f"repos/{repo}/labels", {"name": name, "color": spec[0], "description": spec[1]})
    except github.GitHubError as e:
        if e.status != 422:  # 422: it was created meanwhile
            raise


def apply(repo, number, current, add, remove):
    """Set the labels on an issue that carries current."""
    for name in remove:
        if name in current and name not in add:
            github.remove_label(repo, number, name)
    add = [n for n in add if n not in current]
    for name in add:
        ensure(repo, name)
    github.add_labels(repo, number, add)
