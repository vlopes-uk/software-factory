#!/usr/bin/env python3
"""Factory health: a handful of numbers that say whether the factory is getting better. Run through the gate.

  bash scripts/gate health [--export]     the table (and, with --export, the Grafana database too)

Each number comes from data the factory already keeps, by script, with no tokens:
  phase lead time        first commit of a phase's documents -> its (latest) approval, median per phase (git + state)
  requirement changes    commits to the PRD / REQUIREMENTS after planning was approved (git + state)
  first-pass CI          PRs whose first CI verdict was a pass (or load only), from `gate ci wait`
  fix rounds             per finished agent task (timelog)
  QA escalations         light QA reviews that escalated to a full one (`gate prompt qa --full`)
  merge-review HOLDs     share of merge reviews that said HOLD (merge-review records)
  repeated lessons       lesson keys seen in two or more PRs, and their status (gate lessons)
  visual check           tokens per screen task against other web tasks (visual-check prompts + timelog)
Event-based numbers cover the last WINDOW_DAYS days. A number with too few samples says so instead of guessing.
The few events nothing else records (CI verdicts, QA prompts, escalations, visual checks) go to
~/.factory/health-<product>.jsonl, written only by the gate.
"""
from __future__ import annotations

import datetime as _dt
import json
import statistics
import subprocess
import sys

import gate
import limits

WINDOW_DAYS = 60
MIN_N = 3


# ---------------------------------------------------------------- events

def path():
    return limits.home() / f"health-{limits.product()}.jsonl"


def record(event: str, **kw) -> None:
    """Never raises: health is a side record."""
    try:
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"ts": limits.iso(limits.now_dt()), "event": event, **kw}) + "\n")
    except Exception:
        pass


def events() -> list[dict]:
    out = []
    try:
        for line in path().read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    return out


# ---------------------------------------------------------------- helpers

def ts(s: str | None) -> _dt.datetime | None:
    if not s:
        return None
    try:
        d = _dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=_dt.timezone.utc)


