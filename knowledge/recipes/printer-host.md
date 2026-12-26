# Test uploads, the send dialog and the Device tab without a printer

For a bug in what OrcaSlicer does with a printer on the network: the connection test, **Print** and **Upload**,
the switch to the Device tab, or the printer's web page inside it. `fake_printer.py`, beside this file, stands
in for the printer. It shows nothing about what a real printer does with a file; that is `cannot_test_here`.

**What a stand-in shows.** It shows what OrcaSlicer does with the answers you make it give. Answers a real
printer would give (from the reporter's log, a maintainer's statement or the printer's documented interface)
show what happens to the reporter. A failure you make up (an error, no answer, no web page) shows how OrcaSlicer
handles that failure, and a freeze, a crash or a wrong message there is a bug of its own; it doesn't show why
the reporter's printer fails. (#10260, #14901, #16030)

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

5. The native Device tab, the Send print job dialog and filament sync, as Bambu Lab printers have them: set the
   preference `use_printer_agents` to true, and the printer's `host_type` and `printer_agent` to `moonraker`.
   The stand-in must then also answer `/printer/objects/list`, `/printer/objects/query`,
   `/server/files/directory` (with `disk_usage.free`) and `/websocket` (`printer.objects.subscribe`, with
   `result.status`), which `fake_printer.py` doesn't: write them for the case at hand. `printer_status` then
   says connected, and `print_start` opens the dialog. `filament_sync_ams {"mode":"overwrite"}` reads the slots
   from what the stand-in answers for the printer's filament system: `lane_data` in `/server/database/item`
   (#14743), or a `box` object in `/printer/objects/query` (#14182). (#3468, #14743, #15758, #16328, #16836,
   #18019)

The replay can't start the stand-in, so a bug that needs it has no replay: give the steps, the screenshots and
the lines of `printer.log` that show it.

- Slice again after you change `print_host`: `printer_send` straight after it fails with a `filename_format`
  error. (#15675, #17192)
- `fake_printer.py` says `print_started: true` for every file; a Moonraker without 3MF support says false for a
  `.3mf`. (#14445, #15207)
- Mainsail and Fluidd run fully against a stand-in that answers JSON-RPC on `/websocket`: `server.info`,
  `printer.info`, `printer.objects.list` and `.subscribe`, `server.webcams.list`. On Linux the Device tab has
  no WebRTC; an MJPEG `<img>` stream works. (#10450, #10756, #14199, #11446, #15041)

- Other host types speak their own protocol. Flashforge without a serial number and access code sends lines
  that start with `~` to TCP port 8899, each answered by a line `ok`; with both it uses HTTP on port 8898.
  (#18450, #18463) `crealityprint`: the connection test asks `GET /info` for JSON with a `model`, the upload is
  `POST /upload/<name>`, and the filament box talks over a websocket on the fixed port 9999, so bind the
  stand-in to a loopback address of its own (127.0.0.x), or two runs clash. (#8733, #9359, #10740, #12340,
  #15638, #16030)
- Whether the connection's settings were saved shows in `<datadir>/user/default/machine/*.json`. (#18450)

Worked in #18541 (a click that reached the wrong page after an upload) and #18305 (a webcam in Mainsail).
