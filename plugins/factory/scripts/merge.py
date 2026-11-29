#!/usr/bin/env python3
"""Auto-merge after an independent review, decided by script, never by the AI. Run through the gate.

  bash scripts/gate merge-review record <repo> <pr> approve|hold <sha> <reason…>
        the merge reviewer's verdict for that exact commit: posts the `factory/merge-review` commit status
        (GitHub's branch protection can require it) and a PR comment
  bash scripts/gate merge <repo> <pr>
        merges only if every rule holds, per the autonomy setting `auto_merge`:
          off      prints MERGE OFF; sends the "ready to merge" alert; you merge
          shadow   prints MERGE SHADOW (would merge | would hold: reasons), comments on the PR, logs it; you merge
          low      merges small low-risk PRs only (docs/tests, or front-end ≤ 150 lines)
          normal   merges anything that passes the rules
        Rules: open, not a draft, base main; CI green on the head commit; QA passed on that commit; the merge
        review approved that commit; not conflicting; no `hold` label; at most merge.max_lines (400) changed
        lines; no sensitive path; no deleted or skipped tests; main not broken.
        Then `gh pr merge --squash --match-head-commit <sha> --auto --delete-branch` and a PR comment saying why.
        Prints MERGED, MERGE SHADOW, MERGE HOLD: <reasons> or MERGE OFF.
  bash scripts/gate merge shadow-report        how shadow calls compare with what you did
  bash scripts/gate merge protect <repo>       print the command that makes GitHub require the review status
  bash scripts/gate rebase <repo> <pr>
        rebase a CONFLICTING PR onto main in a throwaway worktree; resolves contracts/openapi.yaml (main's)
        and CODEMAP.md (both sides) by rule; anything else (or a migration) prints REBASE NEEDS DEV.
        When only those files differ from what was reviewed, QA's and the merge review's approvals carry
        over to the new commit. Pushes with --force-with-lease.

Sensitive paths: the defaults below plus `merge.sensitive` (regex list) in .factory/config.json.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import ci
import gate
import limits
import notify

SENSITIVE = [
    r"^\.github/", r"(^|/)infra/", r"\.bicep$",                                         # CI and infra
    r"(^|/)[^/]*[Aa]uth[^/]*(/|$)", r"(^|/)Program\.cs$", r"(^|/)Middleware/",           # auth and security
    r"(?i)rate-?limit", r"(^|/)Validation/", r"(?i)(gdpr|personal-?data)",
    r"(^|/)Migrations/", r"ModelSnapshot\.cs$",                                          # database
    r"^\.factory/", r"^docs/factory/",                                                   # factory files
    r"(^|/)contracts/", r"openapi\.ya?ml$",                                              # API contract
    r"\.csproj$", r"Directory\.(Packages|Build)\.props$", r"(^|/)package(-lock)?\.json$",
    r"pnpm-lock\.yaml$", r"yarn\.lock$",                                                 # dependencies
    r"appsettings[^/]*\.json$", r"(^|/)\.env", r"vite\.config\.", r"(?i)cors",           # app configuration
    r"(^|/)\.gitattributes$", r"(^|/)\.gitignore$", r"CODEOWNERS$", r"(^|/)CLAUDE[^/]*\.md$", r"(^|/)\.claude/",
]
TEST_FILE = re.compile(r"(\.Tests?/|(^|/)tests?/|\.test\.[jt]sx?$|\.spec\.[jt]sx?$|(^|/)e2e/)")
SKIP_ADDED = re.compile(r"^\+.*(\[(Fact|Theory)\([^)]*Skip\s*=|\[Ignore|\b(it|test|describe)\.(skip|fixme)\(|\bx(it|describe)\()")
DOCS_TESTS = re.compile(r"(\.md$|(^|/)docs?/|\.Tests?/|(^|/)tests?/|\.test\.[jt]sx?$|\.spec\.[jt]sx?$|(^|/)e2e/)")
MECHANICAL = re.compile(r"(^|/)(openapi\.ya?ml|CODEMAP\.md)$")
CONTEXT = "factory/merge-review"
LOW_MAX_LINES = 150


def gh(args, ok=(0,)):
    if os.environ.get("FACTORY_GH_FIXTURE") and (args[:2] in (["pr", "comment"], ["pr", "merge"])
                                                 or (args[0] == "api" and "-f" in args)):
        with open(os.environ["FACTORY_GH_FIXTURE"] + ".calls", "a", encoding="utf-8") as f:  # tests: record writes
            f.write(" ".join(args).replace("\n", "\\n") + "\n")
        return ""
    return ci.gh(args, ok_codes=ok)


def cfg() -> dict:
    return json.loads(gate.CONFIG.read_text(encoding="utf-8"))


def mode() -> str:
    eff, _ = gate.effective_autonomy(cfg())
    return eff["auto_merge"]


def sensitive_patterns() -> list[re.Pattern]:
    extra = (cfg().get("merge") or {}).get("sensitive") or []
    return [re.compile(p) for p in SENSITIVE + list(extra)]


def pr_view(repo: str, pr: int) -> dict:
    return json.loads(gh(["pr", "view", str(pr), "--repo", repo, "--json",
                          "number,title,state,isDraft,baseRefName,headRefName,headRefOid,mergeable,labels,files,"
                          "additions,deletions,reviews"]))


def log_path(name: str) -> Path:
    return limits.home() / f"{name}-{limits.product()}.jsonl"


def append(name: str, rec: dict) -> None:
    p = log_path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(dict(rec, ts=limits.iso(limits.now_dt()))) + "\n")


def read_log(name: str) -> list[dict]:
    p = log_path(name)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def carried(repo: str, pr: int, sha: str) -> set:
    """Commits whose approvals count for `sha` (itself, plus the ones a mechanical rebase carried over)."""
    out, frontier = {sha}, {sha}
    recs = [r for r in read_log("carry") if r.get("repo") == repo and r.get("pr") == pr]
    while frontier:
        nxt = {r["old"] for r in recs if r["new"] in frontier} - out
        out |= nxt
        frontier = nxt
    return out


# ---------------------------------------------------------------- merge review

def cmd_record(repo: str, pr: int, verdict: str, sha: str, reason: str) -> None:
    if verdict not in ("approve", "hold"):
        print("Usage: gate merge-review record <repo> <pr> approve|hold <sha> <reason>")
        return
    head = pr_view(repo, pr)["headRefOid"]
    if not head.startswith(sha) or len(sha) < 7:
        print(f"MERGE REVIEW NOT RECORDED: {sha} is not the PR's head ({head[:12]}). Review the current head.")
        return
    state = "success" if verdict == "approve" else "failure"
    gh(["api", f"repos/{repo}/statuses/{head}", "-f", f"state={state}", "-f", f"context={CONTEXT}",
        "-f", f"description={('Approved: ' if verdict == 'approve' else 'Hold: ') + reason}"[:139]])
    body = f"## Merge review: {verdict.upper()}\nReviewed commit: {head}\n\n{reason}"
    gh(["pr", "comment", str(pr), "--repo", repo, "--body", body])
    append("merge-reviews", {"repo": repo, "pr": pr, "sha": head, "verdict": verdict, "reason": reason[:300]})
    notify.emit("merge-review", f"{'👍' if verdict == 'approve' else '✋'} merge review {verdict} on "
                f"{repo.split('/')[-1]}#{pr}", url=f"https://github.com/{repo}/pull/{pr}")
    print(f"MERGE REVIEW RECORDED: {verdict} on {head[:12]}")


def review_ok(repo: str, pr: int, head: str) -> bool:
    shas = carried(repo, pr, head)
    recs = [r for r in read_log("merge-reviews") if r.get("repo") == repo and r.get("pr") == pr and r.get("sha") in shas]
    if recs:
        return recs[-1]["verdict"] == "approve"
    try:  # also accept a status set elsewhere (another machine)
        st = json.loads(gh(["api", f"repos/{repo}/commits/{head}/status"]))
        return any(s.get("context") == CONTEXT and s.get("state") == "success" for s in st.get("statuses", []))
    except (RuntimeError, ValueError):
        return False


def qa_ok(view: dict, repo: str, pr: int) -> bool:
    labels = {l.get("name") for l in view.get("labels") or []}
    if "qa:passed" not in labels:
        return False
    shas = carried(repo, pr, view["headRefOid"])
    for rv in reversed(view.get("reviews") or []):
        body = rv.get("body") or ""
        if body.startswith("## QA verdict:"):
            m = re.search(r"Reviewed commit:\s*([0-9a-f]{7,40})", body)
            return bool(m and "PASSED" in body.splitlines()[0] and any(s.startswith(m.group(1)) or m.group(1).startswith(s) for s in shas))
    return False


# ---------------------------------------------------------------- merge

def diff_findings(repo: str, pr: int) -> list[str]:
    patch = gh(["pr", "diff", str(pr), "--repo", repo])
    out, current, deleted = [], None, False
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(\S+) b/(\S+)", line)
            current, deleted = (m.group(2) if m else None), False
        elif line.startswith("deleted file mode") and current and TEST_FILE.search(current):
            out.append(f"deletes test file {current}")
        elif SKIP_ADDED.search(line) and current:
            out.append(f"skips a test in {current}")
    return sorted(set(out))


def reasons_for(repo: str, pr: int, view: dict, kind: str | None) -> list[str]:
    r = []
    head = view["headRefOid"]
    if view.get("state") != "OPEN":
        r.append(f"PR is {view.get('state', '?').lower()}")
    if view.get("isDraft"):
        r.append("PR is a draft")
    if view.get("baseRefName") not in ("main", "master"):
        r.append(f"base is {view.get('baseRefName')} (hotfixes and back-merges are yours)")
    if view.get("mergeable") == "CONFLICTING":
        r.append("conflicts with main (run `gate rebase` first)")
    labels = {l.get("name") for l in view.get("labels") or []}
    if "hold" in labels:
        r.append("has the `hold` label")
    cs = ci.checks(repo, pr)
    if not cs:
        r.append("no CI checks")
    elif any(c.get("bucket") != "pass" for c in cs):
        r.append("CI not green on the head commit: " + ", ".join(f"{c['name']}={c.get('bucket')}" for c in cs if c.get("bucket") != "pass")[:120])
    if not qa_ok(view, repo, pr):
        r.append("QA hasn't passed this commit")
    if not review_ok(repo, pr, head):
        r.append("the merge review hasn't approved this commit")
    lines = int(view.get("additions") or 0) + int(view.get("deletions") or 0)
    max_lines = int((cfg().get("merge") or {}).get("max_lines", 400))
    if lines > max_lines:
        r.append(f"{lines} changed lines (limit {max_lines})")
    files = [f.get("path", "") for f in view.get("files") or []]
    pats = sensitive_patterns()
    sens = [f for f in files if any(p.search(f) for p in pats)]
    if sens:
        r.append("sensitive: " + ", ".join(sens[:4]) + (" …" if len(sens) > 4 else ""))
    r += diff_findings(repo, pr)
    if notify.run_state().get("main_broken"):
        r.append("main is broken")
    if mode() == "low" and not r:
        if not (all(DOCS_TESTS.search(f) for f in files) or (kind == "web" and lines <= LOW_MAX_LINES)):
            r.append(f"auto_merge is `low`: only docs/tests or front-end PRs up to {LOW_MAX_LINES} lines")
    return r


def cmd_merge(repo_arg: str, pr: int) -> None:
    repo, kind, _ = ci.resolve(repo_arg)
    m = mode()
    view = pr_view(repo, pr)
    head = view["headRefOid"]
    title = (view.get("title") or "")[:80]
    task = None
    short = f"{repo.split('/')[-1]}#{pr}"
    if m == "off":
        notify.alert("ready", f"{short} ready to merge: {title}", pr=f"{repo}#{pr}")
        print("MERGE OFF: auto_merge is off; the merge is yours (alert sent).")
        return
    reasons = reasons_for(repo, pr, view, kind)
    if m == "shadow":
        verdict = "would hold" if reasons else "would merge"
        append("shadow", {"repo": repo, "pr": pr, "sha": head, "verdict": verdict, "reasons": reasons})
        gh(["pr", "comment", str(pr), "--repo", repo, "--body",
            f"## Factory shadow merge: {verdict}\nCommit: {head}\n" + "".join(f"\n- {x}" for x in reasons)
            + "\n\n_Shadow mode: nothing was merged. The merge is yours._"])
        notify.alert("ready", f"{short} {title}\nShadow: {verdict}" + (": " + "; ".join(reasons) if reasons else ""),
                     pr=f"{repo}#{pr}")
        print(f"MERGE SHADOW: {verdict}" + (": " + "; ".join(reasons) if reasons else ""))
        return
    if reasons:
        notify.alert("needs-you", f"{short} not auto-merged: " + "; ".join(reasons), pr=f"{repo}#{pr}")
        print("MERGE HOLD: " + "; ".join(reasons))
        return
    gh(["pr", "merge", str(pr), "--repo", repo, "--squash", "--match-head-commit", head, "--auto", "--delete-branch"])
    gh(["pr", "comment", str(pr), "--repo", repo, "--body",
        f"## Factory auto-merge\nCommit: {head}\n\nMerged (squash) under `auto_merge: {m}`: CI green, QA passed and "
        "the merge review approved this commit; no sensitive paths, no deleted or skipped tests, main green."])
    append("auto-merges", {"repo": repo, "pr": pr, "sha": head, "title": title})
    notify.emit("merged", f"🔀 auto-merged {short}: {title}", url=f"https://github.com/{repo}/pull/{pr}")
    print(f"MERGED: {short} (squash, {head[:12]})")


def cmd_shadow_report() -> None:
    latest = {}
    for r in read_log("shadow"):
        latest[(r["repo"], r["pr"])] = r
    if not latest:
        print("SHADOW REPORT: no shadow calls yet.")
        return
    agree = total = 0
    rows = []
    for (repo, pr), r in sorted(latest.items()):
        try:
            v = json.loads(gh(["pr", "view", str(pr), "--repo", repo, "--json", "state,headRefOid,labels"]))
        except RuntimeError:
            continue
        labels = {l.get("name") for l in v.get("labels") or []}
        if v.get("state") == "MERGED":
            you = "merged as reviewed" if v.get("headRefOid") == r["sha"] else "changed it, then merged"
        elif v.get("state") == "CLOSED":
            you = "closed it"
        elif "hold" in labels:
            you = "put it on hold"
        else:
            continue  # still open: no decision yet
        total += 1
        ok = (r["verdict"] == "would merge") == (you == "merged as reviewed")
        agree += ok
        rows.append(f"  {repo.split('/')[-1]}#{pr}: shadow {r['verdict']}, you {you}{'' if ok else '  ← differs'}")
    print(f"SHADOW REPORT: {agree}/{total} calls match what you did" + (f" ({round(agree / total * 100)}%)" if total else ""))
    for row in rows[-20:]:
        print(row)


def cmd_protect(repo_arg: str) -> None:
    repo, _k, _c = ci.resolve(repo_arg)
    body = {"required_status_checks": {"strict": False, "contexts": [CONTEXT, "build-test"]},
            "enforce_admins": False, "required_pull_request_reviews": None, "restrictions": None}
    print("MERGE PROTECT: run this yourself (it changes the repo's branch protection). Replace `build-test` with your "
          "CI's test job names if they differ:")
    print(f"  echo '{json.dumps(body)}' | gh api -X PUT repos/{repo}/branches/main/protection --input -")
    print("GitHub then refuses a merge without the factory's review status. As the repo admin you can still merge "
          "your own PRs (enforce_admins is off).")


# ---------------------------------------------------------------- rebase

def git(args, cwd, ok=False, env=None):
    p = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env)
    if p.returncode != 0 and not ok:
        raise RuntimeError(f"git {' '.join(args)}: {p.stderr.strip()[:300]}")
    return p


def normalized_diff(wt: Path, base: str, head: str) -> str:
    out = git(["diff", "-U0", "--no-color", base, head], wt).stdout
    keep, skip = [], False
    for line in out.splitlines():
        if line.startswith("diff --git "):
            skip = bool(MECHANICAL.search(line.split(" b/")[-1]))
        if skip or line.startswith(("@@", "index ")):
            continue
        keep.append(line)
    return "\n".join(keep)


def cmd_rebase(repo_arg: str, pr: int) -> None:
    repo, kind, c = ci.resolve(repo_arg)
    if kind not in ("api", "web"):
        raise RuntimeError(f"{repo} is not the api or web repo")
    clone = (gate.ROOT / c["repos"][kind].get("path", "")).resolve()
    view = pr_view(repo, pr)
    if view.get("mergeable") != "CONFLICTING":
        print(f"REBASE: not needed (mergeable: {view.get('mergeable')}); being behind main is fine.")
        return
    branch, base, old = view["headRefName"], view.get("baseRefName") or "main", view["headRefOid"]
    if branch in ("main", "master") or branch.startswith(("hotfix/", "spike/")):
        raise RuntimeError(f"refusing to rewrite {branch}")
    wt = clone.parent / ".factory-worktrees" / f"rebase-{kind}-{pr}"
    git(["fetch", "-q", "origin", base, branch], clone)
    if wt.exists():
        git(["worktree", "remove", "--force", str(wt)], clone, ok=True)
    git(["worktree", "add", "-q", "--detach", str(wt), f"origin/{branch}"], clone)
    env = dict(os.environ, GIT_EDITOR="true")
    resolved = []
    try:
        old_base = git(["merge-base", f"origin/{base}", "HEAD"], wt).stdout.strip()
        git(["config", "rerere.enabled", "true"], wt)
        p = git(["rebase", f"origin/{base}"], wt, ok=True, env=env)
        for _ in range(50):
            if p.returncode == 0:
                break
            conflicted = [f for f in git(["diff", "--name-only", "--diff-filter=U"], wt).stdout.splitlines() if f]
            if not conflicted:
                p = git(["rebase", "--continue"], wt, ok=True, env=env)
                continue
            hard = [f for f in conflicted if not MECHANICAL.search(f)]
            if hard:
                git(["rebase", "--abort"], wt, ok=True)
                mig = any(re.search(r"Migrations/|ModelSnapshot", f) for f in hard)
                print("REBASE NEEDS DEV: " + ", ".join(hard[:6]) + (" (migrations: regenerate with dotnet ef, never hand-merge)" if mig else "")
                      + f". Dispatch the developer in rebase mode for {repo}#{pr}.")
                return
            for f in conflicted:
                if f.endswith("CODEMAP.md"):
                    parts = {}
                    for stage in (1, 2, 3):
                        q = git(["show", f":{stage}:{f}"], wt, ok=True)
                        parts[stage] = q.stdout if q.returncode == 0 else ""
                    with tempfile.TemporaryDirectory() as td:
                        paths = {}
                        for stage, text in parts.items():
                            paths[stage] = Path(td) / f"{stage}"
                            paths[stage].write_text(text, encoding="utf-8", newline="")
                        merged = git(["merge-file", "--union", "-p", str(paths[2]), str(paths[1]), str(paths[3])], wt, ok=True).stdout
                    (wt / f).write_text(merged, encoding="utf-8", newline="")
                else:  # the contract: during a rebase, "ours" is main
                    git(["checkout", "--ours", "--", f], wt)
                git(["add", "--", f], wt)
                resolved.append(f)
            p = git(["rebase", "--continue"], wt, ok=True, env=env)
        else:
            git(["rebase", "--abort"], wt, ok=True)
            raise RuntimeError("rebase did not finish")
        new = git(["rev-parse", "HEAD"], wt).stdout.strip()
        same = normalized_diff(wt, old_base, old) == normalized_diff(wt, f"origin/{base}", new)
        git(["push", "-q", f"--force-with-lease=refs/heads/{branch}:{old}", "origin", f"HEAD:refs/heads/{branch}"], wt)
    finally:
        git(["worktree", "remove", "--force", str(wt)], clone, ok=True)
    note = f"resolved by rule: {', '.join(sorted(set(resolved)))}" if resolved else "no conflicts left"
    if same:
        append("carry", {"repo": repo, "pr": pr, "old": old, "new": new})
        try:
            gh(["api", f"repos/{repo}/statuses/{new}", "-f", "state=success", "-f", f"context={CONTEXT}",
                "-f", f"description=Carried over from {old[:7]}: mechanical rebase"])
        except RuntimeError:
            pass
        print(f"REBASE: pushed {new[:12]} ({note}); the change is the same as reviewed, so QA's and the merge "
              "review's approvals carry over. Wait for CI again.")
    else:
        print(f"REBASE: pushed {new[:12]} ({note}); the change differs from what was reviewed: re-run the merge review "
              f"on `git range-diff {old[:12]}...{new[:12]}`, then wait for CI.")


# ---------------------------------------------------------------- entry points

def _pos(args):
    return [a for a in args if not a.startswith("--")]


def cmd(args: list[str]) -> None:
    args = [a for a in args if a.strip()]
    pos = _pos(args)
    try:
        if pos and pos[0] == "shadow-report":
            cmd_shadow_report()
        elif pos and pos[0] == "protect" and len(pos) > 1:
            cmd_protect(pos[1])
        elif len(pos) >= 2 and pos[1].lstrip("#").isdigit():
            cmd_merge(pos[0], int(pos[1].lstrip("#")))
        else:
            print(__doc__)
            sys.exit(2)
    except (RuntimeError, ValueError, KeyError, OSError) as e:
        print(f"MERGE UNAVAILABLE: {e}; nothing merged.")


def cmd_review(args: list[str]) -> None:
    args = [a for a in args if a.strip()]
    try:
        if len(args) >= 5 and args[0] == "record" and args[2].lstrip("#").isdigit():
            repo, _k, _c = ci.resolve(args[1])
            cmd_record(repo, int(args[2].lstrip("#")), args[3].lower(), args[4], " ".join(args[5:]) or "(no reason)")
        else:
            print("Usage: gate merge-review record <repo> <pr> approve|hold <sha> <reason>")
            sys.exit(2)
    except (RuntimeError, ValueError, KeyError, OSError) as e:
        print(f"MERGE REVIEW NOT RECORDED: {e}")


def cmd_rebase_entry(args: list[str]) -> None:
    pos = _pos([a for a in args if a.strip()])
    try:
        if len(pos) >= 2 and pos[1].lstrip("#").isdigit():
            cmd_rebase(pos[0], int(pos[1].lstrip("#")))
        else:
            print("Usage: gate rebase <repo> <pr>")
            sys.exit(2)
    except (RuntimeError, ValueError, KeyError, OSError) as e:
        print(f"REBASE FAILED: {e}; nothing pushed.")


if __name__ == "__main__":
    cmd(sys.argv[1:])
