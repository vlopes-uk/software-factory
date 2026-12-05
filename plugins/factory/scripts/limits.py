#!/usr/bin/env python3
"""Claude usage limits for the factory: read them live, check before starting work, pause.

Your limits depend on your Claude plan and can change, so nothing here assumes a plan. Claude Code
passes the real usage (5-hour and 7-day windows: % used and reset time) to status line scripts;
`setup` installs a small one that saves it to ~/.factory/limits.json. The thresholds are the
autonomy settings `pause_at_5h_pct` (default 90) and `weekly_reserve_pct` (default 10).

  bash scripts/gate limits setup           install ~/.factory/statusline.py and print the settings.json line
                                           (wraps your existing status line if you have one)
  bash scripts/gate limits show            the last reading, its age, the pause state and what was learned
  bash scripts/gate limits check [--task <api#N|web#N|owner/repo#N>] [--hours <h>]
        Before starting work. Prints one line:
          LIMITS OK: …          go ahead
          LIMITS PAUSE: …       start nothing new; finish running work; the pause is recorded until the reset
          LIMITS PAUSED: …      an earlier pause is still in force
          LIMITS OFF: …         no readings at all (status line not installed): not checked, go ahead
        With a task (its estimate is read from the issue) or --hours, it also predicts that task's share of
        each window from what past tasks cost: tokens per agent hour (the timelog) × % per token (learned
        from readings before and after).
        An old reading (older than 30 minutes) never blocks work by itself: only a Claude Code session refreshes
        it, so after an idle spell every reading is old and pausing on that alone deadlocks the factory (no run
        starts, so nothing refreshes it). The last known values are judged instead (a window whose reset has
        passed counts as 0%), and a real limit error mid-run still pauses (`limits pause`).
  bash scripts/gate limits pause <reason>  ONLY after a usage-limit error: record a pause until the 5-hour reset.
                                           A pause the human asks for is `gate autonomy pause` (no end time).
  bash scripts/gate limits resume          clear the pause (human-only; also done by /factory:autonomy resume)
  bash scripts/gate limits statusline [--then <command>]   what the status line runs (stdin: Claude Code's JSON)

Files (per user, not per repo): ~/.factory/limits.json (last reading), limits-history.jsonl (samples for
learning), run-state-<product>.json (pause). FACTORY_HOME overrides ~/.factory.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import statistics
import subprocess
import sys
from pathlib import Path

import gate

STALE_MIN = 30
LIFT = "lift it early with /factory:autonomy resume"
MIN_TOKENS_DELTA = 5000
WINDOWS = {"five_hour": "5h", "seven_day": "7d"}

STATUSLINE = r'''#!/usr/bin/env python3
"""Factory status line: saves Claude Code's usage limits to ~/.factory/limits.json, then prints a
short line, or runs your previous status line command (--then) with the same input.
Installed by `gate limits setup`; safe to delete."""
import datetime, json, os, pathlib, subprocess, sys

raw = sys.stdin.read()
home = pathlib.Path(os.environ.get("FACTORY_HOME") or pathlib.Path.home() / ".factory")


def when(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        v = v / 1000 if v > 1e11 else v
        return datetime.datetime.fromtimestamp(v, datetime.timezone.utc).isoformat()
    return str(v)


reading = {}
try:
    rl = (json.loads(raw or "{}") or {}).get("rate_limits") or {}
    for key in ("five_hour", "seven_day"):
        w = rl.get(key) or {}
        if w.get("used_percentage") is not None:
            reading[key] = {"pct": float(w["used_percentage"]), "resets_at": when(w.get("resets_at"))}
    if reading:
        reading["ts"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        home.mkdir(parents=True, exist_ok=True)
        tmp = home / "limits.json.tmp"
        tmp.write_text(json.dumps(reading), encoding="utf-8")
        os.replace(tmp, home / "limits.json")
except Exception:
    pass
args = sys.argv[1:]
if args and args[0] == "--then" and len(args) > 1:
    p = subprocess.run(" ".join(args[1:]), shell=True, input=raw, capture_output=True, text=True)
    sys.stdout.write(p.stdout)
elif reading:
    parts = [f"{label} {round(reading[k]['pct'])}%" for k, label in (("five_hour", "5h"), ("seven_day", "7d")) if k in reading]
    print(" · ".join(parts))
'''


# ---------------------------------------------------------------- helpers

def home() -> Path:
    return Path(os.environ.get("FACTORY_HOME") or Path.home() / ".factory")


def now_dt() -> _dt.datetime:
    fake = os.environ.get("FACTORY_NOW")
    if fake:
        return parse_ts(fake)
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)


def parse_ts(s) -> _dt.datetime | None:
    if s is None or s == "":
        return None
    if isinstance(s, (int, float)):
        return _dt.datetime.fromtimestamp(s / 1000 if s > 1e11 else s, _dt.timezone.utc)
    try:
        d = _dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=_dt.timezone.utc)


def iso(d: _dt.datetime) -> str:
    return d.astimezone(_dt.timezone.utc).isoformat().replace("+00:00", "Z")


def hhmm(d: _dt.datetime | None) -> str:
    if not d:
        return "?"
    local = d.astimezone()
    day = "" if local.date() == now_dt().astimezone().date() else local.strftime("%a ")
    return day + local.strftime("%H:%M")


def product() -> str:
    try:
        prod = json.loads(gate.CONFIG.read_text(encoding="utf-8"))["repos"]["product"]["github"]
    except (OSError, ValueError, KeyError, TypeError):
        prod = gate.ROOT.name
    return prod.split("/")[-1].lower()


def settings() -> dict:
    try:
        cfg = json.loads(gate.CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    eff, _ = gate.effective_autonomy(cfg)
    return eff


def read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_json(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def update_json(p: Path, fn) -> dict:
    """Read-modify-write under a lock file, so parallel writers (heartbeats, a pause tap, the watcher) never
    lose each other's changes. `fn(data)` changes the dict in place. Returns the new content."""
    import time
    p.parent.mkdir(parents=True, exist_ok=True)
    lock = p.with_name(p.name + ".lock")
    deadline = time.monotonic() + 10
    fd = None
    while fd is None:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:  # a writer that died leaves its lock: take it over after 30 seconds
                if time.time() - lock.stat().st_mtime > 30:
                    lock.unlink()
                    continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError(f"{lock.name} is locked")
            time.sleep(0.05)
    try:
        data = read_json(p)
        fn(data)
        write_json(p, data)
        return data
    finally:
        os.close(fd)
        try:
            lock.unlink()
        except OSError:
            pass


