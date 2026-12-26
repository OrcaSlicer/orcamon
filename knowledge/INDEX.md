# orcamon knowledge base

Read at the start of every run. Keep this file under 150 lines: pointers and the rules that matter
most. The retrospective (`/orcamon-retro`) maintains it; maintainers teach it with
`/bot orcamon lesson: …`.

## Files

- `mcp.md`: driving OrcaSlicer through its MCP server: call forms that work, waits, dialogs, pitfalls.
- `orca.md`: facts about OrcaSlicer: settings, the slicing pipeline, common bug classes.
- `limits.md`: what a run can't reproduce on its runner, and how to say so.
- `test-builds.md`: how a reporter gets and installs the nightly or a pull request's test build, per system.
- `recipes/`: replay snippets that worked, one file per recipe.
  - `recipes/gcode-check.md`: check the exported G-code inside a replay.
  - `recipes/printer-host.md`: uploads, the send dialog and the Device tab without a printer, with the
    stand-in printer in `recipes/fake_printer.py`, and what a stand-in shows.
  - `recipes/real-input.md`: real mouse and keyboard input on Linux, for focus, shortcut and mouse-capture bugs, with
    `recipes/real_input.py`.

## Top rules

1. Launch with `orcamon-app launch` before any orcaslicer tool; relaunch with `--fresh` for a clean datadir.
2. Load reporters' files from `inputs/` (post-processing scripts removed), never `inputs/.originals/`.
3. A replay's last step asserts the correct behaviour; no recording steps in a replay.
4. Stay in the issue's folder and use absolute paths.
5. The record's `classification` is one of `bug`, `crash`, `feature`, `question`, `support`, `duplicate`,
   `other`; `hist-append` refuses a record the schema doesn't allow, and says why.
6. The verdict is about the report's main complaint, under the report's conditions, and it starts from what the
   thread has already settled. What you saw beside that is a lead, told as one.
