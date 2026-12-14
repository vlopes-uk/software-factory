#!/usr/bin/env python3
"""The regression test of a bug fix is locked once it is committed failing, so the fix can't weaken it.
Run through the gate.

  bash scripts/gate bug lock <task ref> <worktree> <test file…>
        the developer, right after committing the failing test (`test: reproduce BUG-NNN`): records each file's
        content (git blob) at that commit, with the branch. From then on the hook refuses edits to those files on
        that branch, and `gate merge` refuses a PR whose copy differs.
  bash scripts/gate bug check <repo> <pr>     QA and the merge rules: LOCK OK | LOCK BROKEN: <file …> | LOCK NONE
  bash scripts/gate bug locks                 list the locks
  bash scripts/gate bug unlock <task ref>     human-only: the test itself was wrong (the hook refuses agents)

Locks live in <product repo>/.factory/test-locks.json, written only by the gate. Contents are compared by blob,
so a rebase keeps the lock valid as long as the test file is unchanged.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import gate

LOCKS = gate.ROOT / ".factory" / "test-locks.json"


def read() -> dict:
    try:
        return json.loads(LOCKS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write(locks: dict) -> None:
    LOCKS.parent.mkdir(parents=True, exist_ok=True)
    LOCKS.write_text(json.dumps(locks, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def task_key(ref: str) -> str:
    import ci
    if "#" not in ref:
        raise RuntimeError(f"'{ref}' is not a task ref like api#12 or owner/repo#12")
    repo, num = ref.rsplit("#", 1)
    full, _kind, _cfg = ci.resolve(repo)
    return f"{full}#{int(num)}"


def git(wt: Path, *args: str) -> tuple[int, str]:
    p = subprocess.run(["git", "-C", str(wt), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    return p.returncode, p.stdout.strip()


def lock(ref: str, worktree: str, files: list[str]) -> None:
    key = task_key(ref)
    wt = Path(worktree).expanduser().resolve()
    code, top = git(wt, "rev-parse", "--show-toplevel")
    if code != 0:
        print(f"LOCK FAILED: {wt} is not a git worktree")
        return
    _, branch = git(wt, "rev-parse", "--abbrev-ref", "HEAD")
    _, head = git(wt, "rev-parse", "HEAD")
    blobs, problems = {}, []
    for f in files:
        rel = Path(f).expanduser()
        rel = rel.resolve().relative_to(Path(top).resolve()) if rel.is_absolute() else rel
        rel_s = rel.as_posix()
        code, blob = git(wt, "rev-parse", f"HEAD:{rel_s}")
        if code != 0:
            problems.append(f"{rel_s} isn't committed at HEAD")
            continue
        if git(wt, "diff", "--quiet", "HEAD", "--", rel_s)[0] != 0:
            problems.append(f"{rel_s} has uncommitted changes")
            continue
        blobs[rel_s] = blob
    if problems or not blobs:
        print("LOCK FAILED: " + ("; ".join(problems) or "no test files given") + ". Commit the failing test first.")
        return
    locks = read()
    locks[key] = {"branch": branch, "commit": head, "files": blobs, "locked_at": gate.now()}
    write(locks)
    print(f"LOCKED {key} on {branch} at {head[:7]}: " + ", ".join(blobs) + ". Fix the code, not the test: edits "
          "to these files are refused, and a PR that changes them won't merge.")


def lock_for(repo: str, view: dict) -> tuple[str | None, dict | None]:
    m = re.search(r"(?i)\b(?:closes|fixes|resolves)\s+#(\d+)", view.get("body") or "")
    if not m:
        return None, None
    key = f"{repo}#{m.group(1)}"
    return key, read().get(key)


def broken(repo: str, view: dict) -> list[str] | None:
    """None when no lock applies; otherwise the locked files whose content at the PR head differs."""
    import ci
    _key, lk = lock_for(repo, view)
    if not lk:
        return None
    head = view.get("headRefOid") or ""
    bad = []
    for path, blob in lk["files"].items():
        try:
            got = json.loads(ci.gh(["api", f"repos/{repo}/contents/{path}?ref={head}", "--jq", "{sha: .sha}"]))
            if got.get("sha") != blob:
                bad.append(f"{path} (changed)")
        except (RuntimeError, ValueError):
            bad.append(f"{path} (missing or unreadable)")
    return bad


def check(repo_arg: str, pr: int) -> None:
    import ci
    import merge
    repo, _kind, _cfg = ci.resolve(repo_arg)
    view = merge.pr_view(repo, pr)
    bad = broken(repo, view)
    if bad is None:
        print("LOCK NONE: no locked regression test for this PR's task")
    elif bad:
        print("LOCK BROKEN: the locked regression test changed after it was committed failing: " + ", ".join(bad))
    else:
        print("LOCK OK: the regression test is unchanged since it was locked")


def locked_paths() -> list[tuple[str, str, str]]:
    """(task, branch, relative path) for every lock: the hook's view."""
    return [(k, v.get("branch", ""), p) for k, v in read().items() for p in v.get("files", {})]


def cmd(args: list[str]) -> None:
    sub = args[0] if args else ""
    try:
        if sub == "lock" and len(args) >= 4:
            lock(args[1], args[2], args[3:])
        elif sub == "check" and len(args) == 3:
            check(args[1], int(args[2].lstrip("#")))
        elif sub == "locks":
            locks = read()
            print(f"LOCKS: {len(locks)}")
            for k, v in sorted(locks.items()):
                print(f"  {k} on {v.get('branch')} at {v.get('commit', '')[:7]}: " + ", ".join(v.get("files", {})))
        elif sub == "unlock" and len(args) == 2:
            key = task_key(args[1])
            locks = read()
            if locks.pop(key, None) is None:
                print(f"UNLOCK: {key} has no lock")
            else:
                write(locks)
                print(f"UNLOCKED {key}: its regression test may be edited again.")
        else:
            print(__doc__)
            sys.exit(2)
    except (RuntimeError, ValueError) as e:
        print(f"BUG LOCK ERROR: {e}")


if __name__ == "__main__":
    cmd(sys.argv[1:])
