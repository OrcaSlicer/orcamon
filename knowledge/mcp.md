# Driving OrcaSlicer through MCP

The `orcaslicer-mcp-skills` skill is the manual. This file keeps what orcamon runs learned on top of it.

## Replays

- A replay you write by hand needs `"orca_replay_version": "0.2.0"` at its top level, beside `name` and `steps`
  (each with `tool`, `args` and, where it checks something, `expect`). Without it `run-replay` calls the file
  invalid. (25 runs, among them #5917, #7115, #8986, #10018, #12314, #17842)
- A replay's `expect` uses JSON pointers into the result: `{"/plates/0/outcome": {"eq": "ok"}}`.
- A replay can't restart the app, set an environment variable or start a stand-in printer. A bug that needs one of
  those has no replay: give the steps instead. (#10655, #11641, #12275, #12396)
- To assert that a control, a row or a text is on screen: `widget_list {"query":"…","include_menus":false}` with
  `"expect": {"/nodes": {"ge": 1}}` (`{"eq": 0}` for one that must be hidden). `"target":"popup"` lists the rows of
  an open drop-down. (#11478, #14113, #14467, #16132, #18021, #18101; drop-downs: #10564, #12445, #14743, #16095)
- To assert that a dialog opens or doesn't: `app_wait {"for":"dialog","timeout_s":5}` with an `expect` on
  `/satisfied`. (#14226, #17466)
- Numbers that make a good last `expect` without reading G-code; a pointer may contain spaces:
  - `plate_slice`: `/plates/0/filament_changes`, `/plates/0/filaments/1/model_g`; on a toolchanger the tool
    changes are in `/plates/0/extruder_changes`, and `filament_changes` stays 0. A plate that is refused has
    `/plates/0/outcome` `error`, with the message in `/plates/0/error`. (#12815, #13268, #14955, #17983, #18303,
    #18431, #18573; refused: #7532, #18674)
  - `plate_slice_stats {"include":["features"]}`: `/features/Brim/g`. (#18358, #18542)
  - `plate_slice_stats {"include":["layer_features"],"offset":64,"limit":1}`:
    `/layers/items/0/features/Support interface` with `{"exists": true}`. (#18327, #18460)
  - `plate_slice_stats {"include":["layers"],"offset":N,"limit":1}`: `/layers/items/0/height` or `/time_s`.
    (#12822, #17512, #18117)
  - `plate_slice_stats {"include":["view"]}`: `/view/ranges/<view type>` as [min, max]. Hide the start G-code
    first with `view_set {"legend":{"custom":false}}`. (#10402, #10478, #14911, #15692)
- A wrong value in a system profile needs no slicing: install the printer, select the preset, and end the
  replay with `settings_get {"type":"process","keys":["outer_wall_speed"]}` and
  `"expect": {"/items/0/value": {"eq": "50"}}` (values are strings; `regex` works for start G-code).
  (#18296, #18304, #18309)

## Projects and dialogs

- `project_open {"path": ..., "discard_changes": true}` opens a 3MF with its presets and plates;
  `project_import {"paths": [...]}` takes only its objects.
- Installing a printer or changing a setting leaves unsaved changes, so a `project_open` after it needs
  `"discard_changes": true`. It still asks when *presets* are modified, and then hangs until the timeout: before
  a second `project_open`, register
  `dialog_auto_answer {"rules":[{"match":"Load project: unsaved changes","button":"Discard"},{"match":"Would you like to save","button":"no"}]}`
  (a rule matches a dialog's title or message). (13 runs, among them #2588, #7532, #11583, #11905, #17321, #18474)
- A 3MF that opens a dialog needs four steps in a replay: `project_open` with
  `"await": false, "save_as": "open"`; `app_wait {"for":"dialog","timeout_s":50}`; `dialog_answer {"button":"OK"}`;
  `app_wait {"for":"job","job":"${jobs.open}"}`. Repeat the middle two for each dialog. The dialogs: "Customized
  Preset", replaced values, "Modified G-code", "3MF geometry import options" (a 3MF that OrcaSlicer didn't write;
  it opens even with `silent`), "does not contain any geometry data" (a 3MF without objects) and "STEP file
  import parameters". (#18327, #18437, #18491, #9663, #13726, #14924, #15268, #16189, #17342)
- `object_add_primitive` opens a size dialog: pass `"silent": true`. (#14365, #15268, #15450, #17862)
- `project_export` doesn't create the folder it writes to, and neither does `window_screenshot` for `save_path`:
  `mkdir -p` it first. (#18296, #18440, #18463, #18474, #5587, #16727)
- A slice with warnings can open "There are warnings after slicing models", on slicing or on `project_export`,
  also with `silent`: auto-answer it `ok` first. (#14996, #17946)
- Slicing refused because the prime tower is outside the bed or in an excluded area, in a report that isn't
  about the tower: move it with `project_set_settings {"values":{"wipe_tower_x":{"index":0,"value":150}}}` (and
  `wipe_tower_y`), or set `enable_prime_tower` to 0. (#9359, #11116, #12638, #13807, #16427, #16662)

## Settings

- `settings_get` takes `keys`, not `query`, whatever the manual says. An unknown key comes back with similar
  ones; `settings_list` lists them all. (#18395, #18431)
- A fresh datadir starts on the Home tab, in Simple mode. Before you look for a control or a setting, call
  `view_set {"tab":"prepare"}` and `settings_set_mode {"mode":"advanced"}`, in a replay too: otherwise it looks
  missing. (#9795, #11215, #11478, #11868, #13842, #15160)
- Set `support_type` first and `support_style` in a second `settings_set`: in one call the style falls back to
  `default`, which is organic for tree supports. Read it back. (#3899, #5587, #7654, #10473, #16935, #18179)
- `settings_get` gives multi-line G-code with a literal `\n`: turn those into line breaks before `settings_set`.
  (#15847, #16286)
- `preset_list` marks only the presets that aren't installed, with `installed: false`; an installed one
  has no `installed` at all. (#18474)
- `widget_click {"target":{"label":"Click to edit preset"}}` opens a filament's settings; when it opens a menu
  instead, pick `"popup_item":"Edit"` (#14226). That window isn't modal: target it as
  `{"label":"Material settings"}`, not as a dialog. (#8772, #10957, #13323, #14226, #17063, #17447)
- "Selected nozzle temperatures are incompatible" stops a slice that mixes such filaments, and `preferences_set`
  refuses `enable_high_low_temp_mixed_printing`. Before the first slice, open it with `window_open` (`preferences`,
  tab `behaviour`, that key, `await` false), `widget_set_value` true, answer Yes, close. Set after a failed
  slice, the old error stays. (#11341, #13445, #16310, #16384)

## The Preview

- `plate_slice {}` returns `plates[].outcome`; read `plate_slice_stats` for numbers.
- To show layer N, use `view_set {"one_layer":false,"layer_range":[1,N]}`, or `[N,N]` for that layer alone.
  `one_layer: true` with `layer` or `layer_z` shows layer 1. Check `z` in the reply before you take a screenshot.
  (18 runs, among them #4897, #7719, #8909, #10124, #15725, #17842)
- To show the order in which a layer is printed, `view_set {"moves":M}` draws only its first M moves. It goes in a
  call of its own, after the one that sets the layer, the legend or the view type: together they are refused. An
  export can put it back to the last move, so set it again before a screenshot. (#11198, #11425, #12023, #14780,
  #16204, #17877; reset: #6285, #15847)
- For a clear picture: `view_set {"legend_collapsed":true,"gcode_window":false,"sidebar_collapsed":true}`, then the
  camera. (#5917, #12050, #13358, #14780, #16058, #17075)
- With several notifications open, `widget_click {"target":{"imgui_name":"Close"}}` is refused as ambiguous. Add
  `"index":0` to the target and repeat until `app_state`'s `notifications` no longer has "Exported successfully":
  it shows a path of this machine. (#6345, #7654, #9795, #11341, #13068, #13226, #15696, #17946)

## Scripts

- One `script_run` can loop over cases with `orca.host.tools.call`: `settings_set`, `plate_slice`,
  `project_export`, read the G-code, and return a small table. Use it to compare settings, or one setting on and
  off, in a single step. (#11339, #12399, #14967, #15696, #16217, #16855)
- `script_run`'s `result` must have string keys in every dict: a number as a key ends the run as `raised`.
  (#5621, #12049, #14780, #15824, #16531, #17842)
- `app_wait` refuses a `timeout_s` above 50, in a replay too. (#18304, #18313, #18358)
- To act while a slice runs, start it with `widget_click {"target":{"label":"Slice plate"}}`: during
  `plate_slice` every other change is refused. (#15989, #15990)
- Every path passed to a tool is absolute.

## The app's process

- To test what survives a restart, or a saved state: `orcamon-app stop`, then `orcamon-app launch` without
  `--fresh`, which keeps the datadir. (16 runs, among them #3838, #10655, #12275, #13949, #15288, #17100)
- `orcamon-app stop` isn't a normal quit. What the app saves or logs on exit needs
  `widget_click {"target":{"menu":"File>Quit"}}`, a call that ends without a reply. (#14255, #16037, #17724,
  #18087)
- `orcamon-app launch` passes exported variables on to the app: `GTK_THEME=Adwaita:dark` (dark mode),
  `GDK_DPI_SCALE` (text size), `FONTCONFIG_FILE` (missing fonts), `LIBGL_ALWAYS_SOFTWARE` with
  `MESA_GL_VERSION_OVERRIDE` (old graphics). (14 runs, among them #10034, #11519, #11641, #12396, #15675, #16338)
- MCP input is made inside the app: `mouse_gesture` reaches only the 3D canvases and web pages, and
  `widget_click` may not move keyboard focus as a real click does. Bugs in focus, mouse capture or custom-drawn
  controls need real input: `recipes/real-input.md`. (#14743, #16328, #16509)
- Run one `orcamon-app cli` at a time: every call clears and reuses the same datadir. (#7654, #15971)
