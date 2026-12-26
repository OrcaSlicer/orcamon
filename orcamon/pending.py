"""The requests a run handles: every one no earlier run has, so requests that waited are merged.

GitHub keeps one job waiting per issue; a newer request cancels the one waiting. Nothing is lost,
because each run gathers its requests from the thread, not from the event that started it:

  opened     the issue itself, until a run has handled it
  command    each `/bot orcamon …` comment from someone with write access (checked again here), up to
             ORCAMON_REQUEST_MAX_AGE_DAYS (14) old
  dispatch   a run started from the Actions page, with its instructions
  reply      the reporter's comment that started this run, which the gate found a point to act on in

A request is handled once a `published` record lists it (the comment was posted, or written in a dry
run, or the run found nothing worth saying). A request whose run failed stays unhandled, so the next run
takes it.

A reply is different, as every run reads the whole thread: only the event's own comment makes one, and not
when an earlier run has read it, when the issue was closed meanwhile, or when replies have started
ORCAMON_MAX_REPLY_RUNS (3) runs on the issue already. Its text is never an instruction. The reply that starts
the last of those runs is marked `last`: Claude then leaves nothing waiting for another reply, and the comment
says that a maintainer takes it from there (texts.LAST_FOLLOW_UP), which also tells the gate to start no more.
"""

import datetime as dt
import time

from . import common, gate, github


def handled_ids(records):
    out = set()
    for r in records:
        if r.get("type") == "published":
            out.update(str(i) for i in r.get("handled") or [])
    return out


def read_by_a_run(records, comment_id):
    """Whether a run that posted its result had read this comment."""
    posted = {r.get("run") for r in records if r.get("type") == "published"}
    return any(comment_id in (r.get("new_or_edited_comments") or []) for r in records
               if r.get("type") == "fetch" and r.get("run") in posted)


def by_reporter(issue, comment):
    user = comment.get("user") or {}
    return user.get("type") != "Bot" and user.get("login") == (issue.get("user") or {}).get("login")


def reply_refused(records, issue, comment):
    """Why the reporter's comment starts no run, or None when it starts one."""
    if issue.get("state") != "open":
        return "the issue is closed"
    if read_by_a_run(records, comment["id"]):
        return "an earlier run has read it"
    runs = reply_runs(records)
    if runs >= max_reply_runs():
        return f"replies have started {runs} runs on this issue already; a maintainer can start more"
    return None


def max_reply_runs():
    return common.env_int("ORCAMON_MAX_REPLY_RUNS", 3)


def reply_runs(records):
    """How many runs the reporter's replies have started on the issue. A run that failed doesn't count."""
    ended = {r.get("run") for r in records if r.get("type") == "claude"}
    return len(ended & {r.get("run") for r in records if r.get("type") == "trigger" and r.get("kind") == "reply"})


def gather(records, issue, comments, repo, event_name, payload, run, roles=None):
    """The unhandled requests, oldest first."""
    done = handled_ids(records)
    roles = {} if roles is None else roles
    allowed = github.WRITERS + (("triage",) if common.env_flag("ORCAMON_ALLOW_TRIAGE") else ())
    cutoff = common.utcnow() - dt.timedelta(days=common.env_int("ORCAMON_REQUEST_MAX_AGE_DAYS", 14))
    out = []
    if "opened" not in done:
        out.append({"id": "opened", "kind": "opened", "by": (issue.get("user") or {}).get("login"),
                    "created_at": issue.get("created_at"), "instructions": ""})
    for c in comments:
        user = c.get("user") or {}
        if str(c.get("id")) in done or user.get("type") == "Bot" or not gate.BOT_COMMAND.match(c.get("body") or ""):
            continue
        if common.parse_iso(c["created_at"]) < cutoff:
            continue
        login = user.get("login", "")
        if login not in roles:
            roles[login] = github.permission(repo, login)
        if roles[login] not in allowed:
            continue
        out.append({"id": str(c["id"]), "kind": "command", "by": login, "role": roles[login],
                    "created_at": c["created_at"], "url": c.get("html_url"),
                    "instructions": gate.BOT_COMMAND.sub("", c.get("body") or "", count=1).strip()
                    or "(none: run the issue again)"})
    if event_name == "workflow_dispatch":
        inputs = payload.get("inputs") or {}
        out.append({"id": f"dispatch-{run}", "kind": "dispatch", "by": (payload.get("sender") or {}).get("login"),
                    "created_at": common.iso(common.utcnow()),
                    "instructions": (inputs.get("instructions") or "").strip() or "(none: run the issue again)"})
    comment = payload.get("comment") or {}
    if (event_name == "issue_comment" and str(comment.get("id")) not in done | {r["id"] for r in out}
            and by_reporter(issue, comment) and not reply_refused(records, issue, comment)):
        out.append({"id": f"reply-{comment['id']}", "kind": "reply", "by": comment["user"]["login"],
                    "created_at": comment.get("created_at"), "url": comment.get("html_url"), "instructions": "",
                    "last": reply_runs(records) + 1 >= max_reply_runs()})
    out.sort(key=lambda r: r.get("created_at") or "")
    return out


def trigger_record(req):
    """The history record of a request."""
    return {"type": "trigger", "request": req["id"], "kind": req["kind"], "by": req.get("by"),
            "role": req.get("role"), "created_at": req.get("created_at"), "instructions": req.get("instructions", ""),
            **({"last": True} if req.get("last") else {})}


def runs_today(records, today):
    return sum(1 for r in records if r.get("type") == "run_start" and str(r.get("ts", "")).startswith(today))


def debounce(issue, requests):
    """A new issue waits until it is ORCAMON_DEBOUNCE_S (120) old, so the reporter's first edits land."""
    if not any(r["kind"] == "opened" for r in requests) or len(requests) > 1:
        return
    wait = common.env_int("ORCAMON_DEBOUNCE_S", 120)
    left = wait - (common.utcnow() - common.parse_iso(issue["created_at"])).total_seconds()
    if left > 0:
        common.log(f"waiting {int(left)} s: the issue is new")
        time.sleep(left)

