"""The issue's history file, hist_<N>.jsonl: one JSON object per line, append-only, oldest first.

It is the issue's story, for the scripts and for people; Claude's own memory of earlier runs is its
session (its id in session-id.txt). Records, in the order a run writes them:

  trigger    prepare          a request this run handles: the issue being opened, a maintainer's
                              /bot orcamon command (who, their instructions), or a run started from
                              the Actions page
  fetch      prepare          what's new: comments, attachments
  run_start  triage           the build, the OS, the model and effort
  guard      orcamon-guard    a refused call
  claude     Claude           verdict, summary, the comment to post, lessons (through hist-append)
  verify     triage           the bot's own replay check of a reproduced bug
  run_end    triage           how the run ended; the session id, resumed or new, and why a new one began;
                              tokens used and the subscription's limit
  published  publish          what was posted: the text, its URL, the labels, the requests it handled

Claude can only append, through hist-append, and only records the scripts don't write.
"""

import json
import os
import re
import sys

from . import cache, common

RESERVED = {"trigger", "fetch", "run_start", "guard", "verify", "run_end", "published"}
MAX_LINE = 100_000
MAX_COMMENT = 60_000


def path_for(issue):
    return os.path.join(common.issue_dir(issue), f"hist_{int(issue)}.jsonl")


def append(path, record, run=None):
    """Append one record, adding ts and run. Raises ValueError for anything but a JSON object with a
    string type, or a record too large."""
    if not isinstance(record, dict) or not isinstance(record.get("type"), str) or not record["type"]:
        raise ValueError('a record is a JSON object with a "type"')
    rest = {k: v for k, v in record.items() if k not in ("ts", "run", "type")}
    rec = {"ts": common.iso(common.utcnow()), "run": str(run or common.current_run()), "type": record["type"], **rest}
    line = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
    if len(line) > MAX_LINE:
        raise ValueError(f"record too large ({len(line)} > {MAX_LINE} characters): summarize")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with cache.file_lock(path + ".lock", timeout=60), open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())
    return rec


def read(path):
    """Every well-formed record, oldest first; a broken line is skipped, never fatal."""
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    out.append(rec)
    except OSError:
        pass
    return out


def last(records, type_, run=None):
    for rec in reversed(records):
        if rec.get("type") == type_ and (run is None or rec.get("run") == str(run)):
            return rec
    return None


def checked_path(path):
    """The real path of a hist file inside an issue folder: <home>/<N>/hist_<N>.jsonl. Anything else is
    refused, so hist-append can't be used to write other files."""
    real = os.path.realpath(path)
    folder, name = os.path.split(real)
    m = re.fullmatch(r"hist_(\d+)\.jsonl", name)
    if not m or os.path.basename(folder) != m.group(1) or \
            os.path.normcase(os.path.dirname(folder)) != os.path.normcase(os.path.realpath(common.home())):
        raise ValueError(f"not an issue's hist file: {path}")
    return real


def _inline_comment(record, hist_path):
    """A record may name its comment as a file ("comment_file"), so Markdown needn't be quoted inside
    JSON. The file must be in the issue's .work folder; its text becomes "comment"."""
    name = record.pop("comment_file", None)
    if name is None:
        return record
    work = os.path.realpath(os.path.join(os.path.dirname(hist_path), ".work"))
    path = os.path.realpath(os.path.join(os.path.dirname(hist_path), name))  # relative: to the issue folder
    if not os.path.normcase(path).startswith(os.path.normcase(work) + os.sep):
        raise ValueError("comment_file must be a file in this issue's .work folder")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if len(text) > MAX_COMMENT:
        raise ValueError(f"the comment is too long ({len(text)} > {MAX_COMMENT} characters)")
    record["comment"] = text
    return record


def cli_append(argv=None, stdin=None):
    """hist-append <hist file> ['<json record>']   (without the record argument, it is read from stdin)"""
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) not in (1, 2):
        print("usage: hist-append hist_<N>.jsonl '{\"type\":\"claude\", ...}'   (or the record on stdin)",
              file=sys.stderr)
        return 2
    try:
        path = checked_path(argv[0])
        text = argv[1] if len(argv) == 2 else (stdin or sys.stdin).read()
        record = json.loads(text)
        if isinstance(record, dict) and record.get("type") in RESERVED:
            raise ValueError(f'type "{record["type"]}" is written by the scripts')
        if isinstance(record, dict):
            record = _inline_comment(record, path)
        rec = append(path, record)
    except (OSError, ValueError) as e:
        print(f"hist-append: {e}", file=sys.stderr)
        return 1
    print(f"appended a {rec['type']} record for run {rec['run']}")
    return 0


def stop_hook(stdin=None):
    """The Claude Code Stop hook: during an orcamon run, the session may end only once this run's
    claude record is in the hist file. Exit 2 blocks the stop and shows stderr to Claude; a second
    stop (stop_hook_active) is always allowed, so it can't loop."""
    try:
        data = json.load(stdin or sys.stdin)
    except ValueError:
        data = {}
    issue, run = os.environ.get("ORCAMON_ISSUE"), os.environ.get("ORCAMON_RUN_ID")
    if data.get("stop_hook_active") or not issue or not run:
        return 0
    if last(read(path_for(issue)), "claude", run):
        return 0
    print(f"Before you end, append this run's record (step 7 of the orcamon skill), for example:\n"
          f"  hist-append hist_{issue}.jsonl <<'EOF'\n"
          f'  {{"type":"claude","status":"...","classification":"...","summary":"...",'
          f'"comment_file":".work/{run}/comment.md","lessons":["..."]}}\n'
          f"  EOF", file=sys.stderr)
    return 2
