# Driving OrcaSlicer through MCP

The `orcaslicer-mcp-skills` skill is the manual. This file keeps what orcamon runs learned on top of it.

- Answer prompts ahead of time: `dialog_auto_answer {"rules":[{"match":"unsaved changes","button":"no"}]}`
  (a rule matches a dialog's title or message; from OrcaSlicer's tools/mcp/smoke_test.json).
- A replay's `expect` uses JSON pointers into the result: `{"/plates/0/outcome": {"eq": "ok"}}`.
- `project_open {"path": ..., "discard_changes": true}` opens a 3MF with its presets and plates;
  `project_import {"paths": [...]}` takes only its objects.
- `plate_slice {}` returns `plates[].outcome`; read `plate_slice_stats` for numbers.
- Every path passed to a tool is absolute.
- `preset_list` marks only the presets that aren't installed, with `installed: false`; an installed one
  has no `installed` at all. (Tried on nightly 20261222-0230-349b020 for #18474.)
- Installing a printer leaves the project with unsaved changes, so a `project_open` after it needs
  `"discard_changes": true`. (Same.)
