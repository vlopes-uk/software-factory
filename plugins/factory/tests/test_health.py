"""Factory health numbers (phase 5): gate health, its events, the Grafana table."""
import isolate  # noqa: F401  first: never a real product, ~/.factory or Telegram
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import test_timelog as tt
from test_prompts import API, gate as pgate, product

sys.path.insert(0, str(tt.PLUGIN / "scripts"))
NOW = "2026-11-05T14:00:00Z"


def health(tmp, env, *args, when=NOW):
    return subprocess.run([sys.executable, str(tt.GATE), "health", *args], cwd=tmp, capture_output=True, text=True,
                          env=dict(env, FACTORY_NOW=when)).stdout


def test_event_numbers():
    import health as h
    evs = [{"event": "ci", "repo": "o/a", "pr": 1, "verdict": "REAL"}, {"event": "ci", "repo": "o/a", "pr": 1, "verdict": "PASSED"},
           {"event": "ci", "repo": "o/a", "pr": 2, "verdict": "PASSED"}, {"event": "ci", "repo": "o/a", "pr": 3, "verdict": "LOAD"},
           {"event": "ci", "repo": "o/w", "pr": 1, "verdict": "FORMAT"}]
    r = h.first_pass_ci(evs)
    assert r["value"] == 50 and r["n"] == 4, r                          # only the first verdict of each PR counts
    assert h.first_pass_ci(evs[:2])["value"] is None                     # too few PRs: says so
    qa = [{"event": "qa", "depth": "LIGHT"}] * 4 + [{"event": "qa", "depth": "FULL"}, {"event": "escalate"}]
    assert h.escalations(qa)["value"] == 25
    rows = [{"who": "agent", "state": "closed", "tracked": True, "closed": None, "fix_rounds": n} for n in (0, 0, 2)]
    fr = h.fix_rounds(rows, h.limits.now_dt())
    assert fr[0]["value"] == 0.67 and fr[0]["note"] == "max 2" and fr[1]["value"] == 67, fr
    web = [{"who": "agent", "repo_kind": "fe", "state": "closed", "full": f"o/w#{i}", "tokens": t}
           for i, t in ((1, 90000), (2, 110000), (3, 100000), (4, 40000))]
    vis = h.visual(web, [{"event": "visual", "task": f"o/w#{i}"} for i in (1, 2, 3)])
    assert vis["value"] == 100 and "other web tasks: 40k" in vis["note"], vis


