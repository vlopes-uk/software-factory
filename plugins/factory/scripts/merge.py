#!/usr/bin/env python3
"""Merging, decided by script, never by the AI. Run through the gate.

  bash scripts/gate merge <repo> <pr>
        what happens to a PR that is ready (QA passed, CI green), by mode:
          manual       the merge is yours on GitHub: prints MERGE YOURS and sends a "ready" alert
          assisted     checks the rules, then asks for your OK (phone OK / Hold, or /factory:ok in VS Code):
                       prints MERGE ASK (or MERGE HOLD: <reasons>)
          autonomous   checks the rules including the independent merge review, and merges:
                       prints MERGED, MERGE QUEUED (GitHub merges once its required checks pass) or MERGE HOLD;
                       with `merge off` it asks you instead, like assisted
        Rules (the same for an auto-merge and for your OK): open, not a draft, base main; CI green on the head
        commit; QA passed on that commit; not conflicting; no `hold` label; no deleted or skipped tests; a bug
        fix's locked regression test unchanged (gate bug lock); main not broken; size and sensitive paths as below. An auto-merge also needs the merge review's APPROVE for that
        commit; your OK replaces it.
        Size and sensitive paths with `merge_relaxed` on (the default; /factory:autonomy set merge_relaxed off
        restores the strict rules):
          - only production code counts toward the size: tests, lockfiles, docs, translations and generated
            files don't. Up to merge.max_lines (400) code lines merges as usual; up to merge.review_max_lines
            (1500) merges after the stricter merge review (Opus, extra checklist); more is yours.
          - HARD paths are always yours: CI/infra, auth and security, the contract, factory and agent files,
            CODEOWNERS, .env, production app settings, and destructive or edited migrations.
          - REVIEWABLE paths get the stricter merge review instead: Program.cs, Middleware/, Validation/,
            dependencies and lockfiles, other app settings, vite.config, .gitignore/.gitattributes, new
            migrations that only add, and tests of a HARD area (for example tests/**/Auth/).
        With `merge_relaxed` off: at most merge.max_lines changed lines (all files) and no sensitive path at all.
        Merges with `gh pr merge --squash --match-head-commit <sha> --auto --delete-branch` and a PR comment.
  bash scripts/gate merge-review record <repo> <pr> approve|hold <sha> <reason…>
        the merge reviewer's verdict for that exact commit, recorded only while the task's `review` timer runs
        (/factory:build starts it around the merge-reviewer dispatch): posts the `factory/merge-review` commit
        status (branch protection can require it) and a PR comment
  bash scripts/gate merge protect <repo>       print the command that makes GitHub require the review status
  bash scripts/gate rebase <repo> <pr>
        rebase a CONFLICTING PR onto main in a throwaway worktree; resolves contracts/openapi.yaml (main's)
        and CODEMAP.md (both sides) by rule; anything else (or a migration) prints REBASE NEEDS DEV.
        When only those files differ from what was reviewed, QA's and the merge review's approvals carry
        over to the new commit. Pushes with --force-with-lease.

Sensitive paths: the defaults below plus `merge.sensitive` (regex list) in .factory/config.json. Merges that
touch them are always yours, on GitHub.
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

# Always yours (with merge_relaxed on, a test file under one of these is REVIEWABLE instead).
HARD = [
    r"^\.github/", r"(^|/)infra/", r"\.bicep$",                                         # CI and infra
    r"(^|/)[^/]*[Aa]uth[^/]*(/|$)", r"(?i)rate-?limit", r"(?i)(gdpr|personal-?data)",     # auth and security
    r"(?i)cors",
    r"(^|/)Migrations/", r"ModelSnapshot\.cs$",                                          # database (new additive
                                                                                         # migrations: REVIEWABLE)
    r"^\.factory/", r"^docs/factory/",                                                   # factory files
    r"(^|/)contracts/", r"openapi\.ya?ml$",                                              # API contract
    r"(^|/)\.env", r"appsettings\.Production[^/]*\.json$",                               # secrets, prod config
    r"CODEOWNERS$", r"(^|/)CLAUDE[^/]*\.md$", r"(^|/)\.claude/",                          # repo and agent rules
]
# The stricter merge review may approve these (with merge_relaxed on).
REVIEWABLE = [
    r"(^|/)Program\.cs$", r"(^|/)Middleware/", r"(^|/)Validation/",                     # wiring and validation
    r"\.csproj$", r"Directory\.(Packages|Build)\.props$", r"(^|/)package(-lock)?\.json$",
    r"pnpm-lock\.yaml$", r"yarn\.lock$", r"packages\.lock\.json$",                      # dependencies
    r"appsettings[^/]*\.json$", r"vite\.config\.",                                       # app configuration
    r"(^|/)\.gitattributes$", r"(^|/)\.gitignore$",                                      # repo plumbing
]
SENSITIVE = HARD + REVIEWABLE  # merge_relaxed off: every one of them is yours
TEST_FILE = re.compile(r"(\.Tests?/|(^|/)tests?/|\.test\.[jt]sx?$|\.spec\.[jt]sx?$|(^|/)e2e/)")
SKIP_ADDED = re.compile(r"^\+.*(\[(Fact|Theory)\([^)]*Skip\s*=|\[Ignore|\b(it|test|describe)\.(skip|fixme)\(|\bx(it|describe)\()")
# The one allowed e2e skip: a mock-only (or live-only) test guarded on BASE_URL. Removed before SKIP_ADDED runs.
BASE_URL_GUARD = re.compile(r"\b(test\.(skip|fixme)|it\.skip|describe\.skip)\(\s*!!?process\.env\.BASE_URL\s*,")
# Lines that don't count toward the size with merge_relaxed on: tests, docs, translations, lockfiles, generated files.
NOT_CODE = re.compile(r"(\.Tests?/|(^|/)tests?/|\.test\.[jt]sx?$|\.spec\.[jt]sx?$|(^|/)e2e/|\.md$|(^|/)docs?/|"
                      r"(^|/)locales?/|(^|/)i18n/|package-lock\.json$|pnpm-lock\.yaml$|yarn\.lock$|"
                      r"packages\.lock\.json$|\.Designer\.cs$|ModelSnapshot\.cs$|\.g\.cs$|\.snap$|"
                      r"(^|/)__snapshots__/)")
MIGRATION = re.compile(r"(^|/)Migrations/")
MIGRATION_CODE = re.compile(r"(^|/)Migrations/(?!.*(\.Designer\.cs|ModelSnapshot\.cs)$).*\.cs$")
# Operations in a migration's Up() that change or remove existing data or schema.
DESTRUCTIVE_OP = re.compile(r"\b(Drop(Table|Column|Index|ForeignKey|PrimaryKey|UniqueConstraint|CheckConstraint|Schema|"
                            r"Sequence)|Rename(Table|Column|Index)|AlterColumn|AlterTable|AlterSequence|Sql)\s*\(")
MECHANICAL = re.compile(r"(^|/)(openapi\.ya?ml|CODEMAP\.md)$")
CONTEXT = "factory/merge-review"


def gh(args, ok=(0,)):
    if os.environ.get("FACTORY_GH_FIXTURE") and (args[:2] in (["pr", "comment"], ["pr", "merge"], ["pr", "edit"])
                                                 or (args[0] == "api" and "-f" in args)):
        with open(os.environ["FACTORY_GH_FIXTURE"] + ".calls", "a", encoding="utf-8") as f:  # tests: record writes
            f.write(" ".join(args).replace("\n", "\\n") + "\n")
        return ""
    return ci.gh(args, ok_codes=ok)


def cfg() -> dict:
    return json.loads(gate.CONFIG.read_text(encoding="utf-8"))


def settings() -> dict:
    eff, _ = gate.effective_autonomy(cfg())
    return eff


def sensitive_files(files: list[str]) -> list[str]:
    pats = sensitive_patterns()
    return [f for f in files if any(p.search(f) for p in pats)]


def sensitive_patterns() -> list[re.Pattern]:
    extra = (cfg().get("merge") or {}).get("sensitive") or []
    return [re.compile(p) for p in SENSITIVE + list(extra)]


def hard_patterns() -> list[re.Pattern]:
    extra = (cfg().get("merge") or {}).get("sensitive") or []  # your additions are always yours
    return [re.compile(p) for p in HARD + list(extra)]


def classify(files: list[str], additive: list[str]) -> tuple[list[str], list[str]]:
    """(hard, reviewable) files with merge_relaxed on. `additive`: new migration files whose Up() only creates,
    as read from the diff. Migrations are REVIEWABLE only when every migration code file of the PR is in it
    (then its Designer and the model snapshot are too); anything not proven additive is HARD."""
    mig_code = [f for f in files if MIGRATION_CODE.search(f)]
    proven = bool(mig_code) and all(f in additive for f in mig_code)
    hard_p, rev_p = hard_patterns(), [re.compile(p) for p in REVIEWABLE]
    hard, rev = [], []
    for f in files:
        if any(p.search(f) for p in hard_p):
            if TEST_FILE.search(f):
                rev.append(f)
            elif (MIGRATION.search(f) or f.endswith("ModelSnapshot.cs")) and proven:
                rev.append(f)
            else:
                hard.append(f)
        elif any(p.search(f) for p in rev_p):
            rev.append(f)
    return hard, rev


def code_lines(view: dict) -> int:
    """Changed lines of production code: tests, docs, translations, lockfiles and generated files left out.
    Falls back to the PR's total when GitHub gave no per-file counts."""
    files = view.get("files") or []
    if not any("additions" in f for f in files):
        return int(view.get("additions") or 0) + int(view.get("deletions") or 0)
    return sum(int(f.get("additions") or 0) + int(f.get("deletions") or 0)
               for f in files if not NOT_CODE.search(f.get("path", "")))


