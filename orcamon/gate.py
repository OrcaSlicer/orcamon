"""gate: whether this event gets a run, and on which OS. The workflow's first job, on any orcamon runner.

It answers one of two questions, and its reasoning goes into the run's summary either way. For an issue that is
new, or that a maintainer starts a run on: is it the bot's business? For what the reporter writes later: does it
call for the bot to act?

- A new issue: skipped quietly when it's a pull request, a bot's, locked or already closed. Otherwise
  the gate's model, with no tools, reads it and says whether it may be an app bug. When it says no, the gate
  posts the model's reason (texts.out_of_scope) and labels the issue bot_out_of_scope, so the reporter knows the
  bot saw it and why it did nothing; a maintainer who disagrees comments `/bot orcamon`.
- `/bot orcamon …`: from someone with write access or above (ORCAMON_ALLOW_TRIAGE=1 lets the triage
  role in too), checked through the API. The gate reacts 🚀, and asks no model.
- The reporter's comment on an open issue: the model reads the bot's last result and everything written since, and
  says whether the reporter brings a point for the bot to act on: an objection with a reason, new information, a
  question. An acknowledgement or a complaint gets no run. The gate reacts 🚀 when a run starts and 👀 when none
  does (not to a comment edited while the model read it), and posts nothing. After a no, the reporter's next comment
  asks again, about all of them together.
- workflow_dispatch with an issue number: a maintainer starting a run from the Actions page. With its
  "Check scope first" box ticked (gate: true), the model reads the issue as for a new one, and a
  no ends the run with the model's reason in the summary, posting nothing; unticked, the run starts whatever
  the model would say, as after /bot orcamon.

The model and its effort level are ORCAMON_GATE_MODEL and ORCAMON_GATE_EFFORT, which the workflow sets from the
repository's variables of those names. Unset, empty or not usable, they fall back to FALLBACK_MODEL here and to
common.FALLBACK_EFFORT; a model that gives no answer is replaced by the fallback too.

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
FALLBACK_MODEL = "claude-haiku-5-5"  # when ORCAMON_GATE_MODEL names none, or one that gives no answer
OS_WORDS = {"linux": "Linux", "macos": "macOS", "mac os": "macOS", "osx": "macOS", "os x": "macOS", "mac": "macOS",
            "windows": "Windows", "win": "Windows"}
NO_REASON = "the gate's model gave no reason that can be shown"
FIRST_RESULT_S = 2 * 3600  # by when a new issue has the bot's result, with time to wait for a runner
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


# ---- the gate's model ----------------------------------------------------------------------------

def fill(name, **values):
    """prompts/<name> with each {key} replaced by its value. Values are GitHub text, so a {key} in one stays."""
    with open(os.path.join(common.action_dir(), "prompts", name), encoding="utf-8") as f:
        template = f.read()
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), template)


def prompt(issue):
    """The question about a new issue: is it for the bot?"""
    return fill("gate.md", title=issue.get("title") or "", body=(issue.get("body") or "(no description)")[:20000],
                labels=", ".join(lbl.get("name", "") for lbl in issue.get("labels") or []) or "none")


def reply_prompt(issue, comments, comment_id):
    """The question about the reporter's comment comment_id, with everything written since the result it follows:
    does it call for the bot to act? A run that was going may have posted a newer result without reading it."""
    asked = next((i for i, c in enumerate(comments) if c.get("id") == comment_id), len(comments))
    at = labels.last_result(comments[:asked])
    since = comments if at is None else comments[at + 1:]
    reporter = (issue.get("user") or {}).get("login")

    def who(c):
        login = (c.get("user") or {}).get("login", "?")
        return "the reporter" if login == reporter else f"{login} ({(c.get('author_association') or 'none').lower()})"
    # The newest matter most, and an email reply quotes what it answers below its own text.
    written = "\n\n".join(f"## By {who(c)}\n\n{(c.get('body') or '').strip()[:4000]}" for c in since[-15:])
    return fill("reply.md", title=issue.get("title") or "", body=(issue.get("body") or "(no description)")[:8000],
                result="(none yet: its first run may still be going)" if at is None else comments[at]["body"][:8000],
                comments=written)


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


def model():
    """(the gate's model, its effort level)"""
    return common.model("ORCAMON_GATE_MODEL", FALLBACK_MODEL), common.effort("ORCAMON_GATE_EFFORT")


def ask_model(question):
    """(run, reason) for a prompt. A model that gives no answer, as one ORCAMON_GATE_MODEL misnames, is replaced
    by the fallback. When that can't answer either, the issue runs: the triage decides then."""
    why = ""
    for name, effort in dict.fromkeys((model(), (FALLBACK_MODEL, common.FALLBACK_EFFORT))):
        answer = ask(question, name, effort)
        if not isinstance(answer, str):
            return answer
        why = f"the gate {answer}"
        common.warn(why)
    return True, why


def ask(question, name, effort):
    """(run, reason) from the model name for a prompt, or why there is none. The model has no tools, no session
    and no GitHub token."""
    common.log(f"asking {name} at {effort} effort")
    with tempfile.TemporaryDirectory() as config:
        env = dict(common.without(os.environ, common.GITHUB_SECRETS), CLAUDE_CONFIG_DIR=config)
        cmd = [tools.claude(), "-p", question, "--model", name, "--effort", effort, "--tools", "",
               "--output-format", "json", "--json-schema", json.dumps(SCHEMA), "--no-session-persistence",
               "--disable-slash-commands", "--strict-mcp-config"]
        try:
            p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300,
                               stdin=subprocess.DEVNULL, cwd=config)
        except (OSError, subprocess.TimeoutExpired) as e:
            return f"couldn't ask {name} ({type(e).__name__})"
    return parse_answer(p.stdout) or f"got no answer from {name} (exit {p.returncode})"


