# What can't be reproduced here

A run uses the nightly for its runner's OS (Linux, macOS or Windows; see your `run_start` record), with
no printer and no network services. On Linux the app runs on a private headless screen; on macOS and
Windows on the runner's desktop.

- **What a real printer does** with what it is sent (moves, heating, a file it refuses, what its camera
  shows): `cannot_test_here`. What OrcaSlicer does on its side can be tested for a printer reached over the
  network (Klipper, OctoPrint and others): connecting, uploading, the send dialog, and the Device tab with the
  printer's web page. Use the stand-in printer in `recipes/printer-host.md`. (#18541 and #18305 were
  reproduced that way.)
- **Bambu Lab printers over LAN or cloud**: they need the network plugin and a printer. The Device tab's own
  pages, the send dialog's options and filament mapping, and the wizards in the Calibration tab stay empty or
  disabled: `cannot_test_here`. (#18332, #18378, #18397, #18130) The Calibration menu's tests need no printer:
  `calibration_generate_test`.
- **Bambu network plugin, printer cloud services**: not installed, no account. `cannot_test_here`.
- **Another OS's behaviour** (native dialogs, Metal or DirectX rendering, installer issues): on a run
  of another OS, `cannot_test_here`, naming the OS it needs, unless the report suggests it also
  happens on this run's OS.
- **GPU-driver specific rendering**: only one GPU here; say so if it doesn't show. It is `needs_info` when
  the report doesn't give the reporter's GPU and driver, and `cannot_test_here` when it does and this
  machine has another one (`lspci | grep -i vga` on Linux). Never `not_reproduced`, unless they match.
- **Releases before 2.6**: OrcaSlicer's MCP server first ships in 2.6, so only nightlies can be tested.
  `orcamon-app fetch-release` refuses older releases and the reporter's version can't be tried. Don't
  download one yourself. To see whether a bug is fixed already, look for
  the fix PR in the issue's timeline
  (`gh api repos/OrcaSlicer/OrcaSlicer/issues/<n>/timeline`) and check that the nightly
  contains its merge commit (step 5 of the skill). (8 runs, among them #18230, #18440, #18540)
- **Building OrcaSlicer from source and its developer tools**: runs use prebuilt nightlies. `out_of_scope`.
  (#18425, #18454)
