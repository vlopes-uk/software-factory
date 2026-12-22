#!/usr/bin/env python3
"""Mistakes QA finds twice become a line in the code repo's CLAUDE.md. Run through the gate.

  bash scripts/gate lessons record <repo> <pr> <key> <one-line lesson…>
        QA, for each required change a CLAUDE.md rule would prevent: key = short kebab-case name of the mistake
        (reuse a known key for the same mistake). The second PR with the same key in a repo makes it due.
  bash scripts/gate lessons keys <repo>      the keys already used in that repo (QA's prompt lists them)
  bash scripts/gate lessons list             every key: how often, in which PRs, and its status
  bash scripts/gate lessons pr [<repo>]      open (or add to) the repo's lessons PR for the due keys: one line each
        under "## Things agents get wrong" in its CLAUDE.md. CLAUDE.md is always yours to merge. The watcher runs
        this in assisted and autonomous modes; in manual it only tells you.

Records: <product repo>/.factory/lessons.jsonl (what QA found) and .factory/lessons-state.json (proposed, merged or
declined keys), both written only by the gate. A key you decline (lessons PR closed unmerged) isn't proposed again.
No tokens: the PR is made by script.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import gate

LOG = gate.ROOT / ".factory" / "lessons.jsonl"
STATE = gate.ROOT / ".factory" / "lessons-state.json"
KEY = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+){0,6}$")
SECTION = "## Things agents get wrong"
BRANCH = "factory/lessons"
DUE_AT = 2
LONG = 15  # lessons in the section before the PR suggests pruning


# ---------------------------------------------------------------- records

def records() -> list[dict]:
    out = []
    try:
        for line in LOG.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(json.loads(line))
    except (OSError, ValueError):
        pass
    return out


def state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def resolve(repo_arg: str) -> tuple[str, str | None]:
    import ci
    full, kind, _cfg = ci.resolve(repo_arg)
    return full, kind


def by_key(repo: str) -> dict[str, dict]:
    """key -> {prs: sorted PR numbers, text: the latest lesson text}."""
    out: dict[str, dict] = {}
    for r in records():
        if r.get("repo") != repo:
            continue
        k = out.setdefault(r["key"], {"prs": set(), "text": ""})
        k["prs"].add(int(r["pr"]))
        k["text"] = r.get("text") or k["text"]
    for v in out.values():
        v["prs"] = sorted(v["prs"])
    return out


def due(repo: str) -> dict[str, dict]:
    st = state().get(repo, {})
    return {k: v for k, v in by_key(repo).items() if len(v["prs"]) >= DUE_AT and k not in st}


def record(repo_arg: str, pr: int, key: str, text: str) -> None:
    repo, _ = resolve(repo_arg)
    key = key.strip().lower()
    if not KEY.match(key):
        print(f"LESSON REFUSED: '{key}' isn't a short kebab-case key (for example problemdetails-missing)")
        return
    text = " ".join(text.split())
    if not text:
        print("LESSON REFUSED: give the lesson as one line (what to do, not what went wrong)")
        return
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"at": gate.now(), "repo": repo, "pr": pr, "key": key, "text": text[:240]}) + "\n")
    k = by_key(repo)[key]
    st = state().get(repo, {}).get(key)
    if st:
        print(f"LESSON RECORDED: {key} ({len(k['prs'])} PRs; already {st['status']})")
    elif len(k["prs"]) >= DUE_AT:
        print(f"LESSON DUE: {key} (PRs {', '.join('#' + str(p) for p in k['prs'])}): the watcher opens a lessons PR "
              "for CLAUDE.md")
    else:
        print(f"LESSON RECORDED: {key} (first time in {repo})")


# ---------------------------------------------------------------- the lessons PR

def gh(args: list[str]) -> str:
    fx = os.environ.get("FACTORY_GH_FIXTURE")
    if fx and args[:2] in (["pr", "create"], ["pr", "edit"], ["pr", "comment"]):
        with open(fx + ".calls", "a", encoding="utf-8") as f:
            f.write(" ".join(args).replace("\n", "\\n") + "\n")
        return f"https://github.com/{args[args.index('--repo') + 1]}/pull/99\n"
    import ci
    return ci.gh(args)


def git(cwd: Path, *args: str, check: bool = True) -> str:
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:3])}: {(p.stderr or p.stdout).strip()[:200]}")
    return p.stdout.strip()


def refresh(repo: str, st: dict) -> int | None:
    """Update proposed keys from their PR's state; returns the open lessons PR number, if any."""
    open_pr = None
    for key, v in st.get(repo, {}).items():
        if v.get("status") != "proposed":
            continue
        try:
            s = json.loads(gh(["pr", "view", str(v["pr"]), "--repo", repo, "--json", "state"])).get("state")
        except (RuntimeError, ValueError):
            s = "OPEN"
        if s == "MERGED":
            v["status"] = "merged"
        elif s == "CLOSED":
            v["status"] = "declined"
        else:
            open_pr = v["pr"]
    return open_pr


def add_lines(text: str, items: dict[str, dict]) -> tuple[str, int]:
    """CLAUDE.md with one line per new lesson under SECTION (created at the end when missing);
    returns the text and how many lessons the section holds now."""
    lines = text.rstrip("\n").splitlines() if text.strip() else []
    if SECTION not in lines:
        lines += ["", SECTION]
    i = lines.index(SECTION) + 1
    end = next((j for j in range(i, len(lines)) if lines[j].startswith("## ")), len(lines))
    new = [f"- {v['text']} (`lesson: {k}`)" for k, v in items.items() if f"lesson: {k}`" not in text]
    while end > i and not lines[end - 1].strip():
        end -= 1
    lines[end:end] = new
    count = sum(1 for l in lines[i:end + len(new)] if l.startswith("- "))
    return "\n".join(lines) + "\n", count