# ---- deciding ------------------------------------------------------------------------------------

def decide_reply(repo, number, comment_id, out):
    """Fill out for the reporter's comment."""
    issue = github.get(f"repos/{repo}/issues/{number}")  # "Close with comment" sends its event before it closes
    if issue.get("state") != "open" or issue.get("locked"):
        out["reason"] = "the reporter's comment: the issue is closed or locked"
        return out
    comments = github.get_all(f"repos/{repo}/issues/{number}/comments?per_page=100")
    age = (common.utcnow() - common.parse_iso(issue["created_at"])).total_seconds()
    if labels.last_result(comments) is None and age > FIRST_RESULT_S:
        out["reason"] = "the reporter's comment: the bot has posted no result on this issue"
        return out
    if any((c.get("user") or {}).get("type") == "Bot" and texts.LAST_FOLLOW_UP in (c.get("body") or "") for c in comments):
        # No reaction either: the reply was not judged, which keeps an issue that waits for information open.
        out["reason"] = "the reporter's comment: the bot's own follow-ups on this issue are used up; a maintainer can start more"
        return out
    run, reason = ask_model(reply_prompt(issue, comments, comment_id))
    read = next((c for c in comments if c.get("id") == comment_id), {})
    out.update(run=run, reason=f"the reporter's comment: {reason or NO_REASON}", react=comment_id,
               read_at=read.get("updated_at"), os=choose_os(issue_oses(issue.get("body")), None, available_oses()))
    return out


def reaction(repo, d):
    """The reaction to the comment d["react"], or None for none. READ_REACTION tells the auto-close workflow that
    the reply brought nothing, so a reply edited since the model read it, perhaps to add the file, doesn't get it."""
    if d["run"]:
        return labels.RUN_REACTION
    try:
        now = github.get(f"repos/{repo}/issues/comments/{d['react']}").get("updated_at")
    except (github.GitHubError, OSError):
        return None
    return labels.READ_REACTION if now == d.get("read_at") else None


def decide(event_name, payload, repo):
    """{"run": bool, "os": …, "reason": …, "post": text to post or None, "react": comment id or None}, and for
    the reporter's comment "read_at": when it was last edited, as the model read it."""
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
            run, reason = ask_model(prompt(issue))
            if not run:
                out.update(run=False, reason=f"not an app bug ({reason or NO_REASON}); to run it anyway, untick "
                                             "\"Check scope first\"")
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
            run, reason = ask_model(prompt(issue))
            out.update(run=run, reason=reason or NO_REASON, post=None if run else texts.out_of_scope(reason),
                       os=choose_os(issue_oses(issue.get("body")), None, available_oses()))
        return out
    if event_name == "issue_comment":
        c = payload.get("comment") or {}
        user = c.get("user") or {}
        by_reporter = user.get("login") == (issue.get("user") or {}).get("login")
        if payload.get("action") != "created":
            out["reason"] = f"issue_comment {payload.get('action')}"
        elif user.get("type") == "Bot":
            out["reason"] = "a bot's comment"
        elif "pull_request" in issue:
            out["reason"] = "pull requests come in a later phase"
        elif BOT_COMMAND.match(c.get("body") or ""):
            role = github.permission(repo, user.get("login", ""))
            allowed = github.WRITERS + (("triage",) if common.env_flag("ORCAMON_ALLOW_TRIAGE") else ())
            if role in allowed:
                instructions = BOT_COMMAND.sub("", c.get("body") or "", count=1)
                out.update(run=True, reason=f"/bot orcamon from a {role}", react=c.get("id"),
                           os=choose_os(issue_oses(issue.get("body")), requested_os(instructions), available_oses()))
            elif by_reporter:
                return decide_reply(repo, issue["number"], c.get("id"), out)
            else:
                out["reason"] = f"the commenter's role is {role}"
        elif by_reporter:
            return decide_reply(repo, issue["number"], c.get("id"), out)
        else:
            out["reason"] = "neither a /bot orcamon command nor the reporter's comment"
        return out
    out["reason"] = f"event {event_name}"
    return out


def main(argv=None):
    repo, event_name = common.repo(), os.environ.get("GITHUB_EVENT_NAME", "")
    payload = common.event()
    d = decide(event_name, payload, repo)
    number = (payload.get("issue") or {}).get("number") or (payload.get("inputs") or {}).get("issue")
    how = reaction(repo, d) if d["react"] and not common.dry_run() else None
    if how:
        github.react(repo, d["react"], how)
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
