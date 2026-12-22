# OrcaSlicer facts

Facts that helped reproduce issues. Each entry names the issue or run it came from.

- A build ships each vendor's profiles packed (`<Vendor>.opc`), and the app installs them itself when a
  printer or filament is installed (SKILL.md step 5). To read a profile's values as JSON, use the
  source tree: https://github.com/OrcaSlicer/OrcaSlicer/tree/main/resources/profiles. (Maintainer,
  after the dry runs of #18474.)
