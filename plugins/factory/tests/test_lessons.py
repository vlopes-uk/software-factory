"""QA's repeated findings become CLAUDE.md lines (phase 4): gate lessons record|keys|list|pr, the hook, the prompt."""
import isolate  # noqa: F401  first: never a real product, ~/.factory or Telegram
import json
import subprocess
import sys
from pathlib import Path

from test_prompts import API, PLUGIN, gate, product

sys.path.insert(0, str(PLUGIN / "scripts"))
HOOK = PLUGIN / "hooks" / "protect_state.py"


def git(d, *a):
    return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                          capture_output=True, text=True, check=True).stdout.strip()


def test_add_lines_creates_the_section_and_skips_known_lessons():
    import lessons
    item = {"problemdetails-missing": {"text": "Return ProblemDetails for every error.", "prs": [3, 5]}}
    text, n = lessons.add_lines("# Api\n\n- Build: make\n", item)
    assert text.endswith("## Things agents get wrong\n- Return ProblemDetails for every error. "
                         "(`lesson: problemdetails-missing`)\n") and n == 1, text
    again, n = lessons.add_lines(text, item)
    assert again == text and n == 1                                               # already there
    tpl = (PLUGIN / "templates/code-repo/CLAUDE.api.md").read_text()
    with_more, n = lessons.add_lines(tpl + "\n## Other\n- x\n", item)
    sect = with_more.split("## Things agents get wrong")[1].split("## Other")[0]
    assert "lesson: problemdetails-missing" in sect and n == 1, with_more


def test_record_counts_prs_and_says_when_due():
    tmp, env = product()
    out = gate(tmp, env, "lessons", "record", "api", "31", "Bad Key!", "x")
    assert out.startswith("LESSON REFUSED")
    assert gate(tmp, env, "lessons", "record", "api", "31", "problemdetails-missing",
                "Return ProblemDetails for every error.").startswith("LESSON RECORDED: problemdetails-missing (first")
    assert gate(tmp, env, "lessons", "record", "api", "31", "problemdetails-missing", "same PR again").startswith(
        "LESSON RECORDED")                                                         # the same PR doesn't count twice
    out = gate(tmp, env, "lessons", "record", "api", "34", "problemdetails-missing", "Return ProblemDetails always.")
    assert out.startswith("LESSON DUE: problemdetails-missing (PRs #31, #34)"), out
    assert "problemdetails-missing (Return ProblemDetails always.)" in gate(tmp, env, "lessons", "keys", "api")
    assert "2 PRs (#31, #34), due" in gate(tmp, env, "lessons", "list")
    assert gate(tmp, env, "lessons", "keys", "web").endswith("none yet\n")


def test_lessons_pr_is_opened_extended_and_declined():
    tmp, env = product(gh={f"pr view 99 --repo {API} --json state": {"seq": [{"state": "OPEN"}, {"state": "CLOSED"}]}})
    api, origin = tmp.parent / "bk-api", tmp.parent / "bk-api-origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    (api / "CLAUDE.md").write_text("# Api\n\n- Build: make\n")
    git(api, "add", "-A")
    git(api, "commit", "-q", "-m", "init")
    git(api, "branch", "-M", "main")
    git(api, "remote", "add", "origin", str(origin))
    git(api, "push", "-q", "-u", "origin", "main")
    for pr in (31, 34):
        gate(tmp, env, "lessons", "record", "api", str(pr), "problemdetails-missing", "Return ProblemDetails for every error.")
    out = gate(tmp, env, "lessons", "pr")
    assert out.startswith(f"LESSONS PR {API}#99: problemdetails-missing"), out
    claude = git(origin, "show", "factory/lessons:CLAUDE.md")
    assert "## Things agents get wrong\n- Return ProblemDetails for every error. (`lesson: problemdetails-missing`)" in claude
    calls = (tmp / "fx.json.calls").read_text()
    assert "pr create --repo me/bk-api --base main --head factory/lessons" in calls
    assert gate(tmp, env, "lessons", "pr").startswith("LESSONS: nothing due")
    for pr in (40, 41):                                                          # a second lesson: added to the open PR
        gate(tmp, env, "lessons", "record", "api", str(pr), "no-ef-in-endpoints", "Endpoints call handlers, never the DbContext.")
    out = gate(tmp, env, "lessons", "pr", "api")
    assert out.startswith(f"LESSONS PR {API}#99: no-ef-in-endpoints"), out
    claude = git(origin, "show", "factory/lessons:CLAUDE.md")
    assert claude.count("lesson: ") == 2 and "pr comment 99 --repo me/bk-api" in (tmp / "fx.json.calls").read_text()
    gate(tmp, env, "lessons", "pr", "api")                                       # you closed the PR: declined
    assert "declined #99" in gate(tmp, env, "lessons", "list")
    gate(tmp, env, "lessons", "record", "api", "50", "problemdetails-missing", "again")
    assert gate(tmp, env, "lessons", "pr").startswith("LESSONS: nothing due")    # never proposed again


