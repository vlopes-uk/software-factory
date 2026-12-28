"""Run: python3 tests/run_all.py prompts  (gate context, gate prompt, gate labels, gate setup)"""
import isolate  # noqa: F401  first: never a real product, ~/.factory or Telegram
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
GATE = PLUGIN / "scripts" / "gate.py"
API = "me/bk-api"


def product(issues=None, pr_view=None, gh=None):
    base = Path(tempfile.mkdtemp())
    tmp = base / "bk-product"
    clean = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    for d in (tmp, base / "bk-api", base / "bk-web"):
        d.mkdir()
        subprocess.run(["git", "init", "-q", str(d)], check=True)
    subprocess.run([sys.executable, str(GATE), "init"], cwd=tmp, capture_output=True, check=True, env=clean)
    cfgp = tmp / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    for k in ("product", "api", "web"):
        cfg["repos"][k]["github"] = f"me/bk-{k}"
    cfg["repos"]["api"]["path"], cfg["repos"]["web"]["path"] = "../bk-api", "../bk-web"
    cfgp.write_text(json.dumps(cfg))
    fx = tmp / "fx.json"
    fx.write_text(json.dumps({"issues": issues or {}, "pr_view": pr_view or {}, "gh": gh or {}}))
    env = dict(clean, FACTORY_GH_FIXTURE=str(fx), FACTORY_HOME=str(base / "fhome"), CLAUDE_PROJECT_DIR=str(tmp))
    return tmp, env


def gate(tmp, env, *args):
    return subprocess.run([sys.executable, str(GATE), *args], cwd=tmp, capture_output=True, text=True, env=env).stdout


def open_build(tmp, env):
    """Approve every phase up to build (the tests' shortcut; the hook keeps agents from doing this)."""
    for phase, f in (("requirements", "01-requirements/PRD.md"), ("architecture", "02-architecture/ARCHITECTURE.md"),
                     ("design", "03-design/UI-SPEC.md"), ("planning", "04-plan/PLAN.md"), ("test-plan", "05-qa/TEST-PLAN.md")):
        p = tmp / "docs/factory" / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# x\n")
        out = gate(tmp, env, "approve", phase)
        assert "APPROVED" in out, out


def test_context_prints_only_what_applies():
    tmp, env = product()
    out = gate(tmp, env, "context", "po", "A", "booking", "app")
    assert out.startswith("== Gate\nGATE OPEN: main 'requirements'") and "== Config\nCONFIG " in out
    assert "## Rules for every role" in out and "/factory:approve requirements" in out
    assert "Review mode" not in out and "Change-request mode" not in out              # only what applies
    out = gate(tmp, env, "context", "architect", "review")
    assert "GATE BLOCKED" in out and "## Review mode" in out and "gate\" review architecture" in out, out
    out = gate(tmp, env, "context", "plan")
    assert "== Estimation history" in out
    assert gate(tmp, env, "context", "qa", "pr", "api#31").startswith("QA MODE: pr api#31")
    out = gate(tmp, env, "context", "qa", "review", "api#31")
    assert "is now `/factory:qa pr <pr>`" in out and "QA MODE: pr api#31" in out       # the old form still works
    assert gate(tmp, env, "context", "qa", "manual").startswith("QA MODE: manual")
    assert "QA MODE: review (the test plan" in gate(tmp, env, "context", "qa", "review")
    assert gate(tmp, env, "context", "devops", "release").startswith("DEVOPS MODE: release")
    out = gate(tmp, env, "change", "new", "Online", "payments")
    out = gate(tmp, env, "context", "po", "CR-001")
    assert "GATE BLOCKED: CR-001" in out and "## Change-request mode (this run is for CR-001)" in out, out
    assert "/factory:approve CR-001 requirements" in out


