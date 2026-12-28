"""Run: python3 -m pytest plugins/factory/tests -q  (or python3 test_gate.py)"""
import isolate  # noqa: F401  first: never a real product, ~/.factory or Telegram
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
GATE = PLUGIN / "scripts" / "gate.py"
HOOK = PLUGIN / "hooks" / "protect_state.py"
_ISO = tempfile.mkdtemp()  # never touch the real ~/.factory or send real Telegram messages from tests
import os as _os
_os.environ["FACTORY_HOME"] = _ISO
_os.environ["FACTORY_TG_FIXTURE"] = str(Path(_ISO) / "tg.jsonl")


def run(repo, *args):
    p = subprocess.run([sys.executable, str(GATE), *args], cwd=repo, capture_output=True, text=True, env=isolate.env())
    return p.returncode, p.stdout


def hook(event):
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True,
                       env=isolate.env())
    return p.returncode


def write(repo, rel, text):
    f = Path(repo) / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)


def status(repo):
    """Brief status as {'phase': st} for main plus {'main: phase'/'CR-001: phase': st}."""
    _, out = run(repo, "status", "--brief")
    result = {}
    for part in out.strip().removeprefix("Factory status: ").split(" | "):
        scope, cells = part.split(": ", 1)
        for kv in cells.split(", "):
            k, v = kv.split("=")
            result[f"{scope}: {k}"] = v
            if scope == "main":
                result[k] = v
    return result


def test_full_flow():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        assert run(repo, "check", "architecture")[0] == 3          # not initialised
        assert run(repo, "init")[0] == 0
        assert run(repo, "check", "requirements")[0] == 0          # no deps
        assert run(repo, "check", "architecture")[0] == 3          # PRD not approved
        assert run(repo, "approve", "requirements")[0] == 3        # PRD missing

        write(repo, "docs/factory/01-requirements/PRD.md", "v1")
        assert status(repo)["requirements"] == "draft"
        assert run(repo, "approve", "requirements")[0] == 0
        assert run(repo, "check", "architecture")[0] == 0
        assert run(repo, "check", "design")[0] == 0
        assert run(repo, "check", "planning")[0] == 3              # needs arch + design
        assert run(repo, "approve", "planning")[0] == 3            # can't approve past a blocker

        write(repo, "docs/factory/02-architecture/ARCHITECTURE.md", "a")
        write(repo, "docs/factory/02-architecture/adr/0001-stack.md", "adr")
        write(repo, "docs/factory/03-design/UI-SPEC.md", "d")
        time.sleep(1.1)
        assert run(repo, "approve", "architecture")[0] == 0
        assert run(repo, "approve", "design")[0] == 0
        assert run(repo, "check", "planning")[0] == 0

        # drift: edit an ADR after approval -> architecture changed, planning blocked
        write(repo, "docs/factory/02-architecture/adr/0001-stack.md", "adr v2")
        assert status(repo)["architecture"] == "changed"
        assert run(repo, "check", "planning")[0] == 3
        time.sleep(1.1)
        assert run(repo, "approve", "architecture")[0] == 0
        assert run(repo, "check", "planning")[0] == 0

        write(repo, "docs/factory/04-plan/PLAN.md", "p")
        write(repo, "docs/factory/05-qa/TEST-PLAN.md", "t")
        time.sleep(1.1)
        assert run(repo, "approve", "planning")[0] == 0
        assert run(repo, "check", "build")[0] == 3                 # test plan not approved
        time.sleep(1.1)
        assert run(repo, "approve", "test-plan")[0] == 0
        assert run(repo, "check", "build")[0] == 0
        assert run(repo, "approve", "build")[0] == 3               # build is gated per PR

        # staleness: revise + re-approve PRD -> everything downstream stale, build blocked
        write(repo, "docs/factory/01-requirements/PRD.md", "v2")
        assert status(repo)["requirements"] == "changed"
        assert run(repo, "check", "build")[0] == 3
        time.sleep(1.1)
        assert run(repo, "approve", "requirements")[0] == 0
        s = status(repo)
        assert s["architecture"] == "stale" and s["design"] == "stale"
        assert s["planning"] == "stale" and s["build"] == "blocked"
        time.sleep(1.1)
        for ph in ("architecture", "design", "planning", "test-plan"):
            assert run(repo, "approve", ph)[0] == 0, ph
            time.sleep(1.1)
        assert run(repo, "check", "build")[0] == 0


def test_hook_blocks_self_approval_and_state_edits():
    assert hook({"tool_name": "Bash", "tool_input": {"command": "python3 /x/scripts/gate.py approve planning"}}) == 2
    assert hook({"tool_name": "Bash", "tool_input": {"command": "echo {} > .factory/state.json"}}) == 2
    assert hook({"tool_name": "Write", "tool_input": {"file_path": "/repo/.factory/state.json"}}) == 2
    assert hook({"tool_name": "Edit", "tool_input": {"file_path": "/repo/docs/factory/04-plan/PLAN.md"}}) == 0
    assert hook({"tool_name": "Bash", "tool_input": {"command": "python3 /x/scripts/gate.py check build"}}) == 0
    assert hook({"tool_name": "Bash", "tool_input": {"command": "git add docs/factory .factory"}}) == 0


def test_hook_blocks_writes_into_gated_phase():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")

        def h(event):
            p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event),
                               capture_output=True, text=True, cwd=repo)
            return p.returncode

        arch = f"{repo}/docs/factory/02-architecture/ARCHITECTURE.md"
        prd = f"{repo}/docs/factory/01-requirements/PRD.md"
        assert h({"tool_name": "Write", "tool_input": {"file_path": prd}}) == 0
        assert h({"tool_name": "Write", "tool_input": {"file_path": arch}}) == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}) == 2
        assert h({"tool_name": "Write", "tool_input": {"file_path": f"{repo}/src/app.py"}}) == 0
        assert h({"tool_name": "Bash", "tool_input": {"command": "mkdir -p docs/factory/02-architecture && printf '# t' > docs/factory/02-architecture/ARCHITECTURE.md"}}) == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": "ls docs/factory/02-architecture"}}) == 0
        assert h({"tool_name": "Bash", "tool_input": {"command": "echo hi > notes.txt"}}) == 0
        assert h({"tool_name": "Bash", "tool_input": {"command": "cp docs/factory/02-architecture/openapi.yaml contracts/"}}) == 0
        assert h({"tool_name": "Bash", "tool_input": {"command": "cp x.md docs/factory/02-architecture/"}}) == 2
        write(repo, "docs/factory/01-requirements/PRD.md", "v1")
        run(repo, "approve", "requirements")
        assert h({"tool_name": "Write", "tool_input": {"file_path": arch}}) == 0
        assert run(repo, "check", "planning", "--soft") == (0, run(repo, "check", "planning", "--soft")[1])
        assert "GATE BLOCKED" in run(repo, "check", "planning", "--soft")[1]


def test_config_created_and_printed():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        assert "CONFIG MISSING" in run(repo, "config")[1]
        run(repo, "init")
        cfg = json.loads((Path(repo) / ".factory/config.json").read_text())
        assert set(cfg["repos"]) == {"product", "api", "web"}
        out = run(repo, "config")[1]
        assert "WARNING" in out and "dotnet-react-azure.md" in out
        assert (PLUGIN / "stack" / "dotnet-react-azure.md").exists()


def approve_all_main(repo):
    write(repo, "docs/factory/01-requirements/PRD.md", "prd")
    write(repo, "docs/factory/02-architecture/ARCHITECTURE.md", "arch")
    write(repo, "docs/factory/02-architecture/openapi.yaml", "paths: {a: 1}")
    write(repo, "docs/factory/03-design/UI-SPEC.md", "ui")
    write(repo, "docs/factory/04-plan/PLAN.md", "plan")
    write(repo, "docs/factory/05-qa/TEST-PLAN.md", "tp")
    for ph in ("requirements", "architecture", "design", "planning", "test-plan"):
        assert run(repo, "approve", ph)[0] == 0, ph
        time.sleep(1.05)


def cr_doc(repo, folder, sub, name, text):
    write(repo, f"docs/factory/changes/{folder}/{sub}/{name}", text)


