#!/usr/bin/env python3
"""The exact Agent prompts for the factory's subagents, built by script so every skill dispatches the same way.
Run through the gate.

  bash scripts/gate prompt dev <task ref> [--mode fix|rebase|backport] [--ci "<test>: <error>"]… [--extra "<line>"]…
  bash scripts/gate prompt qa <pr ref> [--ci "<the CI verdict line>"] [--full]   (--full: after ESCALATE)
  bash scripts/gate prompt merge-review <pr ref> [--range "<old>...<new>"]

Prints `AGENT:`, optionally `MODEL:` (pass it as the Agent call's model), `TASK:` (the issue ref for the timers),
then `PROMPT:` and the prompt to pass verbatim. Or `PROMPT BLOCKED: <reason>`: dispatch nothing; that is the
chain's end state (⛔ Blocked).

What it works out, so no skill repeats it:
  - the repo, the agent (api -> factory:be-dev, web -> factory:fe-dev) and the local clone (it must exist and be clean)
  - the build gate for the task's scope (main or its change request); hotfix tasks skip it
  - the binding contract: an open change request's full openapi.yaml, otherwise main's
  - the hotfix base branch (`Hotfix: vX.Y.Z` at the top of the issue), which must exist on GitHub
  - the mode files the developer must read: bug (label `bug`), hotfix, rebase, backport
  - for QA: the task behind the PR (`Closes #N`), the review depth (light -> MODEL: haiku) and the CI line
  - the visual check (web tasks that name SCR-NN screens; QA only on a full review): the screens, their wireframes,
    the screenshot folder and the dev-server port, plus the visual mode file
  - for the merge review: the head commit, the size and the stricter-review reasons (over 300 changed lines
    or any stricter-review reason -> MODEL: opus)
"""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
from contextlib import redirect_stdout

import gate

HOTFIX = re.compile(r"^\s*Hotfix:\s*(v\d+\.\d+\.\d+)", re.M)
CR = re.compile(r"Change request:\s*(CR-\d+)", re.I)
CLOSES = re.compile(r"(?i)\b(?:closes|fixes|resolves)\s+#(\d+)")


class Blocked(Exception):
    pass


def split_ref(ref: str) -> tuple[str, str, int, dict]:
    import ci
    if "#" not in ref:
        raise Blocked(f"'{ref}' is not a ref like api#12 or owner/repo#12")
    repo_arg, num = ref.rsplit("#", 1)
    repo, kind, cfg = ci.resolve(repo_arg)
    if kind not in ("api", "web"):
        raise Blocked(f"{repo} is not the api or web repo in .factory/config.json")
    return repo, kind, int(num), cfg


def issue(repo: str, n: int) -> dict:
    import ghx
    try:
        return ghx.issue(repo, n)
    except RuntimeError as e:
        raise Blocked(str(e))


def clone_of(kind: str, cfg: dict) -> str:
    path = (gate.ROOT / cfg["repos"][kind].get("path", "")).resolve()
    if not (path / ".git").exists():
        raise Blocked(f"the {kind} clone {path} is missing: clone it there first (see /factory:init)")
    out = subprocess.run(["git", "-C", str(path), "status", "--porcelain"], capture_output=True, text=True)
    if out.returncode != 0 or out.stdout.strip():
        raise Blocked(f"the {kind} clone {path} has uncommitted changes: commit or stash them first")
    if not os.environ.get("FACTORY_GH_FIXTURE"):
        subprocess.run(["git", "-C", str(path), "fetch", "-q", "origin"], capture_output=True, text=True)
    return str(path)


def scope_of(body: str) -> tuple[str | None, str]:
    """(open CR id or None, absolute path of the binding contract)."""
    state = gate.load()
    m = CR.search(body or "")
    if m:
        cr = m.group(1).upper()
        c = (state.get("changes") or {}).get(cr)
        if c and c.get("status") != "merged":
            return cr, str((gate.ROOT / "docs/factory/changes" / c["folder"] / "02-architecture/openapi.yaml").resolve())
    return None, str((gate.ROOT / "docs/factory/02-architecture/openapi.yaml").resolve())


def build_gate(cr: str | None) -> None:
    buf = io.StringIO()
    with redirect_stdout(buf):
        try:
            gate.cmd_check("build", gate.norm_scope(cr) if cr else gate.MAIN, soft=True)
        except SystemExit:
            pass
    out = buf.getvalue()
    if "GATE BLOCKED" in out:
        raise Blocked(" ".join(l.strip() for l in out.splitlines() if l.strip())[:400])


