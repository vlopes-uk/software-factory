#!/usr/bin/env python3
"""The watcher: the factory's control loop between Claude runs. No tokens: plain Python and `gh`.

  bash scripts/gate watch add        register this product (run it in the product repo)
  bash scripts/gate watch            run the loop (all registered products): every 2 minutes check GitHub,
                                     every minute post new progress lines, and answer your Telegram replies
  bash scripts/gate watch --once     one cycle, then exit
  bash scripts/gate watch check      (per product, called by the loop) the GitHub checks and run starts
  bash scripts/gate watch install    write ~/.factory/factory-gate.py and print the Windows logon task command

What one product check does:
  - main health: the latest CI run (the `ci.slot_workflow` workflow, default ci.yml) on main in the api and
    web repos, read again whenever that run changes, so a re-run that goes green clears "main broken". Red: alert
    "main broken" (once per run). Green: a channel line.
  - merged PRs: a channel line each.
  - blocked tasks (label factory:blocked): alert with the developer's question; reply to answer it.
  - CI sweep (`gate ci sweep`): cancels PR runs that a newer push or the PR's merge made pointless (a channel
    line each), and alerts once per run that has waited in the queue too long (the runner may be down).
  - the run lock: a run whose heartbeat is older than 30 minutes, with no agent timer of that run running
    (for at most 3 hours), is cleared.
  - starting runs: when no run is working, the factory isn't paused (limits or your Pause), a task is ready
    and the usage limits allow it: in assisted mode it asks your OK (decide.py) and an OK starts the run for
    that task; in autonomous mode it starts a fresh Claude Code session with `/factory:build next`. At most
    one launch per 15 minutes; a launch that never becomes a run counts as failed (alert after 2, stop after 3).
  - the morning summary, once a day at summary_hour.

The loop writes a heartbeat (~/.factory/watch-heartbeat.json) every cycle. A /factory:build run that starts while the
heartbeat is older than 10 minutes says so on the phone and restarts the watcher (ending a hung one first).

What it does with ready tasks follows the mode: manual (or `watcher off`): it only watches and alerts; assisted:
it asks your OK; autonomous: it starts runs. Settings in ~/.factory/notify.json: summary_hour (8), launch (a command template with {dir}
and {prompt}; the Windows default opens a new console running `claude "<prompt>"`).
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import gate
import limits
import notify

CHECK_EVERY = 120
CHECK_TIMEOUT = 300
FLUSH_EVERY = 60
LAUNCH_GAP_MIN = 15
REF = re.compile(r"\b((?:api|web)#\d+|[\w.-]+/[\w.-]+#\d+)\b")
WIN_LAUNCH = 'start "factory" /D "{dir}" cmd /c claude "{prompt}"'  # /c: the console closes when the run ends
MAX_FAILED_LAUNCHES = 3
QUIET_MIN = 10  # a heartbeat older than this means the watcher has stopped


def gh_json(args: list[str]):
    import tasks
    if os.environ.get("FACTORY_GH_FIXTURE"):
        fx = json.loads(open(os.environ["FACTORY_GH_FIXTURE"], encoding="utf-8").read())
        val = fx.get("gh", {}).get(" ".join(args))
        if val is None:
            raise RuntimeError(f"no fixture for: gh {' '.join(args)}")
        return val
    return tasks._gh_json(args)


def gh_do(args: list[str]) -> str:
    if os.environ.get("FACTORY_GH_FIXTURE"):
        with open(os.environ["FACTORY_GH_FIXTURE"] + ".calls", "a", encoding="utf-8") as f:
            f.write(" ".join(args).replace("\n", "\\n") + "\n")
        return ""
    import ghx
    return ghx.run(args)


def registry_path() -> Path:
    return limits.home() / "watch.json"


def wstate_path() -> Path:
    return limits.home() / f"watch-{limits.product()}.json"


def repos() -> dict:
    cfg = json.loads(gate.CONFIG.read_text(encoding="utf-8"))
    return {k: v["github"] for k, v in cfg.get("repos", {}).items() if k in ("api", "web") and v.get("github")}


# ---------------------------------------------------------------- starting runs

def gate_out(*args: str) -> str:
    p = subprocess.run([sys.executable, str(Path(__file__).with_name("gate.py")), *args], cwd=str(gate.ROOT),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout


def can_start(by_human: bool = False) -> tuple[bool, str]:
    """May a run start now? `by_human`: your OK asked for it (the mode doesn't matter then)."""
    st = notify.run_state()
    eff, _ = gate.effective_autonomy(json.loads(gate.CONFIG.read_text(encoding="utf-8")))
    if not by_human and eff["watch_action"] == "off":
        return False, (f"the watcher only watches (mode {eff['preset']}"
                       + (", watcher off" if eff["preset"] != "manual" else "") + ")")
    stop = st.get("stopped")
    if stop:
        until = limits.parse_ts(stop.get("until"))
        if not until or until > limits.now_dt():
            return False, "you paused the factory" + (f" until {limits.hhmm(until)}" if until else "")
        notify.update_state(stopped=None)
    if notify.run_alive():
        return False, "a run is working"
    launched = limits.parse_ts(st.get("launched"))
    if launched and (limits.now_dt() - launched).total_seconds() < LAUNCH_GAP_MIN * 60:
        return False, "a run was started a few minutes ago"
    if launched:  # launched over LAUNCH_GAP_MIN ago and no run ever began (`run begin` clears it): it failed
        fails = int(st.get("launch_failures", 0)) + 1
        notify.update_state(launched=None, launch_failures=fails)
        if fails >= MAX_FAILED_LAUNCHES:
            notify.update_state(stopped={"until": None, "reason": f"{fails} launches in a row didn't start a run"})
            notify.alert("paused", f"{fails} launches in a row didn't start a run, so the watcher stopped launching. "
                         "Check that `claude` starts in the product repo, then tap Continue.")
            return False, "launches keep failing"
        if fails >= 2:
            notify.alert("needs-you", f"The last {fails} launches didn't start a run (the console may have closed "
                         "or stopped at a prompt). The watcher tries once more.")
    return True, ""


def skip_today(ref: str) -> None:
    today = limits.now_dt().astimezone().date().isoformat()
    limits.update_json(wstate_path(), lambda ws: ws.setdefault("skipped", {}).setdefault(today, []).append(ref))


def launch(prompt: str) -> str:
    tpl = notify.config().get("launch") or (WIN_LAUNCH if os.name == "nt" else None)
    if not tpl:
        notify.alert("start", f"Work is waiting: start `{prompt}` in the product repo (no launch command set).")
        return "LAUNCH: no launch command on this OS; alert sent"
    cmd = tpl.format(dir=str(gate.ROOT), prompt=prompt)
    if os.environ.get("FACTORY_GH_FIXTURE"):  # tests: record instead of opening a console
        with open(os.environ["FACTORY_GH_FIXTURE"] + ".calls", "a", encoding="utf-8") as f:
            f.write("LAUNCH " + cmd + "\n")
    else:
        # Detached, with no handles of ours: the run lives for an hour, and a child that inherited this process's
        # output pipe kept the watcher's `watch check` call (and with it the whole loop: Telegram, the channel,
        # replies) blocked until the run ended.
        flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(cmd, shell=True, cwd=str(gate.ROOT), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags,
                         start_new_session=os.name != "nt")
    notify.update_state(launched=limits.iso(limits.now_dt()))
    notify.emit("run-launch", f"▶ starting a run: {prompt}")
    return f"LAUNCH: {prompt}"


def maybe_start(ws: dict) -> str | None:
    ok, why = can_start()
    if not ok:
        return None
    verdict = gate_out("limits", "check").strip()
    if verdict.startswith(("LIMITS PAUSE", "LIMITS PAUSED")):
        return None
    plan = gate_out("tasks", "plan", "next")
    m = re.match(r"NEXT:\s+(\S+)", plan.strip())
    if not m:
        return None
    today = limits.now_dt().astimezone().date().isoformat()
    skipped = set(ws.get("skipped", {}).get(today, []))
    refs = [r for r in REF.findall(plan) if r not in skipped]
    seen, ordered = set(), []
    for r in refs:
        if r not in seen:
            seen.add(r)
            ordered.append(r)
    if not ordered:
        return None
    first = ordered[0]
    eff, _ = gate.effective_autonomy(json.loads(gate.CONFIG.read_text(encoding="utf-8")))
    if eff["watch_action"] == "suggest":  # assisted: your OK starts it (one question at a time)
        import decide
        if decide.items(kind="start"):
            return None
        line = next((l.strip() for l in plan.splitlines() if first in l), first)
        return decide.ask("start", first, f"Start {first}? {line[:160]}")
    return launch("/factory:build next" if first == m.group(1) else f"/factory:build {first}")


# ---------------------------------------------------------------- GitHub checks

def main_workflow() -> str:
    try:
        cfg = json.loads(gate.CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    return (cfg.get("ci") or {}).get("slot_workflow", "ci.yml")


def check_main(ws: dict) -> None:
    wf = main_workflow()
    for kind, repo in repos().items():
        # Only the CI workflow decides main's health (a scheduled scan or keepalive on main must not). The key holds
        # updatedAt, so a re-run of the same run (same id) is read again: a red run that goes green clears the flag.
        runs = gh_json(["run", "list", "--repo", repo, "--branch", "main", "--workflow", wf, "--limit", "1", "--json",
                        "databaseId,status,conclusion,workflowName,url,displayTitle,updatedAt"])
        if not runs or runs[0].get("status") != "completed":
            continue
        r = runs[0]
        key = f"{repo}:{r['databaseId']}:{r.get('updatedAt', '')}"
        if ws.setdefault("main_seen", {}).get(repo) == key:
            continue
        ws["main_seen"][repo] = key
        broken = notify.run_state().get("main_broken", {})
        if r.get("conclusion") == "success":
            if repo in broken:
                broken.pop(repo)
                notify.update_state(main_broken=broken or None)
                notify.emit("main-green", f"✅ {kind} main is green again ({r.get('workflowName')})", url=r.get("url"))
            else:
                notify.emit("main-green", f"✅ {kind} main green: {r.get('displayTitle', '')[:80]}", url=r.get("url"))
        elif r.get("conclusion") in ("failure", "timed_out"):
            if broken.get(repo) == r["databaseId"]:  # the same run failed again on a re-run: already alerted
                continue
            broken[repo] = r["databaseId"]
            notify.update_state(main_broken=broken)
            notify.alert("main-broken", f"{kind} main is broken: {r.get('workflowName')} failed on "
                         f"\"{r.get('displayTitle', '')[:80]}\". Auto-merge stays off until it's green.",
                         url=r.get("url"))


def check_merged(ws: dict) -> None:
    for kind, repo in repos().items():
        prs = gh_json(["pr", "list", "--repo", repo, "--state", "merged", "--limit", "10", "--json", "number,title,url"])
        seen = ws.setdefault("merged_seen", {})
        first = repo not in seen
        known = set(seen.get(repo, []))
        for p in prs:
            if p["number"] not in known and not first:
                notify.emit("merged", f"🔀 merged {kind}#{p['number']}: {p.get('title', '')[:80]}", url=p.get("url"))
        seen[repo] = sorted(known | {p["number"] for p in prs})[-50:]


def check_lessons(ws: dict) -> None:
    """Lessons QA found twice: open (or add to) the repo's lessons PR. Manual mode only tells you, once a day.
    Waiting for a CI slot is normal and stays quiet; any other result is told once, until it changes."""
    import lessons
    repos_due = lessons.due_repos()
    if not repos_due:
        return
    eff, _ = gate.effective_autonomy(json.loads(gate.CONFIG.read_text(encoding="utf-8")))
    if eff["preset"] == "manual":
        today = limits.now_dt().date().isoformat()
        if ws.get("lessons_told") != today:
            notify.alert("approval", "Lessons are due for CLAUDE.md in " + ", ".join(repos_due)
                         + ": run `gate lessons pr` when you want the PR.")
            ws["lessons_told"] = today
        return
    for repo in repos_due:
        try:
            out = lessons.open_pr(repo)
        except Exception as e:  # one repo's failure must not hide, or stop the other repo's PR
            out = f"LESSONS FAILED in {repo}: {str(e)[:200]}"
        told = ws.setdefault("lessons_out", {})
        if out.startswith("LESSONS WAITING") or told.get(repo) == out:
            continue
        told[repo] = out
        notify.emit("lessons", "📚 " + out)


def check_blocked(ws: dict) -> None:
    for kind, repo in repos().items():
        issues = gh_json(["issue", "list", "--repo", repo, "--label", "factory:blocked", "--state", "open",
                          "--json", "number,title,url,comments"])
        asked = ws.setdefault("blocked_asked", {})
        for i in issues:
            comments = i.get("comments") or []
            key = f"{repo}#{i['number']}:{len(comments)}"
            if asked.get(f"{repo}#{i['number']}") == key:
                continue
            asked[f"{repo}#{i['number']}"] = key
            question = (comments[-1].get("body") if comments else "") or "(no question found on the issue)"
            notify.alert("blocked", f"{i.get('title', '')[:80]}\n\n{question[:1500]}",
                         task=f"{repo}#{i['number']}", url=i.get("url"), extra={"issue": f"{repo}#{i['number']}"})


def check_sweep(ws: dict) -> None:
    import ci
    alerted = ws.setdefault("queued_alerted", [])
    for line in ci.sweep(ci.config()):
        if line.startswith("SWEEP CANCELLED"):
            notify.emit("ci-sweep", "🧹 " + line[len("SWEEP "):].replace("CANCELLED", "cancelled", 1))
        elif line.startswith("SWEEP QUEUED"):
            rid = line.split(" run ", 1)[1].split(":", 1)[0]
            if rid not in alerted:
                alerted.append(rid)
                last = line.rsplit(" ", 1)[-1]
                url = last if last.startswith("http") else None
                text = line[len("SWEEP QUEUED "):]
                notify.alert("ci-queued", "A CI run is still waiting for a runner: " + (text[:-len(last)].rstrip() if url else text),
                             url=url)
    ws["queued_alerted"] = alerted[-50:]


def check_lock() -> None:
    st = notify.run_state()
    if st.get("run") and not notify.run_alive():
        notify.update_state(run=None)
        notify.alert("needs-you", "A run stopped without finishing (no sign of life for 30 minutes); its lock was "
                     "cleared. Check the last Claude Code window for what happened.")


def morning_summary(ws: dict) -> None:
    c = notify.config()
    now = limits.now_dt().astimezone()
    today = now.date().isoformat()
    if now.hour < int(c.get("summary_hour", 8)) or ws.get("summary_date") == today:
        return
    ws["summary_date"] = today
    p = notify.events_path()
    since = limits.now_dt() - _dt.timedelta(hours=24)
    evs = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if (limits.parse_ts(e.get("ts")) or since) > since:
                evs.append(e)
    count = lambda t: sum(1 for e in evs if e.get("type") == t)
    usage = gate_out("limits", "show").splitlines()
    lines = [f"Last 24h: {count('run-begin')} run(s), {count('pr-opened')} PR(s) opened, {count('merged')} merged, "
             f"{count('main-broken') + sum(1 for e in evs if e.get('type') == 'alert' and '🚨' in e.get('text', ''))} main failure(s)."]
    lines += [l.strip() for l in usage[1:3] if l.strip()]
    auto = [e["text"].replace("🔀 ", "") for e in evs if e.get("type") == "factory-merged"]
    if auto:
        lines.append("Merged by the factory: " + "; ".join(auto[:8]))
    waiting = [l for l in gate_out("decide", "list").splitlines() if l.startswith("DECIDE OPEN:")]
    if waiting:
        lines.append("Waiting for your OK: " + "; ".join(l.split(": ", 1)[1].split(" (asked")[0] for l in waiting[:6]))
    open_alerts = [e["text"] for e in evs if e.get("type") == "alert"][-5:]
    if open_alerts:
        lines.append("Recent alerts:\n" + "\n".join(open_alerts))
    notify.alert("summary", "\n".join(lines))


def cmd_check() -> None:
    ws = limits.read_json(wstate_path())
    done = []
    for name, fn in (("main", check_main), ("merged", check_merged), ("blocked", check_blocked), ("sweep", check_sweep),
                     ("lessons", check_lessons)):
        try:
            fn(ws)
            done.append(name)
        except Exception as e:  # keep going: one failing check must not stop the others
            done.append(f"{name} failed ({str(e)[:80]})")
    try:
        check_lock()
        started = maybe_start(ws)
        if started:
            done.append(started)
        morning_summary(ws)
    except Exception as e:
        done.append(f"runs failed ({str(e)[:80]})")
    limits.write_json(wstate_path(), ws)
    print("WATCH CHECK: " + ", ".join(done))


# ---------------------------------------------------------------- replies

def handle_reply(r: dict) -> None:
    """One button tap ({"data": "...", "message_id": n}) or typed answer ({"text": "...", "reply_to": n})."""
    info = limits.read_json(notify.messages_path()).get(str(r.get("message_id") or r.get("reply_to")), {})
    if r.get("text") is not None:
        issue = info.get("issue")
        if info.get("kind") != "blocked" or not issue:
            notify.chat_reply("Reply to a ⛔ Blocked alert to answer a developer's question. Use the buttons for the rest.")
            return
        repo, num = issue.rsplit("#", 1)
        gh_do(["issue", "comment", num, "--repo", repo, "--body", f"{r['text']}\n\n_(answered from Telegram)_"])
        gh_do(["issue", "edit", num, "--repo", repo, "--remove-label", "factory:blocked"])
        notify.emit("answered", f"↩️ answered {issue}", task=issue)
        ok, why = can_start()
        msg = launch(f"/factory:build {issue}") if ok else f"queued: {why}"
        notify.chat_reply(f"Posted on {issue} and unblocked it. {msg.replace('LAUNCH: ', 'Started ')}", r.get("reply_to"))
        return
    data = notify.resolve_button(r.get("data") or "").split("|")
    action, arg = data[0], data[1:]
    st_until = lambda: (limits.now_dt().astimezone().replace(hour=min(max(int(notify.config().get("summary_hour", 8)), 0), 23), minute=0,
                                                              second=0) + _dt.timedelta(days=1))
    if action == "d" and len(arg) >= 2:  # OK / Hold on a question (decide.py)
        import decide
        notify.chat_reply(decide.answer(arg[0], "ok" if arg[1] == "ok" else "hold", "phone").replace("DECIDE: ", ""))
    elif action == "go" and arg:  # buttons on messages from before OK/Hold
        ok, why = can_start(by_human=True)
        notify.chat_reply(launch(f"/factory:build {arg[0]}").replace("LAUNCH: ", "Started ") if ok else f"Can't start now: {why}.")
    elif action == "skip" and arg:
        skip_today(arg[0])
        notify.chat_reply(f"Skipped {arg[0]} for today.")
    elif action == "hold" and arg:
        repo, num = arg[0].rsplit("#", 1)
        gh_do(["pr", "edit", num, "--repo", repo, "--add-label", "hold"])
        notify.emit("hold", f"✋ hold on {arg[0]}", url=f"https://github.com/{repo}/pull/{num}")
        notify.chat_reply(f"Added `hold` to {arg[0]}.")
    elif action == "merge" and arg:  # buttons on messages from before OK/Hold: the same rules as an OK
        notify.chat_reply(merge_from_phone(arg[0]))
    elif action == "rerun" and len(arg) >= 2:
        gh_do(["run", "rerun", arg[1], "--repo", arg[0], "--failed"])
        notify.chat_reply("Re-running the failed jobs.")
    elif action == "stoptoday":
        until = st_until()
        limits.user_pause("stopped for today", until)
        notify.emit("paused", f"⏸ stopped for today, until {limits.hhmm(until)}")
        notify.chat_reply(f"OK: no new runs until {limits.hhmm(until)}.")
    elif action == "pause":
        limits.user_pause("paused from Telegram")
        notify.alert("paused", "Factory paused from Telegram: no new runs until you tap Continue "
                     "(or /factory:autonomy resume).")
    elif action == "continue":
        limits.resume_all()  # Continue lifts every pause, a usage-limits one too: the next check re-reads the limits
        notify.emit("resumed", "▶ factory resumed")
        ok, why = can_start()
        notify.chat_reply("Resumed." + ("" if ok else f" Next run waits: {why}."))
    else:
        notify.chat_reply("That button isn't recognised (maybe from an older version).")


def merge_from_phone(pr: str) -> str:
    """A Merge tap on an older message: exactly the rules of an OK (merge.reasons_for), minus the merge review."""
    import merge
    repo, num = pr.rsplit("#", 1)
    return merge.merge_with_ok(repo, int(num), None, "phone")


# ---------------------------------------------------------------- the loop

def poll_telegram(gs: dict, timeout: int) -> None:
    c = notify.config()
    ups = notify.tg("getUpdates", {"offset": gs.get("tg_offset", 0), "timeout": timeout,
                                   "allowed_updates": ["message", "callback_query"]}, timeout=timeout + 10)
    msgs = limits.read_json(notify.messages_path())
    for u in ups:
        gs["tg_offset"] = u["update_id"] + 1
        cq, m = u.get("callback_query"), u.get("message")
        sender = (cq or m or {}).get("from", {}).get("id")
        if str(sender) != str(c.get("chat_id")):  # only you
            continue
        if cq:
            mid = cq.get("message", {}).get("message_id")
            payload = {"data": cq.get("data"), "message_id": mid}
            try:
                notify.tg("answerCallbackQuery", {"callback_query_id": cq["id"]})
                notify.tg("editMessageReplyMarkup", {"chat_id": c["chat_id"], "message_id": mid,
                                                    "reply_markup": {"inline_keyboard": []}})
            except RuntimeError:
                pass
        elif m and m.get("reply_to_message"):
            mid = m["reply_to_message"]["message_id"]
            payload = {"text": m.get("text") or "", "reply_to": mid}
        else:
            if m:
                notify.chat_reply("Use the buttons, or reply to a ⛔ Blocked alert to answer it.")
            continue
        d = msgs.get(str(mid), {}).get("dir")
        if not d:
            notify.chat_reply("I don't know which product that message belongs to anymore.")
            continue
        subprocess.run([sys.executable, str(Path(__file__).with_name("gate.py")), "notify", "reply", json.dumps(payload)],
                       cwd=d, env=dict(os.environ, CLAUDE_PROJECT_DIR=d))


def running_pid() -> int | None:
    """The pid of a running watcher, or None."""
    try:
        pid = int((limits.home() / "watch.pid").read_text())
    except (OSError, ValueError):
        return None
    if pid == os.getpid():
        return None
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return pid if str(pid) in out else None
    try:
        os.kill(pid, 0)
        return pid
    except OSError:
        return None


def single_instance() -> bool:
    if running_pid():
        return False
    lock = limits.home() / "watch.pid"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(str(os.getpid()))
    return True


def ensure_running() -> str:
    """For the suggest/autonomous presets: register this product and start the watcher if it isn't running."""
    reg = limits.read_json(registry_path())
    prods = reg.setdefault("products", [])
    d = str(gate.ROOT.resolve())
    if d not in prods:
        prods.append(d)
        limits.write_json(registry_path(), reg)
    write_launcher()  # also repoints an existing launcher at this plugin (an old one could run a stale cached copy)
    tg = "" if notify.configured() else " Telegram isn't set up, so suggestions and alerts stay in the log (`gate notify setup`)."
    pid = running_pid()
    if pid:
        return f"WATCHER: running (pid {pid}), watching this product.{tg}"
    if os.environ.get("FACTORY_GH_FIXTURE"):  # tests: record instead of starting a process
        with open(os.environ["FACTORY_GH_FIXTURE"] + ".calls", "a", encoding="utf-8") as f:
            f.write("WATCHER START\n")
        return f"WATCHER: started.{tg}"
    startup = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup/factory-watch.cmd"
    if os.name == "nt" and startup.exists():
        subprocess.Popen(["cmd", "/c", str(startup)], creationflags=0x00000008)  # DETACHED_PROCESS
    else:
        log = open(limits.home() / "watch.log", "a", encoding="utf-8")
        kw = {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
        subprocess.Popen([sys.executable, str(launcher), "watch"], stdout=log, stderr=log, stdin=subprocess.DEVNULL, **kw)
    return f"WATCHER: started (it wasn't running).{tg}"


def kill_tree(pid: int) -> None:
    """Ends a process and everything it started. Best effort."""
    if os.environ.get("FACTORY_GH_FIXTURE"):
        with open(os.environ["FACTORY_GH_FIXTURE"] + ".calls", "a", encoding="utf-8") as f:
            f.write(f"KILL {pid}\n")
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        else:
            os.kill(pid, 9)
    except (OSError, subprocess.SubprocessError):
        pass


def run_check(d: str, timeout: int = CHECK_TIMEOUT, argv: list[str] | None = None) -> str | None:
    """One product's `watch check`, its output in a temporary file rather than a pipe. A pipe can stay open in a
    process the check started (a launched run, gh, git), and then waiting for its end never returns: on Windows,
    subprocess.run(timeout=…) kills the child but still waits for the pipe, which froze the loop (5 Dec 05:02).
    None = the check ran past its time and its whole process tree was ended."""
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as out:
        p = subprocess.Popen(argv or [sys.executable, str(Path(__file__).with_name("gate.py")), "watch", "check"], cwd=d,
                             stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                             env=dict(os.environ, CLAUDE_PROJECT_DIR=d))
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(p.pid)
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            return None
        out.seek(0)
        return out.read()


def heartbeat_path() -> Path:
    return limits.home() / "watch-heartbeat.json"


def beat() -> None:
    try:
        limits.write_json(heartbeat_path(), {"at": limits.iso(limits.now_dt()), "pid": os.getpid()})
    except OSError:
        pass


def watcher_quiet_minutes() -> int | None:
    """Minutes since the watcher's last heartbeat; None when it never ran or nothing is registered."""
    if not limits.read_json(registry_path()).get("products"):
        return None
    at = limits.parse_ts(limits.read_json(heartbeat_path()).get("at"))
    if not at:
        return None
    return int((limits.now_dt() - at).total_seconds() // 60)


def revive_if_quiet() -> str | None:
    """Called when a /factory:build run starts: a watcher that has gone quiet (hung or gone) is ended and started
    again, and you are told. Never raises."""
    try:
        quiet = watcher_quiet_minutes()
        if quiet is None or quiet < QUIET_MIN:
            return None
        pid = running_pid()
        if pid:
            kill_tree(pid)
        started = ensure_running()
        notify.alert("watcher", f"The watcher had been quiet for {quiet} min (since its last check); "
                     f"{'ended it and ' if pid else ''}started it again.")
        return f"WATCHER REVIVED: quiet {quiet} min. {started}"
    except Exception as e:  # never stop a run over the watcher
        return f"WATCHER CHECK FAILED: {str(e)[:120]}"


def loop(once: bool) -> None:
    reg = limits.read_json(registry_path()).get("products", [])
    if not reg:
        print("WATCH: no products registered; run `gate watch add` in a product repo first.")
        return
    if not once and not single_instance():
        print("WATCH: already running.")
        return
    gs = limits.read_json(limits.home() / "watch-global.json")
    last_check = last_flush = 0.0
    print(f"WATCH: watching {len(reg)} product(s); Ctrl+C to stop.")
    while True:
        now = time.monotonic()
        if now - last_check >= CHECK_EVERY or once:
            last_check = now
            for d in reg:  # never let one product's check stall the loop (Telegram, the channel, replies)
                out = run_check(d)
                if out is None:
                    print(f"{time.strftime('%H:%M')} {Path(d).name}: check took over {CHECK_TIMEOUT}s; ended", flush=True)
                    continue
                print(f"{time.strftime('%H:%M')} {Path(d).name}: {out.strip()[:200]}", flush=True)
            beat()
        if now - last_flush >= FLUSH_EVERY or once:
            last_flush = now
            for d in reg:
                try:
                    notify.flush_channel(product_of(d), gs)
                except Exception as e:
                    print(f"flush failed: {e}", flush=True)
        if notify.configured():
            try:
                poll_telegram(gs, 0 if once else 25)
            except Exception as e:
                print(f"telegram: {e}", flush=True)
                if not once:
                    time.sleep(10)
        elif not once:
            time.sleep(25)
        limits.write_json(limits.home() / "watch-global.json", gs)
        if once:
            return


def product_of(d: str) -> str:
    try:
        prod = json.loads((Path(d) / ".factory/config.json").read_text(encoding="utf-8"))["repos"]["product"]["github"]
    except (OSError, ValueError, KeyError, TypeError):
        prod = Path(d).name
    return prod.split("/")[-1].lower()


def cmd_add() -> None:
    if not gate.CONFIG.exists():
        print("WATCH: no .factory/config.json here; run it in a product repo.")
        return
    reg = limits.read_json(registry_path())
    prods = reg.setdefault("products", [])
    d = str(gate.ROOT.resolve())
    if d not in prods:
        prods.append(d)
    limits.write_json(registry_path(), reg)
    print(f"WATCH: {limits.product()} registered ({len(prods)} product(s)). Start the watcher with `gate watch`, "
          "or install it as a logon task with `gate watch install`.")


LAUNCHER = r'''#!/usr/bin/env python3
"""Runs the factory plugin's gate.py, so the logon task survives plugin updates. A plugin read from its own folder
(a local marketplace, edited and pulled in place) is used as it is; otherwise the newest copy Claude Code installed."""
import glob, os, subprocess, sys
own = __OWN__
plugins = os.path.normcase(os.path.realpath(os.path.expanduser("~/.claude/plugins")))
if os.path.exists(own) and not os.path.normcase(os.path.realpath(own)).startswith(plugins + os.sep):
    found = [own]
else:
    pats = [os.path.expanduser("~/.claude/plugins/**/factory/**/scripts/gate.py")]
    found = sorted({p for pat in pats for p in glob.glob(pat, recursive=True)}, key=os.path.getmtime)
if not found:
    sys.exit("factory plugin not found under ~/.claude/plugins")
sys.exit(subprocess.call([sys.executable, found[-1], *sys.argv[1:]]))
'''


def launcher_text() -> str:
    """The launcher, pointing at the gate.py of the plugin that wrote it."""
    return LAUNCHER.replace("__OWN__", repr(str(Path(__file__).resolve().with_name("gate.py"))), 1)


def write_launcher() -> Path:
    """Writes ~/.factory/factory-gate.py when it is missing or points elsewhere. Returns its path."""
    dest = limits.home() / "factory-gate.py"
    dest.parent.mkdir(parents=True, exist_ok=True)
    text = launcher_text()
    try:
        current = dest.read_text(encoding="utf-8")
    except OSError:
        current = ""
    if current != text:
        dest.write_text(text, encoding="utf-8", newline="\n")
    return dest


def cmd_install() -> None:
    dest = write_launcher()
    py = sys.executable.replace("pythonw", "python")
    print(f"WATCH INSTALL: wrote {dest}")
    print("Windows, start it at every logon (no admin needed), in a terminal:")
    print('  set "STARTUP=%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup"')
    print(f'  echo @start "factory-watch" /min "{py}" "{dest}" watch > "%STARTUP%\\factory-watch.cmd"')
    print('  "%STARTUP%\\factory-watch.cmd"')
    print("It runs in a minimised window called factory-watch; close it to stop, delete the .cmd to remove it from logon.")
    print(f"Or run it in a terminal to watch its output:  \"{py}\" \"{dest}\" watch")


def cmd(args: list[str]) -> None:
    args = [a for a in args if a.strip()]
    sub = args[0].lower() if args and not args[0].startswith("--") else "loop"
    try:
        if sub == "add":
            cmd_add()
        elif sub == "check":
            cmd_check()
        elif sub == "install":
            cmd_install()
        elif sub == "loop":
            loop("--once" in args)
        else:
            print(__doc__)
            sys.exit(2)
    except KeyboardInterrupt:
        print("WATCH: stopped.")
    except (RuntimeError, ValueError, OSError, KeyError) as e:
        print(f"WATCH UNAVAILABLE: {e}")


if __name__ == "__main__":
    cmd(sys.argv[1:])
