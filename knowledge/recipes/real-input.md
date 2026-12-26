# Real mouse and keyboard input on Linux

For a bug in keyboard focus, shortcuts, mouse capture, dragging a native panel, or a custom-drawn control that
`widget_list` doesn't show. The MCP tools make their input inside the app:
`mouse_gesture` reaches only the 3D canvases and web pages, and `widget_click` may not move focus as a real click does, so they can pass
where a person's click fails, and fail where it passes. `real_input.py`, beside this file, sends events through
the X server instead (XTest), as a real mouse and keyboard do.

```bash
IN="$CLAUDE_CONFIG_DIR/skills/orcamon/knowledge/recipes/real_input.py"
"$ORCAMON_PYTHON" "$IN" click 1200 380 key 2 key Right       # click an object, press 2, then the right arrow
"$ORCAMON_PYTHON" "$IN" click 1000 300 key ctrl+v key ctrl+v
```

1. Start the app first: the script takes the display from its MCP session.
2. Coordinates are the screen's, not the window's. Check where the first click landed with a screenshot before
   you build on it.
3. Read the result through the tools (`app_state`, `settings_get`, a screenshot).

A replay can't send this input, so such a bug has no replay: give the steps and the screenshots. It works on the
Linux runner only, under X11 (`../limits.md`).

Worked in #8817, #8827, #9682, #14421, #14743, #16114, #16509 and #17316, each with a script of this kind that the
run wrote for itself.