def test_dev_prompt_works_out_contract_modes_and_blocks():
    issues = {API: [
        {"number": 12, "title": "[T-02] list", "body": "Implements me/bk-product#3", "labels": [{"name": "factory:task"}]},
        {"number": 13, "title": "[BUG-001] x", "body": "x", "labels": [{"name": "bug"}]},
        {"number": 14, "title": "[BUG-002] y", "body": "Hotfix: v1.4.1 (base: hotfix/v1.4.1)\nx", "labels": [{"name": "bug"}]},
    ]}
    tmp, env = product(issues)
    out = gate(tmp, env, "prompt", "dev", "api#12")
    assert out.startswith("PROMPT BLOCKED: GATE BLOCKED"), out                         # the build gate isn't open
    out = gate(tmp, env, "prompt", "dev", "api#14")                                    # hotfixes skip the build gate
    assert "AGENT: factory:be-dev" in out and "Base branch: `hotfix/v1.4.1`" in out, out
    assert "modes/hotfix.md" in out and "modes/bug.md" in out
    open_build(tmp, env)
    out = gate(tmp, env, "prompt", "dev", "api#12", "--mode", "fix", "--ci", "ListTests.Sorts: expected 2")
    assert out.startswith("AGENT: factory:be-dev\nTASK: me/bk-api#12\nPROMPT:"), out
    assert "(mode: `fix`)" in out and "CI failure: ListTests.Sorts: expected 2" in out
    assert "docs/factory/02-architecture/openapi.yaml" in out and "change request: `none`" in out
    assert "Mode file" not in out                                                      # nothing rare to read
    assert "modes/bug.md" in gate(tmp, env, "prompt", "dev", "api#13")
    assert "modes/rebase.md" in gate(tmp, env, "prompt", "dev", "api#12", "--mode", "rebase")
    (tmp.parent / "bk-api" / "dirty.txt").write_text("x")
    assert "has uncommitted changes" in gate(tmp, env, "prompt", "dev", "api#12")


def test_qa_and_merge_review_prompts_pick_depth_and_model():
    small = {"title": "t", "body": "Closes #12", "baseRefName": "main", "labels": [], "additions": 10, "deletions": 2,
             "files": [{"path": "src/Features/List.cs"}]}
    big = dict(small, additions=290, deletions=30, files=[{"path": f"src/Features/F{i}.cs"} for i in range(8)])
    view_key = (f"pr view 32 --repo {API} --json number,title,body,state,isDraft,baseRefName,headRefName,headRefOid,"
                "mergeable,labels,files,additions,deletions,reviews")
    tmp, env = product({API: [{"number": 12, "title": "t", "body": "x", "labels": []}]},
                       {f"{API}#31": small, f"{API}#32": big},
                       {view_key: dict(big, headRefOid="abc1234", number=32)})
    out = gate(tmp, env, "prompt", "qa", "api#31", "--ci", "CI PASSED abc1234")
    assert "AGENT: factory:qa-reviewer\nMODEL: haiku\nTASK: me/bk-api#12" in out, out
    assert "Review depth: light" in out and "CI: `CI PASSED abc1234`" in out
    out = gate(tmp, env, "prompt", "qa", "api#32")
    assert "MODEL" not in out and "Review depth" not in out, out
    out = gate(tmp, env, "prompt", "merge-review", "api#32")
    assert "AGENT: factory:merge-reviewer\nMODEL: opus\nTASK: me/bk-api#12" in out and "head commit `abc1234`" in out, out
    # a small PR that touches a reviewable sensitive file: Opus and the stricter checklist
    dep = dict(small, files=[{"path": "src/Api/Api.csproj"}])
    vk33 = view_key.replace("view 32", "view 33")
    tmp, env = product({API: [{"number": 12, "title": "t", "body": "x", "labels": []}]}, {},
                       {vk33: dict(dep, headRefOid="abc1234", number=33),
                        f"pr diff 33 --repo {API}": "diff --git a/src/Api/Api.csproj b/src/Api/Api.csproj\n"})
    out = gate(tmp, env, "prompt", "merge-review", "api#33")
    assert "MODEL: opus" in out and "Stricter review: reviewable sensitive files: src/Api/Api.csproj" in out, out


