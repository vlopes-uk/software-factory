#!/usr/bin/env python3
"""Deterministic phase gates for the factory plugin.

State lives in <repo>/.factory/state.json. Approval records a SHA-256 of each
phase's artifacts; any later edit to an approved artifact ("changed") or a
re-approval upstream ("stale") blocks every downstream phase until a human
re-approves.

Two kinds of scope:
  main     the product baseline, docs/factory/0N-*
  CR-NNN   a change request (new feature), docs/factory/changes/CR-NNN-<slug>/0N-*
           Each CR phase depends on its own upstream phases AND on the same
           main phase being approved. Gating a CR never blocks main or other CRs.
           A merged CR's docs are folded into main and main is re-baselined.
  EXP-NNN  an exploration, docs/factory/explorations/EXP-NNN-<slug>/: is an idea possible,
           and how? Approach + PoC approvals, then promoted into a CR or rejected.
           Explorations never block, and are never blocked by, main or CRs.

Usage:
  gate.py init
  gate.py config                          print .factory/config.json + stack profile path
  gate.py status [--brief]
  gate.py check <phase> [--scope X] [--soft]
                                          X = CR-NNN or anything else (= main)
                                          exit 0 = may start, 3 = blocked (--soft: always 0)
  gate.py change new <title words...>     create a change request
  gate.py change list
  gate.py approve <phase>                 human-only (the hook blocks the model)
  gate.py approve CR-NNN <phase>          human-only
  gate.py approve merge CR-NNN            human-only: accept CR docs merged into main
  gate.py approve EXP-NNN <approach|poc>  human-only: approve an exploration step
  gate.py explore new <idea words...>     start an exploration (discuss -> PoC -> promote/reject)
  gate.py explore list|show EXP-NNN|check <approach|poc> EXP-NNN|promote EXP-NNN
  gate.py explore reject EXP-NNN <why>    human-only (via the /factory:explore injection)
  gate.py autonomy [show | manual | assisted | autonomous | set <key> <value> | pause | resume]
                                          the mode = who gives the go-ahead (human-only, except show/pause)
  gate.py spec <api#N | web#N>            spec pack: only the spec excerpts that task references
  gate.py tasks list|next|story S-NN|plan <target> [x]
                                          task readiness for /factory:build (see tasks.py)
  gate.py merge <repo> <pr> | protect <repo>
                                          what happens to a ready PR, by mode (see merge.py)
  gate.py merge-review record <repo> <pr> approve|hold <sha> <reason>
  gate.py rebase <repo> <pr>              rebase a conflicting PR; mechanical files by rule
  gate.py notify setup <token> | test | status | alert <kind> … | event <type> …
                                          Telegram alerts and the silent progress channel (see notify.py)
  gate.py run begin | end [summary]       the run lock (one /factory:build run per product)
  gate.py watch [add | install | check | --once]
                                          the watcher: control loop between runs (see watch.py)
  gate.py context <po|architect|design|plan|qa|devops> [input]
                                          a role skill's context: gate, config and the instructions that apply
  gate.py concerns <phase> [--scope CR-NNN] [--alert] | concerns EXP-NNN [--alert]
                                          a document's "Concerns for the approver" (--alert: the phone hand-off)
  gate.py screens serve <worktree> <port> | stop <port> | dir <web|web-qa> <n>
                                          the FE visual check's dev server and screenshot folder (see screens.py)
  gate.py bug lock <task> <worktree> <test file…> | check <repo> <pr> | locks | unlock <task> (human-only)
                                          lock a bug fix's regression test once it fails (see testlock.py)
  gate.py lessons record <repo> <pr> <key> <lesson…> | keys <repo> | list | pr [<repo>]
                                          mistakes QA finds twice become CLAUDE.md lines (see lessons.py)
  gate.py health [--export]               factory health numbers: lead times, first-pass CI, fix rounds, … (health.py)
  gate.py prompt dev <task> [--mode fix|rebase|backport] | qa <pr> | merge-review <pr>
                                          the exact Agent prompt for a dispatch (see prompts.py)
  gate.py labels ensure [cr:CR-NNN <title>]
                                          create the factory's labels in all three repos
  gate.py setup [check | limits | phone <token> | phone test | watcher]
                                          human-only: this machine's one-off setup (/factory:setup)
  gate.py decide list | ok [id|ref] | hold [id|ref] [why]
                                          your go-aheads (ok/hold are human-only; see decide.py)
  gate.py limits setup | show | check [--task <ref>] | statusline | pause <why> | resume
                                          Claude usage limits: read live, pause before them (see limits.py)
  gate.py ci wait <repo> <pr> | fix-format <repo> <pr> | slot | sweep [--dry-run]
                                          wait for a PR's CI and classify failures; fix formatting; CI slots;
                                          cancel out-of-date PR runs (see ci.py)
  gate.py time start|stop <task> <dev|qa|fix> | human <task> <hours> | report [scope] | calibration | export
                                          estimates vs agent time, forecast, learning (see timelog.py)
  gate.py review <phase> [--scope CR-NNN] diff of upstream docs since this phase was approved
                                          (from approval snapshots; git history as fallback)
"""
from __future__ import annotations

import datetime as _dt
import difflib
import shutil
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

try:  # Windows consoles default to a legacy code page; diffs may contain any character
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PHASES: dict[str, dict] = {
    "requirements": {"role": "Product Owner (/factory:po)", "deps": [],
                     "dir": "01-requirements", "primary": "PRD.md", "cr_primary": "REQUIREMENTS.md"},
    "architecture": {"role": "Architect (/factory:architect)", "deps": ["requirements"],
                     "dir": "02-architecture", "primary": "ARCHITECTURE.md", "cr_primary": "ARCHITECTURE.md"},
    "design": {"role": "UI Designer (/factory:design)", "deps": ["requirements"],
               "dir": "03-design", "primary": "UI-SPEC.md", "cr_primary": "UI-SPEC.md"},
    "planning": {"role": "Architect, planning mode (/factory:plan)", "deps": ["architecture", "design"],
                 "dir": "04-plan", "primary": "PLAN.md", "cr_primary": "PLAN.md"},
    "test-plan": {"role": "QA (/factory:qa plan)", "deps": ["planning"],
                  "dir": "05-qa", "primary": "TEST-PLAN.md", "cr_primary": "TEST-PLAN.md"},
    # build is never approved as a whole: each PR is gated by a human merge.
    "build": {"role": "BE/FE Developers (/factory:build), QA review (/factory:qa review)",
              "deps": ["planning", "test-plan"], "dir": None, "primary": None, "cr_primary": None},
}
ORDER = list(PHASES)
DOC_PHASES = [p for p in ORDER if PHASES[p]["dir"]]
EXIT_BLOCKED = 3
CR_RE = re.compile(r"^CR-\d{3,}$")
EXP_RE = re.compile(r"^EXP-\d{3,}$")
EXP_PHASES: dict[str, dict] = {
    "approach": {"role": "Explorer (/factory:explore EXP-NNN)", "deps": [],
                 "files": ["FINDINGS.md"], "primary": "FINDINGS.md"},
    "poc": {"role": "Explorer + BE/FE devs in spike mode (/factory:explore EXP-NNN poc)", "deps": ["approach"],
            "files": ["POC-BRIEF.md", "POC-REPORT.md"], "primary": "POC-REPORT.md"},
}
EXP_ORDER = list(EXP_PHASES)
CONTRACT = "openapi.yaml"
MAIN = None  # scope value for the baseline
REVIEW_LINES = 400  # max diff lines printed per upstream phase


def repo_root() -> Path:
    # Hooks and skills run with CLAUDE_PROJECT_DIR set to the product repo, even when
    # an agent has cd'ed into a sibling code repo.
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and (Path(env) / ".factory").exists():
        return Path(env)
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout.strip()
        if out:
            return Path(out)
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass
    return Path(env or os.getcwd())


ROOT = repo_root()
STATE = ROOT / ".factory" / "state.json"
CONFIG = ROOT / ".factory" / "config.json"
DOCS = ROOT / "docs" / "factory"
CHANGES = DOCS / "changes"
EXPLORATIONS = DOCS / "explorations"
SNAP = ROOT / ".factory" / "snapshots"
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
# ---------------------------------------------------------------- autonomy (build phase only)
# The mode is the go-ahead. manual: you start each step. assisted: the factory runs the steps and asks for your
# OK before it starts a task and before it merges. autonomous: it gives its own OK (merging only what passes the
# merge rules and the independent merge review). Phase approvals, prod deploys, merges of sensitive paths and
# lifting a pause are always yours, in every mode; they are not settings.
MODES = ("manual", "assisted", "autonomous")
AUTONOMY_KEYS = {
    # key: (type, min, max, description)
    "auto_qa": (bool, None, None, "run the QA reviewer automatically on every PR a developer opens"),
    "max_fix_rounds": (int, 0, 3, "automatic developer-fix -> QA re-check rounds when QA or CI finds problems"),
    "max_tasks_per_run": (int, 1, 10, "cap on tasks one /factory:build run may start (autonomous: continue)"),
    "max_parallel": (int, 1, 5, "developers running at the same time"),
    "pause_at_5h_pct": (int, 50, 100, "start no new work once the 5-hour Claude usage window is this % used"),
    "weekly_reserve_pct": (int, 0, 50, "% of the weekly Claude usage limit always kept for you"),
    "watcher": (bool, None, None, "the always-on watcher offers ready tasks (assisted: asks your OK) or starts "
                                  "them (autonomous); off: it only watches and alerts"),
    "merge": (bool, None, None, "autonomous only: merge PRs that pass the merge rules; off = autonomous, but "
                                "every merge asks your OK"),
    "merge_relaxed": (bool, None, None, "size counts production code only, and large PRs or reviewable sensitive "
                                        "files (dependencies, Program.cs, additive migrations…) may merge after a "
                                        "stricter merge review; off = every sensitive path and >max_lines is yours"),
    "max_ci_runs": (int, 1, 6, "CI runs (both repos) the factory lets run or queue at once; drops to 1 for an hour "
                               "after a load failure"),
}
BUDGET_DEFAULTS = {"pause_at_5h_pct": 90, "weekly_reserve_pct": 10, "merge_relaxed": True, "max_ci_runs": 2}
AUTONOMY_PRESETS = {
    "manual":     {"auto_qa": False, "max_fix_rounds": 0, "max_tasks_per_run": 1, "max_parallel": 1,
                   "watcher": False, "merge": False},
    "assisted":   {"auto_qa": True, "max_fix_rounds": 1, "max_tasks_per_run": 3, "max_parallel": 3,
                   "watcher": True, "merge": False},
    "autonomous": {"auto_qa": True, "max_fix_rounds": 2, "max_tasks_per_run": 5, "max_parallel": 3,
                   "watcher": True, "merge": True},
}
for _p in AUTONOMY_PRESETS.values():
    _p.update(BUDGET_DEFAULTS)
