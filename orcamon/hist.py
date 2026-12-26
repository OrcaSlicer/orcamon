"""The issue's history file, hist_<N>.jsonl: one JSON object per line, append-only, oldest first.

It is the issue's story, for the scripts and for people; Claude's own memory of earlier runs is its
session (its id in session-id.txt). Records, in the order a run writes them:

  trigger    prepare          a request this run handles: the issue being opened, a maintainer's
                              /bot orcamon command (who, their instructions), a run started from the
                              Actions page, or the reporter's reply to the bot
  fetch      prepare          what's new: comments, attachments
  run_start  triage           the build, the OS, the OSes orcamon has runners on, the model and effort
  guard      orcamon-guard    a refused call
  claude     Claude           verdict, summary, the comment to post, lessons (through hist-append)
  verify     triage           the bot's own replay check of a reproduced bug
  run_end    triage           how the run ended; the session id, resumed or new, and why a new one began;
                              the session's cost so far (cost_usd) and this run's part of it
                              (run_cost_usd); tokens used and the subscription's limit
  published  publish          what was posted: the text, its URL, the labels, the requests it handled

Claude can only append, through hist-append, and only records the scripts don't write.
"""

import json
import os
import re
import sys

from . import builds, cache, common, github, texts

RESERVED = {"trigger", "fetch", "run_start", "guard", "verify", "run_end", "published"}
MAX_LINE = 100_000
MAX_COMMENT = 20_000  # a comment is a few lines and a table or two
FIXABLE = ("cannot_test_here", "needs_info", "not_reproduced")  # the statuses fixed_by goes with
MAY_BE_INTENDED = re.compile(r"\bmay be (?:intended|intentional|by design)\b", re.I)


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
        record["comment"] = f.read()
    return record


TYPES = {"string": lambda v: isinstance(v, str),
         "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
         "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
         "boolean": lambda v: isinstance(v, bool),
         "array": lambda v: isinstance(v, list),
         "object": lambda v: isinstance(v, dict)}


def schema():
    return common.read_json(os.path.join(common.action_dir(), "skills", "orcamon", "references",
                                         "record.schema.json"))


def _value_problems(key, value, spec):
    if "const" in spec and value != spec["const"]:
        return [f"{key} must be {json.dumps(spec['const'])}"]
    if "enum" in spec and value not in spec["enum"]:
        return [f"{key} must be one of {', '.join(map(str, spec['enum']))}, not {json.dumps(value)}"]
    kind = spec.get("type")
    if kind in TYPES and not TYPES[kind](value):
        return [f"{key} must be a{'n' if kind[0] in 'aeiou' else ''} {kind}"]
    if kind in ("number", "integer") and not spec.get("minimum", value) <= value <= spec.get("maximum", value):
        return [f"{key} must be at least {spec.get('minimum')}" if "maximum" not in spec else
                f"{key} must be between {spec.get('minimum')} and {spec['maximum']}"]
    if kind == "array" and len(value) > spec.get("maxItems", len(value)):
        return [f"{key} may hold at most {spec['maxItems']}, not {len(value)}: keep what matters most"]
    if kind == "array" and "items" in spec:
        return [p for i, item in enumerate(value) for p in _value_problems(f"{key}[{i}]", item, spec["items"])]
    return []


def not_reproduced_problems(record, run_os, fixed):
    """Why "it didn't happen here" doesn't settle the report; empty when it does. An issue closes on this
    verdict, so it takes the reporter's file or exact steps, on an OS the report is from. fixed stands in
    for both: a merged fix that is in the tested build, as then not seeing the bug is what's expected, or
    the reporter's own word that it no longer happens (resolved_in). A bug that only shows sometimes, or
    a question still open for the reporter, is never settled."""
    missing = [key for key in ("tested_with", "reporter_oses", "intermittent") if key not in record]
    if missing:
        return [f"a not_reproduced record needs {key}" for key in missing]
    problems = []
    if record.get("missing_info"):
        problems.append("it still asks the reporter for something (missing_info): that is needs_info")
    if record["intermittent"]:
        problems.append("the bug only shows sometimes, so not seeing it proves little: use needs_info and ask for "
                        "what would catch it, or cannot_test_here when the report has all of that already")
    if fixed:
        return problems
    if record["tested_with"] == "stand_in":
        problems.append("only a stand-in was tested, so the reporter's file or exact steps are still needed: "
                        "use needs_info")
    if not record["reporter_oses"]:
        problems.append("the report doesn't say which OS it is from: use needs_info, and ask")
    elif run_os not in record["reporter_oses"]:
        problems.append(f"the report is from {', '.join(map(str, record['reporter_oses']))} and this run was on "
                        f"{run_os}: use cannot_test_here, or needs_info if the reporter can help")
    return problems


