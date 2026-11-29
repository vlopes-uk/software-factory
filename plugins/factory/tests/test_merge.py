"""Run: python3 -m pytest plugins/factory/tests -q  (or python3 test_merge.py)"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
GATE = PLUGIN / "scripts" / "gate.py"
R = "me/bk-api"
SHA = "abc1234def5678900000000000000000000000000"
VIEW_KEY = (f"pr view 31 --repo {R} --json number,title,state,isDraft,baseRefName,headRefName,headRefOid,mergeable,"
            "labels,files,additions,deletions,reviews")
CHECKS = f"pr checks 31 --repo {R} --json name,bucket,link,state"
DIFF = f"pr diff 31 --repo {R}"
STATUS = f"api repos/{R}/commits/{SHA}/status"


def view(**kw):
    v = {"number": 31, "title": "[T-02] list", "state": "OPEN", "isDraft": False, "baseRefName": "main",
         "headRefName": "factory/12-list", "headRefOid": SHA, "mergeable": "MERGEABLE",
         "labels": [{"name": "qa:passed"}], "files": [{"path": "src/Features/Bookings/List.cs"}],
         "additions": 40, "deletions": 5,
         "reviews": [{"body": f"## QA verdict: PASSED\nReviewed commit: {SHA} · Mode: full review"}]}
    v.update(kw)
    return v


def repo(gh, autonomy=None):
    tmp = tempfile.mkdtemp()
    clean = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    subprocess.run(["git", "init", "-q", tmp], check=True)
    subprocess.run([sys.executable, str(GATE), "init"], cwd=tmp, capture_output=True, check=True, env=clean)
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    for k in ("product", "api", "web"):
        cfg["repos"][k]["github"] = f"me/bk-{k}"
    if autonomy:
        cfg["autonomy"] = autonomy
    cfgp.write_text(json.dumps(cfg))
    fx = Path(tmp) / "fx.json"
    fx.write_text(json.dumps({"gh": gh}))
    env = dict(clean, FACTORY_GH_FIXTURE=str(fx), FACTORY_HOME=str(Path(tmp) / "fhome"),
               FACTORY_TG_FIXTURE=str(Path(tmp) / "tg.jsonl"), CLAUDE_PROJECT_DIR=tmp)
    return tmp, env


def gate(tmp, env, *args):
    return subprocess.run([sys.executable, str(GATE), *args], cwd=tmp, capture_output=True, text=True, env=env).stdout


def writes(tmp):
    p = Path(tmp) / "fx.json.calls"
    return p.read_text().splitlines() if p.exists() else []


def base_gh(**kw):
    g = {VIEW_KEY: view(**kw), CHECKS: [{"name": "build-test", "bucket": "pass", "link": "x"}], DIFF: "diff --git a/x b/x\n",
         STATUS: {"statuses": []}}
    return g


def test_off_shadow_and_settings():
    tmp, env = repo(base_gh(), {"preset": "manual"})
    assert gate(tmp, env, "merge", "api", "31").startswith("MERGE OFF")
    for preset in ("assisted", "autopilot", "suggest", "autonomous"):     # no preset turns auto-merge on
        tmp, env = repo(base_gh(), {"preset": preset})
        assert gate(tmp, env, "merge", "api", "31").startswith("MERGE OFF"), preset
    tmp, env = repo(base_gh(), {"preset": "assisted", "auto_merge": "shadow"})
    out = gate(tmp, env, "merge", "api", "31")
    assert out.startswith("MERGE SHADOW: would hold: the merge review hasn't approved this commit"), out
    assert gate(tmp, env, "merge-review", "record", "api", "31", "approve", SHA[:12], "scope", "matches").startswith(
        "MERGE REVIEW RECORDED: approve")
    w = writes(tmp)
    assert any(x.startswith(f"api repos/{R}/statuses/{SHA} -f state=success -f context=factory/merge-review") for x in w), w
    out = gate(tmp, env, "merge", "api", "31")
    assert out.startswith("MERGE SHADOW: would merge"), out
    assert not any(x.startswith("pr merge") for x in writes(tmp))           # shadow never merges
    assert gate(tmp, env, "merge-review", "record", "api", "31", "approve", "ffff999", "x").startswith("MERGE REVIEW NOT RECORDED")
    out = gate(tmp, env, "autonomy", "show")
    assert "auto_merge" in out and "off/shadow/low/normal" in out and "shadow mode" in out, out
    tmp2, env2 = repo(base_gh())
    assert "no auto-merge" in gate(tmp2, env2, "autonomy", "show")
    hook = PLUGIN / "hooks" / "protect_state.py"
    h = lambda cmd: subprocess.run([sys.executable, str(hook)], capture_output=True, text=True,
                                   input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}})).returncode
    assert h('bash "/p/scripts/gate" autonomy set auto_merge normal') == 2
    assert h(f"gh pr merge 31 --repo {R} --squash") == 2
    assert h(f"gh api repos/{R}/statuses/{SHA} -f state=success -f context=factory/merge-review") == 2
    assert h('bash "/p/scripts/gate" merge api 31') == 0


def test_normal_merges_when_every_rule_holds():
    tmp, env = repo(base_gh(), {"preset": "autopilot", "auto_merge": "normal"})
    gate(tmp, env, "merge-review", "record", "api", "31", "approve", SHA, "ok")
    out = gate(tmp, env, "merge", "api", "31")
    assert out.startswith("MERGED: bk-api#31 (squash, abc1234def56)"), out
    assert f"pr merge 31 --repo {R} --squash --match-head-commit {SHA} --auto --delete-branch" in writes(tmp)


def test_hold_reasons():
    cases = [
        (dict(files=[{"path": "src/Data/Migrations/0002_x.cs"}]), "sensitive: src/Data/Migrations/0002_x.cs"),
        (dict(files=[{"path": "src/Api/Api.csproj"}]), "sensitive: src/Api/Api.csproj"),
        (dict(labels=[{"name": "qa:passed"}, {"name": "hold"}]), "has the `hold` label"),
        (dict(labels=[]), "QA hasn't passed this commit"),
        (dict(reviews=[{"body": "## QA verdict: PASSED\nReviewed commit: 0000000aaaa"}]), "QA hasn't passed this commit"),
        (dict(mergeable="CONFLICTING"), "conflicts with main"),
        (dict(baseRefName="hotfix/v1.2.3"), "base is hotfix/v1.2.3"),
        (dict(additions=600), "changed lines (limit 400)"),
        (dict(isDraft=True), "PR is a draft"),
    ]
    for kw, want in cases:
        tmp, env = repo(base_gh(**kw), {"preset": "autopilot", "auto_merge": "normal"})
        gate(tmp, env, "merge-review", "record", "api", "31", "approve", SHA, "ok")
        out = gate(tmp, env, "merge", "api", "31")
        assert out.startswith("MERGE HOLD") and want in out, (kw, out)
        assert not any(x.startswith("pr merge") for x in writes(tmp))
    g = base_gh()
    g[DIFF] = ("diff --git a/tests/A.Tests/ListTests.cs b/tests/A.Tests/ListTests.cs\ndeleted file mode 100644\n"
               "diff --git a/src/web/a.test.ts b/src/web/a.test.ts\n+  it.skip('flaky', () => {})\n"
               "diff --git a/tests/B.Tests/X.cs b/tests/B.Tests/X.cs\n+    [Fact(Skip = \"later\")]\n")
    g[CHECKS] = [{"name": "build-test", "bucket": "fail", "link": "x"}]
    tmp, env = repo(g, {"preset": "autopilot", "auto_merge": "normal"})
    out = gate(tmp, env, "merge", "api", "31")
    for want in ("deletes test file tests/A.Tests/ListTests.cs", "skips a test in src/web/a.test.ts",
                 "skips a test in tests/B.Tests/X.cs", "CI not green", "merge review hasn't approved"):
        assert want in out, (want, out)
    tmp, env = repo(base_gh(), {"preset": "autopilot", "auto_merge": "low"})   # low: api code isn't low-risk
    gate(tmp, env, "merge-review", "record", "api", "31", "approve", SHA, "ok")
    out = gate(tmp, env, "merge", "api", "31")
    assert out.startswith("MERGE HOLD: auto_merge is `low`"), out
    tmp, env = repo(base_gh(), {"preset": "autopilot", "auto_merge": "normal"})
    gate(tmp, env, "merge-review", "record", "api", "31", "approve", SHA, "ok")
    fh = Path(env["FACTORY_HOME"])
    (fh / "run-state-bk-product.json").write_text(json.dumps({"main_broken": {R: 1}}))
    assert "main is broken" in gate(tmp, env, "merge", "api", "31")


def test_shadow_report():
    g = base_gh()
    g[f"pr view 31 --repo {R} --json state,headRefOid,labels"] = {"state": "MERGED", "headRefOid": SHA, "labels": []}
    tmp, env = repo(g, {"preset": "assisted", "auto_merge": "shadow"})
    gate(tmp, env, "merge-review", "record", "api", "31", "approve", SHA, "ok")
    gate(tmp, env, "merge", "api", "31")
    out = gate(tmp, env, "merge", "shadow-report")
    assert out.startswith("SHADOW REPORT: 1/1 calls match what you did (100%)"), out
    assert "protect" in gate(tmp, env, "merge", "protect", "api").lower()


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=str(cwd), check=True, capture_output=True, text=True).stdout


def rebase_setup(conflict_code):
    tmp, env = repo({})
    base = Path(tmp).parent / (Path(tmp).name + "-r")
    origin, clone = base / "origin.git", base / "bk-api"
    base.mkdir()
    git(base, "init", "-q", "--bare", "-b", "main", str(origin))
    git(base, "clone", "-q", str(origin), str(clone))
    git(clone, "checkout", "-q", "-b", "main")
    (clone / "contracts").mkdir()
    (clone / "contracts/openapi.yaml").write_text("paths:\n  /a: {}\n")
    (clone / "CODEMAP.md").write_text("| Feature | Folder |\n| --- | --- |\n| A | src/A |\n")
    (clone / "a.cs").write_text("class A {}\n")
    git(clone, "add", "-A"); git(clone, "commit", "-qm", "init"); git(clone, "push", "-q", "origin", "main")
    git(clone, "checkout", "-q", "-b", "factory/12-list")
    (clone / "contracts/openapi.yaml").write_text("paths:\n  /a: {}\n  /b-branch: {}\n")
    (clone / "CODEMAP.md").write_text("| Feature | Folder |\n| --- | --- |\n| A | src/A |\n| Bookings | src/Bookings |\n")
    (clone / "b.cs").write_text("class B {}\n")
    if conflict_code:
        (clone / "a.cs").write_text("class A { int branch; }\n")
    git(clone, "add", "-A"); git(clone, "commit", "-qm", "feature"); git(clone, "push", "-q", "origin", "factory/12-list")
    old = git(clone, "rev-parse", "HEAD").strip()
    git(clone, "checkout", "-q", "main")
    (clone / "contracts/openapi.yaml").write_text("paths:\n  /a: {}\n  /c-main: {}\n")
    (clone / "CODEMAP.md").write_text("| Feature | Folder |\n| --- | --- |\n| A | src/A |\n| Clients | src/Clients |\n")
    if conflict_code:
        (clone / "a.cs").write_text("class A { int main; }\n")
    git(clone, "add", "-A"); git(clone, "commit", "-qm", "main moves"); git(clone, "push", "-q", "origin", "main")
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    cfg["repos"]["api"]["path"] = str(clone)
    cfgp.write_text(json.dumps(cfg))
    fx = Path(tmp) / "fx.json"
    fx.write_text(json.dumps({"gh": {VIEW_KEY: view(mergeable="CONFLICTING", headRefOid=old)}}))
    env = dict(env, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    return tmp, env, origin, clone, old


def test_rebase_mechanical_carries_approval():
    tmp, env, origin, clone, old = rebase_setup(conflict_code=False)
    out = gate(tmp, env, "rebase", "api", "31")
    assert out.startswith("REBASE: pushed") and "resolved by rule: CODEMAP.md, contracts/openapi.yaml" in out, out
    assert "approvals carry over" in out, out
    new = git(origin, "rev-parse", "factory/12-list").strip()
    assert new != old
    codemap = git(origin, "show", f"{new}:CODEMAP.md")
    assert "Bookings" in codemap and "Clients" in codemap                   # both sides kept
    assert "/c-main" in git(origin, "show", f"{new}:contracts/openapi.yaml")  # main's contract
    carry = [json.loads(l) for l in (Path(env["FACTORY_HOME"]) / "carry-bk-product.jsonl").read_text().splitlines()]
    assert carry[-1]["old"] == old and carry[-1]["new"] == new
    assert not (clone.parent / ".factory-worktrees" / "rebase-api-31").exists()


def test_rebase_real_conflict_needs_dev():
    tmp, env, origin, clone, old = rebase_setup(conflict_code=True)
    out = gate(tmp, env, "rebase", "api", "31")
    assert out.startswith("REBASE NEEDS DEV: a.cs"), out
    assert git(origin, "rev-parse", "factory/12-list").strip() == old       # nothing pushed


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
