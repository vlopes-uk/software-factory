"""Run: python3 -m pytest plugins/factory/tests -q  (or python3 test_ci.py)"""
import isolate  # noqa: F401  first: never a real product, ~/.factory or Telegram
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
    env = isolate.env(FACTORY_GH_FIXTURE=str(fx), FACTORY_CI_POLL="0", FACTORY_HOME=str(Path(tmp) / "fhome"),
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


RUNS = "run list --repo me/bk-{} --workflow ci.yml --limit 30 --json databaseId,status,event,startedAt"


def slot(tmp, env, *extra):
    return subprocess.run([sys.executable, str(GATE), "ci", "slot", *extra], cwd=tmp, capture_output=True,
                          text=True, env=env).stdout


def test_ci_slot_limits_runs_across_both_repos():
    busy = [{"databaseId": 1, "status": "in_progress"}, {"databaseId": 2, "status": "completed"}]
    queued = [{"databaseId": 3, "status": "queued"}]
    tmp, env = repo_with({RUNS.format("api"): busy, RUNS.format("web"): []})
    out = slot(tmp, env)
    assert out.startswith("CI SLOT FREE (1/2)"), out                    # default max_ci_runs = 2
    out = slot(tmp, env, "--max-wait", "0s")                           # the reservation counts for 3 minutes
    assert out.startswith("CI SLOT BUSY (2/2"), out
    tmp, env = repo_with({RUNS.format("api"): busy, RUNS.format("web"): queued})
    assert slot(tmp, env, "--max-wait", "0s").startswith("CI SLOT BUSY (2/2")
    cfgp = Path(tmp) / ".factory/config.json"                          # you raise it
    cfg = json.loads(cfgp.read_text())
    cfg["autonomy"] = {"preset": "autonomous", "max_ci_runs": 3}
    cfgp.write_text(json.dumps(cfg))
    assert slot(tmp, env).startswith("CI SLOT FREE (2/3)")
    # after a load failure the limit is 1 for the cool-down
    tmp, env = repo_with({RUNS.format("api"): busy, RUNS.format("web"): []})
    fh = Path(env["FACTORY_HOME"])
    fh.mkdir(parents=True, exist_ok=True)
    import time
    (fh / "ci-load-bk-product.json").write_text(json.dumps({"at": time.time() - 600}))
    out = slot(tmp, env, "--max-wait", "0s")
    assert out.startswith("CI SLOT BUSY (1/1") and "load failure 10m ago" in out, out
    (fh / "ci-load-bk-product.json").write_text(json.dumps({"at": time.time() - 4000}))
    assert slot(tmp, env).startswith("CI SLOT FREE (1/2)")
    tmp, env = repo_with({})                                           # gh fails: push anyway
    assert slot(tmp, env).startswith("CI SLOT UNKNOWN")


def test_a_run_and_its_reservation_count_once():
    import datetime as dt
    import time

    def count(ago, reserved_ago, status="in_progress", event="pull_request"):
        now = time.time()
        at = dt.datetime.fromtimestamp(now - ago, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        run = {"databaseId": 1, "status": status, "event": event, "startedAt": at}
        tmp, env = repo_with({RUNS.format("api"): [run], RUNS.format("web"): []})
        fh = Path(env["FACTORY_HOME"])
        fh.mkdir(parents=True, exist_ok=True)
        (fh / "ci-slots-bk-product.json").write_text(json.dumps([now - a for a in reserved_ago]))
        return slot(tmp, env, "--max-wait", "0s").split("(")[1][0]
    assert count(45, [60]) == "1"                                       # the reserved run showed up
    assert count(45, [60], status="completed") == "0"                   # ... and has already ended
    assert count(600, [60]) == "2"                                      # an older run: the reserved one is still to come
    assert count(45, [60, 30]) == "2"                                   # two reservations, one run so far
    assert count(45, [60], event="push") == "2"                         # a merge's run on main isn't the reserved one


def test_load_rerun_waits_for_a_slot_and_load_starts_the_cooldown():
    tl = log("build-test", "Run dotnet test --no-build", "   System.Threading.Tasks.TaskCanceledException: canceled.")
    full = [{"databaseId": 1, "status": "in_progress"}, {"databaseId": 2, "status": "queued"}]
    out = wait({HEAD: {"headRefOid": "abc"}, CHECKS: [check("build-test", "fail")],
                RUN: {"attempt": 1, "jobs": [job("build-test", "failure", "Run dotnet test --no-build")]}, LOG: tl,
                RUNS.format("api"): full, RUNS.format("web"): []}, "--max-wait", "0s")
    assert out.startswith("CI PENDING abc (load failure in build-test; its re-run waits for a free CI slot)"), out
    tmp, env = repo_with({HEAD: {"headRefOid": "abc"}, CHECKS: [check("build-test", "fail")],
                          RUN: {"attempt": 2, "jobs": [job("build-test", "failure", "Run dotnet test --no-build")]},
                          LOG: tl})
    subprocess.run([sys.executable, str(GATE), "ci", "wait", "api", "31"], cwd=tmp, capture_output=True, env=env)
    assert (Path(env["FACTORY_HOME"]) / "ci-load-bk-product.json").exists()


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


SWEEP_RUNS = "run list --repo me/bk-{} --workflow ci.yml --limit 30 --json databaseId,status,event,headBranch,headSha,createdAt,url"
OPEN_PRS = "pr list --repo me/bk-{} --state open --limit 100 --json number,headRefName,headRefOid"
CLOSED_PRS = "pr list --repo me/bk-{} --state closed --limit 30 --json number,headRefName,closedAt,mergedAt"


def sweep_run(rid, status, event, branch, sha, created="2026-12-06T10:00:00Z"):
    return {"databaseId": rid, "status": status, "event": event, "headBranch": branch, "headSha": sha,
            "createdAt": created, "url": f"https://github.com/x/actions/runs/{rid}"}


def sweep_cmd(tmp, env, *extra):
    return subprocess.run([sys.executable, str(GATE), "ci", "sweep", *extra], cwd=tmp, capture_output=True,
                          text=True, env=env).stdout


def test_sweep_cancels_only_out_of_date_pr_runs():
    import datetime as dt
    long_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
    just_now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    api_runs = [
        sweep_run(1, "in_progress", "pull_request", "factory/t-02", "old1"),       # superseded by a newer push
        sweep_run(2, "in_progress", "pull_request", "factory/t-02", "new2"),       # the PR's current commit: keep
        sweep_run(3, "queued", "pull_request", "factory/t-03", "m3"),              # PR merged after it started
        sweep_run(4, "in_progress", "push", "main", "x4"),                          # main: never touched
        sweep_run(5, "completed", "pull_request", "factory/t-09", "z5"),           # finished: ignored
        sweep_run(6, "in_progress", "pull_request", "factory/t-04", "c6", created="2026-12-06T12:00:00Z"),
                                                                                    # the close's own run: keep
        sweep_run(7, "queued", "release", "v1.2.0", "r7", created=long_ago),       # stuck: reported, kept
        sweep_run(8, "in_progress", "pull_request", "someone/else", "h8"),         # no PR found: keep
    ]
    fx = {SWEEP_RUNS.format("api"): api_runs, SWEEP_RUNS.format("web"): [],
          OPEN_PRS.format("api"): [{"number": 40, "headRefName": "factory/t-02", "headRefOid": "new2"}],
          CLOSED_PRS.format("api"): [
              {"number": 41, "headRefName": "factory/t-03", "closedAt": "2026-12-06T11:00:00Z", "mergedAt": "2026-12-06T11:00:00Z"},
              {"number": 42, "headRefName": "factory/t-04", "closedAt": "2026-12-06T11:30:00Z", "mergedAt": None}],
          "run cancel 1 --repo me/bk-api": "", "run cancel 3 --repo me/bk-api": ""}
    tmp, env = repo_with(fx)
    out = sweep_cmd(tmp, env).splitlines()
    assert out[0] == "SWEEP CANCELLED api run 1: superseded (PR #40 is at new2)", out
    assert out[1] == "SWEEP CANCELLED api run 3: PR #41 merged", out
    assert out[2].startswith("SWEEP QUEUED api run 7: queued 45m, is the runner up? https://"), out
    assert len(out) == 3, out
    dry = sweep_cmd(tmp, env, "--dry-run")
    assert "SWEEP WOULD CANCEL api run 1" in dry and "SWEEP CANCELLED" not in dry, dry
    # nothing out of date, and a queued run that is still young
    tmp, env = repo_with({SWEEP_RUNS.format("api"): [sweep_run(2, "queued", "push", "main", "a", created=just_now)],
                          SWEEP_RUNS.format("web"): []})
    assert sweep_cmd(tmp, env).strip() == "SWEEP: nothing to cancel"
    # off by config; gh failing reports and cancels nothing
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    cfg["ci"] = {"sweep": False}
    cfgp.write_text(json.dumps(cfg))
    assert sweep_cmd(tmp, env).strip() == "SWEEP: nothing to cancel"
    tmp, env = repo_with({})
    assert sweep_cmd(tmp, env).startswith("SWEEP UNAVAILABLE")


def test_a_full_slot_sweeps_first():
    busy = [{"databaseId": 1, "status": "in_progress"}, {"databaseId": 2, "status": "in_progress"}]
    after = [{"databaseId": 1, "status": "cancelled"}, {"databaseId": 2, "status": "in_progress"}]
    fx = {RUNS.format("api"): {"seq": [busy, after]}, RUNS.format("web"): [],
          SWEEP_RUNS.format("api"): [sweep_run(1, "in_progress", "pull_request", "factory/t-02", "old"),
                                     sweep_run(2, "in_progress", "pull_request", "factory/t-03", "cur")],
          SWEEP_RUNS.format("web"): [],
          OPEN_PRS.format("api"): [{"number": 40, "headRefName": "factory/t-02", "headRefOid": "new"},
                                   {"number": 43, "headRefName": "factory/t-03", "headRefOid": "cur"}],
          "run cancel 1 --repo me/bk-api": ""}
    tmp, env = repo_with(fx)
    out = slot(tmp, env, "--max-wait", "0s")
    assert out.startswith("CI SLOT FREE (1/2; cancelled 1 out-of-date run(s))"), out
