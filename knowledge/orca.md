# OrcaSlicer facts

Facts that helped reproduce issues. Each entry names the issue or run it came from.

- A build ships each vendor's profiles packed (`<Vendor>.opc`), and the app installs them itself when a
  printer or filament is installed (SKILL.md step 5). To read a profile's values as JSON, use the
  source tree: https://github.com/OrcaSlicer/OrcaSlicer/tree/main/resources/profiles. (Maintainer,
  after the dry runs of #18474.)
- At 100% sparse infill, OrcaSlicer prints all of it as internal solid infill, with the "Internal solid
  infill pattern". The sparse infill pattern is ignored by design. (Maintainer, #18489.)
- With `use_relative_e_distances` off, slicing stops with an error when `before_layer_change_gcode` or
  `layer_change_gcode` contains `G92 E0`, as in the MyKlipper and LONGER LK10 profiles. Take it out first.
  (#18513, #18514)
- A command-line bug can be shown without the app's window: on Linux,
  `~/.cache/orcamon/builds/<build>/app/AppRun --datadir <empty dir> --slice 0 --outputdir <dir> <file>`.
  `bin/orca-slicer` on its own misses its libraries. A replay can't express it, so give the command and its
  output in the comment. (#18326, #18439, #18540, #18573)
