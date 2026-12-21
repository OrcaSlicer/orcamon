# orcamon knowledge base

Read at the start of every run. Keep this file under 150 lines: pointers and the rules that matter
most. The retrospective (`/orcamon-retro`) maintains it; maintainers teach it with
`/bot orcamon lesson: …`.

## Files

- `mcp.md`: driving OrcaSlicer through its MCP server: call forms that work, waits, dialogs, pitfalls.
- `orca.md`: facts about OrcaSlicer: settings, the slicing pipeline, common bug classes.
- `limits.md`: what a run can't reproduce on its runner, and how to say so.
- `recipes/`: replay snippets that worked, one file per recipe.

## Top rules

1. Launch with `orcamon-app launch` before any orcaslicer tool; relaunch with `--fresh` for a clean datadir.
2. Load reporters' files from `inputs/` (post-processing scripts removed), never `inputs/.originals/`.
3. A replay's last step asserts the correct behaviour; no recording steps in a replay.
