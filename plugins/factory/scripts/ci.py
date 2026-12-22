#!/usr/bin/env python3
"""CI for factory PRs without Claude polling it: wait, classify failures, re-run load failures
once, and fix formatting by script. Run through the gate wrapper:

  bash scripts/gate ci wait <repo> <pr> [--max-wait 9m]
        Polls the PR's checks for up to --max-wait (default 9m, under the 10-minute Bash limit)
        and prints ONE verdict line, then detail lines indented by two spaces:
          CI PASSED <sha>                      every test job passed
          CI PENDING <sha> (waited Nm)         not finished yet: run the same command again
          CI RERUN <sha>: <job> (<reason>)     load failure on the first attempt: the failed jobs were
                                               re-run once; run the same command again to wait for them
          CI LOAD <sha>: <job> (<reason>)      load failure again after the re-run: not a defect of the PR;
                                               re-run the failed jobs before merging
          CI FORMAT <sha>: <job> / <step>      only format or lint steps failed: run `gate ci fix-format`
          CI REAL <sha>: <n> failure(s)        then one line per failure: `<test>: <error>`
          CI NONE                              no test checks on the PR
          CI UNAVAILABLE: <reason>             gh failed; fall back to `gh pr checks`
  bash scripts/gate ci fix-format <repo> <pr>
        Checks out the PR head in a throwaway worktree of the local clone, runs the formatter,
        verifies, commits `style: auto-format (factory)` and pushes to the PR branch. Prints
        `FIX-FORMAT: pushed …`, `FIX-FORMAT: nothing to change`, `FIX-FORMAT: still failing …`
        (nothing pushed) or `FIX-FORMAT FAILED: …`.

  bash scripts/gate ci slot [--max-wait 9m]
        The CI slot limit: waits until fewer than `max_ci_runs` CI runs (default 2, set by you with
        /factory:autonomy set max_ci_runs N) are queued or running across the api and web repos, then
        reserves a slot for up to 3 minutes (the time GitHub takes to show the new run) and prints
          CI SLOT FREE (<n>/<limit>)            push now
          CI SLOT BUSY (<n>/<limit>, waited Nm) still full: run it again; after 4 BUSY answers, push anyway
          CI SLOT UNKNOWN: <reason>             gh failed: push anyway
        For an hour after a load failure the limit is 1 (`load_cooldown_min` in the ci config).
        Developers run it right before the push that starts CI; fix-format and load re-runs use it too.
        When the slots are full it first runs the sweep below, so out-of-date runs never hold a slot.
  bash scripts/gate ci sweep [--dry-run]
        Cancels CI runs nobody needs any more, in the api and web repos (`ci.slot_workflow` only), and
        prints one line per run, or `SWEEP: nothing to cancel`:
          SWEEP CANCELLED <kind> run <id>: superseded (PR #n is at <sha>)   a newer push to the PR exists
          SWEEP CANCELLED <kind> run <id>: PR #n merged|closed              started before the PR was closed
          SWEEP QUEUED <kind> run <id>: queued <m>m, is the runner up? <url> not cancelled: it is still needed
          SWEEP UNAVAILABLE: <reason>                                       gh failed; nothing was cancelled
        Only pull_request runs are ever cancelled: never main, hotfix, release or manual runs, and never a
        PR's run for its current commit. The watcher runs it every check. Off with "ci": {"sweep": false};
        the queued warning's age is `queued_alert_min` (default 30).

<repo> is api | web | owner/repo. Test jobs are every check except wake-runner, deploy, smoke and
close-preview jobs. Formatter commands can be overridden per repo kind in .factory/config.json:
  "ci": {"format_fix": {"api": ["dotnet format -v q"]}, "format_check": {"api": ["..."]},
         "slot_workflow": "ci.yml", "load_cooldown_min": 60, "sweep": true, "queued_alert_min": 30}

Testing: FACTORY_GH_FIXTURE=<json> with {"gh": {"<gh args joined by spaces>": <stdout or JSON, or
{"seq": [responses used in turn, the last one repeating]}>}}; FACTORY_CI_POLL=<seconds between polls>.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import gate

SKIP_JOB = re.compile(r"wake-runner|deploy|smoke|close-preview", re.I)
FORMAT_STEP = re.compile(r"\bformat\b|\blint\b|prettier", re.I)
LOAD = re.compile(r"timed? ?out|Timeout|TaskCanceledException|exceeded the maximum execution time|"
                  r"The operation was canceled|received a shutdown signal|lost communication with the server|"
                  r"ECONNRESET|socket hang up", re.I)
TS = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z\s?")
DEFAULT_FIX = {
    "api": ["dotnet restore -v q", "dotnet format --no-restore -v q"],
    "web": ["npm ci --no-audit --no-fund --loglevel=error", "npm run lint -- --fix"],
}
DEFAULT_CHECK = {
    "api": ["dotnet format --verify-no-changes --no-restore -v q"],
    "web": ["npm run lint -- --quiet"],
}
MAX_REAL_LINES = 10
_fixture: dict | None = None
_calls: dict = {}


# ---------------------------------------------------------------- gh access

def gh(args: list[str], ok_codes: tuple = (0,)) -> str:
    """stdout of gh. `gh pr checks` exits non-zero while checks fail or are pending, so callers
    that only need the JSON pass the extra exit codes in ok_codes."""
    global _fixture
    if os.environ.get("FACTORY_GH_FIXTURE"):
        _fixture = _fixture or json.loads(open(os.environ["FACTORY_GH_FIXTURE"], encoding="utf-8").read())
        key = " ".join(args)
        val = _fixture.get("gh", {}).get(key)
        if val is None:
            raise RuntimeError(f"no fixture for: gh {key}")
        if isinstance(val, dict) and "seq" in val:
            i = _calls.get(key, 0)
            _calls[key] = i + 1
            val = val["seq"][min(i, len(val["seq"]) - 1)]
        return val if isinstance(val, str) else json.dumps(val)
    import ghx
    return ghx.run(args, ok_codes, output_beats_exit_code=True)


def config() -> dict:
    if not gate.CONFIG.exists():
        raise RuntimeError("no .factory/config.json; run /factory:init")
    return json.loads(gate.CONFIG.read_text(encoding="utf-8"))


def resolve(repo: str) -> tuple[str, str | None, dict]:
    """(owner/repo, kind api|web|None, config)."""
    cfg = config()
    repos = cfg.get("repos", {})
    if "/" not in repo:
        if repo.lower() not in repos:
            raise RuntimeError(f"unknown repo '{repo}' (use api, web or owner/repo)")
        return repos[repo.lower()]["github"], repo.lower(), cfg
    kind = next((k for k, v in repos.items() if str(v.get("github", "")).lower() == repo.lower()
                 and k in ("api", "web")), None)
    return repo, kind, cfg


def parse_duration(text: str | None, default: int) -> int:
    if not text:
        return default
    m = re.fullmatch(r"(\d+)\s*(s|m|h)?", text.strip().lower())
    if not m:
        return default
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600, None: 60}[m.group(2)]


# ---------------------------------------------------------------- CI slots

ACTIVE = {"queued", "in_progress", "waiting", "pending", "requested"}
RESERVE_S = 180
SKEW_S = 5  # this PC's clock against GitHub's
_held: list[float] = []  # the reservations this process made, for release()


def _slot_file(name: str) -> Path:
    import limits
    d = limits.home()
    d.mkdir(parents=True, exist_ok=True)
    return d / f"ci-{name}-{limits.product()}.json"


def _read(name: str, default):
    try:
        return json.loads(_slot_file(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def note_load() -> None:
    """A load failure was seen: the slot limit is 1 for the cool-down."""
    try:
        _slot_file("load").write_text(json.dumps({"at": time.time()}), encoding="utf-8")
    except OSError:
        pass


def slot_limit(cfg: dict | None = None) -> tuple[int, str]:
    """(limit, why). max_ci_runs, or 1 during the cool-down after a load failure."""
    cfg = cfg or config()
    eff, _ = gate.effective_autonomy(cfg)
    limit = int(eff.get("max_ci_runs", 2))
    cool = int((cfg.get("ci") or {}).get("load_cooldown_min", 60)) * 60
    last = float(_read("load", {}).get("at") or 0)
    if limit > 1 and last and time.time() - last < cool:
        return 1, f"load failure {round((time.time() - last) / 60)}m ago"
    return limit, ""


def active_runs(cfg: dict) -> int:
    """CI runs queued or running in the api and web repos, plus the slots reserved in the last 3 minutes whose
    run GitHub doesn't show yet (a run that has shown up is counted as a run, not as its reservation too)."""
    wf = (cfg.get("ci") or {}).get("slot_workflow", "ci.yml")
    n = 0
    started = []
    for kind in ("api", "web"):
        repo = (cfg.get("repos", {}).get(kind) or {}).get("github")
        if not repo:
            continue
        runs = json.loads(gh(["run", "list", "--repo", repo, "--workflow", wf, "--limit", "30",
                              "--json", "databaseId,status,event,startedAt"]) or "[]")
        n += sum(1 for r in runs if str(r.get("status", "")).lower() in ACTIVE)
        # startedAt, not createdAt: a re-run keeps its old createdAt. Slots are for PR runs: a merge's run on main
        # never had one. A run that already ended used its slot too.
        started += [_epoch(r.get("startedAt")) for r in runs if r.get("event") == "pull_request"]
    now = time.time()
    waiting = sorted(float(t) for t in _read("slots", []) if now - float(t) < RESERVE_S)
    for s in sorted(started):
        if waiting and waiting[0] <= s + SKEW_S:
            waiting.pop(0)
    return n + len(waiting)


