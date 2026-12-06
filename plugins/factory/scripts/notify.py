#!/usr/bin/env python3
"""Telegram alerts, the progress channel, and the run lock. Run through the gate wrapper.

Two places in Telegram (one bot, set up once with `notify setup`):
  bot chat (with sound)    only things that need you, with one-tap reply buttons
  progress channel (silent) the factory's log: every step, or milestones only (channel_detail)

  bash scripts/gate notify setup <bot token>   find your chat and channel (send the bot /start and post
                                               anything in the channel first), save ~/.factory/notify.json
  bash scripts/gate notify test                send a test alert and a test channel line
  bash scripts/gate notify status              what is configured
  bash scripts/gate notify alert <kind> [--task <ref>] [--pr <owner/repo>#<n>] [--url <u>] <text…>
        kinds: needs-you | blocked | ready | ci-load | ci-queued | main-broken | approval | paused | start | summary
  bash scripts/gate notify event <type> [--task <ref>] [--url <u>] [--milestone] <text…>   a channel line
  bash scripts/gate notify reply <json>        (the watcher) act on a button or a typed answer
  bash scripts/gate run begin                  take the run lock (one /factory:build run at a time)
  bash scripts/gate run end [summary…]         release it; the summary goes to the channel

Everything is a no-op (prints NOTIFY OFF) until `notify setup` ran. Nothing here ever fails the
calling skill. Files (per user): ~/.factory/notify.json, events-<product>.jsonl, messages.json.

Testing: FACTORY_TG_FIXTURE=<file>: Telegram calls are appended there as JSON lines instead of sent;
getUpdates answers come from <file>.updates (a JSON list) if it exists.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import gate
import limits

DETAIL_MILESTONES = {"pr-opened", "merged", "main-green", "main-broken", "paused", "resumed", "run-begin",
                     "run-end", "alert", "summary", "deployed"}
LOCK_STALE_MIN = 30
RUN_TIMER_MAX_H = 3


# ---------------------------------------------------------------- config and Telegram

def cfg_path() -> Path:
    return limits.home() / "notify.json"


def config() -> dict:
    return limits.read_json(cfg_path())


def configured() -> bool:
    c = config()
    return bool(c.get("bot_token") and c.get("chat_id"))


def tg(method: str, params: dict, timeout: int = 20):
    """Call the Bot API; returns its `result`. Raises RuntimeError on failure."""
    fx = os.environ.get("FACTORY_TG_FIXTURE")
    if fx:
        with open(fx, "a", encoding="utf-8") as f:
            f.write(json.dumps({"method": method, "params": params}) + "\n")
        if method == "getUpdates":
            up = Path(fx + ".updates")
            data = json.loads(up.read_text(encoding="utf-8")) if up.exists() else []
            if up.exists():
                up.unlink()
            return data
        if method == "getMe":
            return {"username": "testbot"}
        if method == "sendMessage":
            n = sum(1 for _ in open(fx, encoding="utf-8"))
            return {"message_id": 1000 + n, "chat": {"id": params.get("chat_id")}}
        return True
    token = params.pop("_token", None) or config().get("bot_token")  # setup's new token wins over a saved one
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}",
                                 data=json.dumps(params).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8"))
    except Exception as e:  # network, HTTP error
        raise RuntimeError(f"Telegram {method}: {e}")
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method}: {body.get('description')}")
    return body["result"]


def local(ts: str | None = None) -> str:
    d = limits.parse_ts(ts) if ts else limits.now_dt()
    return d.astimezone().strftime("%H:%M")


# ---------------------------------------------------------------- events (the progress channel)

def events_path(prod: str | None = None) -> Path:
    return limits.home() / f"events-{prod or limits.product()}.jsonl"


def emit(etype: str, text: str, task: str | None = None, url: str | None = None, milestone: bool = False) -> None:
    """Append one line for the progress channel. Never raises."""
    try:
        ev = {"ts": limits.iso(limits.now_dt()), "type": etype, "text": text[:500],
              "milestone": milestone or etype in DETAIL_MILESTONES}
        if task:
            ev["task"] = task
        if url:
            ev["url"] = url
        p = events_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except Exception:
        pass


def flush_channel(prod: str, state: dict) -> int:
    """Post new events of one product to the channel as one silent message. Returns lines sent."""
    c = config()
    p = events_path(prod)
    if not p.exists():
        return 0
    lines = p.read_text(encoding="utf-8").splitlines()
    off = state.setdefault("events_offset", {}).get(prod, 0)
    if off > len(lines):
        off = 0
    new = []
    for line in lines[off:]:
        try:
            new.append(json.loads(line))
        except ValueError:
            pass
    state["events_offset"][prod] = len(lines)
    if not c.get("channel_id"):
        return 0
    if c.get("channel_detail", "steps") == "milestones":
        new = [e for e in new if e.get("milestone")]
    if not new:
        return 0
    text = "\n".join(f"{local(e['ts'])} {e['text']}" + (f" {e['url']}" if e.get("url") else "") for e in new)
    for chunk in [text[i:i + 3900] for i in range(0, len(text), 3900)]:
        tg("sendMessage", {"chat_id": c["channel_id"], "text": f"[{prod}]\n{chunk}", "disable_notification": True,
                           "disable_web_page_preview": True})
    return len(new)


# ---------------------------------------------------------------- alerts (the bot chat)

def messages_path() -> Path:
    return limits.home() / "messages.json"


def remember(message_id: int, info: dict) -> None:
    def put(m):
        m[str(message_id)] = dict(info, dir=str(gate.ROOT), ts=limits.iso(limits.now_dt()))
        if len(m) > 400:  # keep the newest
            keep = dict(sorted(m.items(), key=lambda kv: (kv[1] or {}).get("ts", ""))[-400:])
            m.clear()
            m.update(keep)
    limits.update_json(messages_path(), put)


BUTTONS = {
    "needs-you": lambda a: ([("Hold", f"hold|{a['pr']}")] if a.get("pr") else []),
    "ready": lambda a: ([("Hold", f"hold|{a['pr']}")] if a.get("pr") else []),  # informational: merging is an OK
    "ci-load": lambda a: ([("Rerun", f"rerun|{a['repo']}|{a['run']}")] if a.get("run") else []),
    "paused": lambda a: [("Continue", "continue"), ("Stop today", "stoptoday")],
    "decide": lambda a: ([("✅ OK", f"d|{a['decision']}|ok"), ("✋ Hold", f"d|{a['decision']}|hold")]
                         if a.get("decision") else []),
    "summary": lambda a: [("Continue", "continue"), ("Pause factory", "pause")],
}
ICON = {"needs-you": "⚠️", "blocked": "⛔", "ready": "✅", "ci-load": "🔁", "ci-queued": "⏳", "main-broken": "🚨", "approval": "📋",
        "paused": "⏸", "decide": "❔", "summary": "☀️"}
GATE_ONLY_KINDS = ("decide", "ready")  # their buttons act: only the gate sends them, after its checks


def button_data(data: str) -> str:
    """Telegram allows 64 bytes of callback data: longer values are stored and replaced by a short id."""
    if len(data.encode("utf-8")) <= 64:
        return data
    import hashlib
    key = "#" + hashlib.sha1(data.encode("utf-8")).hexdigest()[:12]
    limits.update_json(messages_path(), lambda m: m.__setitem__("btn:" + key, {"data": data, "ts": limits.iso(limits.now_dt())}))
    return key


def resolve_button(data: str) -> str:
    if data and data.startswith("#"):
        return (limits.read_json(messages_path()).get("btn:" + data) or {}).get("data", "")
    return data


def alert(kind: str, text: str, task: str | None = None, pr: str | None = None, url: str | None = None,
          extra: dict | None = None) -> str:
    """Send to the bot chat (with sound) and log it in the channel. Returns a status line."""
    args = dict(extra or {}, task=task, pr=pr)
    if pr and "repo" not in args:
        args["repo"] = pr.split("#")[0]
    url = url or (f"https://github.com/{pr.replace('#', '/pull/')}" if pr else None)
    head = f"{ICON.get(kind, '•')} [{limits.product()}] " + (f"{task}: " if task else "")
    body = head + text + ("\n↩️ Reply to this message to answer." if kind == "blocked" else "")
    emit("alert", f"{ICON.get(kind, '•')} " + (f"{task}: " if task else "") + text.splitlines()[0], task, url, True)
    if not configured():
        return "NOTIFY OFF: alert logged only (run `gate notify setup` to get it on your phone)"
    buttons = [{"text": label, "callback_data": button_data(data)} for label, data in BUTTONS.get(kind, lambda a: [])(args)]
    if url:
        buttons.append({"text": "Open", "url": url})
    params = {"chat_id": config()["chat_id"], "text": body[:3900], "disable_web_page_preview": True}
    if buttons:
        params["reply_markup"] = {"inline_keyboard": [buttons]}
    try:
        msg = tg("sendMessage", params)
    except RuntimeError as e:
        return f"NOTIFY FAILED: {e}"
    remember(msg["message_id"], {"kind": kind, **{k: v for k, v in args.items() if v}})
    return f"NOTIFY: {kind} alert sent"


def chat_reply(text: str, reply_to: int | None = None) -> None:
    if not configured():
        return
    params = {"chat_id": config()["chat_id"], "text": text[:3900], "disable_web_page_preview": True}
    if reply_to:
        params["reply_to_message_id"] = reply_to
    try:
        tg("sendMessage", params)
    except RuntimeError:
        pass


# ---------------------------------------------------------------- run lock

def run_state() -> dict:
    return limits.read_json(limits.state_path())


def update_state(**kv) -> dict:
    def apply(st):
        for k, v in kv.items():
            if v is None:
                st.pop(k, None)
            else:
                st[k] = v
    return limits.update_json(limits.state_path(), apply)


def heartbeat() -> None:
    """Called by gate commands during a run, so the watcher knows the run is alive. Never raises."""
    try:
        if run_state().get("run"):
            def beat(st):
                if st.get("run"):
                    st["run"]["heartbeat"] = limits.iso(limits.now_dt())
            limits.update_json(limits.state_path(), beat)
    except Exception:
        pass


def run_alive() -> bool:
    st = run_state().get("run")
    if not st:
        return False
    hb = limits.parse_ts(st.get("heartbeat") or st.get("started"))
    if hb and (limits.now_dt() - hb).total_seconds() < LOCK_STALE_MIN * 60:
        return True
    import timelog  # an agent may work for an hour without calling the gate: its open timer counts, but only
    # for RUN_TIMER_MAX_H, so a crashed agent's timer can't keep the lock alive (and the watcher frozen) for hours
    limit = limits.now_dt() - _dt.timedelta(hours=RUN_TIMER_MAX_H)
    started = limits.parse_ts(st.get("started"))
    return any(s["state"] == "running" and s["start"] > limit and (not started or s["start"] >= started)
               for segs in timelog.segments(timelog.read_log()).values() for s in segs)


def cmd_run(args: list[str]) -> None:
    sub = args[0].lower() if args else ""
    if sub == "begin":
        if run_alive():
            print("RUN BUSY: another /factory:build run is working on this product. Stop here; the watcher "
                  "starts the next run when it ends.")
            return
        now = limits.iso(limits.now_dt())
        update_state(run={"started": now, "heartbeat": now, "pid": os.getpid()}, launched=None, launch_failures=None)
        emit("run-begin", "▶ run started")
        print("RUN: lock taken")
        import watch  # here, not at the top: watch imports notify
        revived = watch.revive_if_quiet()
        if revived:
            print(revived)
    elif sub == "end":
        summary = " ".join(args[1:]).strip()
        update_state(run=None)
        emit("run-end", "■ run ended" + (f": {summary}" if summary else ""))
        print("RUN: lock released")
    else:
        print("Usage: gate run begin | end [summary]")


# ---------------------------------------------------------------- setup

def cmd_setup(token: str) -> None:
    if not re.fullmatch(r"\d+:[\w-]{20,}", token or ""):
        print("Usage: gate notify setup <bot token from BotFather>")
        return
    me = tg("getMe", {"_token": token})
    ups = tg("getUpdates", {"_token": token, "timeout": 0, "allowed_updates": ["message", "channel_post", "my_chat_member"]})
    chat_id = channel_id = None
    for u in ups:
        m = u.get("message") or {}
        if m.get("chat", {}).get("type") == "private":  # /start, or any message you send the bot
            chat_id = m["chat"]["id"]
        post = u.get("channel_post") or (u.get("my_chat_member") or {})
        ch = post.get("chat") or {}
        if ch.get("type") == "channel":
            channel_id = ch["id"]
    c = config()
    c.update(bot_token=token, bot=me.get("username"))
    if chat_id:
        c["chat_id"] = chat_id
    if channel_id:
        c["channel_id"] = channel_id
    c.setdefault("channel_detail", "steps")
    c.setdefault("summary_hour", 8)
    limits.write_json(cfg_path(), c)
    try:
        os.chmod(cfg_path(), 0o600)
    except OSError:
        pass
    print(f"NOTIFY SETUP: bot @{me.get('username')} saved to {cfg_path()}")
    print(f"  Your chat: {'found' if c.get('chat_id') else 'NOT FOUND: open the bot in Telegram, send it /start, then run setup again'}")
    print(f"  Progress channel: {'found' if c.get('channel_id') else 'NOT FOUND: add the bot to your private channel as an admin, post anything there, then run setup again'}")
    if c.get("chat_id"):
        offset = max((u["update_id"] for u in ups), default=None)
        if offset is not None:
            tg("getUpdates", {"_token": token, "offset": offset + 1, "timeout": 0})


def cmd_status() -> None:
    c = config()
    if not configured():
        print("NOTIFY OFF: run `gate notify setup <bot token>`")
        return
    print(f"NOTIFY: bot @{c.get('bot')} · chat {'yes' if c.get('chat_id') else 'no'} · channel "
          f"{'yes' if c.get('channel_id') else 'no'} ({c.get('channel_detail', 'steps')}) · "
          f"morning summary at {c.get('summary_hour', 8)}:00 · whether the watcher starts runs: /factory:autonomy")


# ---------------------------------------------------------------- entry point

def _opt(args, name):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


def _text(args, flags=("--task", "--pr", "--url", "--run", "--repo")):
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a in flags:
            skip = True
            continue
        if a.startswith("--"):
            continue
        out.append(a)
    return " ".join(out).strip()


def cmd(args: list[str]) -> None:
    args = [a for a in args if a.strip()]
    sub = args[0].lower() if args else "status"
    try:
        if sub == "setup":
            cmd_setup(args[1] if len(args) > 1 else "")
        elif sub == "status":
            cmd_status()
        elif sub == "test":
            print(alert("summary", "Test alert from the factory. Buttons do nothing on this one."))
            emit("summary", "test line for the progress channel", milestone=True)
            print("NOTIFY: test channel line queued (the watcher posts it within a minute)")
        elif sub == "alert":
            kind = args[1] if len(args) > 1 else ""
            if kind in GATE_ONLY_KINDS:
                print(f"NOTIFY REFUSED: `{kind}` alerts carry buttons that act, so only the gate sends them "
                      "(after its checks): use `gate merge` or `gate decide ask`.")
                return
            if kind not in ICON:
                print(f"Usage: gate notify alert <{'|'.join(k for k in ICON if k not in GATE_ONLY_KINDS)}> "
                      "[--task ref] [--pr owner/repo#n] <text>")
                return
            extra = {k: _opt(args, f"--{k}") for k in ("run", "repo") if _opt(args, f"--{k}")}
            print(alert(kind, _text(args[2:]) or kind, _opt(args, "--task"), _opt(args, "--pr"), _opt(args, "--url"), extra))
        elif sub == "event":
            etype = args[1] if len(args) > 1 else "note"
            emit(etype, _text(args[2:]) or etype, _opt(args, "--task"), _opt(args, "--url"), "--milestone" in args)
            print("NOTIFY: event logged")
        elif sub == "reply":
            import watch
            watch.handle_reply(json.loads(args[1] if len(args) > 1 else "{}"))
        else:
            print(__doc__)
            sys.exit(2)
    except (RuntimeError, ValueError, OSError, KeyError) as e:
        print(f"NOTIFY UNAVAILABLE: {e}")


if __name__ == "__main__":
    cmd(sys.argv[1:])