def test_change_request_flow():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        approve_all_main(repo)
        assert run(repo, "check", "build")[0] == 0

        code, out = run(repo, "change", "new", "Online payments!")
        assert code == 0 and "CR-001" in out
        f1 = "CR-001-online-payments"
        assert (Path(repo) / "docs/factory/changes" / f1 / "02-architecture/adr").is_dir()
        run(repo, "change", "new", "Waiting list")
        f2 = "CR-002-waiting-list"

        # CR gates are independent of main and of each other
        assert run(repo, "check", "architecture", "--scope", "CR-001")[0] == 3
        assert run(repo, "check", "requirements", "--scope", "cr-001")[0] == 0
        assert run(repo, "check", "requirements", "--scope", "CR-999")[0] == 3
        assert run(repo, "check", "architecture", "--scope", "bash")[0] == 0   # not a CR -> main
        cr_doc(repo, f1, "01-requirements", "REQUIREMENTS.md", "pay")
        assert run(repo, "approve", "CR-001", "requirements")[0] == 0
        assert run(repo, "check", "architecture", "--scope", "CR-001")[0] == 0
        assert run(repo, "check", "architecture", "--scope", "CR-002")[0] == 3
        assert run(repo, "check", "build")[0] == 0                              # main keeps building

        # finish CR-001 with a contract change, CR-002 also touches the contract
        cr_doc(repo, f1, "02-architecture", "ARCHITECTURE.md", "delta")
        cr_doc(repo, f1, "02-architecture", "openapi.yaml", "paths: {a: 1, pay: 1}")
        cr_doc(repo, f1, "03-design", "UI-SPEC.md", "pay screen")
        time.sleep(1.05)
        for ph in ("architecture", "design"):
            assert run(repo, "approve", "CR-001", ph)[0] == 0
        assert run(repo, "approve", "merge", "CR-001")[0] == 3                  # plan/test missing
        cr_doc(repo, f1, "04-plan", "PLAN.md", "tasks")
        time.sleep(1.05)
        assert run(repo, "approve", "CR-001", "planning")[0] == 0
        cr_doc(repo, f1, "05-qa", "TEST-PLAN.md", "tests")
        time.sleep(1.05)
        assert run(repo, "approve", "CR-001", "test-plan")[0] == 0
        assert run(repo, "check", "build", "--scope", "CR-001")[0] == 0

        cr_doc(repo, f2, "01-requirements", "REQUIREMENTS.md", "wait")
        assert run(repo, "approve", "CR-002", "requirements")[0] == 0
        cr_doc(repo, f2, "02-architecture", "ARCHITECTURE.md", "delta2")
        cr_doc(repo, f2, "02-architecture", "openapi.yaml", "paths: {a: 1, wait: 1}")
        time.sleep(1.05)
        assert run(repo, "approve", "CR-002", "architecture")[0] == 0

        # merge refused until main contract equals the CR contract
        assert run(repo, "approve", "merge", "CR-001")[0] == 3
        write(repo, "docs/factory/02-architecture/openapi.yaml", "paths: {a: 1, pay: 1}")
        write(repo, "docs/factory/01-requirements/PRD.md", "prd + pay")
        assert status(repo)["main: requirements"] == "changed"
        code, out = run(repo, "approve", "merge", "CR-001")
        assert code == 0 and "MERGED" in out, out
        s = status(repo)
        assert s["main: requirements"] == "approved" and s["main: build"] == "ready"
        assert "CR-001: requirements" not in s                                   # merged CRs hidden from brief
        assert run(repo, "check", "build", "--scope", "CR-001")[0] == 0          # merged -> main build

        # CR-002 was designed on the old contract -> merge must demand a rebase
        cr_doc(repo, f2, "03-design", "UI-SPEC.md", "x")
        cr_doc(repo, f2, "04-plan", "PLAN.md", "x")
        cr_doc(repo, f2, "05-qa", "TEST-PLAN.md", "x")
        time.sleep(1.05)
        for ph in ("design", "planning", "test-plan"):
            assert run(repo, "approve", "CR-002", ph)[0] == 0
            time.sleep(1.05)
        write(repo, "docs/factory/02-architecture/openapi.yaml", "paths: {a: 1, wait: 1}")
        code, out = run(repo, "approve", "merge", "CR-002")
        assert code == 3 and "Rebase" in out, out


def test_hook_allows_main_docs_during_merge():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        approve_all_main(repo)
        run(repo, "change", "new", "Payments")
        f = "CR-001-payments"

        def h(event):
            return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event),
                                  capture_output=True, text=True, cwd=repo).returncode

        ui = {"tool_name": "Write", "tool_input": {"file_path": f"{repo}/docs/factory/03-design/UI-SPEC.md"}}
        ui_sh = {"tool_name": "Bash", "tool_input": {"command": "echo x >> docs/factory/03-design/UI-SPEC.md"}}
        prd = Path(repo) / "docs/factory/01-requirements/PRD.md"
        original = prd.read_text()

        def edit_prd_and_check(expected):
            prd.write_text("prd edited by the merge")
            assert status(repo)["main: requirements"] == "changed"
            result = (h(ui), h(ui_sh))
            prd.write_text(original)                       # restore: main is approved again
            assert status(repo)["main: requirements"] == "approved"
            assert result == (expected, expected), result

        # no CR ready to merge: an edited PRD keeps downstream main docs blocked
        edit_prd_and_check(2)
        # the CR is only partly approved: still blocked
        for sub, name in (("01-requirements", "REQUIREMENTS.md"), ("02-architecture", "ARCHITECTURE.md"),
                          ("03-design", "UI-SPEC.md"), ("04-plan", "PLAN.md"), ("05-qa", "TEST-PLAN.md")):
            cr_doc(repo, f, sub, name, "delta")
        time.sleep(1.05)
        assert run(repo, "approve", "CR-001", "requirements")[0] == 0
        edit_prd_and_check(2)
        # every CR phase approved: the merge may write every main doc
        for ph in ("architecture", "design", "planning", "test-plan"):
            time.sleep(1.05)
            assert run(repo, "approve", "CR-001", ph)[0] == 0
        edit_prd_and_check(0)
        prd.write_text("prd edited by the merge")
        assert h({"tool_name": "Write", "tool_input": {"file_path": f"{repo}/docs/factory/05-qa/TEST-PLAN.md"}}) == 0
        # approval stays human-only
        assert h({"tool_name": "Bash", "tool_input": {"command": "python3 /p/scripts/gate.py approve merge CR-001"}}) == 2