def fix_problems(record):
    """Why the pull request in fixed_by can't stand as the fix; empty when it can. It is checked here, while
    Claude can still change its verdict and its comment, because the comment says the bug is fixed."""
    fix = record.get("fixed_by")
    commit = builds.commit_of(os.environ.get("ORCAMON_BUILD"))
    if not fix or (commit and github.merged_into(common.repo(), fix, commit)):
        return []
    return [f"GitHub doesn't confirm that pull request #{fix} is merged and in this run's build: leave fixed_by out, "
            "don't call the bug fixed in the comment, and choose the status without it"]


def resolution_problems(record, number):
    """Why the reporter's comment in resolved_in can't stand as their word that the problem is gone; empty when it
    can. What the comment says is Claude's reading; that the reporter wrote it, on this issue, is GitHub's."""
    if not record.get("resolved_in") or github.by_reporter(common.repo(), record["resolved_in"], number):
        return []
    return ["resolved_in must link the comment on this issue in which its reporter says that the problem no longer "
            f"happens, such as https://github.com/{common.repo()}/issues/{number}#issuecomment-2, and GitHub doesn't "
            "confirm this one: leave resolved_in out, and choose the status without it"]


def ruling_problems(record):
    """Why a maintainer's ruling that the behaviour is by design can't be told as one; empty when it can."""
    if record.get("by_design") != "ruled" or github.by_maintainer(common.repo(), record.get("ruled_in")):
        return []
    return ["ruled_in must link the comment in which an owner, a member or a collaborator says that this is by design, "
            f"such as https://github.com/{common.repo()}/issues/1#issuecomment-2, and GitHub doesn't confirm this one: use "
            "by_design possible"]


def claude_record_problems(record):
    """What makes Claude's record wrong, by record.schema.json and the rules its descriptions give for
    each status; empty when it is right. Keys the schema doesn't name are allowed."""
    sch = schema()
    problems = [f"{key} is missing" for key in sch["required"] if key not in record]
    for key, value in record.items():
        if key in sch["properties"]:
            problems += _value_problems(key, value, sch["properties"][key])
    status = record.get("status")
    if status in ("out_of_scope", "cannot_test_here") and not record.get("scope_reason"):
        problems.append(f"a {status} record needs a scope_reason")
    reason = str(record.get("scope_reason") or "")
    if status == "out_of_scope" and len(reason) > texts.MAX_REASON:
        problems.append(f"scope_reason is {len(reason)} characters long, and the bot posts at most "
                        f"{texts.MAX_REASON}: shorten it")
    if len(str(record.get("comment") or "")) > MAX_COMMENT:
        problems.append(f"the comment is too long ({len(str(record['comment']))} > {MAX_COMMENT} characters)")
    if status != "reproduced" and record.get("by_design"):
        problems.append("by_design is for a reproduced bug: leave it out")
    if status != "not_reproduced" and record.get("resolved_in"):
        problems.append("resolved_in goes with not_reproduced: when the reporter says the problem is gone, that is "
                        "the verdict")
    asked = record.get("missing_info")
    if status == "needs_info" and record.get("fixed_by") and isinstance(asked, list) and len(asked) > 1:
        problems.append("with fixed_by the bot asks the reporter to try the nightly, which is one of the two things a "
                        "comment may ask for: leave one thing in missing_info")
    if status == "reproduced":
        if record.get("fixed_by"):
            problems.append("the bug showed on this build, so a pull request it contains didn't fix it: leave "
                            "fixed_by out")
        if not record.get("by_design") and MAY_BE_INTENDED.search(str(record.get("comment") or "")):
            problems.append("the comment says the behaviour may be intended: set by_design (possible, or ruled when a "
                            "maintainer has said so)")
    if status not in ("out_of_scope", "error", None):
        if not record.get("summary"):
            problems.append(f"a {status} record needs a summary")
        if status != "answered" and not str(record.get("comment") or "").strip():
            problems.append(f"a {status} record needs its comment (comment_file)")
    if status == "needs_info" and not record.get("missing_info"):
        problems.append("a needs_info record needs missing_info: what the reporter should add")
    if status == "not_reproduced" and not problems:
        problems += not_reproduced_problems(record, common.this_os(),
                                            fixed=bool(record.get("fixed_by") or record.get("resolved_in")))
    return problems


def takes_a_verdict(records):
    """Whether this run handles the issue's opening, so that an answer alone isn't enough."""
    run = str(common.current_run())
    return any(r.get("type") == "trigger" and r.get("kind") == "opened" and r.get("run") == run for r in records)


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
            problems = []
            if record.get("type") == "claude":
                number = int(re.fullmatch(r"hist_(\d+)\.jsonl", os.path.basename(path)).group(1))
                problems = claude_record_problems(record) or (
                    fix_problems(record) + ruling_problems(record) + resolution_problems(record, number))
                if record.get("status") == "answered" and takes_a_verdict(read(path)):
                    problems.append("this run handles a new issue, which takes a verdict: answered is for a later run")
            if problems:
                raise ValueError("the record wasn't added: " + "; ".join(problems) +
                                 " (references/record.schema.json)")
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