def mode_file(name: str) -> str:
    return f"Mode file: {(gate.PLUGIN_ROOT / 'agents' / 'modes' / f'{name}.md').as_posix()}"


def stack() -> str:
    cfg = json.loads(gate.CONFIG.read_text(encoding="utf-8"))
    return (gate.PLUGIN_ROOT / "stack" / f"{cfg.get('stack', 'dotnet-react-azure')}.md").as_posix()


def visual_lines(body: str, cr: str | None, n: int, who: str) -> list[str]:
    """The visual-check lines for a web task that names screens (who: 'web' for the developer, 'web-qa' for QA)."""
    import screens
    ids = screens.screens_in(body)
    if not ids:
        return []
    wf = screens.wireframes(ids, cr)
    shots = screens.shots_dir(f"{who}-{n}")
    rel = shots.relative_to(gate.ROOT).as_posix()
    port = screens.port_for(n) + (1 if who == "web-qa" else 0)
    return [f"> Visual check: screens {', '.join(ids)}. {mode_file('visual')}",
            "> Wireframes: " + "; ".join(f"{i} → `{wf[i].resolve().as_posix()}`" if wf[i] else f"{i} → (none found)"
                                         for i in ids),
            f"> Screenshots: `{shots.resolve().as_posix()}` (pass the browser `filename` as `{rel}/<name>.png`); "
            f"dev server port: {port}"]


def emit(agent: str, task: str, lines: list[str], model: str | None = None) -> None:
    print(f"AGENT: {agent}")
    if model:
        print(f"MODEL: {model}")
    print(f"TASK: {task}")
    print("PROMPT:")
    for line in lines:
        print(line)


def dev(ref: str, mode: str, ci_lines: list[str], extra: list[str]) -> None:
    repo, kind, n, cfg = split_ref(ref)
    i = issue(repo, n)
    body = i.get("body") or ""
    labels = {l.get("name") for l in i.get("labels") or []}
    hot = HOTFIX.search(body)
    cr, contract = scope_of(body)
    if not hot:
        build_gate(cr)
    clone = clone_of(kind, cfg)
    if hot and not os.environ.get("FACTORY_GH_FIXTURE"):
        h = subprocess.run(["git", "-C", clone, "ls-remote", "--heads", "origin", f"hotfix/{hot.group(1)}"],
                           capture_output=True, text=True)
        if not h.stdout.strip():
            raise Blocked(f"hotfix/{hot.group(1)} doesn't exist: run `/factory:hotfix {ref}` first")
    modes = []
    if mode in ("rebase", "backport"):
        modes.append(mode)
    if hot:
        modes.append("hotfix")
    if "bug" in labels or hot:
        modes.append("bug")
    what = {"backport": f"back-merge the hotfix for `{repo}#{n}` to `main` (mode: `backport`)",
            "rebase": f"rebase the PR for `{repo}#{n}` (mode: `rebase`)",
            "fix": f"address the QA review, comments and CI failures on the existing PR for `{repo}#{n}` (mode: `fix`)"
            }.get(mode, f"implement `{repo}#{n}` (new work)")
    lines = [f"> Task: {what}.",
             f"> Product repo (specs, read-only for you): `{gate.ROOT.resolve()}`",
             f"> Code repo clone: `{clone}` (GitHub: `{repo}`)",
             f"> Stack profile: `{stack()}`",
             f"> Binding contract: `{contract}`; change request: `{cr or 'none'}`"]
    if hot:
        lines.append(f"> Base branch: `hotfix/{hot.group(1)}`")
    for m in modes:
        lines.append(f"> {mode_file(m)}")
    if kind == "web" and mode in ("", "fix"):
        vis = visual_lines(body, cr, n, "web")
        if vis and mode == "":
            import health
            health.record("visual", task=f"{repo}#{n}".lower())
        lines += vis
    for c in ci_lines:
        lines.append(f"> CI failure: {c}")
    for e in extra:
        lines.append(f"> {e}")
    lines.append("> Follow your instructions exactly. Return at most 12 lines: the PR URL, a 2–3 line summary of the "
                 "changes, one line of test results, and anything you could not do.")
    emit(f"factory:{'be' if kind == 'api' else 'fe'}-dev", f"{repo}#{n}", lines)