def test_hook_change_request_paths():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        approve_all_main(repo)
        run(repo, "change", "new", "Payments")
        f = "CR-001-payments"

        def h(event):
            return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event),
                                  capture_output=True, text=True, cwd=repo).returncode

        base = f"{repo}/docs/factory/changes/{f}"
        assert h({"tool_name": "Write", "tool_input": {"file_path": f"{base}/01-requirements/REQUIREMENTS.md"}}) == 0
        assert h({"tool_name": "Write", "tool_input": {"file_path": f"{base}/02-architecture/ARCHITECTURE.md"}}) == 2
        assert h({"tool_name": "Write", "tool_input": {"file_path": f"{repo}/docs/factory/changes/CR-777-x/01-requirements/R.md"}}) == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": f"echo x > docs/factory/changes/{f}/02-architecture/A.md"}}) == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": f"echo x > docs/factory/changes/{f}/01-requirements/R.md"}}) == 0
        # naming a gated CR folder isn't writing it: a copy's source, a commit message, a heredoc
        arch = f"docs/factory/changes/{f}/02-architecture"
        B = lambda c: h({"tool_name": "Bash", "tool_input": {"command": c}})
        assert B(f"cp {arch}/openapi.yaml contracts/openapi.yaml") == 0
        assert B(f"cp -f {arch}/openapi.yaml ../api/contracts/") == 0
        assert B(f'git commit -m "copy {arch}/openapi.yaml" && sed -i s/a/b/ notes.txt') == 0
        assert B(f"git commit -q -F - <<'EOF'\nfrom {arch}/openapi.yaml\nEOF\ncp a b") == 0
        assert B(f"cat {arch}/A.md | tee out.md > /dev/null") == 0
        # ...but writing it still is, however it's spelled
        assert B(f"cp contracts/openapi.yaml {arch}/openapi.yaml") == 2
        assert B(f"cp -t {arch} contracts/openapi.yaml") == 2
        assert B(f"mv x.md {arch}/") == 2
        assert B(f"sed -i s/a/b/ {arch}/A.md") == 2
        assert B(f"cat a.md | tee {arch}/B.md") == 2
        assert B(f"echo x >> {arch}/A.md") == 2
        assert B(f"cat > {arch}/A.md <<'EOF'\nx\nEOF") == 2
        assert B(f"mkdir -p {arch}/sub") == 2
        assert B(f"rm {arch}/A.md") == 2
        # commands the hook can't follow keep the whole-command check
        assert B(f"python3 -c \"open('{arch}/A.md','w')\"") == 2
        assert B(f'bash -c "cp x {arch}/A.md"') == 2
        assert B(f"git checkout other -- {arch}/A.md && cp a b") == 2
        assert B(f"find {arch} -name '*.md' -delete && cp a b") == 2
        assert B(f"echo {arch}/A.md | xargs rm") == 2
        assert B(f"cp 'unbalanced {arch}/A.md") == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": "python3 /p/scripts/gate.py approve merge CR-001"}}) == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": "python3 /p/scripts/gate.py change new Payments"}}) == 0
        assert h({"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}) == 0   # main build open


def test_review_snapshots_and_diff():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        write(repo, "docs/factory/01-requirements/PRD.md", "S-01 book a slot\nS-02 cancel\n")
        assert "snapshot v1" in run(repo, "approve", "requirements")[1]
        write(repo, "docs/factory/02-architecture/ARCHITECTURE.md", "arch")
        time.sleep(1.05)
        run(repo, "approve", "architecture")
        snap = Path(repo) / ".factory/snapshots/main/requirements/v1/PRD.md"
        assert snap.read_text().startswith("S-01")
        out = run(repo, "review", "architecture")[1]
        assert "0 upstream file change" in out

        # requirements change + re-approval -> architecture stale, review shows the exact diff
        write(repo, "docs/factory/01-requirements/PRD.md", "S-01 book a slot\nS-02 cancel with refund\nS-03 waiting list\n")
        time.sleep(1.05)
        out = run(repo, "approve", "requirements")[1]
        assert "snapshot v2" in out and "review mode" in out
        assert status(repo)["architecture"] == "stale"
        _, st = run(repo, "status")
        assert "/factory:architect review" in st
        out = run(repo, "review", "architecture")[1]
        assert "snapshot v1" in out and "+S-03 waiting list" in out and "-S-02 cancel" in out, out
        assert "1 upstream file change" in out

        # re-approved without content change -> review says it is safe
        time.sleep(1.05)
        run(repo, "approve", "architecture")
        time.sleep(1.05)
        run(repo, "approve", "requirements")              # same content, new approval
        out = run(repo, "review", "architecture")[1]
        assert "only re-approved" in out, out

        # own edits after approval are shown too
        write(repo, "docs/factory/02-architecture/ARCHITECTURE.md", "arch v2")
        out = run(repo, "review", "architecture")[1]
        assert "YOUR DOCUMENT was edited" in out and "+arch v2" in out

        # hook protects snapshots
        def h(event):
            return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event),
                                  capture_output=True, text=True, cwd=repo).returncode
        assert h({"tool_name": "Write", "tool_input": {"file_path": f"{snap}"}}) == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": "echo x > .factory/snapshots/main/requirements/v1/PRD.md"}}) == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": "ls .factory/snapshots/main"}}) == 0


def test_review_git_fallback_for_legacy_approvals():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        g = lambda *a: subprocess.run(["git", "-C", repo, *a], check=True, capture_output=True)
        run(repo, "init")
        write(repo, "docs/factory/01-requirements/PRD.md", "old line\n")
        run(repo, "approve", "requirements")
        write(repo, "docs/factory/02-architecture/ARCHITECTURE.md", "arch")
        time.sleep(1.05)
        run(repo, "approve", "architecture")
        g("add", "-A"); g("commit", "-qm", "baseline")
        # simulate an approval made before snapshots existed
        st = json.loads((Path(repo) / ".factory/state.json").read_text())
        st["phases"]["architecture"].pop("upstream_versions")
        (Path(repo) / ".factory/state.json").write_text(json.dumps(st))
        time.sleep(1.05)
        write(repo, "docs/factory/01-requirements/PRD.md", "new line\n")
        out = run(repo, "review", "architecture")[1]
        assert "git history" in out and "+new line" in out, out


def test_hook_azure_guardrails():
    ok = lambda c: hook({"tool_name": "Bash", "tool_input": {"command": c}})
    assert ok("az group delete -n rg-booking-dev --yes") == 2
    assert ok("az keyvault purge --name kv-booking-prod") == 2
    assert ok("az deployment group create -g rg -f infra/main.bicep --mode Complete") == 2
    assert ok("az deployment group create -g rg-booking-prod -f infra/main.bicep -p env=prod") == 2
    assert ok("gh workflow run deploy.yml -f environment=prod") == 2
    assert ok("az deployment group what-if -g rg-booking-dev -f infra/main.bicep -p env=dev") == 0
    assert ok("az deployment group what-if -g rg-booking-prod -f infra/main.bicep -p env=prod") == 0  # read-only preview
    assert ok("az group create -n rg-booking-dev -l westeurope") == 0
    assert ok("gh release create v1.0.0 --repo me/booking-api --notes-file notes.md") == 0


def test_hook_prod_approval_is_human_only():
    run_ = "repos/o/api/actions/runs/42/pending_deployments"
    assert hook({"tool_name": "Bash", "tool_input": {"command": f"gh api -X POST {run_} -F environment_ids[]=7 -f state=approved -f comment=ok"}}) == 2
    assert hook({"tool_name": "Bash", "tool_input": {"command": f"gh api --method POST {run_} --input body.json"}}) == 2
    assert hook({"tool_name": "Bash", "tool_input": {"command": f"gh api {run_} -f state=approved"}}) == 2
    assert hook({"tool_name": "Bash", "tool_input": {"command": f"gh api {run_}"}}) == 0              # reading is fine
    assert hook({"tool_name": "Bash", "tool_input": {"command": "gh release create v1.4.0 --repo o/api --target main --notes-file n.md"}}) == 0
    assert hook({"tool_name": "Bash", "tool_input": {"command": "gh run watch 42 --repo o/api --interval 30 --exit-status"}}) == 0
    assert hook({"tool_name": "Bash", "tool_input": {"command": "gh workflow run ci.yml -f env=prod"}}) == 2


def test_ci_templates_are_valid_and_verify_versions():
    try:
        import yaml
    except ImportError:
        return
    for name, prod_job in (("api-ci.yml", "deploy-prod"), ("web-ci.yml", "deploy-prod")):
        text = (PLUGIN / "templates" / "ci" / name).read_text(encoding="utf-8")
        wf = yaml.safe_load(text)
        steps = " ".join(str(st) for st in wf["jobs"][prod_job]["steps"])
        assert "github.event.release.tag_name" in steps and "EXPECTED" in steps, name
    web = yaml.safe_load((PLUGIN / "templates/ci/web-ci.yml").read_text(encoding="utf-8"))
    assert "@smoke" in str(web["jobs"]["deploy-prod"]["steps"]) and "@smoke" in str(web["jobs"]["deploy"]["steps"])
    # Out-of-date runs: PR runs cancel (closing the PR too), test jobs cancel, deploys never; every job has a timeout.
    for name in ("api-ci.yml", "web-ci.yml"):
        wf = yaml.safe_load((PLUGIN / "templates" / "ci" / name).read_text(encoding="utf-8"))
        on = wf.get("on", wf.get(True))
        assert "closed" in on["pull_request"]["types"], name
        assert wf["concurrency"]["cancel-in-progress"] is True and "github.run_id" in wf["concurrency"]["group"], name
        assert wf["jobs"]["build-test"]["concurrency"]["cancel-in-progress"] is True, name
        for job, spec in wf["jobs"].items():
            assert "timeout-minutes" in spec, (name, job)
            if "deploy" in job:
                assert spec["concurrency"]["cancel-in-progress"] is False, (name, job)


