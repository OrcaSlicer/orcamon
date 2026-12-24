"""gate: whether this event gets a run, and on which OS. The workflow's first job, on any orcamon runner.

- A new issue: skipped quietly when it's a pull request, a bot's, locked or already closed. Otherwise
  Haiku, with no tools, reads it and says whether it may be an app bug. When it says no, the gate posts
  Haiku's reason (texts.out_of_scope) and labels the issue bot_out_of_scope, so the reporter knows the
  bot saw it and why it did nothing; a maintainer who disagrees comments `/bot orcamon`.
- `/bot orcamon …`: from someone with write access or above (ORCAMON_ALLOW_TRIAGE=1 lets the triage
  role in too), checked through the API. The gate reacts 👀; no Haiku.
- workflow_dispatch with an issue number: a maintainer starting a run from the Actions page. With its
  "Check scope with Haiku first" box ticked (gate: true), Haiku reads the issue as for a new one, and a
  no ends the run with Haiku's reason in the summary, posting nothing; unticked, the run starts whatever
  Haiku would say, as after /bot orcamon.

The OS is the one the maintainer's instructions name ("on Windows"), else one the issue form lists,
Linux first, among the OSes that have runners (ORCAMON_OSES, default Linux), else the first of those.

Outputs: run (true/false), os (Linux, macOS or Windows), reason.
"""

import json
import os
import re
import subprocess
import tempfile

from . import common, github, labels, texts, tools

BOT_COMMAND = re.compile(r"^\s*/bot\s+orcamon\b", re.I)
GATE_MODEL = "claude-haiku-5-5"
OS_WORDS = {"linux": "Linux", "macos": "macOS", "mac os": "macOS", "osx": "macOS", "os x": "macOS", "mac": "macOS",
            "windows": "Windows", "win": "Windows"}
NO_REASON = "Haiku gave no reason that can be shown"
SCHEMA = {"type": "object", "properties": {"run": {"type": "boolean"}, "reason": {"type": "string"}},
          "required": ["run", "reason"]}


# ---- the OS --------------------------------------------------------------------------------------

def _os_names(text):
    found = []
    for m in re.finditer(r"\b(mac ?os|os ?x|osx|macos|mac|windows|win|linux)\b", text or "", re.I):
        name = OS_WORDS.get(re.sub(r"\s+", " ", m.group(1).lower()))
        if name and name not in found:
            found.append(name)
    return found


def issue_oses(body):
    """The OSes the issue form's "Operating System (OS)" answer lists."""
    m = re.search(r"^###\s*Operating System[^\n]*\n+(.*?)(?=^###\s|\Z)", body or "", re.M | re.S)
    return _os_names(m.group(1)) if m else []


def requested_os(instructions):
    """The OS a maintainer's instructions ask for: "on Windows", "try it on macOS"."""
    m = re.search(r"\bon (mac ?os|os ?x|macos|mac|windows|linux)\b", instructions or "", re.I)
    return _os_names(m.group(1))[0] if m else None


def available_oses():
    names = _os_names(os.environ.get("ORCAMON_OSES") or "Linux")
    return names or ["Linux"]


def choose_os(listed, requested, available):
    if requested in available:
        return requested
    for name in ("Linux", "Windows", "macOS"):
        if name in listed and name in available:
            return name
    return "Linux" if "Linux" in available else available[0]


# ---- Haiku ---------------------------------------------------------------------------------------

def prompt(issue):
    with open(os.path.join(common.action_dir(), "prompts", "gate.md"), encoding="utf-8") as f:
        template = f.read()
    labels = ", ".join(lbl.get("name", "") for lbl in issue.get("labels", [])) or "none"
    body = (issue.get("body") or "(no description)")[:20000]
    return (template.replace("{title}", issue.get("title") or "").replace("{labels}", labels)
            .replace("{body}", body))


def parse_answer(stdout):
    """(run, reason) from `claude -p --output-format json` with a JSON schema, or None. The reason is one
    clean line, checked like a comment (texts.fit_reason), as it goes to the public log and summary: a line
    starting with :: there is a command to the runner. Empty when it can't be shown."""
    try:
        result = json.loads(stdout)
    except ValueError:
        return None
    answer = result.get("structured_output") if isinstance(result, dict) else None
    if not isinstance(answer, dict):
        text = (result.get("result") if isinstance(result, dict) else "") or ""
        m = re.search(r"\{.*\}", text, re.S)
        try:
            answer = json.loads(m.group(0)) if m else None
        except ValueError:
            answer = None
    if not isinstance(answer, dict) or not isinstance(answer.get("run"), bool):
        return None
    return answer["run"], texts.fit_reason(answer.get("reason"))