def qa(ref: str, ci_line: str | None, full: bool = False) -> None:
    import tasks
    repo, kind, pr, cfg = split_ref(ref)
    view = tasks.pr_view(repo, pr)
    m = CLOSES.search(view.get("body") or "")
    task = f"{repo}#{m.group(1)}" if m else None
    body = issue(repo, int(m.group(1))).get("body", "") if m else ""
    cr, contract = scope_of(body)
    depth, why = ("FULL", "escalated by a light review") if full else tasks.triage(view)
    clone = clone_of(kind, cfg)
    base = view.get("baseRefName") or "main"
    lines = [f"> Review pull request `{repo}#{pr}`. Local clone: `{clone}`. Product repo with the specs: "
             f"`{gate.ROOT.resolve()}`. Stack profile: `{stack()}`.",
             f"> Check it against its linked task issue, the acceptance criteria, the binding contract (`{contract}`) and "
             "the test plan" + (f" (the open change request {cr}'s, in docs/factory/changes/)" if cr else "")
             + ", and post your review on the PR."]
    if base.startswith("hotfix/"):
        lines.append(f"> Hotfix PR: base `{base}`")
    if ci_line:
        lines.append(f"> CI: `{ci_line}`")
    import lessons
    known = lessons.by_key(repo)
    lines.append("> Lesson keys already used in this repo (reuse one for the same mistake): "
                 + (", ".join(sorted(known)[:30]) if known else "none yet"))
    if depth == "LIGHT":
        lines.append(f"> Review depth: light ({why})")
    elif kind == "web" and m:
        lines += visual_lines(body, cr, int(m.group(1)), "web-qa")
    import health
    health.record("escalate" if full else "qa", task=task, pr=f"{repo}#{pr}", depth=depth)
    emit("factory:qa-reviewer", task or f"{repo}#?", lines, "haiku" if depth == "LIGHT" else None)
    if not task:
        print("NOTE: the PR body has no `Closes #N`, so QA time can't be recorded on its task.")


def merge_review(ref: str, rng: str | None) -> None:
    import merge
    repo, kind, pr, cfg = split_ref(ref)
    view = merge.pr_view(repo, pr)
    m = CLOSES.search(view.get("body") or "")
    task = f"{repo}#{m.group(1)}" if m else None
    body = issue(repo, int(m.group(1))).get("body", "") if m else ""
    _cr, contract = scope_of(body)
    size = int(view.get("additions") or 0) + int(view.get("deletions") or 0)
    lines = [f"> Merge review of `{repo}#{pr}` at head commit `{view['headRefOid']}`.",
             f"> Product repo: `{gate.ROOT.resolve()}`; binding contract: `{contract}`; task: `{task or 'unknown'}`."]
    if rng:
        lines.append(f"> Re-review after rebase: `git range-diff {rng}`")
    try:
        extra = merge.extra_review(repo, pr, view)
    except (RuntimeError, ValueError):
        extra = ["the diff couldn't be read in advance: review it as a large PR"]
    if extra:
        lines.append("> Stricter review: " + "; ".join(extra) + ". Use the checklist under **Stricter review** in "
                     "your instructions.")
    emit("factory:merge-reviewer", task or f"{repo}#?", lines, "opus" if size > 300 or extra else None)


def cmd(args: list[str]) -> None:
    args = [a for a in args if a.strip()]

    def many(flag):
        return [args[i + 1] for i, a in enumerate(args[:-1]) if a == flag]

    def one(flag):
        v = many(flag)
        return v[-1] if v else None
    valued = ("--mode", "--ci", "--extra", "--range")
    flagged = {i + 1 for i, a in enumerate(args) if a in valued} | {i for i, a in enumerate(args) if a.startswith("--")}
    pos = [a for i, a in enumerate(args) if i not in flagged]
    try:
        if len(pos) >= 2 and pos[0] == "dev":
            dev(pos[1], (one("--mode") or "").lower(), many("--ci"), many("--extra"))
        elif len(pos) >= 2 and pos[0] == "qa":
            qa(pos[1], one("--ci"), "--full" in args)
        elif len(pos) >= 2 and pos[0] == "merge-review":
            merge_review(pos[1], one("--range"))
        else:
            print(__doc__)
            sys.exit(2)
    except Blocked as e:
        print(f"PROMPT BLOCKED: {e}")
    except (RuntimeError, ValueError, KeyError, OSError) as e:
        print(f"PROMPT BLOCKED: couldn't build the prompt ({e})")


if __name__ == "__main__":
    cmd(sys.argv[1:])
