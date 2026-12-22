"""The labels the bot sets on an issue.

The bot's own labels (bot_*) say what its latest run found, so a run adds its own and takes the
others off. `bug` and `Need more information` are the maintainers' labels: the bot adds them and
never takes them off.

OrcaSlicer's auto-close workflow (scripts/auto-close-issues.ts there) closes an issue labelled
bot_cant_reproduce three days after the bot's not-reproduced comment, unless someone objects. It
finds that comment by CLOSE_MARK, so the two must change together.
"""

from . import github

VERIFIED = "bot_verified"
CANT_REPRODUCE = "bot_cant_reproduce"
CANT_TEST = "bot_cant_test"
OUT_OF_SCOPE = "bot_out_of_scope"
BUG = "bug"
NEEDS_INFO = "Need more information"

# Colour and description of each label the bot creates when the repository doesn't have it yet.
OWN = {
    VERIFIED: ("0e8a16", "orcamon reproduced this on a nightly"),
    CANT_REPRODUCE: ("fbca04", "orcamon could not reproduce this on a nightly"),
    CANT_TEST: ("c5def5", "orcamon can't test this on its machines (another OS, or a printer)"),
    OUT_OF_SCOPE: ("ededed", "orcamon found this isn't an app bug it can reproduce"),
}

# Hidden in the not-reproduced comment, for the auto-close workflow.
CLOSE_MARK = "<!-- orcamon:not_reproduced -->"
CLOSE_DAYS = 3


def for_status(status):
    """(labels to add, labels to take off) for a run that ends with status."""
    add = {"reproduced": [BUG, VERIFIED], "not_reproduced": [CANT_REPRODUCE], "cannot_test_here": [CANT_TEST],
           "out_of_scope": [OUT_OF_SCOPE], "needs_info": [NEEDS_INFO]}.get(status, [])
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
