# What the bot posts for each status

The bot's publish step posts after your session, from your record in the history (its `status` and `comment`):

| `status` | Comment | Labels |
|---|---|---|
| `out_of_scope` | your `scope_reason`, then a fixed text: the bot only tests app bugs, the issue stays open, and a reply can bring the bot back (your comment is not used) | `bot_out_of_scope` |
| `cannot_test_here` | your comment: which platform or hardware it needs, or that the bug comes and goes, and what you tried here if you did | `bot_cant_test` |
| `needs_info` | your comment: what you tried, exactly what's missing, and that the bot tries again once the reporter replies with it; then a notice the bot adds: the issue closes in 7 days unless the reporter replies with it, and anyone else who has the problem can keep it open with a comment | `Need more information` |
| `reproduced` | your comment, whenever the reported behaviour showed, even if it may be by design (say so); the replay and its recording only when the bot's replay check fails exactly at the last step | `bug`, `bot_verified`; also `bot_may_be_intended` with `by_design`, and when GitHub confirms that the comment in `ruled_in` is a maintainer's, no `bug`, and a first line that says it works as designed, with that link |
| `not_reproduced` | your comment: the build and what you tried, then a notice the bot adds: the issue closes in 3 days unless the reporter 👎s the comment or someone replies. When the bot can't confirm that step 7's conditions hold (GitHub doesn't confirm the fix, or that the comment in `resolved_in` is the reporter's), it leaves out the notice and the label, and the issue stays open | `bot_cant_reproduce` |
| `answered` | your comment: the response to what the reporter or a maintainer wrote; without one, nothing. When the reporter's reply started the run and the issue still waits for what the bot asked for, then a notice the bot adds: it still needs that, and the issue closes in 7 days unless the reporter replies with it | none, and the last verdict's stay |
| `error` (you could not do the job) | nothing; say why in your hist record | none |

The bot leaves its closing notice out, for any status, on an issue that is closed already, when it
couldn't download one of the attachments, and when someone commented or edited the issue during the run.
A question about a bug it has reproduced (`bot_verified`) never closes the issue.

With `fixed_by`, `cannot_test_here`, `needs_info` and `not_reproduced` get a line after your comment, once GitHub
confirms the fix is in the tested nightly: it should be fixed in the latest nightly build (a link) by that pull request, and please
try it and say if it still happens.

The `bot_` labels show the latest run's verdict: each run takes the others off. `bug` and `Need more
information` belong to the maintainers, so the bot never takes them off, with one exception: when its own last
result asked for information and this run reaches a verdict that asks for nothing, `Need more information`
comes off.

The comment that answers the last reply that may start a run (`"last": true` on the trigger) gets a line the
bot adds: this was its last follow-up of its own, and a maintainer takes it from here.

The bot removes `@` mentions and links to sites other than OrcaSlicer's GitHub from your text, and adds
a footer naming the build, the OS and the requests the run handled.
