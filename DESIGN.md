# orcamon: design

orcamon is a GitHub Action that OrcaSlicer's workflow calls, on self-hosted runners labelled
`orcamon`.

## The flow

```
issues: opened                    ┐                       ┌→ work, on an orcamon runner of that OS:
issue_comment "/bot orcamon …"    ├→ gate (any orcamon   ─┤   prepare → triage (Claude) → publish
issue_comment by the reporter     │   runner, seconds)    └   one run per issue at a time
workflow_dispatch (issue, text)   ┘
```

OrcaSlicer's [workflow](caller/orcamon.yml) defines both jobs: their triggers, runners, permissions
and the secret. Each job is one step, `uses: OrcaSlicer/orcamon@main`, and [action.yml](action.yml)
holds the rest. The jobs are OrcaSlicer's own, so the runner group's lock stays in force: only
`OrcaSlicer/OrcaSlicer/.github/workflows/orcamon.yml@refs/heads/main` may use the runners. A reusable
workflow would not keep that lock, because its jobs would be defined in orcamon's file.

### gate

- **A new issue:** pull requests, bots' issues, locked and closed issues are skipped without a word.
  Otherwise the gate's model (`ORCAMON_GATE_MODEL`, at the effort level `ORCAMON_GATE_EFFORT`) reads the title,
  labels and body ([prompts/gate.md](prompts/gate.md)). It has no tools, no session and no GitHub token, and
  answers `{run, reason}`. When it says the issue isn't an app bug, the gate posts its reason
  ([texts.py](orcamon/texts.py)), so the reporter knows the bot saw it, why it did nothing, and that a reply can
  bring it back. A variable that is unset, empty or not usable falls back to `FALLBACK_MODEL` in
  [gate.py](orcamon/gate.py) and to medium effort, and so does a model that gives no answer, with a warning on
  the run's page. If the fallback can't answer either, the issue runs, and the triage decides.
- **`/bot orcamon …`:** only at the start of a comment, from someone with write access or above (the
  triage role too with `ORCAMON_ALLOW_TRIAGE`), checked through the API. The gate reacts 🚀.
- **The reporter's comment**, on an open issue: the question is no longer whether the issue is the bot's business,
  but whether the reporter brings a point for it to act on. The model reads the bot's last result and everything
  written since ([prompts/reply.md](prompts/reply.md)). An objection with a reason, new information or a question
  gets a run; an acknowledgement or a complaint doesn't. What the run does about it is Claude's to decide, with
  the whole issue at hand. The gate reacts 🚀 to a comment that gets a run and 👀 to one that doesn't, and posts
  nothing; its reasoning is in the run's summary. A comment edited while the model read it gets no 👀.
  A first reply often announces the file or the answer that comes an hour later. That gets no run, and the next
  comment asks again, about all of them together. Without a result there is nothing to act on, except in an
  issue's first two hours, when its first run may still be going.
- **A run from the Actions page:** with "Check scope first" ticked (the default), the model
  reads the issue as for a new one, and a no ends the run with its reason in the summary, posting
  nothing. Unticked, the run starts whatever the model would say, as after `/bot orcamon`.
- **The OS:**
  1. one the instructions name ("on Windows"), if `ORCAMON_OSES` lists it;
  2. else one the issue form's "Operating System" answer lists, Linux first, then Windows, then macOS;
  3. else Linux.

  Every self-hosted runner carries its OS label, so routing needs no labels of its own.

### work

Four steps, each with only the token it needs:

