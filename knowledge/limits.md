# What can't be reproduced here

A run uses the nightly for its runner's OS (Linux, macOS or Windows; see your `run_start` record), with
no printer and no network services. On Linux the app runs on a private headless screen; on macOS and
Windows on the runner's desktop.

- **What a real printer does** with what it is sent (moves, heating, a file it refuses, what its camera
  shows): `cannot_test_here`. What OrcaSlicer does on its side can be tested for a printer reached over the
  network (Klipper, OctoPrint and others): connecting, uploading, the send dialog, and the Device tab with the
  printer's web page. Use the stand-in printer in `recipes/printer-host.md`. (#18541 and #18305 were
  reproduced that way.)
- **Bambu Lab printers over LAN or cloud**: what the network plugin, Bambu's cloud or the printer itself
  answers is `cannot_test_here`: no plugin, no account, no printer. The screens are another matter. The native
  Device tab and the Send print job dialog with its filament mapping do open without them: `preferences_set {"values":{"use_printer_agents":true}}` and a stand-in printer
  (`recipes/printer-host.md`). So a bug in what those screens show or do can be tested here. (15 runs, among them
  #3468, #13024, #14743, #16328, #16836, #18019) The Calibration menu's tests need no printer:
  `calibration_generate_test`.
- **A Bambu connection, send or plugin report**: the plugin's version decides much, and upgraded installs keep
  old ones (Preferences > Online > Network plug-in version shows it). It is worth one of your questions when the
  report and its log don't explain the failure. A failed send shows "Error code: 0"; the real code is in the
  log, as `print_job: failed, result = N`. (#11499, #13146, #14379, #14657, #14927, #18049; the code: #12502,
  #14883)
- **Another OS's behaviour** (native dialogs, Metal or DirectX rendering, installer issues): on a run
  of another OS, `cannot_test_here`, naming the OS it needs, unless the report suggests it also
  happens on this run's OS.
- **GPU-driver specific rendering**: only one GPU here; say so if it doesn't show. It is `needs_info` when
  the report doesn't give the reporter's GPU and driver, and `cannot_test_here` when it does and this
  machine has another one. Never `not_reproduced`, unless they match. Go by what the app draws with, not by
  the cards the machine lists: the log's "got opengl version" line names the renderer. A reporter's log has that
  line only at info level or finer, and on a machine with two cards it names the one that session used. (#6433,
  #10958, #11698, #14240, #14571, #17641, #17862, #17925)
- **Native Wayland and EGL**: `orcamon-app launch` runs the app under X11 on one private screen, whatever
  `GDK_BACKEND` you export; `app_state`'s `display_backend` says which is in use. (18 runs, among them #6433,
  #10958, #11519, #12094, #13962, #14961, #16509) A native Wayland session takes a compositor of your own:
  `gnome-shell --headless --wayland --no-x11 --virtual-monitor 1600x1000 --wayland-display <name>` under
  `dbus-run-session` with a private `XDG_RUNTIME_DIR`, then `orcamon-app launch` with `ORCAMON_HEADLESS=none`,
  that runtime dir, its bus address and `WAYLAND_DISPLAY`, and `DISPLAY` unset. (#10059, #14187) This matters
  for a bug in windows, input, scaling or rendering that the report ties to its session: seen or not seen under
  the other kind of session, it isn't settled.
- **Releases before 2.6**: OrcaSlicer's MCP server first ships in 2.6, so only nightlies can be tested.
  `orcamon-app fetch-release` refuses older releases and the reporter's version can't be tried. Don't
  download one yourself. To see whether a bug is fixed already, look for
  the fix PR in the issue's timeline
  (`gh api repos/OrcaSlicer/OrcaSlicer/issues/<n>/timeline`) and check that the nightly
  contains its merge commit (step 5 of the skill). (8 runs, among them #18230, #18440, #18540) When a search
  finds no fix, list the commits of the source file that does the work
  (`gh api 'repos/OrcaSlicer/OrcaSlicer/commits?path=<file>'`), then `commits/<sha>/pulls` names the pull
  request. (#4899, #11905, #14045, #14091, #15829) A pull request merged into another branch, or picked into a
  release, compares as `diverged` though the build has the change: check the changed line in the file at the
  build's commit. (#13979, #15025)
- **Building OrcaSlicer from source and its developer tools**: runs use prebuilt nightlies. `out_of_scope`.
  (#18425, #18454)
