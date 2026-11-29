"""Run: python3 -m pytest plugins/factory/tests -q  (or python3 test_ci.py)"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
GATE = PLUGIN / "scripts" / "gate.py"
sys.path.insert(0, str(PLUGIN / "scripts"))

R = "me/bk-api"
CHECKS = f"pr checks 31 --repo {R} --json name,bucket,link,state"
HEAD = f"pr view 31 --repo {R} --json headRefOid"
RUN = f"run view 777 --repo {R} --json attempt,jobs"
LOG = f"run view 777 --repo {R} --log-failed"
RERUN = f"run rerun 777 --repo {R} --failed"
LINK = "https://github.com/me/bk-api/actions/runs/777/job/1"


def check(name, bucket):
    return {"name": name, "bucket": bucket, "link": LINK, "state": bucket.upper()}


def job(name, conclusion, *failed_steps):
    return {"name": name, "conclusion": conclusion,
            "steps": [{"name": s, "conclusion": "failure"} for s in failed_steps]}


def log(job_name, step, *lines):
    return "\n".join(f"{job_name}\t{step}\t2026-11-29T10:00:00.0000000Z {l}" for l in lines)


def repo_with(fixture):
    tmp = tempfile.mkdtemp()
    subprocess.run(["git", "init", "-q", tmp], check=True)
    subprocess.run([sys.executable, str(GATE), "init"], cwd=tmp, capture_output=True, check=True)
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    for k in ("product", "api", "web"):
        cfg["repos"][k]["github"] = f"me/bk-{k}"
    cfgp.write_text(json.dumps(cfg))
    fx = Path(tmp) / "fx.json"
    fx.write_text(json.dumps({"gh": fixture}))
    env = dict(os.environ, FACTORY_GH_FIXTURE=str(fx), FACTORY_CI_POLL="0", FACTORY_HOME=str(Path(tmp) / "fhome"),
               FACTORY_TG_FIXTURE=str(Path(tmp) / "tg.jsonl"))
    return tmp, env


def wait(fixture, *extra):
    tmp, env = repo_with(fixture)
    p = subprocess.run([sys.executable, str(GATE), "ci", "wait", "api", "31", *extra], cwd=tmp,
                       capture_output=True, text=True, env=env)
    return p.stdout


def test_parsers():
    import ci
    lines = ["  Failed Bk.Api.Tests.Bookings.ListTests.Returns_404 [12 ms]", "  Error Message:",
             "   Assert.Equal() Failure: Expected: 404 Actual: 200",
             " FAIL  src/features/list/List.test.tsx > List > shows empty state",
             "AssertionError: expected 'x' to be 'y'",
             "  1) [chromium] › e2e/bookings.spec.ts:12:5 › books a slot",
             "    Error: Timed out 5000ms waiting for expect(locator).toBeVisible()"]
    got = dict(ci.test_failures(lines))
    assert got["Bk.Api.Tests.Bookings.ListTests.Returns_404"].startswith("Assert.Equal() Failure")
    assert got["src/features/list/List.test.tsx > List > shows empty state"].startswith("AssertionError")
    assert "Timed out" in got["e2e/bookings.spec.ts:12:5 › books a slot"]
    assert ci.parse_duration("9m", 1) == 540 and ci.parse_duration("30s", 1) == 30 and ci.parse_duration("x", 7) == 7
    assert ci.split_log(log("build-test", "Run dotnet test", "a", "b")) == {"build-test": {"Run dotnet test": ["a", "b"]}}


def test_passed_pending_and_skipped_jobs():
    out = wait({HEAD: {"headRefOid": "abc123def4567890"},
                CHECKS: {"seq": [[check("build-test", "pending"), check("wake-runner", "pending")],
                                 [check("build-test", "pass"), check("deploy-dev", "skipping"), check("wake-runner", "fail")]]}})
    assert out.startswith("CI PASSED abc123def456"), out
    out = wait({HEAD: {"headRefOid": "abc123def4567890"}, CHECKS: [check("build-test", "pending")]}, "--max-wait", "0s")
    assert out.startswith("CI PENDING abc123def456") and "Run the same command again" in out, out
    out = wait({HEAD: {"headRefOid": "abc"}, CHECKS: [check("deploy-dev", "pass")]}, "--max-wait", "0s")
    assert out.startswith("CI NONE"), out


def test_real_failure_lists_tests():
    out = wait({HEAD: {"headRefOid": "abc"}, CHECKS: [check("build-test", "fail")],
                RUN: {"attempt": 1, "jobs": [job("build-test", "failure", "Run dotnet test --no-build")]},
                LOG: log("build-test", "Run dotnet test --no-build",
                         "  Failed Bk.Api.Tests.ListTests.Returns_404 [12 ms]", "  Error Message:",
                         "   Assert.Equal() Failure: Expected: 404 Actual: 200")})
    assert out.startswith("CI REAL abc: 1 failure(s)"), out
    assert "  Bk.Api.Tests.ListTests.Returns_404: Assert.Equal() Failure" in out


def test_build_error_without_tests_is_real():
    out = wait({HEAD: {"headRefOid": "abc"}, CHECKS: [check("build-test", "fail")],
                RUN: {"attempt": 1, "jobs": [job("build-test", "failure", "Run dotnet build --no-restore -warnaserror")]},
                LOG: log("build-test", "Run dotnet build --no-restore -warnaserror",
                         "Restoring...", "src/A.cs(3,1): error CS1002: ; expected")})
    assert out.startswith("CI REAL abc: 1 failure(s)"), out
    assert "build-test / Run dotnet build" in out and "error CS1002" in out


def test_format_only():
    out = wait({HEAD: {"headRefOid": "abc"}, CHECKS: [check("build-test", "fail")],
                RUN: {"attempt": 1, "jobs": [job("build-test", "failure", "Run dotnet format --verify-no-changes --no-restore")]},
                LOG: log("build-test", "Run dotnet format --verify-no-changes --no-restore", "WHITESPACE error")})
    assert out.startswith("CI FORMAT abc: build-test / Run dotnet format"), out
    assert "ci fix-format me/bk-api 31" in out


def test_load_failure_reruns_once_then_reports():
    tl = log("build-test", "Run dotnet test --no-build", "  Failed Bk.Api.Tests.SlowTests.Big [5000 ms]",
             "  Error Message:", "   System.Threading.Tasks.TaskCanceledException: A task was canceled.")
    # first attempt: re-run, then the re-run passes
    out = wait({HEAD: {"headRefOid": "abc"},
                CHECKS: {"seq": [[check("build-test", "fail")], [check("build-test", "pending")], [check("build-test", "pass")]]},
                RUN: {"attempt": 1, "jobs": [job("build-test", "failure", "Run dotnet test --no-build")]},
                LOG: tl, RERUN: ""})
    assert out.startswith("CI PASSED abc"), out
    # already the second attempt: report LOAD, no re-run (no fixture for it, so a re-run would fail)
    out = wait({HEAD: {"headRefOid": "abc"}, CHECKS: [check("build-test", "fail")],
                RUN: {"attempt": 2, "jobs": [job("build-test", "failure", "Run dotnet test --no-build")]}, LOG: tl})
    assert out.startswith("CI LOAD abc: build-test (System.Threading.Tasks.TaskCanceledException"), out
    # a job cancelled at the time limit is load too; with no time left the re-run is reported
    out = wait({HEAD: {"headRefOid": "abc"}, CHECKS: [check("build-test", "cancel")],
                RUN: {"attempt": 1, "jobs": [job("build-test", "cancelled")]},
                LOG: log("build-test", "Run dotnet test", "##[error]The job running on runner has exceeded the maximum execution time of 30 minutes."),
                RERUN: ""}, "--max-wait", "0s")
    assert out.startswith("CI RERUN abc: build-test"), out


def test_real_wins_over_load_and_errors_never_crash():
    out = wait({HEAD: {"headRefOid": "abc"}, CHECKS: [check("unit", "fail"), check("e2e", "fail")],
                RUN: {"attempt": 1, "jobs": [job("unit", "failure", "Run npx vitest run"), job("e2e", "failure", "Run npx playwright test")]},
                LOG: log("unit", "Run npx vitest run", " FAIL  src/a.test.ts > a > b", "AssertionError: expected 1 to be 2")
                + "\n" + log("e2e", "Run npx playwright test", "  1) [chromium] › e2e/x.spec.ts:3:1 › x",
                             "    Error: Timed out 5000ms waiting for expect")})
    assert out.startswith("CI REAL abc: 1 failure(s)"), out
    assert "src/a.test.ts > a > b: AssertionError" in out and "also a load failure in e2e" in out
    out = wait({})
    assert out.startswith("CI UNAVAILABLE: no fixture"), out
    tmp, env = repo_with({})
    p = subprocess.run([sys.executable, str(GATE), "ci", "wait", "api"], cwd=tmp, capture_output=True, text=True, env=env)
    assert p.returncode == 2


def test_fix_format_pushes_to_the_pr_branch():
    import shutil
    if not shutil.which("git"):
        return
    tmp, env = repo_with({f"pr view 31 --repo {R} --json headRefName,headRefOid":
                          {"headRefName": "factory/12-list", "headRefOid": "x"}})
    base = Path(tmp).parent / (Path(tmp).name + "-remotes")
    origin, clone = base / "origin.git", base / "bk-api"
    base.mkdir()
    g = lambda cwd, *a: subprocess.run(["git", *a], cwd=str(cwd), check=True, capture_output=True, text=True).stdout
    g(base, "init", "-q", "--bare", str(origin))
    g(base, "clone", "-q", str(origin), str(clone))
    (clone / "a.txt").write_text("messy  \n")
    g(clone, "add", "-A"); g(clone, "commit", "-qm", "init"); g(clone, "push", "-q", "origin", "HEAD:refs/heads/factory/12-list")
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    cfg["repos"]["api"]["path"] = str(clone)
    py = sys.executable.replace("\\", "/")
    fixer = f"\"{py}\" -c \"import pathlib;p=pathlib.Path('a.txt');p.write_text(p.read_text().rstrip()+chr(10))\""
    checker = f"\"{py}\" -c \"import pathlib,sys;sys.exit(pathlib.Path('a.txt').read_text().endswith(' '+chr(10)))\""
    cfg["ci"] = {"format_fix": {"api": [fixer]}, "format_check": {"api": [checker]}}
    cfgp.write_text(json.dumps(cfg))
    run = lambda: subprocess.run([sys.executable, str(GATE), "ci", "fix-format", "api", "31"], cwd=tmp,
                                 capture_output=True, text=True, env=env).stdout
    out = run()
    assert out.startswith("FIX-FORMAT: pushed") and "factory/12-list" in out, out
    assert g(origin, "log", "-1", "--format=%s", "factory/12-list").strip() == "style: auto-format (factory)"
    assert not (clone.parent / ".factory-worktrees" / "fmt-api-31").exists()
    assert run().startswith("FIX-FORMAT: nothing to change"), run()
    cfg["ci"]["format_fix"]["api"] = [f"\"{py}\" -c \"pass\""]
    cfg["ci"]["format_check"]["api"] = [f"\"{py}\" -c \"import sys;print('still bad');sys.exit(1)\""]
    cfgp.write_text(json.dumps(cfg))
    out = run()
    assert out.startswith("FIX-FORMAT: still failing") and "still bad" in out, out


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
