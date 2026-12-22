# Scope: is this an OrcaSlicer app bug?

orcamon only checks bugs in the OrcaSlicer application. Decide from the issue and all its comments,
not from the template or labels alone: reporters pick the wrong template often.

**When unsure, continue.** A wrong "not orcamon's business" on a real bug costs more than a wasted
attempt. A maintainer's instructions (the run's `trigger` record) overrule this file.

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
bugs that need a printer or a printer connection (`cannot_test_here`).

Duplicates: the dedupe bot may list candidates. A duplicate is still an app bug: continue, and mention
the candidate in your report if your reproduction matches it.
