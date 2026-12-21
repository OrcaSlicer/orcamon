# OrcaSlicer facts

Facts that helped reproduce issues. Each entry names the issue or run it came from.

- A build ships each vendor's profiles packed (`<Vendor>.opc`), and the app installs them itself. To
  read a profile as JSON (a printer's presets, a filament's settings), use the source tree:
  https://github.com/OrcaSlicer/OrcaSlicer/tree/main/resources/profiles. `orcamon-app launch --printer`
  reads that tree's JSON, so it fails on a build: set a vendor's printer up in the app instead.
  (Maintainer, after the first dry run of #18474.)