def ask_haiku(issue):
    """(run, reason). Haiku has no tools, no session and no GitHub token. When it can't answer, the
    issue runs: the triage decides then."""
    model = os.environ.get("ORCAMON_GATE_MODEL") or GATE_MODEL
    with tempfile.TemporaryDirectory() as config:
        env = dict(common.without(os.environ, common.GITHUB_SECRETS), CLAUDE_CONFIG_DIR=config)
        cmd = [tools.claude(), "-p", prompt(issue), "--model", model, "--tools", "", "--output-format", "json",
               "--json-schema", json.dumps(SCHEMA), "--no-session-persistence", "--disable-slash-commands",
               "--strict-mcp-config"]
        try:
            p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300,
                               stdin=subprocess.DEVNULL, cwd=config)
        except (OSError, subprocess.TimeoutExpired) as e:
            return True, f"the gate couldn't ask Haiku ({type(e).__name__})"
    answer = parse_answer(p.stdout)
    if answer is None:
        return True, f"the gate got no answer from Haiku (exit {p.returncode})"
    return answer


# ---- deciding ------------------------------------------------------------------------------------

def decide(event_name, payload, repo):
    """{"run": bool, "os": …, "reason": …, "post": text to post or None, "react": comment id or None}."""
    issue = payload.get("issue") or {}
    out = {"run": False, "os": None, "reason": "", "post": None, "react": None}
    if event_name == "workflow_dispatch":
        n = str((payload.get("inputs") or {}).get("issue") or "")
        if not n.isdigit():
            out["reason"] = "workflow_dispatch needs an issue number"
            return out
        issue = github.get(f"repos/{repo}/issues/{n}")
        inputs = payload.get("inputs") or {}
        instructions = inputs.get("instructions") or ""
        out.update(run="pull_request" not in issue, reason="started from the Actions page",
                   os=choose_os(issue_oses(issue.get("body")), requested_os(instructions), available_oses()))
        if out["run"] and str(inputs.get("gate", "")).lower() == "true":
            run, reason = ask_haiku(issue)
            if not run:
                out.update(run=False, reason=f"Haiku: not an app bug ({reason or NO_REASON}); to run it anyway, untick "
                                             "\"Check scope with Haiku first\"")
        return out
    if event_name == "issues":
        if payload.get("action") != "opened":
            out["reason"] = f"issues {payload.get('action')}"
        elif "pull_request" in issue:
            out["reason"] = "a pull request"
        elif (issue.get("user") or {}).get("type") == "Bot":
            out["reason"] = "opened by a bot"
        elif issue.get("locked"):
            out["reason"] = "the issue is locked"
        elif issue.get("state") != "open":
            out["reason"] = "the issue is closed"
        else:
            run, reason = ask_haiku(issue)
            out.update(run=run, reason=reason or NO_REASON, post=None if run else texts.out_of_scope(reason),
                       os=choose_os(issue_oses(issue.get("body")), None, available_oses()))
        return out
    if event_name == "issue_comment":
        c = payload.get("comment") or {}
        user = c.get("user") or {}
        if payload.get("action") != "created" or not BOT_COMMAND.match(c.get("body") or ""):
            out["reason"] = "not a /bot orcamon command"
        elif user.get("type") == "Bot":
            out["reason"] = "a bot's comment"
        elif "pull_request" in issue:
            out["reason"] = "pull requests come in a later phase"
        else:
            role = github.permission(repo, user.get("login", ""))
            allowed = github.WRITERS + (("triage",) if common.env_flag("ORCAMON_ALLOW_TRIAGE") else ())
            if role not in allowed:
                out["reason"] = f"the commenter's role is {role}"
            else:
                instructions = BOT_COMMAND.sub("", c.get("body") or "", count=1)
                out.update(run=True, reason=f"/bot orcamon from a {role}", react=c.get("id"),
                           os=choose_os(issue_oses(issue.get("body")), requested_os(instructions), available_oses()))
        return out
    out["reason"] = f"event {event_name}"
    return out


def main(argv=None):
    repo, event_name = common.repo(), os.environ.get("GITHUB_EVENT_NAME", "")
    payload = common.event()
    d = decide(event_name, payload, repo)
    number = (payload.get("issue") or {}).get("number") or (payload.get("inputs") or {}).get("issue")
    if d["react"] and not common.dry_run():
        github.react(repo, d["react"], "eyes")
    if d["post"]:
        if common.dry_run():
            common.log(f"dry run: would post {d['post']!r} and add the label {labels.OUT_OF_SCOPE}")
        else:
            github.comment(repo, number, d["post"])
            current = [lbl.get("name") for lbl in (payload.get("issue") or {}).get("labels") or []]
            labels.apply(repo, number, current, [labels.OUT_OF_SCOPE], [])
    common.set_output("run", "true" if d["run"] else "false")
    common.set_output("os", d["os"] or "Linux")
    common.log(f"#{number}: {'run on ' + d['os'] if d['run'] else 'no run'} ({d['reason']})")
    common.summary(f"**orcamon gate** #{number}: {'run on ' + d['os'] if d['run'] else 'no run'}: {d['reason']}")
    return 0
