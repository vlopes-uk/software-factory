"""MCP: the hook's allowlist, the localhost-only browser, and the visual check's prompts and helpers (phase 2)."""
import isolate  # noqa: F401  first: never a real product, ~/.factory or Telegram
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from test_prompts import API, PLUGIN, gate, open_build, product

sys.path.insert(0, str(PLUGIN / "scripts"))
HOOK = PLUGIN / "hooks" / "protect_state.py"
WEB = "me/bk-web"
PW = "mcp__plugin_factory_playwright__"


def test_mcpguard_rules():
    import mcpguard as g
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        ok = lambda tool, inp=None, allow=None: g.check(tool, inp or {}, root, allow) is None
        assert ok("mcp__plugin_factory_mslearn__microsoft_docs_search", {"query": "EF Core 10"})
        assert ok("mcp__plugin_factory_context7__query-docs", {"libraryId": "/facebook/react"})
        assert not ok("mcp__github__merge_pull_request", {"pullNumber": 3})          # would bypass the merge rules
        assert not ok("mcp__plugin_other_github__create_pull_request")
        assert not ok("mcp__mslearn__microsoft_docs_search")                          # not ours: needs allowing
        assert ok("mcp__github__get_issue", allow=["GitHub"])                         # the human's allowlist
        assert ok(PW + "browser_navigate", {"url": "http://127.0.0.1:5312/bookings"})
        assert ok(PW + "browser_navigate", {"url": "http://localhost:5173/"})
        assert ok(PW + "browser_navigate", {"url": "http://app.localhost:5173/"})
        assert not ok(PW + "browser_navigate", {"url": "https://example.com/"})
        assert not ok(PW + "browser_tabs", {"action": "new", "url": "http://10.0.0.5/"})
        wf = root / "docs/factory/03-design/wireframes/SCR-03.html"
        assert ok(PW + "browser_navigate", {"url": wf.as_uri()})
        assert not ok(PW + "browser_navigate", {"url": "file:///etc/passwd"})
        assert g.url_ok("file:///C:/Code/x/y.html", Path("C:/Code/x")) == g.inside(Path("C:/Code/x/y.html"), Path("C:/Code/x"))
        assert ok(PW + "browser_take_screenshot", {"filename": ".factory-screens/web-12/SCR-03-empty-390.png"})
        assert ok(PW + "browser_take_screenshot", {})                                 # no file name
        assert ok(PW + "browser_take_screenshot", {"filename": str(root / ".factory-screens/web-12/a.png")})
        assert not ok(PW + "browser_take_screenshot", {"filename": "docs/factory/03-design/x.png"})
        assert not ok(PW + "browser_take_screenshot", {"filename": ".factory-screens/../docs/x.png"})
        assert "localhost" in g.check(PW + "browser_navigate", {"url": "https://example.com"}, root)


def test_hook_applies_mcp_rules_only_in_a_factory_repo():
    tmp, env = product()

    def h(event, cwd=tmp):
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True,
                              cwd=cwd, env=dict(env, CLAUDE_PROJECT_DIR=str(cwd))).returncode
    assert h({"tool_name": "mcp__github__merge_pull_request", "tool_input": {}}) == 2
    assert h({"tool_name": PW + "browser_navigate", "tool_input": {"url": "https://example.com"}}) == 2
    assert h({"tool_name": PW + "browser_navigate", "tool_input": {"url": "http://127.0.0.1:5300/"}}) == 0
    assert h({"tool_name": "mcp__plugin_factory_mslearn__microsoft_docs_fetch", "tool_input": {"url": "https://learn.microsoft.com/x"}}) == 0
    with tempfile.TemporaryDirectory() as other:                                         # not a factory repo
        subprocess.run(["git", "init", "-q", other], check=True)
        assert h({"tool_name": "mcp__github__merge_pull_request", "tool_input": {}}, Path(other)) == 0
    # the human can allow a server; agents can't change that list
    cfgp = tmp / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    cfg["mcp"] = {"allow": ["github"]}
    new = json.dumps(cfg)
    assert h({"tool_name": "Write", "tool_input": {"file_path": str(cfgp), "content": new}}) == 2
    assert h({"tool_name": "Edit", "tool_input": {"file_path": str(cfgp), "old_string": '"stack"',
                                                  "new_string": '"mcp": {"allow": ["github"]}, "stack"'}}) == 2
    cfgp.write_text(new)
    assert h({"tool_name": "mcp__github__get_issue", "tool_input": {}}) == 0
    assert h({"tool_name": "Write", "tool_input": {"file_path": str(cfgp), "content": new}}) == 0   # unchanged