def state_path() -> Path:
    return home() / f"run-state-{product()}.json"


def reading() -> dict | None:
    """The last reading with windows normalised: {ts, age_min, five_hour: {pct, resets_at}, ...}.
    A window whose reset time has passed counts as 0% used."""
    r = read_json(home() / "limits.json")
    ts = parse_ts(r.get("ts"))
    if not ts:
        return None
    now = now_dt()
    out = {"ts": ts, "age_min": (now - ts).total_seconds() / 60}
    for k in WINDOWS:
        w = r.get(k)
        if not isinstance(w, dict) or w.get("pct") is None:
            continue
        reset = parse_ts(w.get("resets_at"))
        pct = float(w["pct"])
        if reset and reset <= now:
            pct, reset = 0.0, None
        out[k] = {"pct": pct, "resets_at": reset}
    return out


# ---------------------------------------------------------------- learning

def token_total() -> int:
    import timelog
    return sum(int(e["tokens"]) for e in timelog.read_log()
               if isinstance(e.get("tokens"), (int, float)) and e["tokens"] > 0)


def tokens_per_hour() -> float | None:
    """Tokens per agent hour over tasks that have token records."""
    import timelog
    segs = timelog.segments(timelog.read_log())
    tok = hrs = 0.0
    for task_segs in segs.values():
        t = sum(s.get("tokens", 0) for s in task_segs if s["stage"] in timelog.AGENT_STAGES)
        if t:
            tok += t
            hrs += sum(s["hours"] for s in task_segs if s["stage"] in timelog.AGENT_STAGES and s["state"] == "closed")
    return tok / hrs if hrs > 0.05 else None