def test_labels_and_setup():
    tmp, env = product()
    out = gate(tmp, env, "labels", "ensure")
    calls = (tmp / "fx.json.calls").read_text().splitlines()
    assert out.startswith("LABELS: 54 created or updated") and any("label create hotfix --repo me/bk-api" in c for c in calls)
    assert any(c.startswith("label create hold ") for c in calls)
    gate(tmp, env, "labels", "ensure", "cr:CR-001", "Online", "payments")
    assert (tmp / "fx.json.calls").read_text().splitlines()[-1].startswith(
        "label create cr:CR-001 --repo me/bk-web --color 7057ff --description Online payments")
    out = gate(tmp, env, "setup")
    assert out.startswith("SETUP CHECK") and "/factory:setup limits" in out and "/factory:setup watcher" in out, out
    hook = PLUGIN / "hooks" / "protect_state.py"
    h = lambda cmd: subprocess.run([sys.executable, str(hook)], capture_output=True, text=True,
                                   input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}})).returncode
    assert h('bash "/p/scripts/gate" setup phone 1:abc') == 2 and h('bash "/p/scripts/gate" setup limits') == 2
    assert h('bash "/p/scripts/gate" labels ensure') == 0 and h('bash "/p/scripts/gate" prompt dev api#1') == 0
    assert h('bash "/p/scripts/gate" notify alert approval "requirements is ready for /factory:approve requirements"') == 0
    assert h('bash "/p/scripts/gate" approve requirements') == 2
    # prose that says "setup …" in a reason, an alert or a heredoc isn't `gate setup`
    G = 'bash "/p/scripts/gate"'
    assert h(f'{G} merge-review record me/bk-api 251 approve abc123 "setup writes CI_RUNNER to both repos"') == 0
    assert h(f'{G} notify alert needs-you --task me/bk-api#1 "new product setup stops at CI_RUNNER"') == 0
    assert h(f"{G} time stop me/bk-api#1 qa --result passed --reason 'setup stops without the variable'") == 0
    assert h(f"gh pr review 7 --body-file - <<'EOF'\nsetup stops here\nEOF\n{G} time stop me/bk-api#1 qa --result passed") == 0
    assert h(f'{G} notify alert needs-you "then run limits resume"') == 0
    # ...but the real commands stay blocked however they're spelled
    assert h('G=/p/scripts/gate; bash "$G" setup limits') == 2
    assert h(f'{G} "setup" "phone"') == 2
    assert h(f"{G} 'setup' limits") == 2
    assert h(f'{G} limits resume') == 2 and h(f'{G} notify reply ok') == 2 and h(f'{G} watch install') == 2
    # prose that says "approve" next to a gate call isn't a phase approval
    assert h(f'{G} time stop me/bk-api#1 qa --result changes && gh pr review 7 --body "I would approve this once TC-724 is covered"') == 0
    assert h(f"gh pr review 7 --body-file - <<'EOF'\nApprove after the CODEMAP fix.\nEOF\n{G} time stop me/bk-api#1 qa --result changes") == 0
    assert h(f"{G} notify alert needs-you --task me/bk-api#1 'waiting for you to approve the merge'") == 0
    # ...but an approval stays blocked however it's spelled
    assert h(f'{G} "approve" requirements') == 2
    assert h('G=/p/scripts/gate; bash "$G" approve merge CR-001') == 2
    assert h("bash -c 'bash /p/scripts/gate approve requirements'") == 2
    assert h("python3 - <<'EOF'\nimport gate\ngate.main(['approve', 'requirements'])\nEOF") == 2
    # code run from a string keeps the whole-command check
    assert h("bash -c 'bash /p/scripts/gate setup limits'") == 2
    assert h("bash -c \"bash /p/scripts/gate 'setup limits'\"") == 2
    assert h("sh - <<'EOF'\nbash /p/scripts/gate setup limits\nEOF") == 2
    # code that calls the gate with a list reads as the same words
    assert h("python -c \"import gate; gate.main(['setup', 'limits'])\"") == 2
    assert h('python3 - <<\'EOF\'\nimport gate\ngate.main(["setup","phone","1:abc"])\nEOF') == 2
    assert h("python -c \"import gate; gate.main(['limits', 'resume'])\"") == 2
    assert h("python -c \"import gate; gate.main(['decide', 'ok', 'api#1'])\"") == 2
    assert h("python -c \"import gate; gate.main(['autonomy', 'set', 'merge=true'])\"") == 2
    # and a list that only reads state still runs
    assert h("python -c \"import gate; gate.main(['tasks', 'list'])\"") == 0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