def test_screens_helpers():
    tmp, env = product()
    os.environ["CLAUDE_PROJECT_DIR"] = str(tmp)
    import importlib
    import gate as g
    importlib.reload(g)
    import screens
    importlib.reload(screens)
    assert screens.screens_in("Screens: SCR-03, scr-05 and SCR-03 again; SCR-030") == ["SCR-03", "SCR-05", "SCR-030"]
    wfd = tmp / "docs/factory/03-design/wireframes"
    wfd.mkdir(parents=True, exist_ok=True)
    (wfd / "SCR-03-booking-list.html").write_text("<html></html>")
    (wfd / "SCR-030-other.html").write_text("<html></html>")
    wf = screens.wireframes(["SCR-03", "SCR-04"])
    assert wf["SCR-03"].name == "SCR-03-booking-list.html" and wf["SCR-04"] is None
    out = gate(tmp, env, "screens", "dir", "web", "12")
    assert out.startswith("SCREENS DIR ") and (tmp / ".factory-screens/web-12").is_dir()
    assert (tmp / ".factory-screens/.gitignore").read_text().strip().endswith("*")
    assert screens.port_for(12) == 5312 and screens.port_for(412) == 5312
    assert gate(tmp, env, "screens", "serve", str(tmp), "5399").startswith("SCREENS FAILED")  # no package.json
    assert gate(tmp, env, "screens", "stop", "5399").startswith("SCREENS: no server")
    assert gate(tmp, env, "screens", "dir", "api", "1").startswith("The FE visual check")       # usage


def test_dev_and_qa_prompts_add_the_visual_check():
    issues = {WEB: [{"number": 12, "title": "[T-05] list", "body": "Screens: SCR-03\nImplements me/bk-product#3",
                     "labels": [{"name": "factory:task"}]},
                    {"number": 13, "title": "[T-06] hook", "body": "no screens", "labels": []}],
              API: [{"number": 2, "title": "[T-02] api", "body": "SCR-03 (just mentioned)", "labels": []}]}
    full = {"title": "t", "body": "Closes #12", "baseRefName": "main", "labels": [], "additions": 300, "deletions": 30,
            "files": [{"path": f"src/features/b/F{i}.tsx"} for i in range(8)]}
    light = dict(full, additions=10, deletions=2, files=[{"path": "src/features/b/List.tsx"}])
    tmp, env = product(issues, {f"{WEB}#40": full, f"{WEB}#41": light})
    (tmp / "docs/factory/03-design/wireframes").mkdir(parents=True, exist_ok=True)
    (tmp / "docs/factory/03-design/wireframes/SCR-03.html").write_text("<html></html>")
    open_build(tmp, env)
    out = gate(tmp, env, "prompt", "dev", "web#12")
    assert "AGENT: factory:fe-dev" in out and "> Visual check: screens SCR-03. Mode file:" in out, out
    assert "modes/visual.md" in out and "SCR-03 → `" in out and "dev server port: 5312" in out
    assert "`.factory-screens/web-12/<name>.png`" in out
    assert "Visual check" not in gate(tmp, env, "prompt", "dev", "web#13")               # no screens named
    assert "Visual check" not in gate(tmp, env, "prompt", "dev", "web#12", "--mode", "rebase")
    assert "Visual check" not in gate(tmp, env, "prompt", "dev", "api#2")                # backend
    out = gate(tmp, env, "prompt", "qa", "web#40")
    assert "> Visual check: screens SCR-03" in out and "web-qa-12" in out and "port: 5313" in out, out
    out = gate(tmp, env, "prompt", "qa", "web#41")
    assert "Review depth: light" in out and "Visual check" not in out, out              # light reviews skip it


def test_plugin_declares_the_servers_and_agents_can_use_them():
    mcp = json.loads((PLUGIN / ".mcp.json").read_text())["mcpServers"]
    assert set(mcp) == {"playwright", "mslearn", "context7"}
    pw = mcp["playwright"]["args"]
    assert any(a.startswith("@playwright/mcp@0.") for a in pw) and "--headless" in pw and "--isolated" in pw  # pinned
    hooks = json.loads((PLUGIN / "hooks/hooks.json").read_text())
    assert "mcp__" in hooks["hooks"]["PreToolUse"][0]["matcher"]
    fe = (PLUGIN / "agents/fe-dev.md").read_text().split("\n", 5)[3]
    assert fe.startswith("tools:") and PW + "browser_take_screenshot" in fe and "context7" in fe
    assert "mslearn" in (PLUGIN / "agents/be-dev.md").read_text().split("\n", 5)[3]
    assert PW + "browser_navigate" in (PLUGIN / "agents/qa-reviewer.md").read_text().split("\n", 5)[3]
    assert (PLUGIN / "agents/modes/visual.md").is_file()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("all tests passed")
