# What can't be reproduced here

A run uses the nightly for its runner's OS (Linux, macOS or Windows; see your `run_start` record), with
no printer and no network services. On Linux the app runs on a private headless screen; on macOS and
Windows on the runner's desktop.

- **Printer connection, device tab, sending prints**: no printer. `cannot_test_here`. The send dialog
  opens, but without a printer it has no print options, and what it shows of a printer's filaments can't be
  checked. (#18332, #18378)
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
