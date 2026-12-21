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