# Older config.json files: read once as the nearest mode, with a warning to pick one.
OLD_PRESETS = {"autopilot": ("autonomous", {"watcher": False}), "suggest": ("assisted", {}),
               "autonomy-suggest": ("assisted", {}), "suggest-only": ("assisted", {}), "autonomy": ("autonomous", {})}
OLD_KEYS = ("confirm_dispatch", "auto_continue", "auto_merge")
NEVER_AUTONOMOUS = {"auto_approve", "planning", "requirements", "architecture",
                    "design", "test_plan", "test-plan", "approve", "deploy_prod", "prod"}
DEFAULT_AUTONOMY = {"preset": "assisted"}


def derive(eff: dict) -> dict:
    """The behaviour the mode implies (not settable): who gives the OK, and what the watcher does."""
    ask = eff["preset"] != "autonomous"
    eff["ask"] = ask                                    # assisted/manual: your OK; autonomous: the factory's
    eff["confirm_dispatch"] = ask                       # a /factory:build next|story typed in a session asks "go?"
    eff["auto_continue"] = not ask                      # autonomous: the run goes on to the next ready task
    eff["watch_action"] = ("off" if eff["preset"] == "manual" or not eff["watcher"]
                           else "suggest" if ask else "start")
    eff["merge"] = bool(eff["merge"]) and not ask      # merging by itself exists only in autonomous
    return eff


def effective_autonomy(cfg: dict) -> tuple[dict, list[str]]:
    """Return (settings, warnings) from cfg['autonomy']: mode defaults + validated overrides + derived values."""
    raw = dict(cfg.get("autonomy") or DEFAULT_AUTONOMY)
    warnings: list[str] = []
    preset = str(raw.get("preset", DEFAULT_AUTONOMY["preset"])).lower()
    extra: dict = {}
    if preset in OLD_PRESETS:
        new, extra = OLD_PRESETS[preset]
        warnings.append(f"preset '{preset}' no longer exists; read as '{new}'"
                        + (" with the watcher off" if extra.get("watcher") is False else "")
                        + f". Pick a mode: /factory:autonomy {new}")
        preset = new
    if preset not in AUTONOMY_PRESETS:
        warnings.append(f"unknown mode '{preset}', using 'assisted'")
        preset = "assisted"
    eff = dict(AUTONOMY_PRESETS[preset], preset=preset)
    eff.update(extra)
    for k, v in raw.items():
        if k == "preset":
            continue
        if k in NEVER_AUTONOMOUS or k.replace("-", "_") in NEVER_AUTONOMOUS:
            warnings.append(f"'{k}' ignored: planning approvals and prod deploys always need you")
            continue
        if k in OLD_KEYS:
            if k == "auto_merge" and preset == "autonomous" and v in ("off", "shadow"):
                eff["merge"] = False
                warnings.append(f"'auto_merge: {v}' read as 'merge off' (shadow mode no longer exists)")
            else:
                warnings.append(f"'{k}' no longer exists: the mode decides it (ignored)")
            continue
        if k == "watcher" and isinstance(v, str):  # older values: off | suggest | start
            v = v != "off"
        if k not in AUTONOMY_KEYS:
            warnings.append(f"unknown autonomy key '{k}' ignored")
            continue
        typ, lo, hi, _ = AUTONOMY_KEYS[k]
        if typ is bool:
            if not isinstance(v, bool):
                warnings.append(f"'{k}' must be true/false; kept {eff[k]}")
                continue
        else:
            if isinstance(v, bool) or not isinstance(v, int):
                warnings.append(f"'{k}' must be a number; kept {eff[k]}")
                continue
            if v < lo or v > hi:
                warnings.append(f"'{k}'={v} clamped to {min(max(v, lo), hi)} (allowed {lo}-{hi})")
                v = min(max(v, lo), hi)
        eff[k] = v
    return derive(eff), warnings


def autonomy_summary(eff: dict) -> str:
    p = eff["preset"]
    if p == "manual":
        bits = ["you start every step: build, then `/factory:qa pr`, fixes and the merge on GitHub"]
        if eff["auto_qa"]:
            bits = ["you start every task; QA runs automatically on its PR; you merge on GitHub"]
    else:
        bits = [f"{'QA runs automatically, ' + str(eff['max_fix_rounds']) + ' auto-fix round(s)' if eff['auto_qa'] else 'no auto QA'}"]
        if p == "assisted":
            bits.append("asks for your OK before starting a task and before merging (phone OK/Hold or /factory:ok)")
        else:
            bits.append(f"starts ready tasks and goes on to the next (max {eff['max_tasks_per_run']} per run)")
            bits.append(("merges PRs that pass the merge rules and the merge review"
                         + (" (relaxed: large or reviewable-sensitive PRs after a stricter review)"
                            if eff.get("merge_relaxed", True) else " (strict rules)")) if eff["merge"]
                        else "asks for your OK before every merge (merge off)")
        bits.append(f"max {eff['max_parallel']} in parallel, at most {eff.get('max_ci_runs', 2)} CI run(s) at once")
    bits.append({"off": "the watcher only watches and alerts", "suggest": "the watcher offers ready tasks for your OK",
                 "start": "the watcher starts runs by itself"}[eff["watch_action"]])
    bits.append(f"pauses at {eff['pause_at_5h_pct']}% of the 5-hour window and keeps {eff['weekly_reserve_pct']}% of the week for you")
    return f"{p}: " + "; ".join(bits) + ". Phase approvals, prod releases and merges of the always-yours paths (CI/infra, auth, contract, destructive migrations…) always need you."


def parse_value(key: str, text: str):
    typ, choices = AUTONOMY_KEYS[key][0], AUTONOMY_KEYS[key][1]
    if typ is str:
        low = text.strip().lower()
        if low not in choices:
            raise ValueError(f"{key} expects one of {'/'.join(choices)}")
        return low
    if typ is bool:
        low = text.strip().lower()
        if low in ("true", "on", "yes", "1"):
            return True
        if low in ("false", "off", "no", "0"):
            return False
        raise ValueError(f"{key} expects true/false")
    return int(text)


def cmd_autonomy(args: list[str]) -> None:
    if not CONFIG.exists():
        print("AUTONOMY: no .factory/config.json; run /factory:init first.")
        return
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    sub = args[0].lower() if args else "show"
    if sub in ("pause", "resume"):  # the human's pause: separate from usage-limits pauses (see limits.py)
        import limits
        import notify
        if sub == "pause":
            reason = " ".join(args[1:])[:200] or "paused by you"
            limits.user_pause(reason)
            notify.emit("paused", f"⏸ factory paused: {reason}", milestone=True)
            print(f"AUTONOMY PAUSED: {reason}. The watcher starts no runs until you run /factory:autonomy resume "
                  "(or tap Continue on Telegram).")
        else:
            lifted = limits.resume_all()
            notify.emit("resumed", "▶ factory resumed", milestone=True)
            print("AUTONOMY RESUMED: " + (f"lifted {' and '.join(lifted)}." if lifted else "nothing was paused.")
                  + " The usage limits are still checked live before each task.")
        return
    if sub in MODES or sub in OLD_PRESETS:  # `/factory:autonomy autonomous` = `preset autonomous`
        args = ["preset", sub] + args[1:]
        sub = "preset"
    if sub == "preset":
        name = (args[1] if len(args) > 1 else "").lower()
        if name in OLD_PRESETS:
            print(f"AUTONOMY: '{name}' no longer exists. The modes are {', '.join(MODES)}"
                  f" (closest: {OLD_PRESETS[name][0]}" + (" + `set watcher off`" if OLD_PRESETS[name][1] else "") + ").")
            return
        if name not in AUTONOMY_PRESETS:
            print(f"AUTONOMY: unknown mode '{name}'. Choose: {', '.join(MODES)}")
            return
        cfg["autonomy"] = {"preset": name}  # a mode resets individual overrides
        CONFIG.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        print(f"AUTONOMY SET: mode '{name}' (individual overrides cleared).")
        if name == "autonomous":
            print("NOTE: autonomous merges PRs that pass the merge rules and the independent merge review; merges "
                  "of sensitive paths still come to you. `/factory:autonomy set merge off` keeps every merge yours.")
    elif sub == "set":
        if len(args) < 3 or args[1] not in AUTONOMY_KEYS:
            if len(args) > 1 and (args[1] in NEVER_AUTONOMOUS or args[1].replace("-", "_") in NEVER_AUTONOMOUS):
                print(f"AUTONOMY: '{args[1]}' can't be automated: planning approvals and prod "
                      "deploys always need you.")
                return
            print("AUTONOMY: usage: set <key> <value>. Keys: " + ", ".join(AUTONOMY_KEYS))
            return
        try:
            value = parse_value(args[1], args[2])
        except ValueError as e:
            print(f"AUTONOMY: {e}")
            return
        typ, lo, hi, _ = AUTONOMY_KEYS[args[1]]
        if typ is int and not lo <= value <= hi:
            print(f"AUTONOMY: {args[1]} must be between {lo} and {hi}; nothing changed.")
            return
        cfg.setdefault("autonomy", dict(DEFAULT_AUTONOMY))[args[1]] = value
        CONFIG.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        print(f"AUTONOMY SET: {args[1]} = {json.dumps(value)}")
    elif sub != "show":
        print("AUTONOMY: usage: show | manual | assisted | autonomous | set <key> <value> | pause [reason] | resume")
        return
    eff, warnings = effective_autonomy(json.loads(CONFIG.read_text(encoding="utf-8")))
    print("AUTONOMY " + autonomy_summary(eff))
    if sub in ("preset", "set") and eff["watch_action"] != "off":  # offering/starting work needs the watcher
        try:
            import watch
            print(watch.ensure_running())
        except Exception as e:
            print(f"WATCHER: couldn't check or start it ({e}); start it with `gate watch`.")
    if "--brief" in args:  # for skills: one line of values, no descriptions
        print("  " + " ".join(f"{k}={json.dumps(eff[k])}" for k in (*AUTONOMY_KEYS, "ask", "confirm_dispatch",
                                                                       "auto_continue", "watch_action")))
        for w in warnings:
            print(f"  WARNING: {w}")
        return
    for k, (typ, lo, hi, desc) in AUTONOMY_KEYS.items():
        rng = "true/false" if typ is bool else "/".join(lo) if typ is str else f"{lo}-{hi}"
        print(f"  {k:18} = {json.dumps(eff[k]):6} ({rng})  {desc}")
    for w in warnings:
        print(f"  WARNING: {w}")


