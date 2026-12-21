# What can't be reproduced here

A run uses the nightly for its runner's OS (Linux, macOS or Windows; see your `run_start` record), with
no printer and no network services. On Linux the app runs on a private headless screen; on macOS and
Windows on the runner's desktop.

- **Printer connection, device tab, sending prints**: no printer. `cannot_test_here`.
- **Bambu network plugin, printer cloud services**: not installed, no account. `cannot_test_here`.
- **Another OS's behaviour** (native dialogs, Metal or DirectX rendering, installer issues): on a run
  of another OS, `cannot_test_here`, naming the OS it needs, unless the report suggests it also
  happens on this run's OS.
- **GPU-driver specific rendering**: only one GPU here; say so if it doesn't show.