| Step | Tokens | Does |
|---|---|---|
| `prepare` | GitHub | Restores the issue's conversation, gathers the requests, fetches the thread and its attachments, and gets the tools and the nightly with its source. Writes Claude's config. Its outputs are the requests, the build, the paths of gh and the source, and the digest of the action's files |
| `triage` | Claude | Refuses to start if a GitHub token is in its environment. Runs Claude (`ORCAMON_MODEL`, at the effort level `ORCAMON_EFFORT`; unset, empty or not usable, `FALLBACK_MODEL` in [triage.py](orcamon/triage.py) at medium effort, which also takes over when Claude does nothing with the model) on the `/orcamon` skill, with its own `CLAUDE_CONFIG_DIR`. Then ends what Claude started, replays a claimed reproduction in a fresh app (the verification), and empties the step's `GITHUB_ENV`/`GITHUB_PATH`/`GITHUB_OUTPUT` files |
| `publish` | GitHub | Checks the action's files against prepare's digest. Checks Claude's record and cleans its text, uploads its screenshots and recording (twice if need be) and posts it (without those that can't be uploaded, which stay with the run as an artifact), sets labels and reacts. Packs the conversation, and writes the job summary and a dry run's preview. Runs with `-I -B` and a fresh bytecode folder |
| `summary` | none | Checks the action's files like publish, and puts publish's summary on the run's page with the links to the artifacts uploaded since |

After `publish`, the action uploads the conversation as the artifact `orcamon-conversation-<N>`. In a
dry run it also uploads the comment that would have been posted, zipped with its files, and a preview:
one HTML page with the comment as GitHub renders it and its screenshots and recording embedded,
uploaded unzipped so that it opens in the browser.

### The run's summary

Each run's summary page says what happened: the status, the labels, the comment (a link to it once
posted; in a dry run, its text and a link to the preview), the model, the run's time, cost and usage, and
Claude's own summary of its run. A summary shows images only from public addresses, and a dry run's files
have none, which is why they are in the preview. A run started from the Actions page is a dry run while
its **Dry run** box is ticked, whatever `ORCAMON_DRY_RUN` says.

## The issue's conversation, on any runner

Every run of an issue continues one Claude session. The session travels with the issue as an Actions
artifact, so any runner can take any issue, and the issue never waits for one machine.

