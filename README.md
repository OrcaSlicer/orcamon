# orcamon

OrcaSlicer's issue bot. When an issue is opened, it tries to reproduce the bug on the latest nightly
build and comments with what it found: the steps it took, screenshots, a recording, and a replay
anyone can run. A bug it reproduces gets the labels `bug` and `bot_verified`, and also `bot_may_be_intended`
when OrcaSlicer may be working as designed, for a maintainer to judge. One it can't reproduce
gets `bot_cant_reproduce`, and closes after 3 days unless the reporter objects or someone replies. The
bot says so only when it had the reporter's file or exact steps and tested on the reporter's OS, when
a merged fix is in the nightly it tested, or when the reporter has said that the problem is gone. With a fix it also points the reporter to the latest nightly. When it needs something from the reporter, it asks and adds
`Need more information`, and the issue closes after 7 days unless the reporter replies with it, or someone else who has the problem comments. One it can't test on its
machines (another OS, a printer) gets `bot_cant_test`. An issue that isn't an app bug (a feature request,
a question) gets `bot_out_of_scope` and a comment saying why, and stays open for the maintainers.

## Commands

Comment on an issue, starting the comment with `/bot orcamon`:

| Command | What the bot does |
|---|---|
| `/bot orcamon` | Runs the issue again |
| `/bot orcamon <instructions>` | Runs it again, following your instructions |
| `/bot orcamon the new sample has been attached` | Picks up new files and comments, and tries again with them |
| `/bot orcamon try it on Windows` | Runs it on Windows (or `on macOS`, `on Linux`), when there's a runner for that OS |
| `/bot orcamon start over` | Forgets its earlier runs on this issue and starts fresh |
| `/bot orcamon lesson: <what to remember>` | Notes a lesson for future runs, which a maintainer reviews before the bot learns it |

The reporter needs no command. When they comment on an open issue, the bot reads it. If they bring a point, such
as an objection to its result, new information or a question, it reacts 🚀 and acts on that: it reconsiders, tests
again or explains. A thank-you or a complaint gets 👀 and starts nothing. The run's summary says how it decided. It
comes back like this up to three times per issue; its third answer says that it was the last, and after that it takes a command.

People with write access to the repository can use these commands. The bot reacts 🚀 when it sees
a command and 👍 when it has answered it. Commands sent while it's busy are answered together in its
next comment.

## Trying it on an issue

Maintainers can run the bot on any issue from OrcaSlicer's Actions page: **orcamon → Run workflow**,
with the issue's number and, if you like, instructions. With **Dry run** ticked, as it is by default,
the bot posts nothing. The run's summary shows the comment it would post, with a link to a preview of
its screenshots and recording.