RUNS = "run list --repo me/bk-{} --workflow ci.yml --limit 30 --json databaseId,status,event,startedAt"


def due_product(runs=()):
    """A product with one due api lesson, a real clone and origin, and CI runs the slot check can read."""
    tmp, env = product(gh={RUNS.format("api"): list(runs), RUNS.format("web"): []})
    api, origin = tmp.parent / "bk-api", tmp.parent / "bk-api-origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    (api / "CLAUDE.md").write_text("# Api\n")
    git(api, "add", "-A")
    git(api, "commit", "-q", "-m", "init")
    git(api, "branch", "-M", "main")
    git(api, "remote", "add", "origin", str(origin))
    git(api, "push", "-q", "-u", "origin", "main")
    for pr in (31, 34):
        gate(tmp, env, "lessons", "record", "api", str(pr), "problemdetails-missing", "Return ProblemDetails.")
    return tmp, env, api, origin


def slots(env):
    f = Path(env["FACTORY_HOME"]) / "ci-slots-bk-product.json"
    return json.loads(f.read_text()) if f.exists() else []


def test_lessons_pr_after_the_last_ones_branch_was_deleted():
    tmp, env, api, origin = due_product()
    git(api, "push", "-q", "origin", "main:factory/lessons")                     # the last lessons PR ...
    git(api, "fetch", "-q", "origin")
    git(origin, "update-ref", "-d", "refs/heads/factory/lessons")                # ... merged, its branch deleted
    assert git(api, "rev-parse", "origin/factory/lessons")                       # the clone still remembers it
    out = gate(tmp, env, "lessons", "pr", "api")
    assert out.startswith(f"LESSONS PR {API}#99"), out
    assert len(slots(env)) == 1                                                  # kept for the PR's CI run


def test_a_failed_lessons_push_gives_its_slot_back():
    tmp, env, _api, origin = due_product()
    hook = origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho no >&2\nexit 1\n", newline="\n")
    hook.chmod(0o755)
    out = gate(tmp, env, "lessons", "pr", "api")
    assert out.startswith("LESSONS FAILED: git push"), out
    assert slots(env) == []


def test_the_watcher_tells_a_lessons_result_once_and_waits_quietly():
    import lessons
    import watch
    tmp, env, _api, _origin = due_product([{"databaseId": i, "status": "queued"} for i in (1, 2)])
    assert gate(tmp, env, "lessons", "pr", "api").startswith("LESSONS WAITING")
    assert slots(env) == []
    said, results = [], iter(["LESSONS WAITING: x", "bad", "LESSONS WAITING: x", "bad", "LESSONS PR a#9: k"])

    def fake_pr(_repo):
        r = next(results)
        if r == "bad":
            raise RuntimeError("git push: stale info")
        return r
    old = (lessons.due_repos, lessons.open_pr, watch.notify.emit, watch.gate.effective_autonomy, watch.gate.CONFIG)
    lessons.due_repos, lessons.open_pr = (lambda: ["a"]), fake_pr
    watch.notify.emit = lambda _t, text, **_k: said.append(text)
    watch.gate.effective_autonomy = lambda _c: ({"preset": "autonomous"}, None)
    watch.gate.CONFIG = tmp / ".factory/config.json"
    try:
        ws = {}
        for _ in range(5):
            watch.check_lessons(ws)
    finally:
        (lessons.due_repos, lessons.open_pr, watch.notify.emit, watch.gate.effective_autonomy,
         watch.gate.CONFIG) = old
    assert said == ["📚 LESSONS FAILED in a: git push: stale info", "📚 LESSONS PR a#9: k"], said


def test_records_are_gate_only_and_qa_sees_the_keys():
    tmp, env = product({API: [{"number": 12, "title": "t", "body": "x", "labels": []}]},
                       {f"{API}#31": {"title": "t", "body": "Closes #12", "baseRefName": "main", "labels": [],
                                      "additions": 300, "deletions": 30,
                                      "files": [{"path": f"src/F{i}.cs"} for i in range(8)]}})
    gate(tmp, env, "lessons", "record", "api", "20", "problemdetails-missing", "Return ProblemDetails.")
    assert "Lesson keys already used in this repo (reuse one for the same mistake): problemdetails-missing" in \
        gate(tmp, env, "prompt", "qa", "api#31")

    def h(tool, **inp):
        return subprocess.run([sys.executable, str(HOOK)], capture_output=True, text=True, cwd=tmp, env=env,
                              input=json.dumps({"tool_name": tool, "tool_input": inp})).returncode
    assert h("Write", file_path=str(tmp / ".factory/lessons.jsonl"), content="") == 2
    assert h("Edit", file_path=str(tmp / ".factory/lessons-state.json"), old_string="a", new_string="b") == 2
    assert h("Bash", command="echo x >> .factory/lessons.jsonl") == 2
    assert h("Bash", command='bash "/p/scripts/gate" lessons record api 31 k "x"') == 0
    assert h("Bash", command="cat .factory/lessons.jsonl") == 0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("all tests passed")
