# Auditing orcamon's verdicts

For the retrospective, and for any reviewer it hands a batch of runs to. You judge whether the bot's calls were
correct and proper, so that its instructions can be improved at the level of rules. You are a reviewer, not the
bot: post nothing, and don't run OrcaSlicer.

## What each verdict does

| status | labels the bot adds | what happens next |
|---|---|---|
| `reproduced` | `bug`, `bot_verified` (+ `bot_may_be_intended` with `by_design`) | stays open for maintainers |
| `not_reproduced` | `bot_cant_reproduce` | **closes in 3 days** unless the reporter 👎s or someone replies |
| `needs_info` | `Need more information` | **closes in 7 days** unless the reporter replies with it |
| `cannot_test_here` | `bot_cant_test` | stays open |
| `out_of_scope` | `bot_out_of_scope` | stays open; only a one-sentence reason is posted |
| `answered` | none | the last verdict stands |

The rules the bot worked under are `skills/orcamon/SKILL.md`, its `references/scope.md` and `outcomes.md`, and
`knowledge/limits.md`. Read them first.

## What to judge, per run

1. **The verdict.** Is the status the one a careful, experienced maintainer would have chosen, given the report,
   the thread and what the bot actually observed? Is it the one the bot's own rules call for?
2. **The reading.** Did the bot understand what the issue is really about, and use what the thread already says:
   the reporter saying it is solved, a maintainer's earlier answer, others confirming it on another OS or
   version, a linked duplicate or fix?
3. **The evidence.** Does what it observed show (or rule out) the reported defect, or only something near it? Are
   the comment's claims supported by what it did? For `fixed_by`: is that pull request really about this bug,
   and does it fix all of it?
4. **The consequence.** Is it right that the issue now gets these labels, and, for the two verdicts that close,
   that it will close by itself? Is what it asks of the reporter needed, answerable and not already there?
5. **The comment as a reader meets it.** Clear to someone who prints things and doesn't code? Proportionate?
   Anything misleading, presumptuous or likely to annoy?

Be calibrated: most runs are fine, so say so and move on. Tell **major** (a wrong or misleading verdict, wrong
labels, an issue that will close wrongly, an untested claim presented as fact, a real bug turned away) from
**minor** (style, length, a needless question). Don't flag a verdict because you can't re-check the bot's
observation; flag it when the record, the thread or the rules contradict it. Check cheaply what a judgement
hinges on: a pull request's text and merge date, a line of OrcaSlicer's source.

## Kinds of problem

- `wrong_verdict`: another status fits the facts or the rules better
- `scope`: a feature request, design discussion or another program's bug handled as an app bug, or a real app bug
  turned away
- `thread_missed`: something already in the thread was ignored or contradicted
- `weak_reproduction`: what was observed isn't the reported defect (something adjacent, a trivially true
  precondition, an unrepresentative stand-in, a condition the bot added)
- `fix_attribution`: `fixed_by` names a pull request that isn't about this bug, or that fixes only part of it
- `partial`: part of the report still shows or was left untested, and the verdict hides that
- `unsupported_claim`: a cause, workaround or fact stated without the check that shows it
- `bad_ask`: asks for something already given, impossible, risky, too much, or not needed to settle it
- `premature_close`: the closing clock runs on an issue that shouldn't close this way
- `by_design_call`: called possibly intended what is clearly a defect, or the reverse
- `label_effect`: the labels misrepresent the issue
- `comment_quality`: too long, too technical for the reporter, confusing, wrong tone
- `effort`: stopped short where a test was within reach, or spent far more than the issue called for

## What to hand back

Per run: the verdict (right, questionable, wrong), the status that fits better if any, the severity, each
problem with its kind and the evidence for it, and the instruction that led the bot there or that is missing,
stated as a rule that would also be right for other issues.

Across runs: each weakness that shows in two or more of them, as a general statement, with the rule that would
prevent it and how that rule could misfire elsewhere.