def test_windows_python_launcher_and_encoding():
    import os, shutil, stat
    py_launcher = PLUGIN / "scripts" / "py"
    bash = shutil.which("bash")
    with tempfile.TemporaryDirectory() as tmp:
        fake_bin = Path(tmp) / "bin"
        fake_bin.mkdir()
        # Microsoft Store alias stub: exists, prints a message, exits 9009
        stub = fake_bin / "python3"
        stub.write_text("#!/bin/sh\necho STUB-NOT-PYTHON\nexit 9009\n")
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        # only "python" is real (python.org installer on Windows)
        (fake_bin / "python").symlink_to(sys.executable)
        env = {"PATH": f"{fake_bin}:/usr/bin:/bin"}
        r = subprocess.run([bash, str(py_launcher), "-c", "import sys; print('OK', sys.version_info[0])"],
                           capture_output=True, text=True, env=env)
        assert r.returncode == 0 and r.stdout.strip() == "OK 3" and "STUB" not in r.stdout, r
        # nothing usable -> clear message, exit 127
        only_stub = Path(tmp) / "only"
        only_stub.mkdir()
        shutil.copy(stub, only_stub / "python3")
        r = subprocess.run([bash, str(py_launcher), "-c", "print(1)"], capture_output=True, text=True,
                           env={"PATH": str(only_stub)})
        assert r.returncode == 127 and "Python 3.9+ not found" in r.stderr, r

    # gate wrapper end-to-end + non-ASCII docs on a legacy-code-page console
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        gate_sh = PLUGIN / "scripts" / "gate"
        def g(*a, env=None):
            return subprocess.run([bash, str(gate_sh), *a], cwd=repo, capture_output=True,
                                  text=True, encoding="utf-8", env=env)
        assert g("init").returncode == 0
        write(repo, "docs/factory/01-requirements/PRD.md", "Paciente: marcação ✓\n")
        assert g("approve", "requirements").returncode == 0
        write(repo, "docs/factory/02-architecture/ARCHITECTURE.md", "arq → API ∥ web")
        time.sleep(1.05)
        g("approve", "architecture")
        Path(repo, "docs/factory/01-requirements/PRD.md").write_text("Paciente: marcação ✓ e pagamento €\n", encoding="utf-8")
        time.sleep(1.05)
        g("approve", "requirements")
        cp1252 = isolate.env(PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
        r = subprocess.run([sys.executable, str(GATE), "review", "architecture"], cwd=repo,
                           capture_output=True, env=cp1252)
        assert r.returncode == 0 and b"Traceback" not in r.stderr, r.stderr
        assert "pagamento €".encode("utf-8") in r.stdout

    # hook catches approvals through the wrapper too
    assert hook({"tool_name": "Bash", "tool_input": {"command": 'bash "/p/scripts/gate" approve planning'}}) == 2
    assert hook({"tool_name": "Bash", "tool_input": {"command": 'bash "/p/scripts/gate" check build'}}) == 0


def test_helpers_ignore_a_session_project_dir():
    # A Claude Code session sets CLAUDE_PROJECT_DIR to the live product; gate.repo_root() prefers it over the cwd.
    with tempfile.TemporaryDirectory() as dummy, tempfile.TemporaryDirectory() as repo:
        (Path(dummy) / ".factory").mkdir()
        before = sorted(p.name for p in Path(dummy).rglob("*"))
        saved = _os.environ.get("CLAUDE_PROJECT_DIR")
        _os.environ["CLAUDE_PROJECT_DIR"] = dummy
        try:
            assert "CLAUDE_PROJECT_DIR" not in isolate.env() and isolate.env(X="1")["X"] == "1"
            subprocess.run(["git", "init", "-q", repo], check=True)
            run(repo, "init")
            assert (Path(repo) / ".factory/config.json").exists()
            assert run(repo, "config", "--brief")[1].startswith("CONFIG {")
        finally:
            if saved is None:
                _os.environ.pop("CLAUDE_PROJECT_DIR", None)
            else:
                _os.environ["CLAUDE_PROJECT_DIR"] = saved
        assert sorted(p.name for p in Path(dummy).rglob("*")) == before   # the "real" product is untouched


def test_task_selection_next_and_story():
    import os
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        cfg = json.loads((Path(repo) / ".factory/config.json").read_text())
        cfg["repos"]["product"]["github"] = "me/bk-product"
        cfg["repos"]["api"]["github"] = "me/bk-api"
        cfg["repos"]["web"]["github"] = "me/bk-web"
        (Path(repo) / ".factory/config.json").write_text(json.dumps(cfg))
        lab = lambda *n: [{"name": x} for x in n]
        story = lambda num, sid, prio: {"number": num, "title": f"[{sid}] story", "state": "OPEN",
                                         "labels": lab("factory:story", f"priority:{prio}"), "body": ""}
        task = lambda num, tid, st, story_no, deps="", extra_labels=(), state="OPEN", cr="": {
            "number": num, "title": f"[{tid}] task {tid}", "state": state,
            "labels": lab("factory:task", *extra_labels),
            "body": f"Implements me/bk-product#{story_no} (ACs: AC1)\n" + (f"Change request: {cr}\n" if cr else "")
                    + (f"Depends on {deps}\n" if deps else "") + "### What\nstuff"}
        fixture = {
            "issues": {
                "me/bk-product": [story(1, "S-01", "should"), story(2, "S-02", "must"), story(3, "S-03", "could")],
                "me/bk-api": [
                    task(10, "T-00-api", "", 1, state="CLOSED", extra_labels=("be",)),
                    task(11, "T-01", "", 1, deps="me/bk-api#10", extra_labels=("be",)),          # ready, should
                    task(12, "T-02", "", 2, deps="me/bk-api#10", extra_labels=("be",)),          # ready, must -> next
                    task(13, "T-03", "", 2, deps="me/bk-api#12", extra_labels=("be",)),          # waiting
                    task(14, "T-04", "", 3, extra_labels=("be", "factory:blocked")),             # blocked
                    task(15, "T-CR001-01", "", 3, cr="CR-001", extra_labels=("be",)),            # gated (unknown CR)
                ],
                "me/bk-web": [
                    task(20, "T-05", "", 2, deps="me/bk-api#10", extra_labels=("fe",)),          # ready, must
                    task(21, "T-06", "", 2, extra_labels=("fe",)),                              # in review
                ],
            },
            "prs": {"me/bk-api": [], "me/bk-web": [{"number": 31, "body": "Closes #21", "headRefName": "factory/21-x"}]},
        }
        fx = Path(repo) / "fixture.json"
        fx.write_text(json.dumps(fixture))
        env = isolate.env(FACTORY_GH_FIXTURE=str(fx))
        T = lambda *a: subprocess.run([sys.executable, str(GATE), "tasks", *a], cwd=repo,
                                      capture_output=True, text=True, env=env).stdout

        # build gate closed -> everything open is gated
        assert "NEXT: none ready" in T("next")
        approve_all_main(repo)
        out = T("list")
        assert "READY     api#11" in out and "WAITING   api#13" in out and "depends on api#12" in out
        assert "BLOCKED   api#14" in out and "IN-REVIEW web#21" in out and "PR #31" in out
        assert "GATED     api#15" in out and "api#10" not in out          # done tasks hidden
        out = T("next")
        assert out.startswith("NEXT: api#12 T-02 (story S-02, must)"), out   # must before should, T order
        assert "web#20" in out and "api#11" in out                          # runners-up
        assert "DISPATCH: api#12 web#20 api#11" in out, out                 # assisted: max_parallel 3
        cfg["autonomy"] = {"preset": "autonomous", "max_parallel": 2}
        (Path(repo) / ".factory/config.json").write_text(json.dumps(cfg))
        assert "DISPATCH: api#12 web#20\n" in T("plan", "next", "")          # capped at max_parallel
        cfg["autonomy"] = {"preset": "autonomous", "max_parallel": 3, "max_tasks_per_run": 1}
        (Path(repo) / ".factory/config.json").write_text(json.dumps(cfg))
        assert "DISPATCH: api#12\n" in T("next")                             # and at max_tasks_per_run
        out = T("story", "S-02")
        assert "STORY S-02: 2 ready of 4 tasks" in out, out
        assert "DISPATCH: api#12 web#20" in out
        assert "STORY S-09: no factory:task" in T("story", "S-09")
        assert "TASK api#13" in T("plan", "api#13", "") and "WAITING" in T("plan", "api#13", "")
        assert T("plan", "next", "").startswith("NEXT: api#12")
        assert "DISPATCH" in T("plan", "story", "S-02")
        # gh unavailable -> graceful message, no traceback
        bad = isolate.env(PATH="/nonexistent")
        r = subprocess.run([sys.executable, str(GATE), "tasks", "next"], cwd=repo, capture_output=True, text=True, env=bad)
        assert "TASKS UNAVAILABLE" in r.stdout and "Traceback" not in r.stderr, r


def test_storyless_blocker_inherits_priority():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        cfg = json.loads((Path(repo) / ".factory/config.json").read_text())
        cfg["repos"]["product"]["github"] = "me/bk-product"
        cfg["repos"]["api"]["github"] = "me/bk-api"
        cfg["repos"]["web"]["github"] = "me/bk-web"
        (Path(repo) / ".factory/config.json").write_text(json.dumps(cfg))
        lab = lambda *n: [{"name": x} for x in n]
        story = lambda num, sid, prio: {"number": num, "title": f"[{sid}] story", "state": "OPEN",
                                         "labels": lab("factory:story", f"priority:{prio}"), "body": ""}
        task = lambda num, tid, story_no=None, deps="": {
            "number": num, "title": f"[{tid}] task {tid}", "state": "OPEN", "labels": lab("factory:task", "be"),
            "body": (f"Implements me/bk-product#{story_no} (ACs: AC1)\n" if story_no else "")
                    + (f"Depends on {deps}\n" if deps else "") + "### What\nstuff"}
        fixture = {
            "issues": {
                "me/bk-product": [story(1, "S-01", "must"), story(2, "S-02", "could")],
                "me/bk-api": [
                    task(10, "T-01", 1),                                  # ready, must
                    task(11, "T-02", 1),                                  # ready, must
                    task(30, "T-CR001-01"),                               # no story: the sync
                    task(31, "T-CR001-02", deps="me/bk-api#30"),          # no story, waits on the sync
                    task(32, "T-CR001-03", 1, deps="me/bk-api#31"),       # must, two steps behind the sync
                    task(40, "T-90"),                                     # no story, nothing waits: stays last
                    task(41, "T-91", 2, deps="me/bk-api#40"),             # could waits on T-90
                ],
                "me/bk-web": [],
            },
            "prs": {"me/bk-api": [], "me/bk-web": []},
        }
        fx = Path(repo) / "fixture.json"
        fx.write_text(json.dumps(fixture))
        env = isolate.env(FACTORY_GH_FIXTURE=str(fx))
        T = lambda *a: subprocess.run([sys.executable, str(GATE), "tasks", *a], cwd=repo,
                                      capture_output=True, text=True, env=env).stdout
        approve_all_main(repo)
        out = T("next")
        assert out.startswith("NEXT: api#30 T-CR001-01 (story -, must, from api#32)"), out
        assert "DISPATCH: api#30 api#10 api#11" in out, out
        listing = T("list")
        assert "prio=must^" in listing and "priority from api#32" in listing, listing
        row40 = next(l for l in listing.splitlines() if "api#40" in l)
        assert "prio=could^" in row40, row40                                 # inherits could, not must


def test_story_and_epic_sync():
    import os
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        cfg = json.loads((Path(repo) / ".factory/config.json").read_text())
        cfg["repos"]["product"]["github"] = "Me/BK-product"          # case differs from issue links
        cfg["repos"]["api"]["github"] = "me/bk-api"
        cfg["repos"]["web"]["github"] = "me/bk-web"
        (Path(repo) / ".factory/config.json").write_text(json.dumps(cfg))
        lab = lambda *n: [{"name": x} for x in n]
        epic = lambda num, eid, state="OPEN": {"number": num, "title": f"[{eid}] epic", "state": state,
                                               "labels": lab("factory:epic"), "body": ""}
        story = lambda num, sid, ep, state="OPEN": {"number": num, "title": f"[{sid}] story", "state": state,
                                                    "labels": lab("factory:story", "priority:must"),
                                                    "body": f"Part of #{ep}\n\nAs a user..."}
        task = lambda num, tid, s, state: {"number": num, "title": f"[{tid}] t", "state": state,
                                           "labels": lab("factory:task"),
                                           "body": f"Implements me/bk-product#{s} (ACs: AC1)\n"}
        fx = {"issues": {
            "me/bk-product": [epic(1, "E-01"), epic(2, "E-02"), epic(3, "E-03", "CLOSED"),
                              story(10, "S-01", 1), story(11, "S-02", 2), story(12, "S-03", 3, "CLOSED"),
                              story(13, "S-04", 2)],
            "me/bk-api": [task(20, "T-01", 10, "CLOSED"), task(21, "T-02", 11, "CLOSED"),
                          task(22, "T-03", 12, "OPEN")],
            "me/bk-web": [task(30, "T-04", 10, "CLOSED"), task(31, "T-05", 11, "OPEN")]},
            "prs": {}}
        f = Path(repo) / "fx.json"
        f.write_text(json.dumps(fx))
        env = isolate.env(FACTORY_GH_FIXTURE=str(f))
        T = lambda *a: subprocess.run([sys.executable, str(GATE), "tasks", *a], cwd=repo,
                                      capture_output=True, text=True, env=env).stdout
        out = T("sync")
        assert "SYNC WOULD: close story S-01" in out, out          # all tasks closed (api + web)
        assert "close epic E-01" in out                            # its only story now closed
        assert "story S-02" not in out and "epic E-02" not in out  # S-02 has an open task
        assert "reopen story S-03" in out and "reopen epic E-03" in out   # new open work (e.g. a CR)
        assert "S-04" not in out                                   # no tasks yet -> untouched
        assert "Dry run" in out
        out = T("sync", "--apply")
        assert "SYNC APPLIED: close story S-01" in out and "Dry run" not in out, out
        # everything consistent -> nothing to do
        fx["issues"]["me/bk-api"] = [task(20, "T-01", 10, "CLOSED")]
        fx["issues"]["me/bk-web"] = []
        fx["issues"]["me/bk-product"] = [epic(1, "E-01", "CLOSED"), story(10, "S-01", 1, "CLOSED")]
        f.write_text(json.dumps(fx))
        assert "up to date" in T("sync")


def test_autonomy_settings_and_protection():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        cfgp = Path(repo) / ".factory/config.json"
        assert json.loads(cfgp.read_text())["autonomy"] == {"preset": "assisted"}
        out = run(repo, "autonomy")[1]
        assert out.startswith("AUTONOMY assisted: QA runs automatically, 1 auto-fix round(s); asks for your OK before "
                              "starting a task and before merging"), out
        assert "Phase approvals, prod releases and merges of the always-yours paths (CI/infra, auth, contract, destructive migrations…) always need you" in out
        assert "Autonomy (build phase): assisted" in run(repo, "status")[1]

        out = run(repo, "autonomy", "autonomous")[1]
        assert "AUTONOMY SET: mode 'autonomous'" in out and "starts ready tasks and goes on to the next (max 5 per run)" in out
        assert "merges PRs that pass the merge rules" in out
        out = run(repo, "autonomy", "set", "max_fix_rounds", "3")[1]
        assert "max_fix_rounds = 3" in out and "3 auto-fix round(s)" in out
        assert "between 0 and 3; nothing changed" in run(repo, "autonomy", "set", "max_fix_rounds", "9")[1]
        assert "expects true/false" in run(repo, "autonomy", "set", "auto_qa", "maybe")[1]
        assert "can't be automated" in run(repo, "autonomy", "set", "auto_approve", "true")[1]
        assert "merge = false" in run(repo, "autonomy", "set", "merge", "off")[1]
        assert "asks for your OK before every merge (merge off)" in run(repo, "autonomy")[1]
        assert "unknown mode" in run(repo, "autonomy", "preset", "yolo")[1]
        assert "no longer exists" in run(repo, "autonomy", "preset", "autopilot")[1]
        assert "overrides cleared" in run(repo, "autonomy", "manual")[1]
        assert "you start every step" in run(repo, "autonomy")[1]

        # hand-edited config: bad values are clamped/ignored with warnings, never crash
        cfg = json.loads(cfgp.read_text())
        cfg["autonomy"] = {"preset": "assisted", "max_parallel": 50, "merge": "yes", "auto_approve": True, "auto_qa": "yes", "foo": 1}
        cfgp.write_text(json.dumps(cfg))
        out = run(repo, "autonomy")[1]
        assert "clamped to 5" in out, out
        assert "'auto_approve' ignored" in out and "'merge' must be true/false" in out and "'auto_qa' must be true/false" in out and "unknown autonomy key 'foo'" in out

        # hook: agents can't change autonomy, but can edit other config
        def h(event):
            return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event),
                                  capture_output=True, text=True, cwd=repo).returncode
        cur = json.loads(cfgp.read_text())
        same = dict(cur, repos={"product": {"github": "me/p", "path": "."}})
        changed = dict(cur, autonomy={"preset": "autopilot"})
        assert h({"tool_name": "Write", "tool_input": {"file_path": str(cfgp), "content": json.dumps(same)}}) == 0
        assert h({"tool_name": "Write", "tool_input": {"file_path": str(cfgp), "content": json.dumps(changed)}}) == 2
        dropped = {k: v for k, v in cur.items() if k != "autonomy"}
        assert h({"tool_name": "Write", "tool_input": {"file_path": str(cfgp), "content": json.dumps(dropped)}}) == 2
        assert h({"tool_name": "Edit", "tool_input": {"file_path": str(cfgp), "old_string": '"preset": "assisted"',
                                                       "new_string": '"preset": "autopilot"'}}) == 2
        assert h({"tool_name": "Edit", "tool_input": {"file_path": str(cfgp), "old_string": "OWNER/PRODUCT-api",
                                                       "new_string": "me/booking-api"}}) == 0
        assert h({"tool_name": "MultiEdit", "tool_input": {"file_path": str(cfgp), "edits": [
            {"old_string": "x", "new_string": "y"}, {"old_string": "\"max_fix_rounds\": 1", "new_string": "\"max_fix_rounds\": 3"}]}}) == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": 'bash "/p/scripts/gate" autonomy preset autonomous'}}) == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": 'bash "/p/scripts/gate" autonomy autonomous'}}) == 2
        assert h({"tool_name": "Bash", "tool_input": {"command": 'bash "/p/scripts/gate" autonomy show'}}) == 0
        assert h({"tool_name": "Bash", "tool_input": {"command": "sed -i s/assisted/autopilot/ .factory/config.json"}}) == 2