def size_limits() -> tuple[int, int]:
    m = cfg().get("merge") or {}
    return int(m.get("max_lines", 400)), int(m.get("review_max_lines", 1500))


def extra_review(repo: str, pr: int, view: dict | None = None) -> list[str]:
    """Why this PR needs the stricter merge review (Opus, extra checklist) before an auto-merge. Empty when it
    needs only the usual one, or when merge_relaxed is off (then those PRs are yours anyway)."""
    if not settings().get("merge_relaxed", True):
        return []
    view = view or pr_view(repo, pr)
    files = [f.get("path", "") for f in view.get("files") or []]
    _findings, _destructive, additive = scan_patch(repo, pr)
    _hard, rev = classify(files, additive)
    out = []
    max_lines, _ = size_limits()
    code = code_lines(view)
    if code > max_lines:
        out.append(f"large: {code} changed code lines (over {max_lines})")
    if rev:
        out.append("reviewable sensitive files: " + ", ".join(rev[:6]) + (" …" if len(rev) > 6 else ""))
    return out


def pr_view(repo: str, pr: int) -> dict:
    return json.loads(gh(["pr", "view", str(pr), "--repo", repo, "--json",
                          "number,title,body,state,isDraft,baseRefName,headRefName,headRefOid,mergeable,labels,files,"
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
    view = pr_view(repo, pr)
    head = view["headRefOid"]
    task = task_of(repo, view)
    if not review_timer_running(task):
        print(f"MERGE REVIEW NOT RECORDED: no `review` timer is running for {task or 'this PR'}'s task. Only the "
              "merge reviewer records a verdict, during its dispatch (`gate time start <task> review`).")
        return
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


def task_of(repo: str, view: dict) -> str | None:
    m = re.search(r"(?i)\b(?:closes|fixes|resolves)\s+#(\d+)", view.get("body") or "")
    return f"{repo}#{m.group(1)}" if m else None


def review_timer_running(task: str | None) -> bool:
    if not task:
        return False
    import timelog
    try:
        key = timelog.norm_task(task).lower()
        segs = timelog.segments(timelog.read_log())
    except Exception:
        return False
    return any(s["stage"] == "review" and s["state"] == "running"
               for t, ss in segs.items() if str(t).lower() == key for s in ss)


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

_patch_cache: dict = {}


def scan_patch(repo: str, pr: int) -> tuple[list[str], list[str], list[str]]:
    """(findings, destructive migration files, additive migration files) from the PR's diff. Findings: deleted
    or skipped tests. Additive: new migration code files whose Up() only creates.
    A migration file is destructive when it isn't new (an edited migration) or its Up() drops, renames or
    alters something, or runs raw SQL. Down() is ignored: an additive migration's Down() drops what Up() adds."""
    if (repo, pr) in _patch_cache:
        return _patch_cache[(repo, pr)]
    patch = gh(["pr", "diff", str(pr), "--repo", repo])
    out, destructive, seen_new = [], set(), set()
    current, is_new, section = None, False, None

    def close(path, new):
        if path and MIGRATION_CODE.search(path):
            (seen_new if new else destructive).add(path)

    for line in patch.splitlines():
        if line.startswith("diff --git "):
            close(current, is_new)
            m = re.match(r"diff --git a/(\S+) b/(\S+)", line)
            current, is_new, section = (m.group(2) if m else None), False, None
        elif line.startswith("new file mode"):
            is_new = True
        elif line.startswith("deleted file mode") and current:
            if TEST_FILE.search(current):
                out.append(f"deletes test file {current}")
            if MIGRATION.search(current):
                destructive.add(current)
        elif SKIP_ADDED.search(BASE_URL_GUARD.sub("", line)) and current:
            out.append(f"skips a test in {current}")
        if current and MIGRATION_CODE.search(current) and line.startswith("+") and not line.startswith("+++"):
            if re.search(r"\bvoid\s+Up\s*\(", line):
                section = "up"
            elif re.search(r"\bvoid\s+Down\s*\(", line):
                section = "down"
            elif section == "up" and DESTRUCTIVE_OP.search(line):
                destructive.add(current)
    close(current, is_new)
    res = (sorted(set(out)), sorted(destructive), sorted(seen_new - destructive))
    _patch_cache[(repo, pr)] = res
    return res


def diff_findings(repo: str, pr: int) -> list[str]:
    return scan_patch(repo, pr)[0]


def reasons_for(repo: str, pr: int, view: dict, need_review: bool = True) -> list[str]:
    """Why this PR may not merge now. The same rules for an auto-merge and for your OK; only an auto-merge
    also needs the merge review (`need_review`)."""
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
    if need_review and not review_ok(repo, pr, head):
        r.append("the merge review hasn't approved this commit")
    files = [f.get("path", "") for f in view.get("files") or []]
    findings, destructive, additive = scan_patch(repo, pr)
    max_lines, review_max = size_limits()
    if settings().get("merge_relaxed", True):
        code = code_lines(view)
        if code > review_max:
            r.append(f"{code} changed code lines (limit {review_max}; tests, docs, lockfiles and generated files "
                     "not counted)")
        hard, _rev = classify(files, additive)
        if hard:
            r.append("sensitive: " + ", ".join(hard[:4]) + (" …" if len(hard) > 4 else ""))
        if destructive:
            r.append("migration that drops, renames, alters or edits: " + ", ".join(destructive[:3]))
    else:
        lines = int(view.get("additions") or 0) + int(view.get("deletions") or 0)
        if lines > max_lines:
            r.append(f"{lines} changed lines (limit {max_lines})")
        sens = sensitive_files(files)
        if sens:
            r.append("sensitive: " + ", ".join(sens[:4]) + (" …" if len(sens) > 4 else ""))
    r += findings
    import testlock
    try:
        bad = testlock.broken(repo, view)
    except Exception as e:  # never merge on a check that couldn't run
        bad = [f"couldn't check ({e})"]
    if bad:
        r.append("the locked regression test changed: " + ", ".join(bad[:3]))
    if notify.run_state().get("main_broken"):
        r.append("main is broken")
    return r


def do_merge(repo: str, pr: int, head: str, why: str) -> str:
    """Merge (squash) exactly `head`. Returns MERGED or MERGE QUEUED, from GitHub's answer."""
    short = f"{repo.split('/')[-1]}#{pr}"
    gh(["pr", "merge", str(pr), "--repo", repo, "--squash", "--match-head-commit", head, "--auto", "--delete-branch"])
    try:
        state = json.loads(gh(["pr", "view", str(pr), "--repo", repo, "--json", "state"])).get("state")
    except (RuntimeError, ValueError):
        state = None
    merged = state == "MERGED"
    gh(["pr", "comment", str(pr), "--repo", repo, "--body",
        f"## Factory merge\nCommit: {head}\n\n{'Merged' if merged else 'Queued to merge'} (squash): {why}"])
    append("auto-merges", {"repo": repo, "pr": pr, "sha": head, "why": why[:200], "merged": merged})
    notify.emit("factory-merged", f"🔀 {'merged' if merged else 'queued to merge'} {short}", url=f"https://github.com/{repo}/pull/{pr}")
    if merged:
        return f"MERGED: {short} (squash, {head[:12]})"
    return (f"MERGE QUEUED: {short} ({head[:12]}): GitHub merges it once its required checks pass "
            "(the factory reports it as merged when the watcher sees it)")


def cmd_merge(repo_arg: str, pr: int) -> None:
    repo, _kind, _ = ci.resolve(repo_arg)
    eff = settings()
    view = pr_view(repo, pr)
    head = view["headRefOid"]
    title = (view.get("title") or "")[:80]
    short = f"{repo.split('/')[-1]}#{pr}"
    ref = f"{repo}#{pr}"
    if eff["preset"] == "manual":
        notify.alert("ready", f"{short} ready to merge: {title}. The merge is yours, on GitHub.", pr=ref)
        print("MERGE YOURS: manual mode; merge it on GitHub (alert sent).")
        return
    auto = eff["merge"] and not eff["ask"]
    reasons = reasons_for(repo, pr, view, need_review=auto)
    if reasons:
        notify.alert("needs-you", f"{short} not merged: " + "; ".join(reasons), pr=ref)
        print("MERGE HOLD: " + "; ".join(reasons))
        return
    if auto:
        extra = extra_review(repo, pr, view)
        print(do_merge(repo, pr, head, "CI green, QA passed and the merge review approved this commit"
                                       + (" (stricter review: " + "; ".join(extra) + ")" if extra else "")
                                       + "; no paths that are always yours, no deleted or skipped tests, main green."))
        return
    print("MERGE ASK: " + decide_ask(ref, head, f"Merge {short}? {title}\nQA ✓ · CI ✓ · no paths that are always yours"))


def decide_ask(ref: str, head: str, text: str) -> str:
    import decide
    return decide.ask("merge", ref, text, sha=head, url=f"https://github.com/{ref.replace('#', '/pull/')}")


def merge_with_ok(repo: str, pr: int, sha: str | None, by: str) -> str:
    """Your OK to merge (phone or VS Code): the same rules as an auto-merge, minus the merge review."""
    view = pr_view(repo, pr)
    head = view["headRefOid"]
    short = f"{repo.split('/')[-1]}#{pr}"
    if sha and head != sha:
        again = decide_ask(f"{repo}#{pr}", head, f"Merge {short}? It changed since you were asked "
                           f"({sha[:7]} → {head[:7]}).")
        return f"Not merged: {short} changed since you were asked; asked again ({again.split(':')[0]})."
    reasons = reasons_for(repo, pr, view, need_review=False)
    if reasons:
        return f"Not merged: {short}: " + "; ".join(reasons) + ". If you still want it, merge it on GitHub."
    return do_merge(repo, pr, head, f"your OK ({by}); CI green, QA passed, no sensitive paths, main green.")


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
        if pos and pos[0] == "protect" and len(pos) > 1:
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