The artifact holds `hist_<N>.jsonl` (the issue's story, one record per line), `session-id.txt`, and the
session's files. It holds no attachments, which are downloaded again, and no screenshots, which are in
the comments. Before upload, anything that looks like a credential is redacted, along with the value of
every token in the environment. If any remains (say, in a binary file), nothing is uploaded and the next
run starts a new session from the history. The artifact is kept for the repository's artifact retention
(OrcaSlicer's is 60 days; 90 at most for a public repo); after that a run starts a new session.

Dry runs keep a conversation of their own, `orcamon-dry-conversation-<N>`, which starts from the real
one while there is no dry one yet. So a run that posts never continues a dry run's session, or
remembers a comment nobody saw; a conversation saved under the real name that holds only dry runs is
left alone too.

Anyone signed in to GitHub can download a public repo's artifacts. The transcript holds the issue's
text and what the bot did on the runner, nothing more.

## Several requests for one issue

The work job's concurrency group is the issue, so an issue has at most one run going. GitHub keeps one
job waiting per group: a newer request cancels the waiting one. Nothing is lost, because a run doesn't
work from the event that started it. `prepare` gathers every request no earlier run has handled:

- the issue's opening, until a run has handled it;
- each `/bot orcamon` comment from someone allowed, up to 14 days old;
- a run started from the Actions page;
- the reporter's comment that started this run, unless a run that posted its result has read it already.
  Other comments make no request, as each run reads the whole thread.

Claude gets them oldest first (`trigger` records), and the later one wins when two disagree. The comment
links the commands it answers, without @mentions, and each gets 👍. A request counts as handled once a
`published` record lists it. A failed run's requests stay open for the next run.

Three other limits:
- An issue gets at most 5 runs a day.
- Replies start at most 3 runs on an issue, not counting runs that failed. After that, it takes a maintainer. The
  reply that starts the last of them is marked for Claude, which then leaves nothing waiting for another answer, and
  `publish` adds a line to that comment: this was the bot's last follow-up of its own. The gate looks for that line,
  so a later reply gets no run and no reaction, instead of a 🚀 that nothing follows.
- A brand-new issue waits until it is 2 minutes old, so the reporter's first edits land.

## The machine's cache

Every runner on a machine shares `ORCAMON_CACHE` ([cache.py](orcamon/cache.py)):

```
builds/<yyyymmdd-hhmm-commit>/   a nightly, unpacked; build.json, written last, marks it complete
builds/latest-<OS>-<arch>.json   the newest nightly here (a file, as symlinks need rights on Windows)
tools/gh-<version>/              gh, checked against its release's checksums
tools/python-<hash>/             a virtual environment with Pillow and NumPy, for Claude's scripts
source/<commit>/                 OrcaSlicer's code, system profiles and tests at a nightly's commit, to read
skills/orcaslicer-mcp-skills-<sha>/
downloads/<url hash>/            issue attachments, by URL
locks/                           one lock file per thing being fetched
try/                             `main.py try`'s run folder and conversations
```

- **Locks:** each fetch holds an OS file lock (`fcntl.flock`, `msvcrt.locking`). The OS releases it if
  the process dies, so a killed job leaves no stale lock. The first runner downloads; the others wait,
  then reuse.
- **Atomic writes:** downloads go to a temporary name, are checked (size, sha256), then renamed. A
  build is unpacked into a temporary folder, then renamed into place.
- **Cleanup:** builds and sources unused for 7 days are removed, but never the newest nightly. A removal takes the
  build's lock first.
- **Not in the cache:** each run's own files (its datadir, MCP session, Claude config, conversation)
  live in `RUNNER_TEMP`, which the runner empties after each job.

The nightly is named by the time its asset was uploaded and the commit its tag points to. The tag is
trusted only once it's newer than the asset, since the build workflow uploads first and moves the tag
after. When GitHub has nothing new, or can't be reached, the newest build here is used.

## Per OS

| | Linux | macOS | Windows |
|---|---|---|---|
| Nightly | AppImage, `--appimage-extract` (no FUSE) | universal dmg: `hdiutil attach`, `ditto` the app | portable zip |
| The app shows on | a private headless screen per run (gnome-shell, KWin or Xvfb) | the logged-in desktop | the logged-in desktop |

orcamon starts and drives a build with OrcaSlicer's own harness, `tools/mcp/orca_mcp.py`, kept
unmodified in [orcamon/vendor](orcamon/vendor/README.md). It works through the app's command-line flags
and MCP tools, which every build shares, so one copy serves every nightly. Each launch takes a free
port; when another runner's app took the same port first, the launch starts again on another. Only
nightlies can be tested until 2.6, the first release with the MCP server; `fetch-release` refuses older
ones before downloading anything.

## Two levels of skill

1. **[OrcaSlicer/orcaslicer-mcp-skills](https://github.com/OrcaSlicer/orcaslicer-mcp-skills):** how to
   drive OrcaSlicer through its MCP, for anyone. Fetched at `main` (or `ORCAMON_MCP_SKILLS_REF`) and
   cached by commit.
2. **[skills/orcamon](skills/orcamon/SKILL.md):** the bot's job: read the thread, decide the scope,
   reproduce, write the replay and the record. It comes with `references/` (outcomes, comment
   templates, the record's schema) and [knowledge/](knowledge/INDEX.md), copied in at each run.

Claude's settings ([claude/settings.json](claude/settings.json)) allow its tools in the run folder and
deny its own history file and credentials. They also hook the guard, which refuses projects and
presets that carry a post-processing script, before any MCP call.

Claude's commands run in bash on every OS, whatever shell the runner's account has, so that a command that
works on one runner works on all.

## The recording

After Claude ends, `verify` runs its replay in a fresh app and records it. The recording is public, and
OrcaSlicer's pop-ups show full paths, which in the run's own folder have the runner's folder and the account's
name. So the app's data folder, where replays export to, is a new folder under `/tmp` (on Windows, under
`ProgramData`), removed afterwards.

The recording isn't posted when a step other than one that loads a file names a path of the machine, as it may
write there, when a pop-up shows such a path at the end, or when OrcaSlicer can't say.

## Usage and limits

Each run logs one public line, which its summary page shows too: the model and its effort level, the run
time, the cost, the tokens and the subscription's limit.

```
<model>, <effort> effort, 3 min; estimated cost $1.28; tokens 1.2M in (1.1M cached), 35k out; limit seven_day: allowed, resets 2026-12-26 01:00 UTC
```

The cost is this run's, by Claude Code's own estimate: what the tokens would cost at the API's prices, not
what the subscription is charged. Claude Code reports what a session cost, so a resumed run takes off what
the session came to before.

The token counts come from Claude Code's result message, and the limit from its `rate_limit_event`,
which carries a percentage only when the account is near the limit. The plan's usage as `/usage` shows
it can't be read with the bot's token: a `claude setup-token` login is inference-only, and Claude Code's
`get_usage` answers it with no plan limits.

## Labels

| Result | Labels | Comment |
|---|---|---|
| Reproduced | adds `bug`, `bot_verified`; also `bot_may_be_intended` when it may work as designed, and no `bug` when a maintainer has said that it does | steps and screenshots; the replay and its recording when the bot's replay fails exactly at its last step |
| Needs information | adds `Need more information`, removes `bot_cant_reproduce` | what's missing, and that the issue closes in 7 days unless the reporter replies with it |
| Not reproduced | adds `bot_cant_reproduce`, only when the issue closes on it | what was tried, and that the issue closes in 3 days unless someone objects |
| Can't test here | adds `bot_cant_test` | which OS or hardware it needs, or that the bug comes and goes, and what was tried here |
| Responded, and the last verdict stands (a later run only) | none; the last verdict's stay | the answer, or why an objection doesn't change the result; when it answers the reporter on an issue that waits for information, also that it still does and closes in 7 days |
| Not an app bug (the gate or Claude) | adds `bot_out_of_scope` | why, in one sentence, and that the issue stays open for the maintainers |

A reproduction counts on Claude's screenshots and account alone; the replay is extra evidence, and a
replay that doesn't show the bug isn't posted. The `bot_` labels show the latest run's verdict, so
each run takes the others off. The bot never removes `bug` or `Need more information`: they are the
maintainers' labels. One exception: when the bot's own last result asked for information and this run reaches a
verdict that asks for nothing, `Need more information` comes off, or the issue would read as waiting for the
reporter for good. The bot creates its own labels the first time it needs them.

A result that needs information, can't test the bug or didn't see it may name the merged pull request that fixes the bug. Once GitHub confirms
that the tested nightly has it, `publish` adds a line that points the reporter to the latest nightly and asks
whether the bug still happens there. Whether that pull request is about this bug is Claude's judgement, which
GitHub can't confirm.

`bot_may_be_intended` without `bug` takes a link to a comment by one of the repository's people. `publish` then
opens the bot's comment with that link. What the maintainer's comment says is, again, Claude's reading. When the
link can't be confirmed, the bug counts as one that may be intended: `bug` stays, and the bot's comment names no
ruling.

**Who the repository's people are.** GitHub marks an owner, a member or a collaborator on what they write, but
shows a member whose membership is private as a plain contributor to a token from outside the organization, which
both of the bot's are. So a commenter's permission on the repository counts too: write and above. `prepare` asks it
for the people in a thread (up to 40, contributors first) and marks them `maintainer` in the thread Claude reads,
so that their rulings, diagnoses and open questions are read as such; the check of a ruling's link asks it again.

A comment that needs information asks for two things at most, trying the nightly included; `hist-append` refuses
a record with more.

### When "could not reproduce" counts

An issue closes on this verdict, so not seeing the bug isn't enough. The bot must have had all it takes:
the reporter's own file or exact steps, a run on an OS the report is from, the hardware the bug is tied
to, a bug that doesn't come and go, nothing of the report left, and nothing left to ask. Otherwise the result is
`needs_info`, when the reporter can supply the next step, or `cannot_test_here`, when another OS or hardware, or a
maintainer's look at a bug that comes and goes, has to settle it. A merged fix in the tested
nightly stands in for the file and the OS, because then not seeing the bug is what's expected. Without
that exception, a runner fleet with one OS could never settle a report from another.

The reporter's own word that the problem no longer happens stands in for them as well, and for the hardware: it
is their report, and asking them for more, or leaving the issue open for a machine the bot doesn't have, serves
nobody. Claude names the comment (`resolved_in`), and GitHub is asked whether the issue's author wrote it, on this
issue. What the comment says is Claude's reading.

It is checked twice. Claude's record states the facts (`tested_with`, `reporter_oses`, `intermittent`,
`fixed_by`, `resolved_in`), and `hist-append` refuses a `not_reproduced` record they contradict, a fix GitHub
doesn't confirm is merged and in the build, or a comment that isn't the reporter's, saying why, so Claude picks
another verdict before the comment says anything wrong. `publish` then decides on its own whether the issue may
close: it compares the run's OS with the issue form's answer, and asks GitHub about the fix or the reporter's
comment again. If either doesn't hold, or GitHub
can't say, the comment goes up without the closing notice and without `bot_cant_reproduce`.

### Closing

OrcaSlicer's daily auto-close workflow (`scripts/auto-close-issues.ts`, which also closes duplicates)
goes by the bot's latest result comment, which carries one hidden mark ([labels.py](orcamon/labels.py)):

| Mark | The issue closes | What keeps it open |
|---|---|---|
| `<!-- orcamon:not_reproduced -->`, with the label `bot_cant_reproduce` | after 3 days | the reporter's 👎, or anyone's comment |
| `<!-- orcamon:needs_info -->`, with the label `Need more information` | after 7 days | the reporter's 👎 or edit of the issue, anyone else's comment (the notice says so, for those who have the problem too), or the reporter's reply, unless the gate found nothing to act on in it |
| `<!-- orcamon:result -->` | never | |

`publish` leaves the notice out of either closing result when the bot missed something it was given: an
attachment it couldn't download, or a comment or an edit made while the run was going, which the workflow
wouldn't count as a reply because it comes before the bot's comment. A question about a bug the bot has
reproduced (`bot_verified`) doesn't close the issue either. The label `bug` doesn't count for that: the
issue form sets it on every report.

On an issue that waits for information, the reporter's reply counts only when it brings something, which the
gate's reaction tells the workflow ([labels.py](orcamon/labels.py)). After 🚀 a run posts a new result, and the
days count from that one. 👀 says the gate read the reply and found nothing to act on: it doesn't keep the issue
open, and the 7 days start again from it, so a reporter who announces the file has a week to send it. A reply
without a reaction was never judged, and one edited after the 👀 may hold more than the gate read, so both keep the
issue open. Only the reporter's comments wake the gate, so anyone else's comment keeps the issue open too.

A response to the reporter that leaves a request for information standing (`answered`) carries that request's
mark and notice again, so the 7 days count from the response. After any other verdict it closes nothing, and
neither does a response to a maintainer's command: they have taken the issue up.

Taking the label off keeps the issue open too. A maintainer's `/bot orcamon` rerun posts a new result,
which replaces the one before. On an issue that is closed already, the comment has no notice and the
mark that closes nothing, so a later reopening isn't closed again by it.

## Knowledge

Lessons arrive in each run's record. `main.py lessons` collects them from the recent conversation
artifacts, and the [orcamon-retro](.claude/skills/orcamon-retro/SKILL.md) skill folds them into
`knowledge/` as a pull request here. So issue text never changes what the bot knows without a review.

## Security

- **Claude never holds a GitHub token that can write.** The triage step refuses to start with one. For
  lookups Claude gets only a token of orcamon's own GitHub App (`ORCAMON_READER_APP_ID`), minted for
  the run: the App can only read OrcaSlicer's code, issues and pull requests, so its token can't
  write, nor can a leaked key mint one that does. The token expires within the hour. gh in
  Claude's shell has a configuration of its own, so it never finds a login saved under the runner's
  account. Claude does hold its own token, which its commands can read, so a prompt-injected run could
  leak it. It's a token of its own (`CLAUDE_CODE_OAUTH_TOKEN_ORCAMON`),
  so revoking it leaves the dedup workflow alone.
- **What publish trusts:** only prepare's step outputs, which the runner keeps out of Claude's reach,
  and its own code, checked against prepare's digest. Claude can't pass variables to it through the step
  files, which are emptied after Claude ends.
- **Uploading files:** GitHub's attachment storage refuses the job's token and any App's, so publish
  uploads with a person's token (`ORCAMON_UPLOAD_TOKEN`) and posts the comment with the job's. Only
  publish gets it. It should be a fine-grained token for this repository with only Issues read and write.
- **What the cache shares:** Claude can write to the machine's cache, so a misled run could change the build, the
  source or the Python that later runs use. Only the triage step runs any of them. It has no GitHub token that
  can write, they don't get the runner's step files, and on Linux whatever carries the run's mark is ended with it. macOS
  and Windows have no such mark to find a process by: there it is ended with its process group, or by the
  runner after the job.
- **Files the bot posts:** Claude names its screenshots, so publish takes only a file of its own (no link), up to
  50 MB, that starts like the kind of picture or video its name says, with nothing that reads like a credential in
  its bytes. That stops a mistake, not a file made to hide something. The check's recording goes up only when
  `verify` says that it may. The files kept as an artifact when GitHub doesn't take them are copied to a new
  folder first. A replay that names a path of the machine isn't posted.
- **What remains:** a run could plant code somewhere else that `publish` runs, such as the runner's
  Python. That would let it post or label as the bot for the minute before the job's token expires, and
  as the upload token's owner until that one expires or is revoked. Neither token has the `contents`
  permission, so code is out of reach.
- **The runner's account:** a misled run can reach whatever that account can: its files, SSH keys,
  logins and keyring. Claude's commands run without Claude Code's sandbox, which keeps OrcaSlicer's
  headless screen and Chrome from starting, and a run has no one to approve a command outside it. Use
  an account without personal logins, as GitHub advises for any self-hosted runner.
- **What posts:** links only to OrcaSlicer's GitHub (an address taken out of a code span leaves the span closed), no @mentions (an `@` stays as it is only in code, which is
  posted as an HTML element that GitHub reads no mention in; not in an indented code block, nor in a comment with
  any but the simplest HTML), no hidden comments, as the bot's own mark
  the results that close an issue, and nothing that looks like a credential. The gate's reason for turning an issue away goes through
  the same checks. Public logs carry status lines only: no issue text, transcripts or tokens. The run's
  summary, public too, also shows the comment and Claude's summary of its run, both cleaned and checked
  as a posted comment is. A posted replay's models, projects and presets go in a zip among the run's
  artifacts, without a reporter's original, a file that names a post-processing script or a path of the
  machine, or one holding anything like a credential. `orcamon-app launch` keeps the app's MCP token out of Claude's transcript.
- **Claude's files:** its permission rules name the issue's folder by its absolute path, so they hold
  wherever its shell has moved, and its temporary files go to the run's folder, which the runner
  empties after the job.
- **On the web** (`orcamon-browse`, WebFetch): the bot identifies as a bot, logs in nowhere and solves
  no CAPTCHAs.
- **This repo's `main`** decides what the runners do: protect it, or pin a commit in the caller.

## Phases 2 and 3 (to come)

- **Review** (`/bot orcamon review` on a bug-fix PR): run the linked issue's reproduction on the
  nightly, where it should fail, and on the PR's CI build, where it should pass, and post the
  evidence. A PR's build is untrusted code, so this runs only on a maintainer's command.
- **Fix** (`/bot orcamon fix it` on an issue): Claude writes a patch. A later step pushes
  `orcamon/fix-<N>` and opens a draft PR with the org's GitHub App token, since a PR opened with
  `GITHUB_TOKEN` starts no CI. Claude only hands over a patch file.

## Still to test

- Resuming a session on another machine and another OS.
- The macOS and Windows build paths: unpacking, launching, recording.
- Two apps on one macOS or Windows desktop.