def test_bug_priority_ids_and_story_reopen():
    import os
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        cfgp = Path(repo) / ".factory/config.json"
        cfg = json.loads(cfgp.read_text())
        cfg["repos"]["product"]["github"] = "me/bk-product"
        cfg["repos"]["api"]["github"] = "me/bk-api"
        cfg["repos"]["web"]["github"] = "me/bk-web"
        cfgp.write_text(json.dumps(cfg))
        approve_all_main(repo)
        lab = lambda *n: [{"name": x} for x in n]
        story = lambda num, sid, prio, state="OPEN": {"number": num, "title": f"[{sid}] s", "state": state,
                                                     "labels": lab("factory:story", f"priority:{prio}"), "body": ""}
        task = lambda num, title, s, labels, state="OPEN": {"number": num, "title": title, "state": state,
                                                            "labels": lab("factory:task", *labels),
                                                            "body": f"Implements me/bk-product#{s}\n"}
        fx = {"issues": {
            "me/bk-product": [story(1, "S-01", "must"), story(2, "S-02", "should", "CLOSED"), story(3, "S-03", "could")],
            "me/bk-api": [task(10, "[T-01] feature must", 1, ("be",)),
                          task(11, "[BUG-001] low bug", 2, ("be", "bug", "severity:low"), "CLOSED"),
                          task(12, "[BUG-002] medium bug", 2, ("be", "bug", "severity:medium"))],
            "me/bk-web": [task(20, "[BUG-007] high bug", 2, ("fe", "bug", "severity:high")),
                          task(21, "[T-09] feature could", 3, ("fe",))]},
            "prs": {}}
        f = Path(repo) / "fx.json"
        f.write_text(json.dumps(fx))
        env = isolate.env(FACTORY_GH_FIXTURE=str(f))
        T = lambda *a: subprocess.run([sys.executable, str(GATE), "tasks", *a], cwd=repo,
                                      capture_output=True, text=True, env=env).stdout
        out = T("next")
        assert out.startswith("NEXT: web#20 BUG-007 (story S-02, bug, high)"), out   # high bug beats a must feature
        assert "api#10" in out                                                     # must feature is runner-up
        listing = T("list")
        order = [l.split()[1] for l in listing.splitlines() if l.startswith("  READY")]
        assert order == ["web#20", "api#10", "api#12", "web#21"], order            # high > must > medium(=should) > could
        assert "prio=BUG-high" in listing
        assert T("bug-id").strip() == "BUG-ID: BUG-008"
        # an open bug fix against a closed story reopens it; after the fix is merged it closes again
        assert "reopen story S-02" in T("sync")
        for t_ in fx["issues"]["me/bk-api"] + fx["issues"]["me/bk-web"]:
            if t_["number"] in (12, 20):
                t_["state"] = "CLOSED"
        fx["issues"]["me/bk-product"][1]["state"] = "OPEN"
        f.write_text(json.dumps(fx))
        assert "close story S-02" in T("sync")


