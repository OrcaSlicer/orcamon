"""Every orcamon command: python -I -B -X utf8 main.py <command> [args]. See orcamon/cli.py."""

import os
import subprocess
import sys

if __name__ == "__main__" and sys.platform == "win32" and not sys.flags.utf8_mode:
    # Issue text, comments and Claude's records hold any character, and Windows' default code page
    # can't encode most of them. The action starts every step in UTF-8 mode; this covers a person
    # typing `python main.py …`.
    sys.exit(subprocess.run([sys.executable, "-X", "utf8", *sys.orig_argv[1:]]).returncode)

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from orcamon import cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(cli.main())
