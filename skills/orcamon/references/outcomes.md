# What the bot posts for each status

The bot's publish step posts after your session, from your record in the history (its `status` and `comment`):

| `status` | Comment | Labels |
|---|---|---|
| `out_of_scope` | exactly "Orca bot: not orcamon's business" (your comment is not used) | none |
| `cannot_test_here` | your comment: which platform or hardware it needs | none |
| `needs_info` | your comment: what you tried, exactly what's missing, and that a maintainer will rerun the bot once it's added | `Need more information` |
| `reproduced`, and the bot's replay check fails at the last step | your comment, the replay, the recording | `bug`, `bot verified` |
| `reproduced`, replay check not confirming (or the guard refused the replay) | your comment, with a note that it isn't verified | none |
| `not_reproduced` | your comment: the build and what you tried | none (`bot verified` comes off, if an earlier run set it) |
| `error` (you could not do the job) | nothing; say why in your hist record | none |

The bot removes `@` mentions and links to sites other than OrcaSlicer's GitHub from your text, and adds
a footer naming the build, the OS and the requests the run handled.