def test_hotfix_tasks_rank_first_skip_gate_and_wait_for_backport():
    import os
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        cfgp = Path(repo) / ".factory/config.json"
        cfg = json.loads(cfgp.read_text())
        cfg["repos"]["product"]["github"] = "me/bk-product"
        cfg["repos"]["api"]["github"] = "me/bk-api"
        cfg["repos"]["web"]["github"] = "me/bk-web"
        cfgp.write_text(json.dumps(cfg))
        # build gate is NOT open: features are gated, hotfixes are not
        lab = lambda *n: [{"name": x} for x in n]
        fx = {"issues": {
            "me/bk-product": [],
            "me/bk-api": [
                {"number": 10, "title": "[T-01] feature", "state": "OPEN", "labels": lab("factory:task", "be"),
                 "body": ""},
                {"number": 30, "title": "[BUG-004] prod double booking", "state": "OPEN",
                 "labels": lab("factory:task", "be", "bug", "severity:critical", "hotfix"),
                 "body": "Hotfix: v1.4.1 (base: hotfix/v1.4.1)\n"},
                {"number": 31, "title": "[BUG-005] other prod bug", "state": "OPEN",
                 "labels": lab("factory:task", "be", "bug", "severity:high", "hotfix"),
                 "body": "Hotfix: v1.4.1\n"}],
            "me/bk-web": [
                {"number": 40, "title": "[BUG-006] high bug", "state": "OPEN",
                 "labels": lab("factory:task", "fe", "bug", "severity:critical"), "body": ""}]},
            "prs": {},
            "merged_prs": {"me/bk-api": [
                {"number": 77, "body": "Closes #31", "headRefName": "factory/31-fix", "baseRefName": "hotfix/v1.4.1"},
                {"number": 78, "body": "Closes #30", "headRefName": "factory/30-x", "baseRefName": "hotfix/v1.3.9"}]}}
        f = Path(repo) / "fx.json"
        f.write_text(json.dumps(fx))
        env = isolate.env(FACTORY_GH_FIXTURE=str(f))
        T = lambda *a: subprocess.run([sys.executable, str(GATE), "tasks", *a], cwd=repo,
                                      capture_output=True, text=True, env=env).stdout
        out = T("next")
        assert out.startswith("NEXT: api#30 BUG-004 (story -, HOTFIX v1.4.1, base hotfix/v1.4.1)"), out
        listing = T("list")
        assert "GATED     api#10" in listing and "GATED     web#40" in listing, listing   # features/bugs gated
        assert "BACKPORT  api#31" in listing and "prio=HOTFIX" in listing, listing      # merged into hotfix, not main
        one = T("plan", "api#30")
        assert "HOTFIX: v1.4.1  base branch: hotfix/v1.4.1" in one, one
        hot = T("hotfix")
        assert hot.startswith("HOTFIXES: 2 open") and "BACKPORT PENDING: api#31(v1.4.1)" in hot, hot
        # back-merge PR opened to main -> in review; merged to main (issue closed) -> done
        fx["prs"]["me/bk-api"] = [{"number": 79, "body": "Closes #31", "headRefName": "factory/31-backport"}]
        f.write_text(json.dumps(fx))
        assert "IN-REVIEW api#31" in T("list")
        fx["issues"]["me/bk-api"][2]["state"] = "CLOSED"
        f.write_text(json.dumps(fx))
        assert "BACKPORT PENDING" not in T("hotfix")


