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
  `"discard_changes": true`. (Same.) If the unsaved changes dialog opens all the same, answer `Discard`.
  (#18474)
- A 3MF that opens a dialog ("Customized Preset", replaced values) needs four steps in a replay:
  `project_open` with `"await": false, "save_as": "open"`; `app_wait {"for":"dialog","timeout_s":50}`;
  `dialog_answer {"button":"OK"}`; `app_wait {"for":"job","job":"${jobs.open}"}`. Repeat the middle two for
  each dialog. (#18327, #18437, #18491)
- `app_wait` refuses a `timeout_s` above 50, in a replay too. (#18304, #18313, #18358)
- `project_export` doesn't create the folder it writes to: `mkdir -p` it first. (#18296, #18440, #18463,
  #18474)
- `settings_get` takes `keys`, not `query`, whatever the manual says. An unknown key comes back with similar
  ones; `settings_list` lists them all. (#18395, #18431)
- A wrong value in a system profile needs no slicing: install the printer, select the preset, and end the
  replay with `settings_get {"type":"process","keys":["outer_wall_speed"]}` and
  `"expect": {"/items/0/value": {"eq": "50"}}` (values are strings; `regex` works for start G-code).
  (#18296, #18304, #18309)
- Numbers that make a good last `expect` without reading G-code; a pointer may contain spaces:
  - `plate_slice`: `/plates/0/filament_changes`, `/plates/0/filaments/1/model_g`. (#18431, #18573)
  - `plate_slice_stats {"include":["features"]}`: `/features/Brim/g`. (#18358, #18542)
  - `plate_slice_stats {"include":["layer_features"],"offset":64,"limit":1}`:
    `/layers/items/0/features/Support interface` with `{"exists": true}`. (#18327, #18460)
- To show the order in which a layer is printed, `view_set {"layer":N,"moves":M}` draws only its first M
  moves. (#18487, #18573)