def history() -> list[dict]:
    p = home() / "limits-history.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def record_sample(r: dict) -> None:
    sample = {"ts": iso(now_dt()), "product": product(), "tokens": token_total()}
    for k in WINDOWS:
        if k in r:
            sample[k] = r[k]["pct"]
            sample[k + "_reset"] = iso(r[k]["resets_at"]) if r[k]["resets_at"] else None
    p = home() / "limits-history.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(sample) + "\n")


def pct_per_token(window: str) -> tuple[float | None, int]:
    """Median % of the window per token, from consecutive samples of this product in the same window
    (same reset time) where the factory used tokens. A sudden 3x change (a plan change) restarts it."""
    samples = [s for s in history() if s.get("product") == product() and s.get(window) is not None]
    ratios = []
    for a, b in zip(samples, samples[1:]):
        dt = b["tokens"] - a["tokens"]
        dp = b[window] - a[window]
        if a.get(window + "_reset") and a.get(window + "_reset") == b.get(window + "_reset") \
                and dt >= MIN_TOKENS_DELTA and dp >= 0:
            ratios.append(dp / dt)
    if len(ratios) >= 4:
        prev = statistics.median(ratios[-5:-1])
        if prev > 0 and not (prev / 3 <= ratios[-1] <= prev * 3):
            ratios = ratios[-1:]
    recent = ratios[-5:]
    return (statistics.median(recent) if recent else None), len(ratios)


def task_hours(task: str | None, hours: str | None) -> float | None:
    if hours:
        try:
            return float(hours.lower().rstrip("h"))
        except ValueError:
            return None
    if not task:
        return None
    import tasks
    import timelog
    full = timelog.norm_task(task)
    repo, num = full.rsplit("#", 1)
    import ghx
    try:
        body = ghx.issue(repo, int(num), "body").get("body", "")
    except RuntimeError:
        body = ""
    est = timelog.parse_estimates(body or "")
    return est["rev_agent"] if est["rev_agent"] is not None else est["est_agent"]


# ---------------------------------------------------------------- commands

def pause(reason: str, until: _dt.datetime | None) -> None:
    until = until or now_dt() + _dt.timedelta(hours=1)
    fresh = not read_json(state_path()).get("paused")
    update_json(state_path(), lambda st: st.__setitem__(
        "paused", {"at": iso(now_dt()), "until": iso(until), "reason": reason, "kind": "limits"}))
    if fresh:
        try:
            import notify
            notify.alert("paused", f"Paused: {reason}. Resumes after {hhmm(until)}.")
        except Exception:
            pass


def active_pause() -> dict | None:
    st = read_json(state_path()).get("paused")
    if not st:
        return None
    until = parse_ts(st.get("until"))
    if until and until <= now_dt():
        update_json(state_path(), lambda full: full.pop("paused", None))
        return None
    return st


def user_stop() -> dict | None:
    """The human's pause (Telegram Pause / Stop today, /factory:autonomy pause), if in force."""
    st = read_json(state_path()).get("stopped")
    if not st:
        return None
    until = parse_ts(st.get("until"))
    return None if until and until <= now_dt() else st


def user_pause(reason: str, until: _dt.datetime | None = None) -> None:
    """Record a pause the human asked for. No end time unless given: it lasts until they resume."""
    update_json(state_path(), lambda full: full.__setitem__(
        "stopped", {"at": iso(now_dt()), "until": iso(until) if until else None, "reason": reason}))