def test_spec_pack_extracts_only_referenced_specs():
    import os, shutil
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        cfgp = Path(repo) / ".factory/config.json"
        cfg = json.loads(cfgp.read_text())
        cfg["repos"]["product"]["github"] = "me/bk-product"
        cfg["repos"]["api"]["github"] = "me/bk-api"
        cfg["repos"]["web"]["github"] = "me/bk-web"
        cfgp.write_text(json.dumps(cfg))
        write(repo, "docs/factory/01-requirements/PRD.md",
              "# PRD\n## 7. Stories\n### S-01 Create order\n- AC1: Given items, then created.\n"
              "### S-02 List orders\n- AC1: lists them.\n## 8. NFRs\nfast\n")
        shutil.copy(PLUGIN / "templates/openapi.yaml", Path(repo) / "docs/factory/02-architecture/openapi.yaml")
        write(repo, "docs/factory/02-architecture/ARCHITECTURE.md",
              "# Arch\n## 5. Decisions\nx\n## 6. Backend design\nOrders slice: handlers.\n### Orders\ndetail\n## 7. Frontend\ny\n")
        write(repo, "docs/factory/02-architecture/adr/0001-database.md", "# ADR 0001: Azure SQL\nchosen")
        write(repo, "docs/factory/02-architecture/adr/0002-hosting.md", "# ADR 0002: App Service")
        write(repo, "docs/factory/03-design/UI-SPEC.md",
              "# UI\n## 6. Screens\n### SCR-01 Orders list\nlist\n### SCR-02 Order form\nform states: empty, error\n## 7. Components\n")
        write(repo, "docs/factory/05-qa/TEST-PLAN.md",
              "# TP\n| Story · AC | Test case | Level |\n| --- | --- | --- |\n| S-01 · AC1 | TC-001 create | Integration |\n"
              "| S-02 · AC1 | TC-002 list | Integration |\n")
        body = ("Implements me/bk-product#1 (ACs: AC1)\n\n### Spec references (binding)\n"
                "- `docs/factory/02-architecture/openapi.yaml`: operationIds `createOrder`, `deleteOrder`\n"
                "- `ARCHITECTURE.md` §6 feature `Orders`; ADR 0001\n- `UI-SPEC.md` SCR-02\n- `TEST-PLAN.md` TC-001\n")
        fx = {"issues": {"me/bk-product": [{"number": 1, "title": "[S-01] Create order", "state": "OPEN",
                                             "labels": [{"name": "factory:story"}], "body": ""}],
                         "me/bk-api": [{"number": 12, "title": "[T-03] createOrder", "state": "OPEN",
                                        "labels": [{"name": "factory:task"}], "body": body}]}}
        f = Path(repo) / "fx.json"
        f.write_text(json.dumps(fx))
        env = isolate.env(FACTORY_GH_FIXTURE=str(f))
        out = subprocess.run([sys.executable, str(GATE), "spec", "api#12"], cwd=repo,
                             capture_output=True, text=True, env=env).stdout
        assert out.startswith("# Spec pack for me/bk-api#12"), out
        assert "### S-01 Create order" in out and "S-02 List orders" not in out          # only its story
        assert "operationId: createOrder" in out and "listOrders" not in out           # only its operation
        assert "CreateOrderRequest:" in out and "ProblemDetails:" in out               # schemas it references (recursive)
        assert "OrderPage" not in out                                                  # not unrelated schemas
        assert "## Architecture §6" in out and "Orders slice" in out and "## 7. Frontend" not in out
        assert "ADR 0001: Azure SQL" in out and "App Service" not in out
        assert "### SCR-02 Order form" in out and "SCR-01 Orders list" not in out
        assert "TC-001 create" in out and "TC-002" not in out
        assert "- operationId deleteOrder" in out                                      # reported as missing
        assert len(out) < len("".join(p.read_text() for p in (Path(repo) / "docs").rglob("*.md")) +
                              (Path(repo) / "docs/factory/02-architecture/openapi.yaml").read_text())
        bad = subprocess.run([sys.executable, str(GATE), "spec", "nonsense"], cwd=repo,
                             capture_output=True, text=True, env=env).stdout
        assert "SPEC PACK UNAVAILABLE" in bad


def exp_doc(repo, folder, name, text):
    write(repo, f"docs/factory/explorations/{folder}/{name}", text)


def test_exploration_flow():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        # explorations run any time: nothing in main is approved yet
        code, out = run(repo, "explore", "new", "Offline mode!")
        assert code == 0 and "EXP-001" in out, out
        f = "EXP-001-offline-mode"
        assert (Path(repo) / "docs/factory/explorations" / f).is_dir()
        assert run(repo, "explore", "check", "approach", "EXP-001")[0] == 0
        assert run(repo, "explore", "check", "poc", "EXP-001")[0] == 3
        assert run(repo, "approve", "EXP-001", "approach")[0] == 3            # FINDINGS.md missing
        exp_doc(repo, f, "FINDINGS.md", "# F\n**Chosen approach:** <A, B or C, filled in after the human picks>\n")
        assert status(repo)["EXP-001: approach"] == "draft"
        code, out = run(repo, "approve", "EXP-001", "approach")
        assert code == 3 and "Chosen approach" in out, out                     # placeholder only
        exp_doc(repo, f, "FINDINGS.md", "# F\n**Chosen approach:** B, service worker cache\n")
        code, out = run(repo, "approve", "EXP-001", "approach")
        assert code == 0 and "service worker" in out, out
        assert run(repo, "explore", "check", "poc", "EXP-001")[0] == 0
        assert run(repo, "explore", "promote", "EXP-001")[0] == 3              # PoC not approved
        exp_doc(repo, f, "POC-REPORT.md", "works")
        assert run(repo, "approve", "EXP-001", "poc")[0] == 3                  # brief missing
        exp_doc(repo, f, "POC-BRIEF.md", "prove sync")
        time.sleep(1.05)
        assert run(repo, "approve", "EXP-001", "poc")[0] == 0
        s = status(repo)
        assert s["EXP-001: approach"] == "approved" and s["EXP-001: poc"] == "approved"
        assert s["requirements"] == "not-started"                               # main untouched

        # drift: editing the findings un-approves; re-approving the approach makes the PoC stale
        exp_doc(repo, f, "FINDINGS.md", "# F\n**Chosen approach:** B, service worker cache + IndexedDB\n")
        assert status(repo)["EXP-001: approach"] == "changed"
        assert run(repo, "explore", "promote", "EXP-001")[0] == 3
        time.sleep(1.05)
        assert run(repo, "approve", "EXP-001", "approach")[0] == 0
        assert status(repo)["EXP-001: poc"] == "stale"
        assert run(repo, "explore", "promote", "EXP-001")[0] == 3
        time.sleep(1.05)
        assert run(repo, "approve", "EXP-001", "poc")[0] == 0

        code, out = run(repo, "explore", "promote", "EXP-001")
        assert code == 0 and "CR-001" in out, out
        state = json.loads((Path(repo) / ".factory/state.json").read_text())
        assert state["changes"]["CR-001"]["exploration"] == "EXP-001"
        assert state["explorations"]["EXP-001"]["status"] == "promoted"
        assert (Path(repo) / "docs/factory/changes/CR-001-offline-mode/01-requirements").is_dir()
        assert "CR-001" in (Path(repo) / f"docs/factory/explorations/{f}/DECISION.md").read_text()
        assert run(repo, "approve", "EXP-001", "poc")[0] == 3                  # frozen
        assert run(repo, "explore", "promote", "EXP-001")[0] == 3
        assert "EXP-001: approach" not in status(repo)                          # closed: hidden from brief
        approve_all_main(repo)
        code, out = run(repo, "check", "requirements", "--scope", "CR-001")
        assert code == 0 and "promoted from EXP-001" in out and f in out, out
        assert "EXP-001" in run(repo, "status")[1]

        # reject: needs a reason, works through the `pre` injection, keeps the record
        run(repo, "explore", "new", "Blockchain receipts")
        assert run(repo, "explore", "reject", "EXP-002")[0] == 2
        code, out = run(repo, "explore", "pre", "reject EXP-002 too costly for what it gives")
        assert code == 0 and "REJECTED" in out, out
        assert "too costly" in (Path(repo) / "docs/factory/explorations/EXP-002-blockchain-receipts/DECISION.md").read_text()
        code, out = run(repo, "explore", "pre", "EXP-002")
        assert "REJECTED" in out and "frozen" in out
        assert "EXP-002" in run(repo, "explore", "pre", "")[1]                 # list
        assert run(repo, "approve", "EXP-002", "approach")[0] == 3