def _epoch(iso) -> float:
    import datetime as _dt
    try:
        return _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def reserve() -> None:
    now = time.time()
    keep = [t for t in _read("slots", []) if now - float(t) < RESERVE_S] + [now]
    try:
        _slot_file("slots").write_text(json.dumps(keep), encoding="utf-8")
        _held.append(now)
    except OSError:
        pass


def release() -> None:
    """Gives back the slot this process reserved last: its push failed, so no CI run is coming."""
    if not _held:  # slot_free() failed open: nothing was reserved
        return
    mine = _held.pop()
    try:
        _slot_file("slots").write_text(json.dumps([t for t in _read("slots", []) if t != mine]), encoding="utf-8")
    except OSError:
        pass


# ---------------------------------------------------------------- sweep

SWEEP_FIELDS = "databaseId,status,event,headBranch,headSha,createdAt,url"


def _age_min(iso: str) -> int:
    import datetime as _dt
    try:
        t = _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return 0
    return int((_dt.datetime.now(_dt.timezone.utc) - t).total_seconds() // 60)


def sweep(cfg: dict, dry: bool = False) -> list[str]:
    """Cancels the pull_request CI runs nobody needs: a newer push to the PR exists, or the PR was merged or
    closed after the run started. Reports (never cancels) runs queued longer than `queued_alert_min`.
    Raises RuntimeError when gh fails before anything was decided."""
    cc = cfg.get("ci") or {}
    if cc.get("sweep") is False:
        return []
    wf = cc.get("slot_workflow", "ci.yml")
    queued_alert = int(cc.get("queued_alert_min", 30))
    lines = []
    for kind in ("api", "web"):
        repo = (cfg.get("repos", {}).get(kind) or {}).get("github")
        if not repo:
            continue
        runs = json.loads(gh(["run", "list", "--repo", repo, "--workflow", wf, "--limit", "30",
                              "--json", SWEEP_FIELDS]) or "[]")
        active = [r for r in runs if str(r.get("status", "")).lower() in ACTIVE]
        if not active:
            continue
        open_prs = closed_prs = None
        for r in active:
            why = None
            if r.get("event") == "pull_request":
                if open_prs is None:
                    open_prs = {p["headRefName"]: p for p in json.loads(gh(
                        ["pr", "list", "--repo", repo, "--state", "open", "--limit", "100",
                         "--json", "number,headRefName,headRefOid"]) or "[]")}
                branch = r.get("headBranch", "")
                op = open_prs.get(branch)
                if op:
                    if op.get("headRefOid") and r.get("headSha") and op["headRefOid"] != r["headSha"]:
                        why = f"superseded (PR #{op['number']} is at {op['headRefOid'][:7]})"
                else:
                    if closed_prs is None:
                        closed_prs = {}
                        for p in json.loads(gh(["pr", "list", "--repo", repo, "--state", "closed", "--limit", "30",
                                                "--json", "number,headRefName,closedAt,mergedAt"]) or "[]"):
                            closed_prs.setdefault(p["headRefName"], p)  # newest first: keep the latest PR per branch
                    cp = closed_prs.get(branch)
                    # The run the close itself starts (web's close-preview) is created after closedAt: keep it.
                    if cp and cp.get("closedAt") and str(r.get("createdAt", "")) < str(cp["closedAt"]):
                        why = f"PR #{cp['number']} {'merged' if cp.get('mergedAt') else 'closed'}"
            if why:
                rid = r["databaseId"]
                if dry:
                    lines.append(f"SWEEP WOULD CANCEL {kind} run {rid}: {why}")
                    continue
                try:
                    gh(["run", "cancel", str(rid), "--repo", repo])
                    lines.append(f"SWEEP CANCELLED {kind} run {rid}: {why}")
                except RuntimeError as e:  # it finished in the meantime, most likely
                    lines.append(f"SWEEP SKIPPED {kind} run {rid}: {why}; cancel failed ({str(e)[:80]})")
            elif str(r.get("status", "")).lower() == "queued" and _age_min(r.get("createdAt", "")) >= queued_alert:
                lines.append(f"SWEEP QUEUED {kind} run {r['databaseId']}: queued {_age_min(r['createdAt'])}m, "
                             f"is the runner up? {r.get('url', '')}".rstrip())
    return lines


def _sweep_quietly(cfg: dict) -> int:
    """For the slot checks: sweep, never fail. Returns how many runs it cancelled."""
    try:
        return sum(1 for l in sweep(cfg) if l.startswith("SWEEP CANCELLED"))
    except (RuntimeError, ValueError, KeyError, OSError):
        return 0


def cmd_sweep(dry: bool) -> None:
    lines = sweep(config(), dry)
    print("\n".join(l for l in lines) if lines else "SWEEP: nothing to cancel")


def slot_free() -> bool:
    """For the factory's own pushes and re-runs: True when a slot is free (and reserves it). Fails open."""
    try:
        cfg = config()
        limit, _ = slot_limit(cfg)
        if active_runs(cfg) < limit or (_sweep_quietly(cfg) and active_runs(cfg) < limit):
            reserve()
            return True
        return False
    except (RuntimeError, ValueError, KeyError, OSError):
        return True


def cmd_slot(max_wait: int) -> None:
    cfg = config()
    poll = int(os.environ.get("FACTORY_CI_POLL", "60"))
    start = time.monotonic()
    limit, why = slot_limit(cfg)
    note = f"; limit {limit} because of a {why}" if why else ""
    while True:
        try:
            n = active_runs(cfg)
            swept = _sweep_quietly(cfg) if n >= limit else 0
            if swept:
                n = active_runs(cfg)
        except (RuntimeError, ValueError) as e:
            print(f"CI SLOT UNKNOWN: {e}. Push anyway.")
            return
        if n < limit:
            reserve()
            extra = f"; cancelled {swept} out-of-date run(s)" if swept else ""
            print(f"CI SLOT FREE ({n}/{limit}{note}{extra}). Push now.")
            return
        waited = time.monotonic() - start
        if waited + poll >= max_wait:
            print(f"CI SLOT BUSY ({n}/{limit}, waited {round(waited / 60)}m{note}). Run the same command again; "
                  "after 4 BUSY answers, push anyway.")
            return
        time.sleep(poll)


# ---------------------------------------------------------------- classification

def run_id(link: str) -> str | None:
    m = re.search(r"/actions/runs/(\d+)", link or "")
    return m.group(1) if m else None


def split_log(log: str) -> dict:
    """`gh run view --log-failed` lines are `<job>\\t<step>\\t<timestamp> <text>` -> {job: {step: [text]}}."""
    out: dict = {}
    for line in log.splitlines():
        parts = line.split("\t", 2)
        if len(parts) < 3:
            continue
        job, step, text = parts
        out.setdefault(job.strip(), {}).setdefault(step.strip(), []).append(TS.sub("", text).rstrip())
    return out


def test_failures(lines: list[str]) -> list[tuple[str, str]]:
    """[(test name, first error line)] from dotnet test, vitest and playwright output."""
    found = []
    for i, line in enumerate(lines):
        s = line.strip()
        name = None
        m = re.match(r"^Failed\s+([\w.<>`,+-]+(?:\(.*\))?)\s*\[", s)                  # dotnet test
        if m:
            name = m.group(1)
        m = m or re.match(r"^(?:FAIL|×|✗)\s+(.+?)(?:\s+\d+m?s)?$", s)                  # vitest
        if m and not name:
            name = m.group(1).strip()
        m2 = re.match(r"^\d+\)\s+\[[\w-]+\]\s+›\s+(.+)$", s)                            # playwright
        if m2:
            name = m2.group(1).strip()
        if not name or len(name) > 200:
            continue
        err = ""
        for nxt in lines[i + 1:i + 15]:
            t = nxt.strip()
            if not t or t.lower() in ("error message:", "stack trace:"):
                continue
            if re.match(r"^(Failed|FAIL|×|✗|\d+\)\s+\[)", t):
                break
            err = t
            break
        found.append((name, err[:200]))
    seen, uniq = set(), []
    for n, e in found:
        if n not in seen:
            seen.add(n)
            uniq.append((n, e))
    return uniq


def first_error(lines: list[str]) -> str:
    for l in lines:
        if re.search(r"\berror\b|Error:|ERR!|FAIL", l):
            return l.strip()[:200]
    return (lines[-1].strip() if lines else "")[:200]


def classify_job(job: str, steps: dict, failed_steps: list[str], cancelled: bool) -> dict:
    """{'kind': real|load|format, 'items': [(name, error)], 'step': str, 'reason': str}"""
    names = failed_steps or list(steps)
    if names and all(FORMAT_STEP.search(n) for n in names):
        return {"kind": "format", "items": [], "step": names[0], "reason": "format/lint"}
    all_lines = [l for st in steps.values() for l in st]
    items = test_failures(all_lines)
    real = [(n, e) for n, e in items if not LOAD.search(e)]
    if real:
        return {"kind": "real", "items": real, "step": names[0] if names else "", "reason": ""}
    load_hit = next((l.strip() for l in all_lines if LOAD.search(l)), None)
    if items or cancelled or load_hit:
        why = (items[0][1] if items else load_hit) or "cancelled"
        return {"kind": "load", "items": items, "step": names[0] if names else "", "reason": why[:120]}
    step = names[0] if names else "?"
    return {"kind": "real", "items": [(f"{job} / {step}", first_error(steps.get(step, all_lines)))],
            "step": step, "reason": ""}


# ---------------------------------------------------------------- wait

def checks(repo: str, pr: int) -> list[dict]:
    raw = gh(["pr", "checks", str(pr), "--repo", repo, "--json", "name,bucket,link,state"], ok_codes=(0, 1, 8))
    data = json.loads(raw or "[]")
    return [c for c in data if not SKIP_JOB.search(c.get("name", "")) and c.get("bucket") != "skipping"]


def head_sha(repo: str, pr: int) -> str:
    return json.loads(gh(["pr", "view", str(pr), "--repo", repo, "--json", "headRefOid"]))["headRefOid"]


def failures(repo: str, failed: list[dict]) -> tuple[list[dict], dict]:
    """Classified failing jobs, and {run id: attempt}."""
    out, attempts = [], {}
    for rid in sorted({run_id(c.get("link")) for c in failed} - {None}):
        meta = json.loads(gh(["run", "view", rid, "--repo", repo, "--json", "attempt,jobs"]))
        attempts[rid] = int(meta.get("attempt") or 1)
        log = split_log(gh(["run", "view", rid, "--repo", repo, "--log-failed"], ok_codes=(0, 1)))
        for j in meta.get("jobs", []):
            if j.get("conclusion") not in ("failure", "cancelled", "timed_out") or SKIP_JOB.search(j.get("name", "")):
                continue
            failed_steps = [s["name"] for s in j.get("steps", []) if s.get("conclusion") in ("failure", "cancelled")]
            res = classify_job(j["name"], log.get(j["name"], {}), failed_steps,
                               j.get("conclusion") in ("cancelled", "timed_out"))
            res.update(job=j["name"], run=rid)
            out.append(res)
    return out, attempts


def _progress(repo: str, pr: int, line: str, run: str | None = None) -> None:
    """Channel line + heartbeat for a verdict; an alert for LOAD (with a Rerun button). Never raises."""
    try:
        import notify
        notify.heartbeat()
        word = line.split(":")[0].split(" (")[0]
        verdict = word.split()[1] if len(word.split()) > 1 else word
        if verdict == "PENDING":
            return
        if verdict in ("LOAD", "RERUN"):
            note_load()
        icon = {"PASSED": "✅", "REAL": "❌", "LOAD": "🔁", "RERUN": "🔁", "FORMAT": "🧹", "NONE": "•"}.get(verdict, "•")
        notify.emit("ci", f"{icon} CI {verdict.lower()} on {repo.split('/')[-1]}#{pr}", url=f"https://github.com/{repo}/pull/{pr}")
        if verdict == "LOAD":
            notify.alert("ci-load", f"CI failed on load again after the automatic re-run ({repo.split('/')[-1]}#{pr}). "
                         "Not a defect of the PR.", pr=f"{repo}#{pr}", extra={"run": run, "repo": repo})
    except Exception:
        pass


def cmd_wait(repo_arg: str, pr: int, max_wait: int) -> None:
    import io
    import contextlib
    buf = io.StringIO()
    holder: dict = {}
    with contextlib.redirect_stdout(buf):
        _wait(repo_arg, pr, max_wait, holder)
    out = buf.getvalue()
    sys.stdout.write(out)
    if out.strip():
        _progress(holder.get("repo", repo_arg), pr, out.strip().splitlines()[0], holder.get("run"))


def _wait(repo_arg: str, pr: int, max_wait: int, holder: dict) -> None:
    repo, _kind, _cfg = resolve(repo_arg)
    holder["repo"] = repo
    poll = int(os.environ.get("FACTORY_CI_POLL", "60"))
    start = time.monotonic()
    rerun_done: set = set()
    while True:
        sha = head_sha(repo, pr)[:12]
        cs = checks(repo, pr)
        waited = time.monotonic() - start
        pending = [c for c in cs if c.get("bucket") == "pending"]
        if not cs and waited < 120 and waited + poll < max_wait:   # checks may not be registered yet
            time.sleep(poll)
            continue
        if not cs:
            print("CI NONE: no test checks on this PR")
            return
        if pending:
            if waited + poll >= max_wait:
                print(f"CI PENDING {sha} (waited {round(waited / 60)}m; "
                      f"{len(pending)} job(s) running: {', '.join(c['name'] for c in pending[:4])}). "
                      "Run the same command again to keep waiting.")
                return
            time.sleep(poll)
            continue
        failed = [c for c in cs if c.get("bucket") in ("fail", "cancel")]
        if not failed:
            print(f"CI PASSED {sha}")
            return
        jobs, attempts = failures(repo, failed)
        real = [j for j in jobs if j["kind"] == "real"]
        fmt = [j for j in jobs if j["kind"] == "format"]
        load = [j for j in jobs if j["kind"] == "load"]
        if real:
            items = [it for j in real for it in j["items"]]
            print(f"CI REAL {sha}: {len(items)} failure(s)")
            for name, err in items[:MAX_REAL_LINES]:
                print(f"  {name}: {err or '(no error line found)'}")
            if len(items) > MAX_REAL_LINES:
                print(f"  … and {len(items) - MAX_REAL_LINES} more")
            for j in load:
                print(f"  (also a load failure in {j['job']}: {j['reason']})")
            return
        if fmt:
            j = fmt[0]
            print(f"CI FORMAT {sha}: {j['job']} / {j['step']} "
                  f"(run: bash \"${{CLAUDE_PLUGIN_ROOT}}/scripts/gate\" ci fix-format {repo} {pr})")
            return
        if not load:  # failed checks we couldn't attribute to a job: report them as real
            print(f"CI REAL {sha}: {len(failed)} failure(s)")
            for c in failed[:MAX_REAL_LINES]:
                print(f"  {c.get('name')}: failed (no failing job found in the run; read `gh run view --log-failed`)")
            return
        j = load[0]
        holder["run"] = j["run"]
        fresh = [rid for rid in {x["run"] for x in load} if attempts.get(rid, 1) == 1 and rid not in rerun_done]
        starting = [rid for rid in {x["run"] for x in load} if attempts.get(rid, 1) == 1 and rid in rerun_done]
        if starting and not fresh:  # our re-run hasn't registered yet: GitHub still shows the old attempt
            if time.monotonic() - start + poll >= max_wait:
                print(f"CI RERUN {sha}: {j['job']} ({j['reason']}); failed jobs re-run once. "
                      "Run the same command again to wait for them.")
                return
            time.sleep(poll)
            continue
        if fresh and not slot_free():  # re-running into a full runner fails on load again: wait for a slot
            if time.monotonic() - start + poll >= max_wait:
                print(f"CI PENDING {sha} (load failure in {j['job']}; its re-run waits for a free CI slot). "
                      "Run the same command again to keep waiting.")
                return
            time.sleep(poll)
            continue
        if fresh:
            for rid in fresh:
                try:
                    gh(["run", "rerun", rid, "--repo", repo, "--failed"])
                except RuntimeError:  # already re-running (an earlier call asked for it): just wait
                    pass
                rerun_done.add(rid)
            if time.monotonic() - start + poll >= max_wait:
                print(f"CI RERUN {sha}: {j['job']} ({j['reason']}); failed jobs re-run once. "
                      "Run the same command again to wait for them.")
                return
            time.sleep(poll)
            continue
        print(f"CI LOAD {sha}: {j['job']} ({j['reason']}); already re-run once, so not a defect of the PR. "
              "Re-run the failed jobs before merging.")
        return


# ---------------------------------------------------------------- fix-format

def sh(cmd: str, cwd: Path, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), shell=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def git(args: list[str], cwd: Path) -> str:
    out = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {out.stderr.strip()[:300]}")
    return out.stdout


def cmd_fix_format(repo_arg: str, pr: int) -> None:
    repo, kind, cfg = resolve(repo_arg)
    if kind not in ("api", "web"):
        raise RuntimeError(f"{repo} is not the api or web repo in .factory/config.json")
    clone = (gate.ROOT / cfg["repos"][kind].get("path", "")).resolve()
    if not (clone / ".git").exists():
        raise RuntimeError(f"no local clone at {clone}")
    info = json.loads(gh(["pr", "view", str(pr), "--repo", repo, "--json", "headRefName,headRefOid"]))
    branch = info["headRefName"]
    if branch in ("main", "master") or branch.startswith(("hotfix/", "spike/")):
        raise RuntimeError(f"refusing to push to {branch}")
    ci = cfg.get("ci", {})
    fix = ci.get("format_fix", {}).get(kind) or DEFAULT_FIX[kind]
    check = ci.get("format_check", {}).get(kind) or DEFAULT_CHECK[kind]
    wt = clone.parent / ".factory-worktrees" / f"fmt-{kind}-{pr}"
    budget = int(os.environ.get("FACTORY_FIX_TIMEOUT", "540"))
    started = time.monotonic()
    git(["fetch", "-q", "origin", branch], clone)
    if wt.exists():
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=str(clone), capture_output=True)
    git(["worktree", "add", "-q", "--detach", str(wt), f"origin/{branch}"], clone)
    try:
        for c in fix:
            left = budget - (time.monotonic() - started)
            p = sh(c, wt, max(int(left), 30))
            if p.returncode != 0 and "lint" not in c:  # a linter --fix exits 1 when unfixable issues remain
                tail = (p.stderr or p.stdout).strip().splitlines()[-5:]
                print(f"FIX-FORMAT FAILED: `{c}` exited {p.returncode}: " + " | ".join(tail)[:400])
                return
        changed = git(["status", "--porcelain"], wt).strip().splitlines()
        bad = []
        for c in check:
            p = sh(c, wt, max(int(budget - (time.monotonic() - started)), 30))
            if p.returncode != 0:
                bad += [l for l in (p.stdout + p.stderr).strip().splitlines() if l.strip()][-6:]
        if bad:
            print("FIX-FORMAT: still failing after the fixer; nothing pushed. Treat it as a real failure:")
            for l in bad[:6]:
                print(f"  {l.strip()[:200]}")
            return
        if not changed:
            print("FIX-FORMAT: nothing to change (the formatter finds no issue locally); treat the CI failure as real.")
            return
        git(["add", "-A"], wt)
        git(["commit", "-q", "-m", "style: auto-format (factory)"], wt)
        poll = int(os.environ.get("FACTORY_CI_POLL", "60"))
        while not slot_free() and time.monotonic() - started + poll < budget:  # the push starts a CI run
            time.sleep(poll)
        try:
            git(["push", "-q", "origin", f"HEAD:refs/heads/{branch}"], wt)
        except Exception:
            release()
            raise
        sha = git(["rev-parse", "--short", "HEAD"], wt).strip()
        print(f"FIX-FORMAT: pushed {sha} to {branch} ({len(changed)} file(s)). CI runs again: "
              f"`gate ci wait {repo} {pr}`.")
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=str(clone), capture_output=True)


