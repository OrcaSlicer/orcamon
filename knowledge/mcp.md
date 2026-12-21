# Driving OrcaSlicer through MCP

The `orcaslicer-mcp-skills` skill is the manual. This file keeps what orcamon runs learned on top of it.

- Answer prompts ahead of time: `dialog_auto_answer {"rules":[{"match":"unsaved changes","button":"no"}]}`
  (a rule matches a dialog's title or message; from OrcaSlicer's tools/mcp/smoke_test.json).
- A replay's `expect` uses JSON pointers into the result: `{"/plates/0/outcome": {"eq": "ok"}}`.
- `project_open {"path": ..., "discard_changes": true}` opens a 3MF with its presets and plates;
  `project_import {"paths": [...]}` takes only its objects.
- `plate_slice {}` returns `plates[].outcome`; read `plate_slice_stats` for numbers.
- Every path passed to a tool is absolute.