def test_hook_exploration_and_spike_guards():
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        run(repo, "explore", "new", "Offline mode")
        f = "EXP-001-offline-mode"

        def h(event, cwd=repo):
            event.setdefault("cwd", cwd)
            return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event),
                                  capture_output=True, text=True, cwd=repo).returncode

        def w(name):
            return {"tool_name": "Write", "tool_input": {"file_path": f"{repo}/docs/factory/explorations/{f}/{name}"}}

        def b(cmd):
            return {"tool_name": "Bash", "tool_input": {"command": cmd}}

        assert h(w("FINDINGS.md")) == 0
        assert h(w("notes/research.md")) == 0
        assert h(w("POC-BRIEF.md")) == 2                                        # approach not approved
        assert h(w("DECISION.md")) == 2
        assert h({"tool_name": "Write", "tool_input": {"file_path": f"{repo}/docs/factory/explorations/EXP-009-x/FINDINGS.md"}}) == 2
        assert h(b(f"echo x > docs/factory/explorations/{f}/POC-REPORT.md")) == 2
        assert h(b(f"echo x > docs/factory/explorations/{f}/FINDINGS.md")) == 0
        assert h(b('bash "/p/scripts/gate" explore reject EXP-001 nah')) == 2
        assert h(b('bash "/p/scripts/gate" explore pre "reject EXP-001 nah"')) == 2
        assert h(b('bash "/p/scripts/gate" explore new Something')) == 0
        assert h(b('bash "/p/scripts/gate" approve EXP-001 approach')) == 2

        exp_doc(repo, f, "FINDINGS.md", "Chosen approach: A")
        assert run(repo, "approve", "EXP-001", "approach")[0] == 0
        assert h(w("POC-BRIEF.md")) == 0
        assert h(b(f"echo x > docs/factory/explorations/{f}/POC-REPORT.md")) == 0

        # spike branches: pushed, never PR'd or merged
        assert h(b("git push -u origin spike/EXP-001-offline-mode")) == 0
        assert h(b("gh pr create --head spike/EXP-001-offline-mode --fill")) == 2
        assert h(b("git merge origin/spike/EXP-001-offline-mode")) == 2
        assert h(b("git cherry-pick origin/spike/EXP-001-offline-mode~2")) == 2
        assert h(b("git push origin spike/EXP-001-offline-mode:main")) == 2
        with tempfile.TemporaryDirectory() as code:
            subprocess.run(["git", "init", "-q", "-b", "main", code], check=True)
            subprocess.run(["git", "-C", code, "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "-q", "--allow-empty", "-m", "x"], check=True)
            subprocess.run(["git", "-C", code, "checkout", "-q", "-b", "spike/EXP-001-offline-mode"], check=True)
            assert h(b(f"cd {code} && gh pr create --fill")) == 2
            assert h(b("gh pr create --fill"), cwd=code) == 2

        # hotfix branches: only reviewed PRs; a PR into one passes even with the build phase closed
        assert h(b("gh pr create --repo me/api --fill")) == 2                          # build not open
        assert h(b("gh pr create --repo me/api --base hotfix/v1.4.1 --fill")) == 0
        assert h(b("gh pr create --repo me/api -B hotfix/v1.4.1 --fill")) == 0
        assert h(b("git push -u origin factory/31-double-booking")) == 0
        assert h(b("git push origin hotfix/v1.4.1")) == 2
        assert h(b("git push origin HEAD:hotfix/v1.4.1")) == 2
        assert h(b("git push origin HEAD:refs/heads/hotfix/v1.4.1")) == 2

        # closed explorations are frozen
        run(repo, "explore", "pre", "reject EXP-001 not needed")
        assert h(w("FINDINGS.md")) == 2


def test_qa_triage_and_brief_outputs():
    import os
    sys.path.insert(0, str(PLUGIN / "scripts"))
    import tasks
    f = lambda *paths, add=10, dele=2, **kw: {"files": [{"path": p} for p in paths], "additions": add,
                                              "deletions": dele, "title": kw.get("title", "[T-01] x"),
                                              "body": kw.get("body", "Closes #1"), "baseRefName": kw.get("base", "main"),
                                              "labels": [{"name": n} for n in kw.get("labels", [])]}
    assert tasks.triage(f("src/Features/Bookings/List.cs", "tests/Bookings/ListTests.cs"))[0] == "LIGHT"
    assert tasks.triage(f("README.md", "tests/a.test.ts", add=500))[0] == "LIGHT"              # docs/tests only
    assert tasks.triage(f("src/a.ts", "src/b.ts", add=200))[0] == "FULL"                       # too big
    assert tasks.triage(f("src/a.ts", "src/b.ts", "src/c.ts", "src/d.ts", "src/e.ts"))[0] == "FULL"  # too many files
    for sensitive in ("contracts/openapi.yaml", "src/Api/Program.cs", "src/Data/Migrations/0002_x.cs",
                      "src/Features/Auth/Login.cs", "src/AuthorizationPolicies.cs", ".github/workflows/ci.yml",
                      "package.json", "src/Api/Api.csproj", "src/Api/appsettings.Development.json", "src/mocks/handlers.ts"):
        v, why = tasks.triage(f(sensitive))
        assert v == "FULL" and "touches" in why, (sensitive, why)
    assert tasks.triage(f("src/a.ts", labels=["bug"]))[0] == "FULL"
    assert tasks.triage(f("src/a.ts", base="hotfix/v1.2.3"))[0] == "FULL"
    assert tasks.triage(f("src/a.ts", title="[BUG-001] back-merge hotfix v1.2.3"))[0] == "FULL"
    assert tasks.triage(f())[0] == "FULL"                                                        # no file list
    with tempfile.TemporaryDirectory() as repo:
        subprocess.run(["git", "init", "-q", repo], check=True)
        run(repo, "init")
        cfgp = Path(repo) / ".factory/config.json"
        cfg = json.loads(cfgp.read_text())
        for k in ("product", "api", "web"):
            cfg["repos"][k]["github"] = f"me/bk-{k}"
        cfgp.write_text(json.dumps(cfg))
        fx = Path(repo) / "fx.json"
        fx.write_text(json.dumps({"pr_view": {"me/bk-api#31": f("src/Features/X/A.cs")}}))
        env = isolate.env(FACTORY_GH_FIXTURE=str(fx))
        T = lambda *a: subprocess.run([sys.executable, str(GATE), "tasks", *a], cwd=repo,
                                      capture_output=True, text=True, env=env).stdout
        assert T("triage", "api", "31").startswith("TRIAGE: LIGHT (small change (1 files, 12 lines))")
        assert T("triage", "me/bk-api", "#31").startswith("TRIAGE: LIGHT")
        assert T("triage", "web", "99").startswith("TRIAGE: FULL (couldn't read me/bk-web#99")
        assert T("triage", "api").startswith("Usage:")
        _, out = run(repo, "autonomy", "show", "--brief")
        assert out.splitlines()[1].strip().startswith("auto_qa=true max_fix_rounds=1"), out
        assert "automatic developer-fix" not in out                                             # no descriptions
        _, out = run(repo, "config", "--brief")
        assert out.startswith("CONFIG {") and "autonomy" not in out.splitlines()[0] and "me/bk-api" in out
        assert len(out.splitlines()) <= 3


if __name__ == "__main__":
    test_helpers_ignore_a_session_project_dir()
    test_qa_triage_and_brief_outputs()
    test_spec_pack_extracts_only_referenced_specs()
    test_bug_priority_ids_and_story_reopen()
    test_hotfix_tasks_rank_first_skip_gate_and_wait_for_backport()
    test_hook_prod_approval_is_human_only()
    test_ci_templates_are_valid_and_verify_versions()
    test_exploration_flow()
    test_hook_exploration_and_spike_guards()
    test_autonomy_settings_and_protection()
    test_story_and_epic_sync()
    test_task_selection_next_and_story()
    test_windows_python_launcher_and_encoding()
    test_hook_azure_guardrails()
    test_review_snapshots_and_diff()
    test_review_git_fallback_for_legacy_approvals()
    test_change_request_flow()
    test_hook_allows_main_docs_during_merge()
    test_hook_change_request_paths()
    test_config_created_and_printed()
    test_hook_blocks_writes_into_gated_phase()
    test_full_flow()
    test_hook_blocks_self_approval_and_state_edits()
    print("all tests passed")