# ---------------------------------------------------------------- entry point

def cmd(args: list[str]) -> None:
    args = [a for a in args if a.strip()]
    sub = args[0].lower() if args else ""
    pos = [a for a in args[1:] if not a.startswith("--")]
    try:
        if sub == "sweep":
            cmd_sweep("--dry-run" in args)
            return
        if sub == "slot":
            mw = args[args.index("--max-wait") + 1] if "--max-wait" in args and args.index("--max-wait") + 1 < len(args) else None
            cmd_slot(parse_duration(mw, 540))
            return
        if sub not in ("wait", "fix-format") or len(pos) < 2 or not pos[1].lstrip("#").isdigit():
            print(__doc__)
            sys.exit(2)
        repo, pr = pos[0], int(pos[1].lstrip("#"))
        if sub == "wait":
            mw = args[args.index("--max-wait") + 1] if "--max-wait" in args and args.index("--max-wait") + 1 < len(args) else None
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            try:
                with redirect_stdout(buf):
                    cmd_wait(repo, pr, parse_duration(mw, 540))
            finally:
                out = buf.getvalue()
                sys.stdout.write(out)
                m = re.match(r"CI (PASSED|REAL|FORMAT|LOAD) (\w+)", out)
                if m:  # the verdicts that settle a commit, for the factory's health numbers
                    import health
                    full = resolve(repo)[0] if "/" not in repo else repo
                    health.record("ci", repo=full, pr=pr, sha=m.group(2), verdict=m.group(1))
        else:
            cmd_fix_format(repo, pr)
    except (RuntimeError, ValueError, KeyError, OSError, subprocess.TimeoutExpired) as e:
        label = {"wait": "CI UNAVAILABLE", "slot": "CI SLOT UNKNOWN", "sweep": "SWEEP UNAVAILABLE"}.get(sub, "FIX-FORMAT FAILED")
        print(f"{label}: {e}")


if __name__ == "__main__":
    cmd(sys.argv[1:])