DEFAULT_CONFIG = {
    "stack": "dotnet-react-azure",
    "autonomy": dict(DEFAULT_AUTONOMY),
    "repos": {
        "product": {"github": "OWNER/PRODUCT-product", "path": "."},
        "api": {"github": "OWNER/PRODUCT-api", "path": "../PRODUCT-api", "label": "be"},
        "web": {"github": "OWNER/PRODUCT-web", "path": "../PRODUCT-web", "label": "fe"},
    },
}


# ---------------------------------------------------------------- basics

def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def load() -> dict:
    if not STATE.exists():
        return {}
    return json.loads(STATE.read_text(encoding="utf-8"))


def save(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def label(scope) -> str:
    return scope or "main"


def norm_scope(raw: str | None):
    if raw and CR_RE.match(raw.strip().upper()):
        return raw.strip().upper()
    return MAIN


def require_init(state: dict) -> None:
    if not state:
        print("GATE: factory not initialised in this repo. Run /factory:init first.")
        sys.exit(EXIT_BLOCKED)


def cr(state: dict, scope: str) -> dict:
    c = state.get("changes", {}).get(scope)
    if c is None:
        print(f"GATE: unknown change request {scope}. Create one with /factory:change new <title>.")
        sys.exit(EXIT_BLOCKED)
    return c


# ---------------------------------------------------------------- scope-aware paths

def phase_dir(phase: str, scope, state: dict) -> Path:
    d = PHASES[phase]["dir"]
    if scope is MAIN:
        return DOCS / d
    return CHANGES / cr(state, scope)["folder"] / d


def primary(phase: str, scope, state: dict) -> Path:
    key = "primary" if scope is MAIN else "cr_primary"
    return phase_dir(phase, scope, state) / PHASES[phase][key]


def records(state: dict, scope) -> dict:
    if scope is MAIN:
        return state.setdefault("phases", {})
    return cr(state, scope).setdefault("phases", {})


def artifact_files(phase: str, scope, state: dict) -> list[Path]:
    d = phase_dir(phase, scope, state)
    if not d.is_dir():
        return []
    return sorted(f for f in d.rglob("*") if f.is_file() and f.name != ".gitkeep")


def digest(phase: str, scope, state: dict) -> str:
    h = hashlib.sha256()
    for f in artifact_files(phase, scope, state):
        h.update(rel(f).encode() + b"\0")
        h.update(f.read_bytes() + b"\0")
    return h.hexdigest()


def deps_of(phase: str, scope) -> list[tuple]:
    """(phase, scope) pairs this phase depends on."""
    deps = [(d, scope) for d in PHASES[phase]["deps"]]
    if scope is not MAIN and phase != "build":
        deps.append((phase, MAIN))  # a CR builds on the approved baseline
    return deps


# ---------------------------------------------------------------- status engine

def status_of(phase: str, scope, state: dict, memo: dict | None = None) -> str:
    """not-started | draft | approved | changed | stale | ready | blocked | merged"""
    memo = {} if memo is None else memo
    key = (phase, scope)
    if key in memo:
        return memo[key]
    if scope is not MAIN and cr(state, scope).get("status") == "merged":
        result = status_of(phase, MAIN, state, memo) if phase == "build" else "merged"
        memo[key] = result
        return result
    deps = deps_of(phase, scope)
    deps_ok = all(status_of(p, s, state, memo) == "approved" for p, s in deps)
    if PHASES[phase]["dir"] is None:  # build
        result = "ready" if deps_ok else "blocked"
    else:
        rec = records(state, scope).get(phase)
        if rec is None:
            result = "draft" if primary(phase, scope, state).exists() else "not-started"
        elif rec.get("sha256") != digest(phase, scope, state):
            result = "changed"
        elif not deps_ok:
            result = "stale"
        else:
            mine = rec["approved_at"]
            newer = any(records(state, s)[p]["approved_at"] > mine for p, s in deps)
            result = "stale" if newer else "approved"
    memo[key] = result
    return result


def blockers(phase: str, scope, state: dict) -> list[str]:
    memo: dict = {}
    out = []
    for p, s in deps_of(phase, scope):
        st = status_of(p, s, state, memo)
        if st != "approved":
            out.append(f"{label(s)} {p} is '{st}' (owner: {PHASES[p]['role']})")
    return out


def mergeable_crs(state: dict) -> list[str]:
    """Open CRs that `/factory:change merge` may currently fold into main: the same
    preconditions as cmd_merge. While one exists, main docs being 'changed' or downstream
    'stale' is the merge in progress, not an unapproved edit."""
    main_recs = records(state, MAIN)
    for p in DOC_PHASES:
        rec = main_recs.get(p)
        if rec is None or any(main_recs.get(d, {}).get("approved_at", "") > rec["approved_at"]
                              for d in PHASES[p]["deps"]):
            return []
    out = []
    for cid, c in state.get("changes", {}).items():
        if c.get("status") != "open":
            continue
        memo: dict = {(p, MAIN): "approved" for p in DOC_PHASES}
        if all(status_of(p, cid, state, memo) == "approved" for p in DOC_PHASES):
            out.append(cid)
    return out


def path_scope_phase(path: str, state: dict | None = None):
    """Map a file path to (phase, scope) of the artifact folder containing it, or None.
    scope may be an unknown 'CR-NNN?' string when the folder isn't registered."""
    try:
        r = Path(path).resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        r = Path(path).as_posix()
    state = load() if state is None else state
    for phase in DOC_PHASES:
        d = f"docs/factory/{PHASES[phase]['dir']}"
        if r == d or r.startswith(d + "/"):
            return phase, MAIN
    m = re.match(r"docs/factory/changes/([^/]+)/([^/]+)", r)
    if m:
        folder, sub = m.groups()
        cid = next((k for k, v in state.get("changes", {}).items() if v["folder"] == folder), None)
        for phase in DOC_PHASES:
            if PHASES[phase]["dir"] == sub:
                return phase, (cid or f"unregistered:{folder}")
    return None


# kept for backwards compatibility with the hook
def phase_for_path(path: str):
    hit = path_scope_phase(path)
    return hit[0] if hit else None


# ---------------------------------------------------------------- explorations (EXP-NNN)
# An exploration answers "is this possible, and how?" before any change request exists:
#   discuss  -> FINDINGS.md with a chosen approach      (human: approve EXP-NNN approach)
#   PoC      -> spike/EXP-NNN-* branches, POC-BRIEF.md + POC-REPORT.md
#                                                       (human: approve EXP-NNN poc)
#   decide   -> promote into a CR (both approvals needed) or reject (human only)
# Explorations never block, and are never blocked by, main or change requests.

def norm_exp(raw):
    if raw and EXP_RE.match(raw.strip().upper()):
        return raw.strip().upper()
    return None


def exp(state: dict, eid: str) -> dict:
    e = state.get("explorations", {}).get(eid)
    if e is None:
        print(f"GATE: unknown exploration {eid}. Create one with /factory:explore new <idea>.")
        sys.exit(EXIT_BLOCKED)
    return e


def exp_dir(eid: str, state: dict) -> Path:
    return EXPLORATIONS / exp(state, eid)["folder"]


def exp_files(phase: str, eid: str, state: dict) -> list[Path]:
    d = exp_dir(eid, state)
    return [d / n for n in EXP_PHASES[phase]["files"] if (d / n).is_file()]


def exp_digest(phase: str, eid: str, state: dict) -> str:
    h = hashlib.sha256()
    for f in exp_files(phase, eid, state):
        h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def exp_status(phase: str, eid: str, state: dict) -> str:
    """not-started | draft | approved | changed | stale"""
    e = exp(state, eid)
    rec = e.get("phases", {}).get(phase)
    if rec is None:
        return "draft" if (exp_dir(eid, state) / EXP_PHASES[phase]["primary"]).is_file() else "not-started"
    if rec.get("sha256") != exp_digest(phase, eid, state):
        return "changed"
    for d in EXP_PHASES[phase]["deps"]:
        drec = e.get("phases", {}).get(d)
        if exp_status(d, eid, state) != "approved" or drec["approved_at"] > rec["approved_at"]:
            return "stale"
    return "approved"


def exp_blockers(phase: str, eid: str, state: dict) -> list[str]:
    e = exp(state, eid)
    if e["status"] != "open":
        return [f"{eid} is {e['status']}; its documents are frozen"]
    return [f"{eid} {d} is '{exp_status(d, eid, state)}' (the human approves it with /factory:approve {eid} {d})"
            for d in EXP_PHASES[phase]["deps"] if exp_status(d, eid, state) != "approved"]


CHOSEN_RE = re.compile(r"^\W*Chosen approach\W*:\**[ \t]*(.*)$", re.I | re.M)


def chosen_approach(eid: str, state: dict):
    f = exp_dir(eid, state) / "FINDINGS.md"
    if not f.is_file():
        return None
    m = CHOSEN_RE.search(f.read_text(encoding="utf-8", errors="replace"))
    if not m:
        return None
    v = m.group(1).strip().strip("*").strip()
    if not v or v.startswith("<") or v.upper() in ("TBD", "-", "NONE", "N/A"):
        return None
    return v


def path_exploration(path: str, state: dict | None = None):
    """Map a path to (exploration id, file inside its folder), or None.
    The id is 'unregistered:<folder>' when the folder isn't a registered exploration."""
    try:
        r = Path(path).resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        r = Path(path).as_posix()
    m = re.match(r"docs/factory/explorations/([^/]+)(?:/(.*))?$", r)
    if not m:
        return None
    state = load() if state is None else state
    folder, rest = m.group(1), (m.group(2) or "")
    eid = next((k for k, v in state.get("explorations", {}).items() if v["folder"] == folder), None)
    return (eid or f"unregistered:{folder}"), rest


def exploration_write_blocker(path: str, state: dict):
    """Reason a write to `path` must be refused, or None. Used by the hook."""
    hit = path_exploration(path, state)
    if not hit:
        return None
    eid, rest = hit
    if eid.startswith("unregistered:"):
        return (f"{eid.split(':', 1)[1]} is not a registered exploration. "
                "Create explorations with /factory:explore new <idea>.")
    e = state["explorations"][eid]
    if e["status"] != "open":
        return f"{eid} is {e['status']}; its documents are frozen."
    if rest == "DECISION.md":
        return "DECISION.md is written only by gate.py when an exploration is promoted or rejected."
    for phase, spec in EXP_PHASES.items():
        if rest in spec["files"]:
            bl = exp_blockers(phase, eid, state)
            if bl:
                return f"cannot write {eid} {phase} artifacts yet: " + "; ".join(bl)
    return None


def exp_next(eid: str, state: dict) -> str:
    e = exp(state, eid)
    if e["status"] != "open":
        return ""
    a, p = exp_status("approach", eid, state), exp_status("poc", eid, state)
    if a in ("not-started", "draft"):
        return (f"{eid}: discuss with /factory:explore {eid}, record the chosen approach in FINDINGS.md, "
                f"then /factory:approve {eid} approach")
    if a == "changed":
        return f"{eid}: FINDINGS.md was edited after approval: review it, then /factory:approve {eid} approach"
    if p in ("not-started", "draft"):
        return (f"{eid}: build the PoC with /factory:explore {eid} poc, try the demo, then "
                f"/factory:approve {eid} poc (or /factory:explore {eid} reject <why>)")
    if p in ("changed", "stale"):
        return f"{eid}: the PoC docs are {p}: review POC-REPORT.md, then /factory:approve {eid} poc"
    return (f"{eid}: approach and PoC approved: /factory:explore {eid} promote "
            f"(or /factory:explore {eid} reject <why>)")


def slugify(title: str, default: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-") or default


def write_decision(eid: str, state: dict, line: str) -> None:
    f = exp_dir(eid, state) / "DECISION.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    text = f.read_text(encoding="utf-8") if f.exists() else f"# {eid} decision\n\n"
    f.write_text(text + f"- {line}\n", encoding="utf-8")


def explore_list(state: dict) -> None:
    exps = state.get("explorations", {})
    if not exps:
        print("No explorations yet. Start one: /factory:explore new <idea>")
    for eid, e in sorted(exps.items()):
        extra = {"promoted": f" -> {e.get('promoted_to', '')}",
                 "rejected": f": {e.get('rejected_reason', '')}"}.get(e["status"], "")
        cells = ", ".join(f"{p}={exp_status(p, eid, state)}" for p in EXP_ORDER)
        print(f"{eid}  [{e['status']}{extra}]  {e['title']}  ({cells})  "
              f"->  docs/factory/explorations/{e['folder']}/")


def explore_show(state: dict, eid: str) -> None:
    e = exp(state, eid)
    folder = f"docs/factory/explorations/{e['folder']}"
    print(f"EXPLORATION {eid} '{e['title']}' [{e['status']}]  {folder}/")
    for p in EXP_ORDER:
        rec = e.get("phases", {}).get(p, {})
        print(f"  {p.ljust(9)} {exp_status(p, eid, state).ljust(11)} approved at {rec.get('approved_at', '-')}")
    print(f"  chosen approach: {chosen_approach(eid, state) or '(not chosen yet)'}")
    if e["status"] == "rejected":
        print(f"REJECTED {e.get('rejected_at', '')}: {e.get('rejected_reason', '')}. Its documents are frozen.")
        return
    if e["status"] == "promoted":
        print(f"PROMOTED to {e.get('promoted_to')} on {e.get('promoted_at', '')}. Its documents are frozen; "
              f"continue with /factory:po {e.get('promoted_to')}.")
        return
    bl = exp_blockers("poc", eid, state)
    print("POC GATE OPEN: the PoC may be built (spike branches only)." if not bl
          else "POC GATE BLOCKED: " + "; ".join(bl))
    print(f"Write ONLY in: {folder}/ (FINDINGS.md now; POC-BRIEF.md and POC-REPORT.md once the approach "
          "is approved). Spike code goes only on spike/" + eid + "-* branches.")
    print("Next: " + exp_next(eid, state))


# ---------------------------------------------------------------- concerns for the approver

CONCERNS_HEAD = re.compile(r"^##\s+(?:\d+\.\s*)?Concerns for the approver\b", re.I)
CONCERN_ITEM = re.compile(r"^\s{0,3}(?:[-*]|\d+[.)])\s+(.+)$")
CONCERN_PLACEHOLDER = "<assumption or risk>"
# The documents a phase's concerns are read from (main and CR folders use the same names, except the PO's).
CONCERN_FILES = {"requirements": ["PRD.md", "REQUIREMENTS.md"], "architecture": ["ARCHITECTURE.md", "OPERATIONS.md"],
                 "design": ["UI-SPEC.md"], "planning": ["PLAN.md"], "test-plan": ["TEST-PLAN.md"]}


def concerns_in(path: Path) -> list[str] | None:
    """The items of a document's 'Concerns for the approver' section; None when it has no such section.
    'None.' and the template's placeholder line count as no items."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    found, items, fence = False, [], False
    for line in lines:
        if line.lstrip().startswith("```"):
            fence = not fence
        if fence:
            continue
        if CONCERNS_HEAD.match(line):
            found = True
            continue
        if found and line.startswith("#"):
            break
        if found:
            m = CONCERN_ITEM.match(line)
            if m and CONCERN_PLACEHOLDER not in m.group(1):
                items.append(m.group(1).strip())
            elif items and line.startswith("  ") and line.strip():  # wrapped continuation of the last item
                items[-1] += " " + line.strip()
    return items if found else None


def phase_concerns(phase: str, scope, state: dict) -> list[tuple[str, list[str] | None]]:
    """(document, concerns) for each of the phase's documents that exists."""
    d = phase_dir(phase, scope, state)
    return [(rel(d / n), concerns_in(d / n)) for n in CONCERN_FILES.get(phase, []) if (d / n).is_file()]


def print_concerns(docs: list[tuple[str, list[str] | None]], intro: str) -> int:
    """Print the concerns; returns how many there are."""
    total = sum(len(c or []) for _, c in docs)
    print(f"{intro}: {total} open concern(s)." if total else f"{intro}: no open concerns.")
    for name, items in docs:
        if items is None:
            print(f"  ({name} has no 'Concerns for the approver' section)")
        for i, c in enumerate(items or [], 1):
            print(f"  {i}. {c}" + (f"  [{Path(name).name}]" if len(docs) > 1 else ""))
    return total


def cmd_concerns(args: list[str]) -> None:
    state = load()
    require_init(state)
    alert = "--alert" in args
    words = [a for a in args if a != "--alert"]
    eid = next((norm_exp(w) for w in words if norm_exp(w)), None)
    if eid:
        f = exp_dir(eid, state) / "FINDINGS.md"
        docs = [(rel(f), concerns_in(f))] if f.is_file() else []
        what, approve_cmd = f"{eid} approach", f"/factory:approve {eid} approach"
    else:
        scope = MAIN
        if "--scope" in words:
            i = words.index("--scope")
            scope = norm_scope(words[i + 1] if i + 1 < len(words) else None)
            words = words[:i] + words[i + 2:]
        if len(words) != 1 or words[0] not in DOC_PHASES:
            print(f"Usage: gate.py concerns <{'|'.join(DOC_PHASES)}> [--scope CR-NNN] [--alert] | "
                  "concerns EXP-NNN [--alert]")
            sys.exit(2)
        if scope is not MAIN:
            cr(state, scope)
        docs = phase_concerns(words[0], scope, state)
        what = f"{label(scope)} {words[0]}" if scope is not MAIN else words[0]
        approve_cmd = f"/factory:approve {scope + ' ' if scope is not MAIN else ''}{words[0]}"
    if not docs:
        print(f"CONCERNS: no document for {what} yet.")
    items = [c for _, cs in docs for c in (cs or [])]
    print_concerns(docs, f"CONCERNS {what}")
    if alert:
        import notify
        text = f"{what} is ready for {approve_cmd}"
        if items:
            text += f"\nConcerns for you ({len(items)}):\n" + "\n".join(f"{i}. {c}" for i, c in enumerate(items, 1))
        print(notify.alert("approval", text))


def explore_new(state: dict, title: str) -> None:
    exps = state.setdefault("explorations", {})
    n = 1 + max([int(k.split("-")[1]) for k in exps] or [0])
    eid = f"EXP-{n:03d}"
    folder = f"{eid}-{slugify(title, 'idea')}"
    exps[eid] = {"title": title, "folder": folder, "status": "open", "created_at": now(), "phases": {}}
    save(state)
    (EXPLORATIONS / folder).mkdir(parents=True, exist_ok=True)
    print(f"CREATED {eid}: '{title}' at docs/factory/explorations/{folder}/")
    print(f"Next: /factory:explore {eid} (discuss the options; the Explorer writes FINDINGS.md)")
    print_explore_discuss_rules()


EXPLORE_GRILL_SCOPE = ("only what the idea leaves open: the outcome the user wants, who uses it, hard constraints "
                       "(budget, deadline, platforms, data) and what 'good enough' looks like. Skip what the input "
                       "already says. After FINDINGS.md is written, the decision is which approach.")


def print_explore_discuss_rules() -> None:
    print()
    print(instructions("grilling", grill_scope=EXPLORE_GRILL_SCOPE))
    print()
    print(instructions("self-grill"))


def explore_check(state: dict, phase: str, eid: str, soft: bool) -> None:
    bl = exp_blockers(phase, eid, state)
    if bl:
        print(f"GATE BLOCKED: {eid} '{phase}' cannot start yet.")
        for b in bl:
            print(f"  - {b}")
        print("STOP.")
        if not soft:
            sys.exit(EXIT_BLOCKED)
        return
    print(f"GATE OPEN: {eid} '{phase}' may proceed (current status: {exp_status(phase, eid, state)}).")


def explore_promote(state: dict, eid: str) -> None:
    e = exp(state, eid)
    if e["status"] != "open":
        print(f"GATE: {eid} is already {e['status']}.")
        sys.exit(EXIT_BLOCKED)
    problems = [f"{eid} {p} is '{exp_status(p, eid, state)}'" for p in EXP_ORDER
                if exp_status(p, eid, state) != "approved"]
    if problems:
        print(f"GATE: cannot promote {eid}; the human must approve both the approach and the PoC first:")
        for pr in problems:
            print(f"  - {pr}")
        sys.exit(EXIT_BLOCKED)
    cid, folder = new_change(state, e["title"])
    state["changes"][cid]["exploration"] = eid
    stamp = now()
    e.update(status="promoted", promoted_to=cid, promoted_at=stamp)
    write_decision(eid, state, f"Promoted to {cid} on {stamp}. Chosen approach: {chosen_approach(eid, state)}")
    save(state)
    make_dirs(CHANGES / folder)
    print(f"PROMOTED {eid} -> {cid}: '{e['title']}' at docs/factory/changes/{folder}/")
    print(f"The CR's roles read docs/factory/explorations/{e['folder']}/ (FINDINGS.md, POC-REPORT.md) first.")
    bl = blockers("requirements", cid, state)
    if bl:
        print("Note: this CR can start once the baseline is approved: " + "; ".join(bl))
    else:
        print(f"Next: /factory:po {cid}")


def explore_reject(state: dict, words: list[str]) -> None:
    eid = norm_exp(words[0]) if words else None
    reason = " ".join(words[1:]).strip()
    if not eid or not reason:
        print("Usage: /factory:explore reject EXP-NNN <why>  (the reason is kept on file)")
        sys.exit(2)
    e = exp(state, eid)
    if e["status"] != "open":
        print(f"GATE: {eid} is already {e['status']}.")
        sys.exit(EXIT_BLOCKED)
    stamp = now()
    e.update(status="rejected", rejected_at=stamp, rejected_reason=reason)
    write_decision(eid, state, f"Rejected on {stamp}: {reason}")
    save(state)
    print(f"REJECTED: {eid} '{e['title']}': {reason}")
    print(f"Its findings stay on file in docs/factory/explorations/{e['folder']}/ (DECISION.md records why).")


def cmd_exp_approve(phase: str, eid: str) -> None:
    state = load()
    require_init(state)
    e = exp(state, eid)
    if e["status"] != "open":
        print(f"GATE: {eid} is {e['status']}; its documents are frozen.")
        sys.exit(EXIT_BLOCKED)
    bl = exp_blockers(phase, eid, state)
    if bl:
        print(f"GATE: cannot approve {eid} '{phase}' yet:")
        for b in bl:
            print(f"  - {b}")
        sys.exit(EXIT_BLOCKED)
    d = exp_dir(eid, state)
    missing = [n for n in EXP_PHASES[phase]["files"] if not (d / n).is_file()]
    if missing:
        print(f"GATE: cannot approve {eid} '{phase}': missing " + ", ".join(missing)
              + f" in docs/factory/explorations/{e['folder']}/.")
        sys.exit(EXIT_BLOCKED)
    if phase == "approach" and not chosen_approach(eid, state):
        print(f"GATE: cannot approve {eid} 'approach': FINDINGS.md has no 'Chosen approach:' yet. "
              f"Pick one with the Explorer (/factory:explore {eid}) first.")
        sys.exit(EXIT_BLOCKED)
    files = exp_files(phase, eid, state)
    e.setdefault("phases", {})[phase] = {
        "approved_at": now(),
        "approved_by": os.environ.get("USER") or os.environ.get("USERNAME") or "unknown",
        "sha256": exp_digest(phase, eid, state),
        "files": [rel(f) for f in files],
    }
    save(state)
    print(f"APPROVED: {eid} '{phase}' ({len(files)} files hashed).")
    if phase == "approach":
        print(f"  Chosen approach: {chosen_approach(eid, state)}")
        f = d / "FINDINGS.md"
        print_concerns([(rel(f), concerns_in(f))], "  Approved with")
        if exp_status("poc", eid, state) == "stale":
            print(f"Now stale: {eid} poc (re-check the PoC against the new approach, then re-approve it).")
    nxt = exp_next(eid, state)
    if nxt:
        print(f"Next: {nxt}")


def cmd_explore(args: list[str]) -> None:
    state = load()
    require_init(state)
    state.setdefault("explorations", {})
    sub = args[0].lower() if args else "list"
    if sub == "pre":
        # `!` injection of /factory:explore: runs before the model, so it is the human's path to
        # `reject`. The hook refuses `explore pre` and `explore reject` from the model.
        words = " ".join(args[1:]).split()
        if len(words) >= 2 and norm_exp(words[0]) and words[1].lower() in ("reject", "promote"):
            words = [words[1], words[0], *words[2:]]  # id first (`EXP-001 reject <why>`) = `reject EXP-001 <why>`
        ids = [norm_exp(w) for w in words if norm_exp(w)]
        if words and words[0].lower() == "reject":
            explore_reject(state, words[1:])
        elif ids:
            explore_show(state, ids[0])
            rest = [w.lower() for w in words if not norm_exp(w)]
            if exp(state, ids[0])["status"] == "open" and rest[:1] not in (["poc"], ["promote"]):
                print_explore_discuss_rules()
        else:
            explore_list(state)
    elif sub == "list":
        explore_list(state)
    elif sub == "new" and len(args) > 1:
        explore_new(state, " ".join(args[1:]).strip())
    elif sub == "show" and len(args) > 1 and norm_exp(args[1]):
        explore_show(state, norm_exp(args[1]))
    elif sub == "check" and len(args) > 2 and args[1] in EXP_PHASES and norm_exp(args[2]):
        explore_check(state, args[1], norm_exp(args[2]), "--soft" in args)
    elif sub == "promote" and len(args) > 1 and norm_exp(args[1]):
        explore_promote(state, norm_exp(args[1]))
    elif sub == "reject":
        explore_reject(state, args[1:])
    else:
        print("Usage: gate.py explore new <idea words...> | list | show EXP-NNN | "
              "check <approach|poc> EXP-NNN [--soft] | promote EXP-NNN | reject EXP-NNN <why> (human)")
        sys.exit(2)


# ---------------------------------------------------------------- commands

def cmd_config(brief: bool = False) -> None:
    if not CONFIG.exists():
        print("CONFIG MISSING: run /factory:init to create .factory/config.json")
        return
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    if brief:  # for skills: compact, without the autonomy block (shown by `autonomy show`)
        print("CONFIG " + json.dumps({k: v for k, v in cfg.items() if k != "autonomy"}, separators=(",", ":")))
    else:
        print(json.dumps(cfg, indent=2))
    if "OWNER/" in json.dumps(cfg):
        print("WARNING: config.json still has placeholder repo names; fix them via /factory:init.")
    print(f"Stack profile: {PLUGIN_ROOT / 'stack' / (cfg.get('stack', 'dotnet-react-azure') + '.md')}")


def cmd_init() -> None:
    state = load()
    if state:
        print(f"Factory already initialised at {rel(STATE)}.")
    else:
        save({"version": 2, "created_at": now(), "phases": {}, "changes": {}})
        print(f"Created {rel(STATE)}.")
    if not CONFIG.exists():
        CONFIG.write_text(json.dumps(DEFAULT_CONFIG, indent=2) + "\n", encoding="utf-8")
        print(f"Created {rel(CONFIG)} with placeholders (edit repo names).")
    make_dirs(DOCS)
    print("Artifact folders ready under docs/factory/.")


def make_dirs(base: Path) -> None:
    dirs = [base / PHASES[p]["dir"] for p in DOC_PHASES]
    dirs += [base / "02-architecture" / "adr", base / "03-design" / "wireframes"]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
        if not any(d.iterdir()):
            (d / ".gitkeep").touch()


def new_change(state: dict, title: str) -> tuple[str, str]:
    """Register a new CR in `state` (caller saves); return (id, folder)."""
    changes = state.setdefault("changes", {})
    n = 1 + max([int(k.split("-")[1]) for k in changes] or [0])
    cid = f"CR-{n:03d}"
    folder = f"{cid}-{slugify(title, 'change')}"
    changes[cid] = {"title": title, "folder": folder, "status": "open",
                    "created_at": now(), "phases": {}}
    return cid, folder


def cmd_change(args: list[str]) -> None:
    state = load()
    require_init(state)
    changes = state.setdefault("changes", {})
    if not args or args[0] == "list":
        if not changes:
            print("No change requests yet. Create one: /factory:change new <title>")
        for cid, c in sorted(changes.items()):
            print(f"{cid}  [{c['status']}]  {c['title']}  ->  docs/factory/changes/{c['folder']}")
        return
    if args[0] != "new" or len(args) < 2:
        print("Usage: gate.py change new <title words...> | gate.py change list")
        sys.exit(2)
    title = " ".join(args[1:]).strip()
    cid, folder = new_change(state, title)
    save(state)
    make_dirs(CHANGES / folder)
    print(f"CREATED {cid}: '{title}' at docs/factory/changes/{folder}/")
    bl = blockers("requirements", cid, state)
    if bl:
        print("Note: this CR can start once the baseline is approved: " + "; ".join(bl))
    else:
        print(f"Next: /factory:po {cid}")


def status_rows(scope, state: dict, memo: dict) -> list[tuple]:
    rows = []
    for phase in ORDER:
        s = status_of(phase, scope, state, memo)
        rec = records(state, scope).get(phase, {}) if PHASES[phase]["dir"] else {}
        rows.append((phase, s, rec.get("approved_at", "-")))
    return rows


def cmd_status(brief: bool) -> None:
    state = load()
    if not state:
        if brief:
            return
        require_init(state)
    memo: dict = {}
    main_rows = status_rows(MAIN, state, memo)
    open_crs = [k for k, v in sorted(state.get("changes", {}).items()) if v["status"] == "open"]
    if brief:
        line = "Factory status: main: " + ", ".join(f"{p}={s}" for p, s, _ in main_rows)
        for cid in open_crs:
            line += f" | {cid}: " + ", ".join(f"{p}={s}" for p, s, _ in status_rows(cid, state, memo))
        for eid, e in sorted(state.get("explorations", {}).items()):
            if e["status"] == "open":
                line += f" | {eid}: " + ", ".join(f"{p}={exp_status(p, eid, state)}" for p in EXP_ORDER)
        print(line)
        return
    w = max(len(p) for p in ORDER)
    print("MAIN (baseline)")
    print(f"  {'PHASE'.ljust(w)}  {'STATUS'.ljust(11)}  {'APPROVED AT'.ljust(25)}  OWNER")
    for p, s, a in main_rows:
        print(f"  {p.ljust(w)}  {s.ljust(11)}  {a.ljust(25)}  {PHASES[p]['role']}")
    changes = state.get("changes", {})
    if changes:
        print("\nCHANGE REQUESTS")
        short = {"requirements": "req", "architecture": "arch", "design": "design",
                 "planning": "plan", "test-plan": "test", "build": "build"}
        for cid, c in sorted(changes.items()):
            if c["status"] == "merged":
                print(f"  {cid}  merged {c.get('merged_at', '')}  {c['title']}")
                continue
            cells = ", ".join(f"{short[p]}={s}" for p, s, _ in status_rows(cid, state, memo))
            src = f"  (from {c['exploration']})" if c.get("exploration") else ""
            print(f"  {cid}  {c['title']}{src}\n      {cells}")
    if state.get("explorations"):
        print("\nEXPLORATIONS (never block main or CRs)")
        for eid, e in sorted(state["explorations"].items()):
            if e["status"] == "promoted":
                print(f"  {eid}  promoted -> {e.get('promoted_to')}  {e['title']}")
            elif e["status"] == "rejected":
                print(f"  {eid}  rejected {e.get('rejected_at', '')}  {e['title']}: {e.get('rejected_reason', '')}")
            else:
                cells = ", ".join(f"{p}={exp_status(p, eid, state)}" for p in EXP_ORDER)
                print(f"  {eid}  {e['title']}\n      {cells}")
    if CONFIG.exists():
        try:
            eff, _ = effective_autonomy(json.loads(CONFIG.read_text(encoding="utf-8")))
            print("\nAutonomy (build phase): " + autonomy_summary(eff))
        except (ValueError, OSError):
            pass
    steps = next_steps(state, memo)
    if steps:
        print("\nNext:")
        for s in steps:
            print(f"  - {s}")


def review_cmd(phase: str, scope) -> str:
    arg = "" if scope is MAIN else f" {scope}"
    return {"requirements": f"/factory:po{arg} review",
            "architecture": f"/factory:architect{arg} review",
            "design": f"/factory:design{arg} review",
            "planning": f"/factory:plan{arg} review",
            "test-plan": f"/factory:qa review-plan{arg}"}[phase]


def next_step_for(scope, state: dict, memo: dict) -> str:
    tag = "" if scope is MAIN else f"{scope} "
    arg = "" if scope is MAIN else f" {scope}"
    for phase in ORDER:
        s = status_of(phase, scope, state, memo)
        if phase == "build":
            if s == "ready":
                if scope is MAIN:
                    return "build is open: /factory:build <api|web>#N, then /factory:qa review <api|web>#PR"
                return (f"{tag}build is open: build its tasks; merge docs into main any time with "
                        f"/factory:change merge {scope}")
            return ""
        if s in ("not-started", "draft") and not blockers(phase, scope, state):
            cmd = PHASES[phase]["role"].split("(")[1].rstrip(")")
            return f"{tag}{phase}: run {cmd}{arg}, then /factory:approve{arg} {phase}"
        if s == "stale":
            return (f"{tag}{phase} is stale (upstream changed): run {review_cmd(phase, scope)} "
                    f"for an impact report, then /factory:approve{arg} {phase}")
        if s == "changed":
            return f"{tag}{phase} was edited after approval: review the edits, then /factory:approve{arg} {phase}"
        if s != "approved":
            return ""
    return ""


def next_steps(state: dict, memo: dict) -> list[str]:
    out = [next_step_for(MAIN, state, memo)]
    for cid, c in sorted(state.get("changes", {}).items()):
        if c["status"] == "open":
            out.append(next_step_for(cid, state, memo))
    for eid in sorted(state.get("explorations", {})):
        out.append(exp_next(eid, state))
    return [s for s in out if s]


def cmd_check(phase: str, scope, soft: bool) -> None:
    state = load()
    if not state:
        print("GATE BLOCKED: factory not initialised in this repo. Run /factory:init first. STOP.")
        if soft:
            return
        sys.exit(EXIT_BLOCKED)
    if scope is not MAIN and scope not in state.get("changes", {}):
        print(f"GATE BLOCKED: unknown change request {scope}. "
              "Create it with /factory:change new <title>. STOP.")
        if soft:
            return
        sys.exit(EXIT_BLOCKED)
    if scope is not MAIN and state["changes"][scope]["status"] == "merged":
        if phase != "build":
            print(f"GATE BLOCKED: {scope} is merged into main; its documents are frozen. "
                  "Change main, or open a new CR with /factory:change new <title>. STOP.")
            if soft:
                return
            sys.exit(EXIT_BLOCKED)
        print(f"Note: {scope} is merged; its tasks are now gated by the main build phase.")
        scope = MAIN
    bl = blockers(phase, scope, state)
    if bl:
        print(f"GATE BLOCKED: {label(scope)} '{phase}' cannot start yet.")
        for b in bl:
            print(f"  - {b}")
        print("Approve upstream phases with /factory:approve (human only). STOP.")
        if soft:
            return
        sys.exit(EXIT_BLOCKED)
    s = status_of(phase, scope, state)
    print(f"GATE OPEN: {label(scope)} '{phase}' may proceed (current status: {s}).")
    if scope is not MAIN:
        c = state["changes"][scope]
        print(f"SCOPE: change request {scope} '{c['title']}'")
        if PHASES[phase]["dir"]:
            print(f"Write ONLY in: {rel(phase_dir(phase, scope, state))}/  "
                  f"(primary file: {PHASES[phase]['cr_primary']})")
        print(f"Baseline (read-only for this CR): docs/factory/0N-*/  "
              f"Other CR docs: docs/factory/changes/{c['folder']}/")
        if c.get("exploration") and c["exploration"] in state.get("explorations", {}):
            e = state["explorations"][c["exploration"]]
            print(f"EXPLORATION: {scope} was promoted from {c['exploration']}. Read "
                  f"docs/factory/explorations/{e['folder']}/FINDINGS.md and POC-REPORT.md first. The chosen "
                  f"approach was decided with the human; build on it (raise a question if you must deviate). "
                  f"Its spike branches are reference code only: never merge or copy them wholesale.")
    elif PHASES[phase]["dir"]:
        print(f"SCOPE: main baseline. Write ONLY in: {rel(phase_dir(phase, MAIN, state))}/")
    if s == "approved":
        print("Note: already approved; any edit marks it 'changed' and blocks what depends on it.")


# ---------------------------------------------------------------- context: one injection per role skill

ROLE_PHASE = {"po": "requirements", "architect": "architecture", "design": "design", "plan": "planning",
              "qa": "test-plan", "devops": "architecture"}
PR_REF = re.compile(r"^((api|web)#\d+|[\w.-]+/[\w.-]+#\d+)$", re.I)


def instructions(name: str, **subs) -> str:
    text = (PLUGIN_ROOT / "templates" / "instructions" / f"{name}.md").read_text(encoding="utf-8")
    for k, v in subs.items():
        text = text.replace("{" + k + "}", str(v))
    return text.rstrip()


GRILL_ROLES = ("po", "architect", "design")


def grill_scope(role: str, scope, state: dict) -> str:
    """What this role's grilling interview covers, for this scope."""
    if role == "po":
        if scope is MAIN:
            return ("the whole product: the problem and who has it (personas) and why now, goals and measurable "
                    "success metrics, the core journeys, v1 scope and explicitly what is out, constraints (deadlines, "
                    "compliance, integrations, platforms), and non-functional expectations from the user's view.")
        c = (state.get("changes") or {}).get(scope) or {}
        if c.get("exploration"):
            return (f"only what {c['exploration']}'s FINDINGS.md and POC-REPORT.md leave open for this feature "
                    "(often the acceptance criteria, edge cases and priorities). Don't re-ask what they settle.")
        return ("only this feature: who it is for and why, what changes in the journeys, what is in and out, "
                "its acceptance criteria and priorities, and how it affects existing stories.")
    if role == "architect":
        return ("only what the PRD and the stack profile don't settle: expected load and data volume, who signs in "
                "and how, budget and subscription constraints, integrations, then each per-project decision "
                "(database, API hosting, auth, …) offered as 2 or 3 options with your recommendation.")
    return ("brand (colours, fonts, logo), platforms and breakpoints, tone and reference products, then the screen "
            "inventory and the navigation model.")


def cmd_context(role: str, words: list[str]) -> None:
    """Everything a role skill needs before it starts, in short form, plus only the shared instructions
    that apply to this run (review mode, change-request mode). Replaces the separate check/config/status
    injections and the copies of the shared instructions in each skill."""
    if role not in ROLE_PHASE:
        print(f"Usage: gate context <{'|'.join(ROLE_PHASE)}> [input words…]")
        return
    words = [w for w in " ".join(words).split() if w]
    lower = [w.lower() for w in words]
    phase = ROLE_PHASE[role]
    if role == "qa":
        if lower[:1] == ["pr"] or (lower[:1] == ["review"] and len(words) > 1 and PR_REF.match(words[1])):
            if lower[0] == "review":
                print("NOTE: `/factory:qa review <pr>` is now `/factory:qa pr <pr>` (the old form still works).")
            print(f"QA MODE: pr {words[1] if len(words) > 1 else '(missing PR ref)'}")
            print("== Config")
            cmd_config(brief=True)
            return
        if lower[:1] == ["manual"]:
            print("QA MODE: manual (your own checks; no gate)")
            return
        if "review-plan" in lower:
            print("NOTE: `/factory:qa review-plan` is now `/factory:qa review`.")
        print("QA MODE: " + ("review (the test plan, after upstream changes)" if {"review", "review-plan"} & set(lower)
                             else "plan (write the test plan)"))
    if role == "devops" and lower[:1] not in (["plan"], []):
        print(f"DEVOPS MODE: {lower[0]} (no phase gate)")
        print("== Config")
        cmd_config(brief=True)
        return
    scope_word = next((w.upper() for w in words if re.fullmatch(r"(?i)CR-\d+", w)), None)
    scope = norm_scope(scope_word) if scope_word else MAIN
    print("== Gate")
    try:
        cmd_check(phase, scope, soft=True)
    except SystemExit:
        pass
    print("== Config")
    cmd_config(brief=True)
    if role in ("plan", "qa"):
        print("== Estimation history (this product)")
        try:
            import timelog
            timelog.cmd(["calibration"])
        except Exception as e:  # never blank the rest
            print(f"CALIBRATION UNAVAILABLE: {e}")
    state = load()
    try:
        st = status_of(phase, scope, state) if state else None
    except Exception:
        st = None
    cr = scope is not MAIN
    approve_cmd = f"/factory:approve {scope + ' ' if cr else ''}{phase}"
    subs = dict(plugin=PLUGIN_ROOT.as_posix(), phase=phase, scope=scope if cr else "main",
                scope_flag=f" --scope {scope}" if cr else "", approve_cmd=approve_cmd)
    print("== Instructions for this run")
    print(instructions("role-common", **subs))
    review = bool({"review", "review-plan"} & set(lower)) or st == "stale"
    scope_text = grill_scope(role, scope, state) if role in GRILL_ROLES and not review else None
    if scope_text:
        print()
        print(instructions("grilling", grill_scope=scope_text))
    print()
    print(instructions("self-grill", **subs))
    if cr:
        print()
        print(instructions("change-request", **subs))
    if review:
        print()
        if st == "stale" and "review" not in lower:
            print(f"(Review mode because '{phase}' is stale.)")
        print(instructions("review-mode", **subs))


# ---------------------------------------------------------------- labels and machine setup

LABELS = [  # (name, colour, description): every label the factory uses, created in all three repos
    ("factory:epic", "5319e7", "Epic created by the PO"), ("factory:story", "1d76db", "User story created by the PO"),
    ("factory:task", "0e8a16", "Implementation task created in planning"), ("be", "c5def5", "Backend task (.NET)"),
    ("fe", "fef2c0", "Frontend task (React)"), ("priority:must", "b60205", "MoSCoW must"),
    ("priority:should", "d93f0b", "MoSCoW should"), ("priority:could", "fbca04", "MoSCoW could"),
    ("factory:blocked", "000000", "Agent stopped: needs a human or an upstream fix"),
    ("qa:passed", "0e8a16", "QA reviewer passed the PR"), ("qa:changes-requested", "d93f0b", "QA reviewer requested changes"),
    ("bug", "d73a4a", "Bug fix task (from /factory:bug)"), ("severity:critical", "b60205", "Bug: data loss, security, prod down"),
    ("severity:high", "d93f0b", "Bug: core journey broken, no workaround"), ("severity:medium", "fbca04", "Bug: workaround exists"),
    ("severity:low", "c5def5", "Bug: cosmetic / edge case"), ("hotfix", "b60205", "Production hotfix"),
    ("hold", "e99695", "Don't merge: the factory won't merge or offer it"),
]


def cmd_labels(args: list[str]) -> None:
    """gate labels ensure [cr:CR-NNN <title…>]: create the factory's labels (or one CR label) in all three repos."""
    if not args or args[0] != "ensure":
        print("Usage: gate labels ensure [cr:CR-NNN <title…>]")
        return
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    repos = sorted({r["github"] for k, r in cfg.get("repos", {}).items() if k in ("product", "api", "web")})
    if any("OWNER/" in r for r in repos):
        print("LABELS: skipped, config.json still has placeholder repo names (fix them via /factory:init).")
        return
    wanted = LABELS
    if len(args) > 1 and args[1].lower().startswith("cr:"):
        wanted = [(args[1], "7057ff", " ".join(args[2:])[:90] or args[1])]
    done = failed = 0
    for repo in repos:
        for name, colour, desc in wanted:
            cmd = ["label", "create", name, "--repo", repo, "--color", colour, "--description", desc, "--force"]
            if os.environ.get("FACTORY_GH_FIXTURE"):
                with open(os.environ["FACTORY_GH_FIXTURE"] + ".calls", "a", encoding="utf-8") as f:
                    f.write(" ".join(cmd) + "\n")
                done += 1
                continue
            p = subprocess.run(["gh", *cmd], capture_output=True, text=True)
            done, failed = (done + 1, failed) if p.returncode == 0 else (done, failed + 1)
    print(f"LABELS: {done} created or updated in {', '.join(repos)}" + (f"; {failed} failed (check `gh auth status`)" if failed else ""))


def cmd_setup(args: list[str]) -> None:
    """Human-only (/factory:setup): this machine's one-off setup. The hook keeps agents out of it."""
    sub = args[0].lower() if args else "check"
    if sub == "limits":
        import limits
        limits.cmd(["setup"])
    elif sub == "phone":
        import notify
        notify.cmd(["test"] if args[1:2] == ["test"] else ["setup", args[1] if len(args) > 1 else ""])
    elif sub == "watcher":
        import watch
        watch.cmd(["add"])
        watch.cmd(["install"])
    elif sub == "check":
        import limits, notify, watch
        print("SETUP CHECK")
        r = limits.reading()
        print("  limits:  " + ("reading usage" if r else "not set up: /factory:setup limits"))
        print("  phone:   " + ("set up (`/factory:setup phone test` sends a test)" if notify.configured()
                               else "not set up: /factory:setup phone <bot token>"))
        reg = limits.read_json(watch.registry_path()).get("products", [])
        here = str(ROOT.resolve()) in reg
        pid = watch.running_pid()
        print("  watcher: " + (f"running (pid {pid})" if pid else "not running") + ("; watching this product" if here
              else "; this product isn't registered: /factory:setup watcher"))
        print("  mcp:     " + mcp_setup_line())
    else:
        print("Usage: /factory:setup [check | limits | phone <bot token> | phone test | watcher]")


FACTORY_MCP = ("playwright", "mslearn", "context7")


def mcp_setup_line() -> str:
    """Whether the factory's MCP servers can start here and are allowed to run unattended."""
    missing = []
    if not shutil.which("npx"):
        missing.append("npx not found (install Node LTS: Playwright MCP runs with npx)")
    try:
        allow = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8")).get(
            "permissions", {}).get("allow", [])
    except (OSError, ValueError, AttributeError):
        allow = []
    need = [f"mcp__plugin_factory_{s}" for s in FACTORY_MCP if f"mcp__plugin_factory_{s}" not in allow]
    if need:
        missing.append("unattended runs would stop to ask: add " + ", ".join(f'"{n}"' for n in need)
                       + ' to "permissions.allow" in .claude/settings.json (see /factory:init step 3)')
    return "ready (playwright, mslearn, context7)" if not missing else "; ".join(missing)


def approval_record(phase: str, scope, state: dict) -> dict:
    files = artifact_files(phase, scope, state)
    return {
        "approved_at": now(),
        "approved_by": os.environ.get("USER") or os.environ.get("USERNAME") or "unknown",
        "sha256": digest(phase, scope, state),
        "files": [rel(f) for f in files],
        "file_hashes": {rel(f): sha(f) for f in files},
    }


def snap_root(phase: str, scope) -> Path:
    return SNAP / label(scope) / phase


def take_snapshot(phase: str, scope, state: dict) -> int:
    """Copy the phase's current artifacts to .factory/snapshots/<scope>/<phase>/vN; return N."""
    root = snap_root(phase, scope)
    root.mkdir(parents=True, exist_ok=True)
    n = 1 + max([int(d.name[1:]) for d in root.iterdir() if d.name.startswith("v") and d.name[1:].isdigit()]
                or [0])
    base = phase_dir(phase, scope, state)
    for f in artifact_files(phase, scope, state):
        dst = root / f"v{n}" / f.relative_to(base)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
    (root / f"v{n}").mkdir(parents=True, exist_ok=True)
    return n


def stamp_versions(phase: str, scope, state: dict, rec: dict) -> None:
    rec["snapshot"] = take_snapshot(phase, scope, state)
    rec["upstream_versions"] = {
        f"{label(s)}:{p}": records(state, s).get(p, {}).get("snapshot")
        for p, s in deps_of(phase, scope) if PHASES[p]["dir"]}


def cmd_approve(phase: str, scope) -> None:
    state = load()
    require_init(state)
    if scope is not MAIN and cr(state, scope)["status"] != "open":
        print(f"GATE: {scope} is already merged; change main or open a new CR.")
        sys.exit(EXIT_BLOCKED)
    if PHASES[phase]["dir"] is None:
        print("GATE: 'build' is approved per PR by merging it on GitHub, not here.")
        sys.exit(EXIT_BLOCKED)
    bl = blockers(phase, scope, state)
    if bl:
        print(f"GATE: cannot approve {label(scope)} '{phase}' while upstream is not approved:")
        for b in bl:
            print(f"  - {b}")
        sys.exit(EXIT_BLOCKED)
    p = primary(phase, scope, state)
    if not p.exists():
        print(f"GATE: cannot approve {label(scope)} '{phase}': {rel(p)} does not exist.")
        sys.exit(EXIT_BLOCKED)
    rec = approval_record(phase, scope, state)
    if scope is not MAIN and phase == "architecture":
        main_contract = DOCS / "02-architecture" / CONTRACT
        # main architecture is approved (it is a dependency), so its current file is the approved one
        rec["base_contract_sha256"] = sha(main_contract) if main_contract.exists() else None
    stamp_versions(phase, scope, state, rec)
    docs = phase_concerns(phase, scope, state)
    rec["open_concerns"] = sum(len(c or []) for _, c in docs)
    records(state, scope)[phase] = rec
    save(state)
    print(f"APPROVED: {label(scope)} '{phase}' ({len(rec['files'])} files hashed, snapshot v{rec['snapshot']}).")
    print_concerns(docs, "  Approved with")
    memo: dict = {}
    stale = [f"{label(s)} {p}" for s in [MAIN, *state.get("changes", {})]
             for p in DOC_PHASES
             if not (s is MAIN and p == phase and scope is MAIN)
             and (s is MAIN or state["changes"][s]["status"] == "open")
             and status_of(p, s, state, memo) == "stale"]
    if stale:
        print("Now stale (run each role's review mode for an impact report, then re-approve): "
              + ", ".join(stale))
    for s in next_steps(state, memo):
        print(f"Next: {s}")


def cmd_merge(scope) -> None:
    """Human-only: accept that a CR's docs have been folded into the main docs."""
    state = load()
    require_init(state)
    c = cr(state, scope)
    if c["status"] != "open":
        print(f"GATE: {scope} is already merged.")
        sys.exit(EXIT_BLOCKED)
    # main docs may be 'changed' (that IS the merge being applied) but nothing may be stale or missing
    # i.e. every main phase has an approval and none was approved before its upstream's re-approval
    main_recs = records(state, MAIN)
    main_bad = []
    for p in DOC_PHASES:
        rec = main_recs.get(p)
        if rec is None:
            main_bad.append(f"main {p} has never been approved")
        elif any(main_recs.get(d, {}).get("approved_at", "") > rec["approved_at"]
                 for d in PHASES[p]["deps"]):
            main_bad.append(f"main {p} is stale (an upstream phase was re-approved after it)")
    if main_bad:
        print("GATE: cannot merge; the main baseline must be approved (edited by the merge is fine):")
        for pr in main_bad:
            print(f"  - {pr}")
        sys.exit(EXIT_BLOCKED)
    # judge the CR against the baseline as it was approved, ignoring the in-progress merge edits
    memo: dict = {(p, MAIN): "approved" for p in DOC_PHASES}
    problems = [f"{scope} {p} is '{status_of(p, scope, state, memo)}'"
                for p in DOC_PHASES if status_of(p, scope, state, memo) != "approved"]
    if problems:
        print(f"GATE: cannot merge {scope}; every CR phase must be approved first:")
        for pr in problems:
            print(f"  - {pr}")
        sys.exit(EXIT_BLOCKED)
    # contract safety: CR contract must have been drafted on the contract main still had approved
    cr_contract = phase_dir("architecture", scope, state) / CONTRACT
    main_contract = DOCS / "02-architecture" / CONTRACT
    if cr_contract.exists():
        base = records(state, scope)["architecture"].get("base_contract_sha256")
        approved_main = records(state, MAIN)["architecture"].get("file_hashes", {}).get(rel(main_contract))
        if approved_main and base and approved_main != base:
            print(f"GATE: cannot merge {scope}: the main contract changed (another merge?) after "
                  f"{scope}'s architecture was approved. Rebase: /factory:architect {scope} rebase, "
                  f"then /factory:approve {scope} architecture (and downstream), then merge again.")
            sys.exit(EXIT_BLOCKED)
        if not main_contract.exists() or sha(main_contract) != sha(cr_contract):
            print(f"GATE: cannot merge {scope}: main {CONTRACT} is not identical to the CR's "
                  f"{CONTRACT} yet. Run /factory:change merge {scope} first.")
            sys.exit(EXIT_BLOCKED)
    stamp = now()
    for p in DOC_PHASES:  # re-baseline without touching approved_at (avoids cascading staleness)
        rec = records(state, MAIN)[p]
        files = artifact_files(p, MAIN, state)
        rec.update(sha256=digest(p, MAIN, state), files=[rel(f) for f in files],
                   file_hashes={rel(f): sha(f) for f in files}, rebaselined_at=stamp)
        rec.setdefault("merged_changes", []).append(scope)
        rec["snapshot"] = take_snapshot(p, MAIN, state)
    for p in DOC_PHASES:  # second pass: deps now point at the re-baselined snapshots
        records(state, MAIN)[p]["upstream_versions"] = {
            f"main:{d}": records(state, MAIN)[d]["snapshot"] for d in PHASES[p]["deps"]}
    c.update(status="merged", merged_at=stamp)
    save(state)
    print(f"MERGED: {scope} '{c['title']}' is now part of the main baseline (main re-baselined).")
    others = [k for k, v in state["changes"].items() if v["status"] == "open"]
    if others:
        print("Open CRs to sanity-check against the new baseline: " + ", ".join(sorted(others)))


def read_tree(base: Path) -> dict:
    if not base.is_dir():
        return {}
    return {f.relative_to(base).as_posix(): f.read_text(encoding="utf-8", errors="replace")
            for f in sorted(base.rglob("*")) if f.is_file() and f.name != ".gitkeep"}


def git_tree_at(when: str, folder: Path) -> dict | None:
    """Contents of folder in the last commit at or before `when`, or None if unavailable."""
    try:
        r = rel(folder)
        rev = subprocess.run(["git", "rev-list", "-1", f"--before={when}", "HEAD", "--", r],
                             cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout.strip()
        if not rev:
            return None
        names = subprocess.run(["git", "ls-tree", "-r", "--name-only", rev, "--", r], cwd=ROOT,
                               capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout.split()
        out = {}
        for n in names:
            if n.endswith(".gitkeep"):
                continue
            out[Path(n).relative_to(r).as_posix()] = subprocess.run(
                ["git", "show", f"{rev}:{n}"], cwd=ROOT, capture_output=True, text=True,
                encoding="utf-8", errors="replace", check=True).stdout
        return out
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError):
        return None


def print_diff(old: dict, new: dict, old_tag: str, new_tag: str) -> int:
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted(k for k in set(old) & set(new) if old[k] != new[k])
    print(f"  files: {len(changed)} modified, {len(added)} added, {len(removed)} removed")
    for k in added:
        print(f"    + {k}")
    for k in removed:
        print(f"    - {k}")
    lines: list[str] = []
    for k in changed + added + removed:
        lines += difflib.unified_diff(old.get(k, "").splitlines(), new.get(k, "").splitlines(),
                                      f"{old_tag}/{k}", f"{new_tag}/{k}", lineterm="", n=2)
    for line in lines[:REVIEW_LINES]:
        print("    " + line)
    if len(lines) > REVIEW_LINES:
        print(f"    ... {len(lines) - REVIEW_LINES} more diff lines; read the files directly.")
    return len(changed) + len(added) + len(removed)


def cmd_review(phase: str, scope) -> None:
    state = load()
    require_init(state)
    if PHASES[phase]["dir"] is None:
        print("REVIEW: build has no document; review PRs with /factory:qa review <api|web>#PR.")
        return
    if scope is not MAIN:
        cr(state, scope)
    rec = records(state, scope).get(phase)
    memo: dict = {}
    st = status_of(phase, scope, state, memo)
    print(f"REVIEW {label(scope)} '{phase}' (status: {st})")
    if rec is None:
        print("  Not approved yet, so there is no baseline to compare against. "
              "Run the role normally to create or finish the document.")
        return
    print(f"  Your document was approved at {rec['approved_at']}.")
    deps = [(p, s) for p, s in deps_of(phase, scope) if PHASES[p]["dir"]]
    if not deps:
        print("  This phase has no upstream documents.")
    total = 0
    for p, s in deps:
        key = f"{label(s)}:{p}"
        dep_state = status_of(p, s, state, memo)
        print(f"\nUPSTREAM {key} (now: {dep_state})")
        if dep_state != "approved":
            print(f"  WARNING: {key} is '{dep_state}'. Ask the human to approve it before you edit; "
                  "your writes are blocked until then.")
        ver = (rec.get("upstream_versions") or {}).get(key)
        old_dir = snap_root(p, s) / f"v{ver}" if ver else None
        if old_dir and old_dir.is_dir():
            old, source = read_tree(old_dir), f"snapshot v{ver}"
        else:
            old, source = git_tree_at(rec["approved_at"], phase_dir(p, s, state)), "git history"
        if old is None:
            print("  No baseline available (no snapshot and no git commit at that time). "
                  "Compare against the current upstream documents in full.")
            continue
        print(f"  Compared: {source} (as it was when '{phase}' was approved) -> current files")
        total += print_diff(old, read_tree(phase_dir(p, s, state)), f"{p}@then", f"{p}@now")
    own_snap = snap_root(phase, scope) / f"v{rec.get('snapshot')}" if rec.get("snapshot") else None
    if st == "changed" and own_snap and own_snap.is_dir():
        print(f"\nYOUR DOCUMENT was edited after approval:")
        print_diff(read_tree(own_snap), read_tree(phase_dir(phase, scope, state)), "approved", "now")
    print(f"\nSUMMARY: {total} upstream file change(s) since '{phase}' was approved.")
    if total == 0 and st == "stale":
        print("  Upstream content is unchanged (it was only re-approved). Re-approving as-is is safe.")


def main(argv: list[str]) -> None:
    if not argv:
        print(__doc__)
        sys.exit(2)
    cmd, args = argv[0], [a for a in argv[1:] if a.strip()]  # skills may pass empty named args
    flags = [a for a in args if a.startswith("--")]
    pos = [a for a in args if not a.startswith("--")]
    if cmd == "init":
        cmd_init()
    elif cmd == "spec":  # spec pack for one task (reads GitHub via gh)
        import specs
        specs.cmd([a for a in argv[1:] if a.strip()])
    elif cmd == "autonomy":
        cmd_autonomy([a for a in argv[1:] if a.strip()])
    elif cmd == "config":
        cmd_config("--brief" in flags)
    elif cmd == "status":
        cmd_status("--brief" in flags)
    elif cmd == "change":
        cmd_change(pos)
    elif cmd == "explore":
        cmd_explore([a for a in argv[1:] if a.strip()])
    elif cmd == "time":  # estimates, time spent, calibration, Grafana export (see timelog.py)
        import timelog
        timelog.cmd(argv[1:])
    elif cmd == "merge":  # auto-merge after an independent review (see merge.py)
        import merge
        merge.cmd(argv[1:])
    elif cmd == "merge-review":
        import merge
        merge.cmd_review(argv[1:])
    elif cmd == "rebase":
        import merge
        merge.cmd_rebase_entry(argv[1:])
    elif cmd == "notify":  # Telegram alerts and the progress channel (see notify.py)
        import notify
        notify.cmd(argv[1:])
    elif cmd == "run":  # the run lock: one /factory:build run per product at a time (see notify.py)
        import notify
        notify.cmd_run([a for a in argv[1:] if a.strip()])
    elif cmd == "watch":  # the watcher: control loop between runs (see watch.py)
        import watch
        watch.cmd(argv[1:])
    elif cmd == "prompt":  # the exact Agent prompt for a dev, QA or merge-review dispatch (see prompts.py)
        import prompts
        prompts.cmd(argv[1:])
    elif cmd == "labels":
        cmd_labels(pos)
    elif cmd == "setup":  # human-only: limits, phone, watcher (the /factory:setup skill)
        cmd_setup(pos)
    elif cmd == "health":  # is the factory getting better? (see health.py)
        import health
        health.cmd(argv[1:])
    elif cmd == "lessons":  # QA's repeated findings become CLAUDE.md lines (see lessons.py)
        import lessons
        lessons.cmd(argv[1:])
    elif cmd == "bug":  # the locked regression test of a bug fix (see testlock.py)
        import testlock
        testlock.cmd(argv[1:])
    elif cmd == "screens":  # the FE visual check: dev server and screenshot folder (see screens.py)
        import screens
        screens.cmd(argv[1:])
    elif cmd == "concerns":  # a document's concerns for the approver; --alert sends the phone hand-off
        cmd_concerns(argv[1:])
    elif cmd == "context":  # one injection per role skill: gate, config, the instructions that apply
        cmd_context(pos[0] if pos else "", argv[2:])
    elif cmd == "decide":  # your go-aheads: OK / Hold from the phone or VS Code (see decide.py)
        import decide
        decide.cmd(argv[1:])
    elif cmd == "limits":  # Claude usage limits: capture, check before work, pause (see limits.py)
        import limits
        limits.cmd(argv[1:])
    elif cmd == "ci":  # wait for a PR's CI, classify failures, fix formatting (see ci.py)
        import ci
        ci.cmd(argv[1:])
    elif cmd == "tasks":  # task readiness for /factory:build (reads GitHub via gh)
        import tasks
        tasks.cmd(argv[1:])
    elif cmd in ("check", "review"):
        scope = MAIN
        if "--scope" in args:
            i = args.index("--scope")
            scope = norm_scope(args[i + 1] if i + 1 < len(args) else None)
            pos = [a for a in pos if a != (args[i + 1] if i + 1 < len(args) else None)]
        if len(pos) != 1 or pos[0] not in PHASES:
            print(f"Usage: gate.py {cmd} <{'|'.join(ORDER)}> [--scope CR-NNN] [--soft]")
            sys.exit(2)
        if cmd == "review":
            cmd_review(pos[0], scope)
        else:
            cmd_check(pos[0], scope, "--soft" in flags)
    elif cmd == "approve":
        if len(pos) == 2 and pos[0].lower() == "merge":
            cmd_merge(norm_scope(pos[1]) or sys.exit(f"Usage: gate.py approve merge CR-NNN"))
        elif len(pos) == 2 and norm_exp(pos[0]) and pos[1] in EXP_PHASES:
            cmd_exp_approve(pos[1], norm_exp(pos[0]))
        elif len(pos) == 2 and norm_scope(pos[0]) and pos[1] in PHASES:
            cmd_approve(pos[1], norm_scope(pos[0]))
        elif len(pos) == 1 and pos[0] in PHASES:
            cmd_approve(pos[0], MAIN)
        else:
            print("Usage: gate.py approve <phase> | approve CR-NNN <phase> | approve merge CR-NNN | "
                  "approve EXP-NNN <approach|poc>")
            sys.exit(2)
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except BrokenPipeError:  # output piped into head etc.
        sys.exit(0)
