# What the bot posts for each status

The bot's publish step posts after your session, from your record in the history (its `status` and `comment`):

| `status` | Comment | Labels |
|---|---|---|
| `out_of_scope` | exactly "Orca bot: not orcamon's business" (your comment is not used) | `bot_out_of_scope` |
| `cannot_test_here` | your comment: which platform or hardware it needs, when the report or the evidence ties the bug to it | `bot_cant_test` |
| `needs_info` | your comment: what you tried, exactly what's missing, and that a maintainer will rerun the bot once it's added | `Need more information` |
| `reproduced` | your comment, whenever the reported behaviour showed, even if it may be by design (say so); the replay and its recording only when the bot's replay check fails exactly at the last step | `bug`, `bot_verified` |
| `not_reproduced` | your comment: the build and what you tried, then a notice the bot adds: the issue closes in 3 days unless the reporter 👎s the comment or someone replies (none on an issue that is closed already) | `bot_cant_reproduce` |
| `error` (you could not do the job) | nothing; say why in your hist record | none |

The `bot_` labels show the latest run's verdict: each run takes the others off. `bug` and `Need more
information` belong to the maintainers, so the bot never takes them off.

The bot removes `@` mentions and links to sites other than OrcaSlicer's GitHub from your text, and adds
a footer naming the build, the OS and the requests the run handled.
