# Test uploads, the send dialog and the Device tab without a printer

For a bug in what OrcaSlicer does with a printer on the network: the connection test, **Print** and **Upload**,
the switch to the Device tab, or the printer's web page inside it. `fake_printer.py`, beside this file, stands
in for the printer. It shows nothing about what a real printer does with a file; that is `cannot_test_here`.

1. Start it in the background. It prints its address:

   ```bash
   W="$ORCAMON_RUN_DIR"
   "$ORCAMON_PYTHON" "$CLAUDE_CONFIG_DIR/skills/orcamon/knowledge/recipes/fake_printer.py" --port 0 \
     --log "$W/printer.log" --save "$W/uploads" > "$W/printer.txt" &
   sleep 1; cat "$W/printer.txt"
   ```

   Two runs can share a machine, so take a free port (`--port 0`), not a fixed one. `--upload-delay 8` makes an
   upload take that long, to act while it runs.
2. Install the reporter's printer, then point it there. `moonraker` and `octoprint` ("Octo/Klipper" in the app)
   both work; use the host type the report has:
   `settings_set {"type":"printer","values":{"host_type":"moonraker","print_host":"http://127.0.0.1:<port>"}}`,
   and `printer_test_host {}` should say it works.
3. Upload: slice, then `printer_send {}` opens the send dialog. `dialog_answer {"button":"Upload"}` or
   `"Upload and Print"`, then `app_wait` for the job. In your work dir, `printer.log` has each request with its time, and
   `uploads/` the file as the printer gets it, `.gcode` or `.gcode.3mf`.
4. The Device tab: `view_set {"tab":"device"}` shows the stand-in's page, which counts the clicks it gets.
   For a bug in Mainsail or Fluidd inside the tab, unzip their release and serve it with `--root`. Those pages
   also need Moonraker's `/websocket`, which the script doesn't have: write that part for the case at hand.

The replay can't start the stand-in, so a bug that needs it has no replay: give the steps, the screenshots and
the lines of `printer.log` that show it.

- Other host types speak their own protocol. Flashforge without a serial number and access code sends lines
  that start with `~` to TCP port 8899, each answered by a line `ok`; with both it uses HTTP on port 8898.
  (#18450, #18463)
- Whether the connection's settings were saved shows in `<datadir>/user/default/machine/*.json`. (#18450)

Worked in #18541 (a click that reached the wrong page after an upload) and #18305 (a webcam in Mainsail).