def open_pr(repo_arg: str) -> str:
    import ci
    import notify
    repo, kind = resolve(repo_arg)
    items = due(repo)
    st = state()
    current = refresh(repo, st)
    save_state(st)
    if not items:
        return f"LESSONS: nothing due in {repo}"
    cfg = json.loads(gate.CONFIG.read_text(encoding="utf-8"))
    clone = (gate.ROOT / cfg["repos"][kind].get("path", "")).resolve()
    if not (clone / ".git").exists():
        return f"LESSONS FAILED: the {kind} clone {clone} is missing"
    git(clone, "fetch", "-q", "origin")
    wt = clone.parent / ".factory-worktrees" / f"lessons-{kind}"
    if wt.exists():
        git(clone, "worktree", "remove", "--force", str(wt), check=False)
    on_github = (git(clone, "ls-remote", "origin", f"refs/heads/{BRANCH}").split() or [""])[0]
    base = f"origin/{BRANCH}" if current and on_github else "origin/main"
    git(clone, "worktree", "add", "-q", "-B", BRANCH, str(wt), base)
    reserved = False
    try:
        f = wt / "CLAUDE.md"
        text = f.read_text(encoding="utf-8") if f.exists() else ""
        new_text, count = add_lines(text, items)
        if new_text == text:
            return f"LESSONS: {repo}'s CLAUDE.md already has them"
        f.write_text(new_text, encoding="utf-8", newline="\n")
        git(wt, "add", "CLAUDE.md")
        git(wt, "commit", "-q", "-m", "docs(claude): lessons from QA reviews (" + ", ".join(items) + ")")
        if not ci.slot_free():  # last, so that only a real push takes a slot
            return "LESSONS WAITING: no CI slot free; next cycle"
        reserved = True
        # The lease names what GitHub has now ("" = no such branch). Without it git compares with the clone's
        # origin/factory/lessons, which outlives a merged PR's deleted branch: "stale info", refused every time.
        git(wt, "push", "-q", f"--force-with-lease={BRANCH}:{on_github}", "-u", "origin", BRANCH)
        body = ("Mistakes QA found in more than one PR, as rules for the agents in `CLAUDE.md`:\n\n"
                + "\n".join(f"- `{k}`: {v['text']} (PRs {', '.join('#' + str(p) for p in v['prs'])})"
                            for k, v in items.items())
                + "\n\nCLAUDE.md is always yours to merge. Close this PR to decline: those keys won't be proposed "
                  "again." + (f"\n\n⚠️ The section now has {count} lessons: consider pruning old ones." if count > LONG
                              else ""))
        if current:
            gh(["pr", "comment", str(current), "--repo", repo, "--body", "Added: " + ", ".join(items)])
            num, url = current, f"https://github.com/{repo}/pull/{current}"
        else:
            url = gh(["pr", "create", "--repo", repo, "--base", "main", "--head", BRANCH, "--title",
                      "lessons: CLAUDE.md rules from QA reviews", "--body", body]).strip().splitlines()[-1]
            num = int(url.rstrip("/").rsplit("/", 1)[-1])
        reserved = False  # its CI run uses the slot
    finally:
        if reserved:
            ci.release()
        git(clone, "worktree", "remove", "--force", str(wt), check=False)
    st = state()
    for k in items:
        st.setdefault(repo, {})[k] = {"status": "proposed", "pr": num, "at": gate.now()}
    save_state(st)
    notify.alert("approval", f"Lessons for {kind}'s CLAUDE.md ({', '.join(items)}): review and merge on GitHub",
                 url=url)
    return f"LESSONS PR {repo}#{num}: " + ", ".join(items)


def due_repos() -> list[str]:
    return sorted({r["repo"] for r in records() if due(r["repo"])})


def cmd(args: list[str]) -> None:
    sub = args[0] if args else ""
    try:
        if sub == "record" and len(args) >= 5:
            record(args[1], int(args[2].lstrip("#")), args[3], " ".join(args[4:]))
        elif sub == "keys" and len(args) == 2:
            repo, _ = resolve(args[1])
            ks = by_key(repo)
            print(f"LESSON KEYS {repo}: " + ("; ".join(f"{k} ({v['text'][:60]})" for k, v in sorted(ks.items()))
                                             or "none yet"))
        elif sub == "list":
            st = state()
            repos = sorted({r["repo"] for r in records()})
            print(f"LESSONS: {sum(len(by_key(r)) for r in repos)} keys")
            for r in repos:
                for k, v in sorted(by_key(r).items()):
                    s = st.get(r, {}).get(k, {})
                    status = s.get("status") or ("due" if len(v["prs"]) >= DUE_AT else "seen once")
                    print(f"  {r} {k}: {len(v['prs'])} PRs ({', '.join('#' + str(p) for p in v['prs'])}), {status}"
                          + (f" #{s['pr']}" if s.get("pr") else ""))
        elif sub == "pr":
            targets = [args[1]] if len(args) > 1 else due_repos()
            if not targets:
                print("LESSONS: nothing due")
            for t in targets:
                print(open_pr(t))
        else:
            print(__doc__)
            sys.exit(2)
    except (RuntimeError, ValueError, KeyError) as e:
        print(f"LESSONS FAILED: {e}")


if __name__ == "__main__":
    cmd(sys.argv[1:])