def git_times(path_: str, since: str | None = None) -> list[_dt.datetime]:
    args = ["git", "-C", str(gate.ROOT), "log", "--format=%aI"]
    if since:
        args.append(f"--since={since}")
    p = subprocess.run(args + ["--", path_], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return [d for d in (ts(l.strip()) for l in p.stdout.splitlines()) if d]


def row(metric: str, value, unit: str, n: int, note: str = "") -> dict:
    return {"metric": metric, "value": value, "unit": unit, "n": n, "note": note}


def few(metric: str, unit: str, n: int, what: str) -> dict:
    return row(metric, None, unit, n, f"not enough data yet ({n} {what})")


def scopes(state: dict) -> list:
    return [gate.MAIN] + sorted(state.get("changes", {}))


# ---------------------------------------------------------------- the numbers

def phase_lead(state: dict) -> list[dict]:
    out = []
    for phase in gate.DOC_PHASES:
        hours = []
        for sc in scopes(state):
            rec = gate.records(state, sc).get(phase) if (sc is gate.MAIN or sc in state.get("changes", {})) else None
            approved = ts((rec or {}).get("approved_at"))
            if not approved:
                continue
            try:
                d = gate.phase_dir(phase, sc, state)
            except SystemExit:
                continue
            first = min(git_times(gate.rel(d)) or [approved])
            if first < approved:
                hours.append((approved - first).total_seconds() / 3600)
        name = f"Lead time: {phase}"
        out.append(row(name, round(statistics.median(hours), 1), "h", len(hours),
                       "first committed draft → approval, median") if hours else few(name, "h", 0, "approved scopes"))
    return out


def requirement_changes(state: dict) -> dict:
    changed, n = 0, 0
    for sc in scopes(state):
        plan = ts(gate.records(state, sc).get("planning", {}).get("approved_at"))
        if not plan:
            continue
        n += 1
        try:
            f = gate.primary("requirements", sc, state)
        except SystemExit:
            continue
        changed += len(git_times(gate.rel(f), since=plan.isoformat()))
    name = "Requirement changes after planning"
    if not n:
        return few(name, "commits", 0, "planned scopes")
    return row(name, round(changed / n, 2), "per scope", n, f"{changed} commit(s) to the PRD/REQUIREMENTS after planning")


def first_pass_ci(evs: list[dict]) -> dict:
    first: dict = {}
    for e in evs:
        if e.get("event") == "ci":
            first.setdefault((e.get("repo"), e.get("pr")), e.get("verdict"))
    name = "First-pass CI"
    if len(first) < MIN_N:
        return few(name, "%", len(first), "PRs")
    ok = sum(1 for v in first.values() if v in ("PASSED", "LOAD"))
    return row(name, round(ok / len(first) * 100), "%", len(first), "first CI verdict was a pass (load-only counts)")


def fix_rounds(rows: list[dict], since: _dt.datetime) -> list[dict]:
    done = [r for r in rows if r.get("who") == "agent" and r.get("state") == "closed" and r.get("tracked")
            and (r.get("closed") is None or r["closed"] >= since)]
    if len(done) < MIN_N:
        return [few("Fix rounds per task", "rounds", len(done), "finished tasks")]
    rounds = [r["fix_rounds"] for r in done]
    return [row("Fix rounds per task", round(statistics.mean(rounds), 2), "rounds", len(done),
                f"max {max(rounds)}"),
            row("Tasks with no fix round", round(sum(1 for x in rounds if x == 0) / len(rounds) * 100), "%", len(done))]


def escalations(evs: list[dict]) -> dict:
    light = sum(1 for e in evs if e.get("event") == "qa" and e.get("depth") == "LIGHT")
    esc = sum(1 for e in evs if e.get("event") == "escalate")
    name = "QA escalations"
    if light < MIN_N:
        return few(name, "%", light, "light reviews")
    return row(name, round(esc / light * 100), "%", light, f"{esc} light review(s) escalated to full")


def merge_holds(since: _dt.datetime) -> dict:
    import merge
    recs = [r for r in merge.read_log("merge-reviews") if (ts(r.get("ts")) or since) >= since]
    name = "Merge-review HOLDs"
    if len(recs) < MIN_N:
        return few(name, "%", len(recs), "merge reviews")
    holds = sum(1 for r in recs if r.get("verdict") == "hold")
    return row(name, round(holds / len(recs) * 100), "%", len(recs), f"{holds} HOLD(s)")


def lessons_row() -> dict:
    import lessons
    st = lessons.state()
    repos = sorted({r["repo"] for r in lessons.records()})
    keys = [(r, k, v) for r in repos for k, v in lessons.by_key(r).items()]
    repeated = [x for x in keys if len(x[2]["prs"]) >= lessons.DUE_AT]
    status = {}
    for r, k, _v in repeated:
        s = st.get(r, {}).get(k, {}).get("status", "due")
        status[s] = status.get(s, 0) + 1
    return row("Repeated lessons", len(repeated), "keys", len(keys),
               ", ".join(f"{n} {s}" for s, n in sorted(status.items())) or "none repeated")


def visual(rows: list[dict], evs: list[dict]) -> dict:
    screen = {str(e.get("task", "")).lower() for e in evs if e.get("event") == "visual"}
    web = [r for r in rows if r.get("who") == "agent" and r.get("repo_kind") == "fe" and r.get("state") == "closed"
           and r.get("tokens")]
    with_v = [r["tokens"] for r in web if r.get("full") in screen]
    without = [r["tokens"] for r in web if r.get("full") not in screen]
    name = "Visual check: tokens per screen task"
    if len(with_v) < MIN_N:
        return few(name, "k tokens", len(with_v), "screen tasks")
    note = (f"other web tasks: {round(statistics.mean(without) / 1000)}k" if without else "no other web tasks to compare")
    return row(name, round(statistics.mean(with_v) / 1000), "k tokens", len(with_v), note)


def collect(model: dict | None = None) -> list[dict]:
    """The health rows, in display order. Each part fails on its own: one missing source never blanks the rest."""
    now = limits.now_dt()
    since = now - _dt.timedelta(days=WINDOW_DAYS)
    state = gate.load() or {}
    evs = events()
    evs = [e for e in evs if (ts(e.get("ts")) or now) >= since]
    rows_ = (model or {}).get("rows")
    if rows_ is None:
        try:
            import timelog
            rows_ = timelog.build_model()["rows"]
        except Exception:
            rows_ = []
    out: list[dict] = []
    parts = [lambda: phase_lead(state), lambda: [requirement_changes(state)], lambda: [first_pass_ci(evs)],
             lambda: fix_rounds(rows_, since), lambda: [escalations(evs)], lambda: [merge_holds(since)],
             lambda: [lessons_row()], lambda: [visual(rows_, evs)]]
    for p in parts:
        try:
            out += p()
        except Exception as e:  # noqa: BLE001
            out.append(row("(unavailable)", None, "", 0, str(e)[:100]))
    for i, r in enumerate(out):
        r["ord"] = i
    return out


def print_table(rows_: list[dict]) -> None:
    print(f"HEALTH (event-based numbers: last {WINDOW_DAYS} days)")
    w = max(len(r["metric"]) for r in rows_)
    for r in rows_:
        val = "—" if r["value"] is None else f"{r['value']} {r['unit']}"
        print(f"  {r['metric'].ljust(w)}  {val.ljust(16)} n={r['n']:<4} {r['note']}")


def cmd(args: list[str]) -> None:
    if args and args[0] not in ("--export",):
        print(__doc__)
        sys.exit(2)
    if not gate.load():
        print("HEALTH: factory not initialised here")
        return
    rows_ = collect()
    print_table(rows_)
    if "--export" in args:
        import timelog
        timelog.cmd_export(quiet=True)
        print("HEALTH EXPORTED to the Grafana database")


if __name__ == "__main__":
    cmd(sys.argv[1:])
