"""The locked regression test of a bug fix (phase 3): gate bug lock|check|unlock, the hook and the merge rule."""
import isolate  # noqa: F401  first: never a real product, ~/.factory or Telegram
import json
import subprocess
import sys
from pathlib import Path

import test_merge as tm
from test_prompts import gate, product

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "protect_state.py"
TEST = "tests/Bookings/DoubleBookingTests.cs"


def git(d, *a):
    return subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, check=True).stdout.strip()


def api_with_failing_test(tmp):
    api = tmp.parent / "bk-api"
    git(api, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
    git(api, "switch", "-q", "-c", "factory/13-double-booking")
    f = api / TEST
    f.parent.mkdir(parents=True)
    f.write_text("public class DoubleBookingTests { /* fails */ }\n")
    git(api, "add", "-A")
    git(api, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "test: reproduce BUG-001")
    return api, f


def test_lock_records_the_committed_test():
    tmp, env = product()
    api, f = api_with_failing_test(tmp)
    assert gate(tmp, env, "bug", "lock", "api#13", str(api), "tests/Missing.cs").startswith("LOCK FAILED")
    f.write_text("weakened\n")
    assert "uncommitted changes" in gate(tmp, env, "bug", "lock", "api#13", str(api), TEST)
    git(api, "checkout", "-q", "--", TEST)
    out = gate(tmp, env, "bug", "lock", "api#13", str(api), TEST)
    assert out.startswith("LOCKED me/bk-api#13 on factory/13-double-booking"), out
    locks = json.loads((tmp / ".factory/test-locks.json").read_text())
    assert locks["me/bk-api#13"]["files"][TEST] == git(api, "rev-parse", f"HEAD:{TEST}")
    assert "me/bk-api#13" in gate(tmp, env, "bug", "locks")
    out = gate(tmp, env, "bug", "unlock", "api#13")                         # the human's command
    assert out.startswith("UNLOCKED me/bk-api#13") and json.loads((tmp / ".factory/test-locks.json").read_text()) == {}


def test_hook_keeps_the_locked_test_unchanged():
    tmp, env = product()
    api, f = api_with_failing_test(tmp)
    gate(tmp, env, "bug", "lock", "api#13", str(api), TEST)

    def h(tool, **inp):
        return subprocess.run([sys.executable, str(HOOK)], capture_output=True, text=True, cwd=tmp, env=env,
                              input=json.dumps({"tool_name": tool, "tool_input": inp})).returncode
    assert h("Edit", file_path=str(f), old_string="fails", new_string="passes") == 2
    assert h("Write", file_path=str(api / "src/Bookings/Book.cs"), content="fix") == 0          # the fix itself
    assert h("Bash", command=f"cd {api} && sed -i 's/x/y/' {TEST}") == 2
    assert h("Bash", command=f"echo x > {TEST}") == 2
    assert h("Bash", command=f"cd {api} && git checkout HEAD~1 -- {TEST}") == 2
    assert h("Bash", command=f"cd {api} && dotnet test --filter DoubleBooking 2>&1 | tail -n 60") == 0
    assert h("Bash", command=f"cat {TEST}") == 0
    assert h("Write", file_path=str(tmp / ".factory/test-locks.json"), content="{}") == 2
    assert h("Bash", command="echo '{}' > .factory/test-locks.json") == 2
    assert h("Bash", command='bash "/p/scripts/gate" bug unlock api#13') == 2
    assert h("Bash", command='bash "/p/scripts/gate" bug check api 31') == 0
    git(api, "switch", "-q", "-c", "factory/20-other", "HEAD~1")                # another branch: not locked there
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("other task\n")
    assert h("Edit", file_path=str(f), old_string="other", new_string="x") == 0


def test_merge_refuses_a_changed_locked_test():
    contents = f"api repos/{tm.R}/contents/{TEST}?ref={tm.SHA} --jq {{sha: .sha}}"
    for blob, held in (("blob-locked", False), ("blob-edited", True)):
        gh = dict(tm.base_gh(), **{contents: {"sha": blob}})
        tmp, env = tm.repo(gh, {"preset": "assisted"})
        (Path(tmp) / ".factory/test-locks.json").write_text(json.dumps(
            {f"{tm.R}#12": {"branch": "factory/12-list", "commit": "c0ffee", "files": {TEST: "blob-locked"}}}))
        out = tm.gate(tmp, env, "merge", "api", "31")
        assert ("the locked regression test changed" in out) == held, out
        assert out.startswith("MERGE HOLD" if held else "MERGE ASK"), out
        out = tm.gate(tmp, env, "bug", "check", "api", "31")
        assert out.startswith("LOCK BROKEN" if held else "LOCK OK"), out
    tmp, env = tm.repo(tm.base_gh(), {"preset": "assisted"})                    # no lock: nothing changes
    assert tm.gate(tmp, env, "bug", "check", "api", "31").startswith("LOCK NONE")
    assert tm.gate(tmp, env, "merge", "api", "31").startswith("MERGE ASK")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("all tests passed")