def resume_all() -> list[str]:
    """Lift every pause (the human's and a usage-limits one). Returns what was lifted.
    Safe: if the limits really are reached, the next `limits check` pauses again from the live reading."""
    lifted = []

    def lift(full):
        lifted.extend(n for k, n in (("stopped", "your pause"), ("paused", "the usage-limits pause")) if full.pop(k, None))
    update_json(state_path(), lift)
    return lifted


FRESH_PCT = 20  # a task bigger than a whole 5h window starts only below this


def cmd_check(task: str | None, hours: str | None) -> None:
    try:
        import notify
        notify.heartbeat()
    except Exception:
        pass
    st = active_pause()
    if st:
        print(f"LIMITS PAUSED: usage limits ({st.get('reason')}); until {hhmm(parse_ts(st.get('until')))}. "
              f"Start no new work; {LIFT}.")
        return
    r = reading()
    if r is None:
        print("LIMITS OFF: no usage readings yet (run `gate limits setup` once); not checked, go ahead.")
        return
    stale = r["age_min"] > STALE_MIN
    eff = settings()
    limit5, reserve = eff["pause_at_5h_pct"], eff["weekly_reserve_pct"]
    h = task_hours(task, hours)
    tph = tokens_per_hour()
    pred = {}
    for k in WINDOWS:
        ppt, _n = pct_per_token(k)
        pred[k] = h * tph * ppt if (h and tph and ppt) else None
    if not stale:  # an old reading is no new information: keep it out of the learning samples
        record_sample(r)
    five, week = r.get("five_hour"), r.get("seven_day")
    now_bits = []
    if five:
        now_bits.append(f"5h {five['pct']:.0f}% " + (f"(resets {hhmm(five['resets_at'])})" if five["resets_at"] else "(new window)"))
    if week:
        now_bits.append(f"7d {week['pct']:.0f}%")
    if week and week["pct"] + (pred["seven_day"] or 0) >= 100 - reserve:
        until = week["resets_at"]
        why = f"weekly usage at {week['pct']:.0f}%" + (f" (+~{pred['seven_day']:.0f}% for this task)" if pred["seven_day"] else "") \
              + f"; the last {reserve}% of the week is kept for you"
        pause(why, until)
        print(f"LIMITS PAUSE: {why}. No new work until {hhmm(until)}; {LIFT}.")
        return
    big = ""
    if five and pred["five_hour"] and pred["five_hour"] >= limit5 and five["pct"] < FRESH_PCT:
        # 5 Dec: a task predicted at ~140% of a whole window can never pass `pct + prediction < limit`, not even
        # right after a reset, so it only ever ran when you tapped Continue. Start it while the window is fresh;
        # the real limit still stops it (running work finishes; a usage-limit error pauses until the reset).
        big = (f" · this task (~{pred['five_hour']:.0f}% of 5h, est {h:g}h) is bigger than a whole window: started "
               f"while the window is fresh (under {FRESH_PCT}%); it stops at the real limit")
    if not big and five and five["pct"] + (pred["five_hour"] or 0) >= limit5:
        until = five["resets_at"]
        why = f"5h at {five['pct']:.0f}%" + (f" (+~{pred['five_hour']:.0f}% for this task)" if pred["five_hour"] else "") \
              + f", limit {limit5}%"
        pause(why, until)
        print(f"LIMITS PAUSE: {why}; resets {hhmm(until)}. Start no new work; finish what's running; {LIFT}.")
        return
    extra = big
    if h is not None and not big:
        extra = (f" · this task ~{pred['five_hour']:.0f}% of 5h (est {h:g}h)" if pred["five_hour"] is not None
                 else f" · no cost history yet for a prediction (est {h:g}h)")
    age = f" · last reading {round(r['age_min'])} min old (refreshes once this session talks to Claude)" if stale else ""
    stop = user_stop()
    note = (f" · note: you paused the factory ({stop.get('reason')}); this run was started by hand, so it goes "
            "ahead, but the watcher starts none until /factory:autonomy resume") if stop else ""
    print(f"LIMITS OK: {' · '.join(now_bits) or 'no window data'}{extra}{age}{note}")


