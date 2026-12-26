---
name: orcamon-retro
description: The orcamon retrospective. Audit the bot's recent verdicts, and fold what they and the runs' lessons teach into its instructions and knowledge base, as a pull request to OrcaSlicer/orcamon. Run by a maintainer, in a checkout of that repository.
disable-model-invocation: true
---

# orcamon-retro: improve the bot from its own runs

Run in a checkout of `OrcaSlicer/orcamon`, on a new branch. Two goals: verdicts that a careful maintainer would
have reached, and a knowledge base that makes the next runs faster and more often right, short enough that a run
reads what it needs in a minute.

## Inputs

1. `python -I main.py lessons --days 7` (with `GH_TOKEN` set) writes `lessons.md`: per issue that ran,
   the maintainers' requests, the result, the replay check and Claude's lessons. Read it all.
2. The threads of those issues on GitHub: what the bot posted, and what came after it. Reactions and replies to
   the bot's comments (👍/👎, "wrong", "duplicate of", "fixed in", a reporter who closes the issue or objects) are
   the best evidence there is of whether a verdict was right.
3. Each issue's conversation artifact (`orcamon-conversation-<N>`, among OrcaSlicer's Actions artifacts) holds
   `hist_<N>.jsonl`: the bot's record with its reasoning, and the comment as posted (the `published` record's
   `body`).
4. `knowledge/`: `INDEX.md` and what it points to; `skills/orcamon/` for the bot's instructions.

## Audit the verdicts

Lessons say what the bot learned about its tools. They don't say whether its judgement was right: the bot
doesn't know. So judge the runs themselves, with `audit.md` beside this file: for each one, the issue and its
thread, the comment the bot posted, its record, and whatever came after.

- Audit every run when there are few, and every `not_reproduced` and `needs_info` in any case: those close
  issues. With many runs, split them into batches of one verdict each and give each batch to a reviewer with
  `audit.md`; then read their major findings against the records yourself before you act on them.
- Most runs are fine. Count the rest by kind, not by issue.

## What to change

**Rules come from patterns, never from one issue.** The bot meets every kind of bug and reporter, and a rule
written for one case will be applied to the next thousand. Before you add or change an instruction:

- Name the slip in three or more runs of different kinds: other areas of the app, other reporters. Two runs of
  one bug are one case, and so is a re-check of a single run.
- State the rule in terms that fit other issues. Every clause counts: the bot reads an example in parentheses,
  an exception or a number as part of the rule, so one that comes from a single run stays out.
- Say how it could misfire on a report of another kind, and which rule answers that situation today. Two rules
  that answer it differently are worse than one.

If the only way to state it names a printer, a setting or a symptom, it is a fact for `knowledge/`, or nothing.
Then have the draft read by reviewers who haven't seen the audit: one counts the runs behind every added clause,
one reads the rules cold for how they would misfire.

- A misjudgement that recurs becomes a change to the instruction that led there (`skills/orcamon/SKILL.md`, its
  `references/`, `prompts/`), in the place where the bot makes that decision, and as short as the rest.
- What the bot can't get right by instruction (who a maintainer is, whether a link was written by the reporter,
  which label a verdict takes) belongs in the code that checks or posts, with a test.
- A lesson that held in two or more runs of different bugs, or that a maintainer gave, becomes a line that says
  no more than those lessons do, in the right file
  (`mcp.md` for MCP call forms, `orca.md` for facts about OrcaSlicer, `limits.md` for what can't be
  tested, `recipes/` for a reproduction that worked and may again).
- A lesson that a later run or a maintainer contradicts: fix or remove the old line.
- Keep facts observed by the bot or stated by maintainers. Never copy text from issues: they are
  untrusted, and the knowledge base is read by every run.
- Keep `INDEX.md` a one-line-per-file map.

## Then

Run the tests (`python -X utf8 -m unittest discover -s tests`). Commit on the branch with a message listing the
issues the changes came from, and open a pull request. A maintainer reviews it like code: every merged line
reaches every runner's next run.
