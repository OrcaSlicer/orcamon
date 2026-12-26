# Scope: is this an OrcaSlicer app bug?

orcamon only checks bugs in the OrcaSlicer application. Decide from the issue and all its comments,
not from the template or labels alone: reporters pick the wrong template often.

**When unsure, continue.** Turning away a real bug costs more than a wasted attempt. A maintainer's instructions (the run's `trigger` record) overrule this file.

| In scope: continue | Out of scope: `out_of_scope` |
|---|---|
| Crashes, hangs and freezes of the app | Feature requests and enhancements, including new printer or filament profiles |
| Wrong slicing or G-code: missing features, wrong moves, settings ignored | Questions, how-to and support requests ("how do I…") |
| GUI misbehaviour: controls, dialogs, tabs, preview, gizmos | Print-quality tuning where the app does what its settings say |
| Import, export and project load/save errors | Printer firmware, hardware and mechanics |
| Presets and profiles misbehaving in the app: inheritance, values not saved, wrong values in a system profile | Third-party services and the environment: printer cloud and network plugins, OS or GPU-driver problems outside the app |
| Regressions ("worked in 2.x") | Wiki, website and documentation; spam and empty issues |
| OrcaSlicer mishandling a file another program made (a Bambu Studio or Qidi Studio 3MF) | Bugs in another program: Bambu Studio, PrusaSlicer, Creality Print, Anycubic Slicer Next and other forks (the version or the window in the screenshots tells) |

Not out of scope, but maybe not testable here (step 4 decides): bugs only on macOS or Windows, and
bugs in what a real printer does (`cannot_test_here`).

**A wish and a fault can come in one issue.** Read what the report says goes wrong today apart from what it asks
for. A claim about the app as it is ("this setting has no effect", "this used to work") is in scope, also on the
feature-request form, and whatever the labels say. An annoyance with how the app is meant to work is a request.

The reason you give says what the issue is about, in the reporter's terms, and stops there. It doesn't add what
the issue is not ("rather than a bug"), which reads as a brush-off to someone who has just described a problem,
and it claims nothing you didn't check.

Duplicates: the dedupe bot may list candidates. A duplicate is still an app bug: continue, and mention
the candidate in your report if your reproduction matches it.