def cmd_show() -> None:
    eff = settings()
    print(f"LIMITS SETTINGS: pause at {eff['pause_at_5h_pct']}% of the 5-hour window, keep {eff['weekly_reserve_pct']}% of the week")
    r = reading()
    if r is None:
        print("  No usage readings yet: run `gate limits setup` once.")
    else:
        for k, label in WINDOWS.items():
            if k in r:
                print(f"  {label}: {r[k]['pct']:.0f}% used, resets {hhmm(r[k]['resets_at'])}")
        print(f"  Reading is {round(r['age_min'])} min old" + (" (stale: new work pauses)" if r["age_min"] > STALE_MIN else ""))
    st = active_pause()
    stop = user_stop()
    if st:
        print(f"  Paused for usage limits: {st.get('reason')} until {hhmm(parse_ts(st.get('until')))} ({LIFT})")
    if stop:
        u = parse_ts(stop.get("until"))
        print(f"  Paused by you: {stop.get('reason')}" + (f" until {hhmm(u)}" if u else " (until you resume)")
              + " (/factory:autonomy resume)")
    if not st and not stop:
        print("  Not paused")
    tph = tokens_per_hour()
    print(f"  Learned: {round(tph):,} tokens per agent hour" if tph else "  Learned: no token history yet")
    for k, label in WINDOWS.items():
        ppt, n = pct_per_token(k)
        if ppt:
            print(f"    {label}: {ppt * 100_000:.2f}% per 100k tokens ({n} sample(s))")


def cmd_setup() -> None:
    dest = home() / "statusline.py"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(STATUSLINE, encoding="utf-8", newline="\n")
    py = Path(sys.executable).as_posix()
    cmd = f'"{py}" "{dest.as_posix()}"'
    existing = None
    settings_file = Path.home() / ".claude" / "settings.json"
    cur = read_json(settings_file).get("statusLine") or {}
    if cur.get("command") and "statusline.py" not in cur.get("command", ""):
        existing = cur["command"]
        cmd += f" --then {existing}"
    print(f"LIMITS SETUP: wrote {dest}")
    print(f"Add this to {settings_file} (user settings), then start a new Claude Code session:")
    print(json.dumps({"statusLine": {"type": "command", "command": cmd}}, indent=2))
    if existing:
        print("It keeps your current status line: the factory saves the usage, then runs your command.")
    print("Usage readings exist on Claude subscription plans (Pro/Max/Team); with an API key there are none, "
          "and the check stays off.")


def cmd(args: list[str]) -> None:
    args = [a for a in args if a.strip()]
    sub = args[0].lower() if args else "show"

    def opt(name):
        return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None

    try:
        if sub == "check":
            cmd_check(opt("--task"), opt("--hours"))
        elif sub == "show":
            cmd_show()
        elif sub == "setup":
            cmd_setup()
        elif sub == "pause":
            reason = " ".join(a for a in args[1:] if not a.startswith("--")) or "paused by hand"
            r = reading() or {}
            until = parse_ts(opt("--until")) or (r.get("five_hour") or {}).get("resets_at")
            pause(reason[:200], until)
            st = active_pause() or {}
            print(f"LIMITS PAUSED: {reason}; until {hhmm(parse_ts(st.get('until')))}.")
        elif sub == "resume":
            update_json(state_path(), lambda full: full.pop("paused", None))
            print("LIMITS: usage-limits pause cleared.")
        elif sub == "statusline":
            then = args[args.index("--then") + 1:] if "--then" in args else []
            sys.argv = ["statusline.py"] + (["--then", *then] if then else [])
            exec(compile(STATUSLINE, "statusline.py", "exec"), {"__name__": "__main__"})
        else:
            print(__doc__)
            sys.exit(2)
    except (RuntimeError, ValueError, OSError, KeyError) as e:  # never break the calling skill
        print(f"LIMITS UNAVAILABLE: {e}; not checked.")


if __name__ == "__main__":
    cmd(sys.argv[1:])