def test_health_from_git_timelog_and_export():
    with tempfile.TemporaryDirectory() as tmp:
        env = tt.setup_repo(tmp)
        g = lambda *a, date=None: subprocess.run(["git", "-C", tmp, "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                                 capture_output=True, text=True, check=True,
                                                 env=dict(os.environ, **({"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date} if date else {})))
        prd = Path(tmp) / "docs/factory/01-requirements/PRD.md"
        prd.parent.mkdir(parents=True, exist_ok=True)
        prd.write_text("# PRD v1\n")
        g("add", "docs/factory/01-requirements/PRD.md")
        g("commit", "-q", "-m", "prd draft", date="2026-11-01T00:00:00Z")
        for when, verb, task, stage in [("2026-11-02T10:00:00Z", "start", "api#1", "dev"), ("2026-11-02T12:00:00Z", "stop", "api#1", "dev"),
                                        ("2026-11-02T13:00:00Z", "start", "api#1", "fix"), ("2026-11-02T13:30:00Z", "stop", "api#1", "fix"),
                                        ("2026-11-03T10:00:00Z", "start", "api#2", "dev"), ("2026-11-03T11:00:00Z", "stop", "api#2", "dev"),
                                        ("2026-11-04T10:00:00Z", "start", "api#3", "dev"), ("2026-11-04T11:00:00Z", "stop", "api#3", "dev")]:
            tt.t(tmp, env, when, verb, task, stage)
        out = subprocess.run([sys.executable, str(tt.GATE), "approve", "requirements"], cwd=tmp, capture_output=True,
                             text=True, env=env).stdout
        assert "APPROVED" in out, out
        out = health(tmp, env)
        assert out.startswith("HEALTH (event-based numbers: last 60 days)"), out
        lead = next(l for l in out.splitlines() if "Lead time: requirements" in l)
        assert "n=1" in lead and " h " in lead, lead                     # draft 2026-11-01 -> approved now
        assert "Lead time: architecture" in out and "not enough data yet (0 approved scopes)" in out
        fr = next(l for l in out.splitlines() if "Fix rounds per task" in l)
        assert "0.33 rounds" in fr and "n=3" in fr and "max 1" in fr, fr
        assert "First-pass CI" in out and "Merge-review HOLDs" in out and "Repeated lessons" in out
        # the Grafana table
        tt.t(tmp, env, NOW, "export")
        db = sqlite3.connect(str(Path(tmp) / "metrics" / "factory.db"))
        rows = db.execute("SELECT metric, value, samples FROM health WHERE product='p' ORDER BY ord").fetchall()
        db.close()
        assert rows[0][0] == "Lead time: requirements" and any(m == "Fix rounds per task" and v == 0.33 for m, v, _ in rows), rows
        dash = json.loads((tt.PLUGIN.parents[1] / "dashboard/dashboards/factory-time.json").read_text(encoding="utf-8"))
        panel = next(p for p in dash["panels"] if p["title"] == "Factory health")
        assert "FROM health" in panel["targets"][0]["queryText"]


def test_prompts_record_qa_escalation_and_visual_events():
    full = {"title": "t", "body": "Closes #12", "baseRefName": "main", "labels": [], "additions": 10, "deletions": 2,
            "files": [{"path": "src/Features/List.cs"}]}
    tmp, env = product({API: [{"number": 12, "title": "t", "body": "x", "labels": []}]}, {f"{API}#31": full})
    pgate(tmp, env, "prompt", "qa", "api#31")
    pgate(tmp, env, "prompt", "qa", "api#31", "--full")
    evs = [json.loads(l) for l in (Path(env["FACTORY_HOME"]) / "health-bk-product.jsonl").read_text().splitlines()]
    assert [e["event"] for e in evs] == ["qa", "escalate"] and evs[0]["depth"] == "LIGHT", evs
    hook = tt.PLUGIN / "hooks/protect_state.py"
    rc = subprocess.run([sys.executable, str(hook)], capture_output=True, text=True, cwd=tmp, env=env, input=json.dumps(
        {"tool_name": "Bash", "tool_input": {"command": "echo x >> ~/.factory/health-bk-product.jsonl"}})).returncode
    assert rc == 2



def test_ci_wait_records_settled_verdicts():
    import test_ci as tc
    tmp, env = tc.repo_with({tc.HEAD: {"headRefOid": "abc123def4567890"}, tc.CHECKS: [tc.check("build-test", "pass")]})
    out = subprocess.run([sys.executable, str(tt.GATE), "ci", "wait", "api", "31"], cwd=tmp, capture_output=True,
                         text=True, env=env).stdout
    assert out.startswith("CI PASSED"), out
    evs = [json.loads(l) for l in (Path(env["FACTORY_HOME"]) / "health-bk-product.jsonl").read_text().splitlines()]
    assert evs[-1]["event"] == "ci" and evs[-1]["verdict"] == "PASSED" and evs[-1]["repo"] == "me/bk-api", evs
    tmp, env = tc.repo_with({tc.HEAD: {"headRefOid": "abc"}, tc.CHECKS: [tc.check("build-test", "pending")]})
    subprocess.run([sys.executable, str(tt.GATE), "ci", "wait", "api", "31", "--max-wait", "0s"], cwd=tmp,
                   capture_output=True, text=True, env=env)
    assert not (Path(env["FACTORY_HOME"]) / "health-bk-product.jsonl").exists()   # pending settles nothing


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("all tests passed")
