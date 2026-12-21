"""Run: python3 -m pytest plugins/factory/tests -q  (or python3 test_watch.py)"""
import isolate  # noqa: F401  first: never a real product, ~/.factory or Telegram
import importlib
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


def product_repo(gh=None, notify_cfg=True, extra_fx=None):
    tmp = tempfile.mkdtemp()
    subprocess.run(["git", "init", "-q", tmp], check=True)
    clean = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    subprocess.run([sys.executable, str(GATE), "init"], cwd=tmp, capture_output=True, check=True, env=clean)
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    for k in ("product", "api", "web"):
        cfg["repos"][k]["github"] = f"me/bk-{k}"
    cfg["autonomy"] = {"preset": "assisted"}
    cfgp.write_text(json.dumps(cfg))
    fhome = Path(tmp) / "fhome"
    fhome.mkdir()
    if notify_cfg:
        (fhome / "notify.json").write_text(json.dumps({"bot_token": "1:x", "chat_id": 42, "channel_id": -100,
                                                       "channel_detail": "steps", "start_runs": True,
                                                       "summary_hour": 25, "launch": "LAUNCH {dir} {prompt}"}))
    fx = Path(tmp) / "fx.json"
    fx.write_text(json.dumps(dict({"gh": gh or {}}, **(extra_fx or {}))))
    env = {"FACTORY_HOME": str(fhome), "FACTORY_GH_FIXTURE": str(fx), "FACTORY_TG_FIXTURE": str(Path(tmp) / "tg.jsonl"),
           "CLAUDE_PROJECT_DIR": tmp}
    return tmp, env, fhome


def calls(tmp, method=None):
    p = Path(tmp) / "tg.jsonl"
    out = [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []
    return [c for c in out if method is None or c["method"] == method]


def ghcalls(tmp):
    p = Path(tmp) / "fx.json.calls"
    return p.read_text().splitlines() if p.exists() else []


def gate(tmp, env, *args):
    return subprocess.run([sys.executable, str(GATE), *args], cwd=tmp, capture_output=True, text=True,
                          env=isolate.env(**env)).stdout


def load(env):
    os.environ.update(env)
    import gate as g, limits, notify, tasks, watch
    for m in (g, limits, notify, tasks, watch):
        importlib.reload(m)
    tasks._fixture = None
    return g, limits, notify, watch


def test_alerts_buttons_and_off():
    tmp, env, fhome = product_repo()
    out = gate(tmp, env, "notify", "alert", "ready", "--pr", f"{R}#31", "merge", "me")
    assert out.startswith("NOTIFY REFUSED"), out                                  # buttons that act: the gate's only
    assert gate(tmp, env, "notify", "alert", "decide", "x").startswith("NOTIFY REFUSED")
    out = gate(tmp, env, "notify", "alert", "needs-you", "--task", "api#12", "--pr", f"{R}#31", "QA", "failed,", "CI", "green")
    assert out.startswith("NOTIFY: needs-you alert sent"), out
    msg = calls(tmp, "sendMessage")[-1]["params"]
    assert msg["chat_id"] == 42 and "api#12: QA failed, CI green" in msg["text"] and "disable_notification" not in msg
    labels = [b["text"] for b in msg["reply_markup"]["inline_keyboard"][0]]
    assert labels == ["Hold", "Open"], labels
    assert msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"hold|{R}#31"
    mids = json.loads((fhome / "messages.json").read_text())
    assert list(mids.values())[0]["kind"] == "needs-you" and list(mids.values())[0]["dir"] == tmp
    long_repo = "a-very-long-owner-name/a-very-long-repository-name-for-buttons"
    gate(tmp, env, "notify", "alert", "ci-load", "--repo", long_repo, "--run", "123456789012", "load")
    data = calls(tmp, "sendMessage")[-1]["params"]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    g, limits, notify, watch = load(env)
    assert data.startswith("#") and notify.resolve_button(data) == f"rerun|{long_repo}|123456789012"  # not cut at 64
    tmp2, env2, _ = product_repo(notify_cfg=False)
    assert gate(tmp2, env2, "notify", "alert", "needs-you", "x").startswith("NOTIFY OFF")
    assert not calls(tmp2)


def test_events_flush_to_silent_channel():
    tmp, env, fhome = product_repo()
    gate(tmp, env, "time", "start", "api#12", "dev")
    gate(tmp, env, "time", "stop", "api#12", "dev", "--result", "pr", "--tokens", "40k")
    lines = [json.loads(l) for l in (fhome / "events-bk-product.jsonl").read_text().splitlines()]
    assert [l["type"] for l in lines] == ["stage-start", "pr-opened"], lines
    assert "40.0k tokens" in lines[1]["text"] and lines[1]["milestone"] and not lines[0]["milestone"]
    (fhome / "watch.json").write_text(json.dumps({"products": [tmp]}))
    g, limits, notify, watch = load(env)
    gs = {}
    assert notify.flush_channel("bk-product", gs) == 2
    post = calls(tmp, "sendMessage")[-1]["params"]
    assert post["chat_id"] == -100 and post["disable_notification"] is True and "development started" in post["text"]
    assert notify.flush_channel("bk-product", gs) == 0                        # offset kept: nothing twice
    cfg = json.loads((fhome / "notify.json").read_text())
    cfg["channel_detail"] = "milestones"
    (fhome / "notify.json").write_text(json.dumps(cfg))
    gate(tmp, env, "time", "start", "api#12", "qa")
    gate(tmp, env, "run", "begin")
    assert notify.flush_channel("bk-product", gs) == 1                        # only the run start
    assert "run started" in calls(tmp, "sendMessage")[-1]["params"]["text"]


def test_run_lock():
    tmp, env, fhome = product_repo()
    assert gate(tmp, env, "run", "begin").startswith("RUN: lock taken")
    assert gate(tmp, env, "run", "begin").startswith("RUN BUSY")
    assert gate(tmp, env, "run", "end", "2 tasks").startswith("RUN: lock released")
    assert gate(tmp, env, "run", "begin").startswith("RUN: lock taken")
    st = json.loads((fhome / "run-state-bk-product.json").read_text())
    st["run"]["heartbeat"] = st["run"]["started"] = "2026-01-01T00:00:00Z"   # silent for a long time
    (fhome / "run-state-bk-product.json").write_text(json.dumps(st))
    g, limits, notify, watch = load(env)
    watch.check_lock()
    assert not notify.run_state().get("run")
    assert "stopped without finishing" in calls(tmp, "sendMessage")[-1]["params"]["text"]


def test_watch_check_main_merged_blocked():
    run = lambda conclusion, rid: [{"databaseId": rid, "status": "completed", "conclusion": conclusion,
                                   "workflowName": "api-ci", "url": f"https://x/{rid}", "displayTitle": "T-02 list"}]
    gh = {f"run list --repo {R} --branch main --workflow ci.yml --limit 1 --json databaseId,status,conclusion,workflowName,url,displayTitle,updatedAt": run("failure", 1),
          "run list --repo me/bk-web --branch main --workflow ci.yml --limit 1 --json databaseId,status,conclusion,workflowName,url,displayTitle,updatedAt": [],
          f"pr list --repo {R} --state merged --limit 10 --json number,title,url": [{"number": 30, "title": "old", "url": "u"}],
          "pr list --repo me/bk-web --state merged --limit 10 --json number,title,url": [],
          f"issue list --repo {R} --label factory:blocked --state open --json number,title,url,comments":
              [{"number": 12, "title": "[T-02] list", "url": "https://i/12", "comments": [{"body": "Which sort order?"}]}],
          "issue list --repo me/bk-web --label factory:blocked --state open --json number,title,url,comments": []}
    tmp, env, fhome = product_repo(gh)
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    cfg["autonomy"] = {"preset": "manual"}                                 # manual: the watcher starts no runs
    cfgp.write_text(json.dumps(cfg))
    out = gate(tmp, env, "watch", "check")
    assert out.startswith("WATCH CHECK: main, merged, blocked, sweep failed"), out   # no sweep fixture here
    texts = [c["params"]["text"] for c in calls(tmp, "sendMessage")]
    assert any("api main is broken" in t for t in texts) and any("Which sort order?" in t for t in texts), texts
    assert json.loads((fhome / "run-state-bk-product.json").read_text())["main_broken"] == {R: 1}
    n = len(calls(tmp, "sendMessage"))
    gate(tmp, env, "watch", "check")
    assert len(calls(tmp, "sendMessage")) == n                                 # no repeats
    fx = json.loads((Path(tmp) / "fx.json").read_text())
    fx["gh"][f"run list --repo {R} --branch main --workflow ci.yml --limit 1 --json databaseId,status,conclusion,workflowName,url,displayTitle,updatedAt"] = run("success", 2)
    fx["gh"][f"pr list --repo {R} --state merged --limit 10 --json number,title,url"] = [
        {"number": 31, "title": "[T-02] list", "url": "u31"}, {"number": 30, "title": "old", "url": "u"}]
    (Path(tmp) / "fx.json").write_text(json.dumps(fx))
    gate(tmp, env, "watch", "check")
    ev = (fhome / "events-bk-product.jsonl").read_text()
    assert "main is green again" in ev and "merged api#31" in ev and "merged api#30" not in ev
    assert "main_broken" not in json.loads((fhome / "run-state-bk-product.json").read_text())


def test_maybe_start_and_go_skip():
    tmp, env, fhome = product_repo()
    g, limits, notify, watch = load(env)
    outputs = {("limits", "check"): "LIMITS OK: 5h 40%", ("tasks", "plan", "next"): "NEXT: api#12 T-02 (story S-01, must)\n  list\nRunners-up (also ready):\n  READY web#3 T-05"}
    watch.gate_out = lambda *a: outputs[a]
    ws = {}
    assert watch.maybe_start(ws).startswith("DECIDE ASKED: q1 start api#12")     # assisted: asks your OK first
    btns = calls(tmp, "sendMessage")[-1]["params"]["reply_markup"]["inline_keyboard"][0]
    assert [b["text"] for b in btns][:2] == ["✅ OK", "✋ Hold"] and btns[0]["callback_data"] == "d|q1|ok"
    assert watch.maybe_start(ws) is None                                          # one question at a time
    watch.handle_reply({"data": "d|q1|hold", "message_id": 1})                    # Hold: not offered again today
    ws = limits.read_json(watch.wstate_path())
    assert watch.maybe_start(ws).startswith("DECIDE ASKED: q2 start web#3")
    watch.handle_reply({"data": "d|q2|ok", "message_id": 2})
    assert ghcalls(tmp)[-1] == f"LAUNCH LAUNCH {tmp} /factory:build web#3"
    watch.handle_reply({"data": "d|q2|ok", "message_id": 2})                      # a second tap does nothing
    assert "already answered" in calls(tmp, "sendMessage")[-1]["params"]["text"]
    assert watch.maybe_start({}) is None                                          # launched minutes ago
    # a launch that never became a run counts as failed: alert after 2, stop after 3
    for n in (1, 2, 3):
        notify.update_state(launched="2000-01-01T00:00:00Z")
        ok, why = watch.can_start()
    assert not ok and why == "launches keep failing" and notify.run_state()["stopped"]
    assert "3 launches in a row" in calls(tmp, "sendMessage")[-1]["params"]["text"]
    limits.resume_all()
    notify.update_state(launched=None, launch_failures=None)
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    cfg["autonomy"] = {"preset": "autopilot"}                 # an old config: read as autonomous, watcher off
    cfgp.write_text(json.dumps(cfg))
    assert watch.maybe_start({}) is None
    cfg["autonomy"] = {"preset": "autonomous"}
    cfgp.write_text(json.dumps(cfg))
    assert watch.maybe_start({}) == "LAUNCH: /factory:build next"
    notify.update_state(launched=None)
    outputs[("limits", "check")] = "LIMITS PAUSE: 5h at 91%"
    assert watch.maybe_start({}) is None
    outputs[("limits", "check")] = "LIMITS OK"
    watch.handle_reply({"data": "pause", "message_id": 3})
    assert watch.maybe_start({}) is None and "paused" in watch.can_start()[1]
    watch.handle_reply({"data": "continue", "message_id": 4})
    assert watch.can_start()[0]
    limits.pause("usage limit reached", None)                                    # Continue lifts a limits pause too
    watch.handle_reply({"data": "continue", "message_id": 4})
    assert "paused" not in notify.run_state()
    watch.handle_reply({"data": "stoptoday", "message_id": 5})
    assert "until" in watch.can_start()[1]


def test_replies_answer_hold_rerun_merge_and_auth():
    view = lambda *paths, labels=(): {"files": [{"path": p, "additions": 3, "deletions": 1} for p in paths],
                                      "additions": 3, "deletions": 1, "title": "t", "body": "", "baseRefName": "main",
                                      "labels": [{"name": n} for n in labels]}
    tmp, env, fhome = product_repo(extra_fx={"pr_view": {f"{R}#31": view("src/Features/List.cs"),
                                                         f"{R}#32": view("src/Data/Migrations/0002.cs"),
                                                         f"{R}#33": view("src/a.cs", labels=("hold",))}})
    out = gate(tmp, env, "notify", "alert", "blocked", "--task", f"{R}#12", "Which", "sort?")
    assert out.startswith("NOTIFY: blocked alert sent")
    mid = calls(tmp, "sendMessage")[-1]
    mid = 1000 + len(calls(tmp))
    m = json.loads((fhome / "messages.json").read_text())
    k = list(m)[-1]
    m[k]["issue"] = f"{R}#12"
    (fhome / "messages.json").write_text(json.dumps(m))
    g, limits, notify, watch = load(env)
    watch.handle_reply({"text": "Newest first", "reply_to": int(k)})
    gc = ghcalls(tmp)
    assert gc[0].startswith(f"issue comment 12 --repo {R} --body Newest first") and \
        gc[1] == f"issue edit 12 --repo {R} --remove-label factory:blocked" and gc[2].startswith("LAUNCH"), gc
    watch.handle_reply({"data": f"hold|{R}#31", "message_id": 9})
    watch.handle_reply({"data": f"rerun|{R}|777", "message_id": 9})
    assert ghcalls(tmp)[-2:] == [f"pr edit 31 --repo {R} --add-label hold", f"run rerun 777 --repo {R} --failed"]
    import merge                                    # an old Merge button: exactly the rules of an OK (test_merge)
    merge.merge_with_ok = lambda repo, pr, sha, by: f"checked {repo}#{pr} {sha} {by}"
    assert watch.merge_from_phone(f"{R}#31") == f"checked {R}#31 None phone"
    # the loop: only your chat id is obeyed; a button is answered and its keyboard removed
    (Path(tmp) / "tg.jsonl.updates").write_text(json.dumps([
        {"update_id": 5, "callback_query": {"id": "a", "from": {"id": 999}, "data": f"hold|{R}#31", "message": {"message_id": int(k)}}},
        {"update_id": 6, "callback_query": {"id": "b", "from": {"id": 42}, "data": "pause", "message": {"message_id": int(k)}}}]))
    gs = {}
    watch.poll_telegram(gs, 0)
    assert gs["tg_offset"] == 7
    methods = [c["method"] for c in calls(tmp)]
    assert methods.count("answerCallbackQuery") == 1 and "editMessageReplyMarkup" in methods
    assert json.loads((fhome / "run-state-bk-product.json").read_text())["stopped"]["reason"] == "paused from Telegram"


def test_limits_pause_alerts_once_and_setup_install():
    tmp, env, fhome = product_repo()
    gate(tmp, env, "limits", "pause", "usage", "limit", "reached")
    gate(tmp, env, "limits", "pause", "again")
    paused = [c for c in calls(tmp, "sendMessage") if "Paused:" in c["params"]["text"]]
    assert len(paused) == 1 and paused[0]["params"]["reply_markup"]["inline_keyboard"][0][0]["text"] == "Continue"
    out = gate(tmp, env, "watch", "install")
    assert (fhome / "factory-gate.py").exists() and "Startup" in out and "factory-watch.cmd" in out
    assert gate(tmp, env, "watch", "add").startswith("WATCH: bk-product registered")
    assert json.loads((fhome / "watch.json").read_text())["products"] == [str(Path(tmp).resolve())]
    out = gate(tmp, env, "watch", "--once")
    assert out.startswith("WATCH: watching 1 product(s)"), out
    assert gate(tmp, env, "notify", "status").startswith("NOTIFY: bot @None · chat yes · channel yes (steps) · morning summary")



def test_hook_keeps_human_controls():
    hook = PLUGIN / "hooks" / "protect_state.py"
    h = lambda cmd: subprocess.run([sys.executable, str(hook)], capture_output=True, text=True,
                                   input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}})).returncode
    for blocked in ('bash "/p/scripts/gate" limits resume', 'bash "/p/scripts/gate" notify reply \'{"data":"continue"}\'',
                    'bash "/p/scripts/gate" notify setup 1:abc', 'bash "/p/scripts/gate" watch install',
                    "echo {} > ~/.factory/run-state-bk.json"):
        assert h(blocked) == 2, blocked
    for allowed in ('bash "/p/scripts/gate" limits check --task api#1', 'bash "/p/scripts/gate" notify alert ready x',
                    'bash "/p/scripts/gate" run end "x"', "cat ~/.factory/limits.json"):
        assert h(allowed) == 0, allowed


def test_setup_finds_chat_from_any_message_and_keeps_settings():
    tmp, env, fhome = product_repo()
    cfg = json.loads((fhome / "notify.json").read_text())
    cfg.pop("chat_id")
    cfg["start_runs"] = False
    (fhome / "notify.json").write_text(json.dumps(cfg))
    (Path(tmp) / "tg.jsonl.updates").write_text(json.dumps([
        {"update_id": 9, "message": {"chat": {"id": 42, "type": "private"}, "text": "hi"}}]))
    out = gate(tmp, env, "notify", "setup", "123456:" + "A" * 30)
    assert "Your chat: found" in out and "Progress channel: found" in out, out
    saved = json.loads((fhome / "notify.json").read_text())
    assert saved["chat_id"] == 42 and saved["start_runs"] is False and saved["bot_token"] == "123456:" + "A" * 30


def test_setup_token_wins_over_saved_one():
    tmp, env, fhome = product_repo()
    g, limits, notify, watch = load(env)
    seen = {}
    import urllib.request
    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"ok": true, "result": {}}'
    def fake(req, timeout=0):
        seen["url"] = req.full_url
        return Resp()
    os.environ.pop("FACTORY_TG_FIXTURE", None)
    orig = urllib.request.urlopen
    urllib.request.urlopen = fake
    try:
        notify.tg("getMe", {"_token": "999:new"})
        assert "/bot999:new/" in seen["url"], seen                    # not the saved 1:x
        notify.tg("getMe", {})
        assert "/bot1:x/" in seen["url"], seen
    finally:
        urllib.request.urlopen = orig
        os.environ["FACTORY_TG_FIXTURE"] = env["FACTORY_TG_FIXTURE"]


def test_modes_switch_the_watcher_and_start_it():
    tmp, env, fhome = product_repo()
    g, limits, notify, watch = load(env)
    out = gate(tmp, env, "autonomy", "manual")
    assert "WATCHER" not in out and not watch.can_start()[0], out                  # manual: the watcher only watches
    for old in ("autopilot", "suggest"):
        assert "no longer exists" in gate(tmp, env, "autonomy", "preset", old)
    out = gate(tmp, env, "autonomy", "assisted")
    assert "mode 'assisted'" in out and "offers ready tasks for your OK" in out and "WATCHER: started" in out, out
    assert ghcalls(tmp)[-1] == "WATCHER START"
    assert json.loads((fhome / "watch.json").read_text())["products"] == [str(Path(tmp).resolve())]
    assert (fhome / "factory-gate.py").exists()
    assert watch.can_start()[0]
    out = gate(tmp, env, "autonomy", "preset", "autonomous")
    assert "the watcher starts runs by itself" in out and "WATCHER: started" in out, out
    eff = gate(tmp, env, "autonomy", "show", "--brief")
    assert "merge=true" in eff and 'watch_action="start"' in eff and "confirm_dispatch=false auto_continue=true" in eff, eff
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    cfg["autonomy"] = {"preset": "suggest", "auto_merge": "shadow", "confirm_dispatch": False}
    cfgp.write_text(json.dumps(cfg))
    eff = gate(tmp, env, "autonomy", "show", "--brief")                           # an old config still works
    assert "preset 'suggest' no longer exists; read as 'assisted'" in eff and "'confirm_dispatch' no longer exists" in eff, eff
    (fhome / "watch.pid").write_text(str(os.getpid()))                          # "running": a live pid
    import watch as w2
    w2.running_pid = lambda: 4242
    assert "running (pid 4242)" in w2.ensure_running()

def test_a_green_rerun_clears_main_broken_and_a_red_rerun_doesnt_alert_twice():
    """5 Dec: run 47475727055 failed, was re-run green with the same id, and the flag stayed: merges were held for
    hours. The key now holds updatedAt, so the re-run is read again."""
    key = f"run list --repo {R} --branch main --workflow ci.yml --limit 1 --json databaseId,status,conclusion,workflowName,url,displayTitle,updatedAt"
    run = lambda conclusion, at: [{"databaseId": 7, "status": "completed", "conclusion": conclusion, "workflowName": "api-ci",
                                   "url": "https://x/7", "displayTitle": "T-05 types", "updatedAt": at}]
    gh = {key: run("failure", "2026-12-05T04:03:00Z"),
          f"run list --repo me/bk-web --branch main --workflow ci.yml --limit 1 --json databaseId,status,conclusion,workflowName,url,displayTitle,updatedAt": [],
          f"pr list --repo {R} --state merged --limit 10 --json number,title,url": [],
          "pr list --repo me/bk-web --state merged --limit 10 --json number,title,url": [],
          f"issue list --repo {R} --label factory:blocked --state open --json number,title,url,comments": [],
          "issue list --repo me/bk-web --label factory:blocked --state open --json number,title,url,comments": []}
    tmp, env, fhome = product_repo(gh)
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    cfg["autonomy"] = {"preset": "manual"}
    cfgp.write_text(json.dumps(cfg))
    state = lambda: json.loads((fhome / "run-state-bk-product.json").read_text())
    alerts = lambda: [c for c in calls(tmp, "sendMessage") if "main is broken" in c["params"]["text"]]
    gate(tmp, env, "watch", "check")
    assert state()["main_broken"] == {R: 7} and len(alerts()) == 1
    def set_run(conclusion, at):
        fx = json.loads((Path(tmp) / "fx.json").read_text())
        fx["gh"][key] = run(conclusion, at)
        (Path(tmp) / "fx.json").write_text(json.dumps(fx))
    set_run("failure", "2026-12-05T04:40:00Z")                                # re-run, red again: no second alert
    gate(tmp, env, "watch", "check")
    assert len(alerts()) == 1 and state()["main_broken"] == {R: 7}
    set_run("success", "2026-12-05T05:10:00Z")                                # re-run, green: same id, cleared
    gate(tmp, env, "watch", "check")
    assert "main_broken" not in state()
    assert "main is green again" in (fhome / "events-bk-product.jsonl").read_text()


def test_a_check_past_its_time_is_ended_and_a_quiet_watcher_is_revived():
    """5 Dec 05:02: the loop stopped right after a launch and nothing noticed for hours."""
    tmp, env, fhome = product_repo()
    g, limits, notify, watch = load(env)
    assert watch.run_check(tmp, timeout=0) is None                            # never waits past its time
    assert any(c.startswith("KILL ") for c in ghcalls(tmp))                    # and ends the whole tree
    limits.write_json(watch.registry_path(), {"products": [tmp]})
    assert watch.revive_if_quiet() is None                                    # never beat: nothing to judge yet
    watch.beat()
    assert watch.revive_if_quiet() is None                                    # fresh heartbeat
    limits.write_json(watch.heartbeat_path(), {"at": "2026-12-05T05:02:00Z", "pid": 1})
    os.environ["FACTORY_NOW"] = "2026-12-05T08:21:00Z"
    try:
        out = watch.revive_if_quiet()
    finally:
        os.environ.pop("FACTORY_NOW")
    assert out.startswith("WATCHER REVIVED: quiet 199 min"), out
    assert "WATCHER START" in ghcalls(tmp)
    assert any("The watcher had been quiet for 199 min" in c["params"]["text"] for c in calls(tmp, "sendMessage"))
    out = gate(tmp, dict(env, FACTORY_NOW="2026-12-05T08:30:00Z"), "run", "begin")   # a run start checks it too
    assert "RUN: lock taken" in out and "WATCHER REVIVED" in out, out


def test_a_check_whose_child_keeps_the_output_open_returns_at_once():
    """The old loop read the check's output through a pipe: a process the check started that kept the pipe open
    (here: a grandchild sleeping 20 s) held the loop until it ended. The output now goes to a file."""
    import time
    tmp, env, fhome = product_repo()
    g, limits, notify, watch = load(env)
    child = ("import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)']); "
             "print('WATCH CHECK: main')")
    t0 = time.monotonic()
    out = watch.run_check(tmp, timeout=15, argv=[sys.executable, "-c", child])
    assert out.strip() == "WATCH CHECK: main", out
    assert time.monotonic() - t0 < 8, "the loop waited for the grandchild"


def test_a_launched_run_never_blocks_the_watcher():
    """2026-11-30: the launched console inherited the watcher's output pipe, so `watch check` (and the whole loop:
    the Telegram channel, alerts, replies) waited until the run ended, about an hour."""
    import time
    tmp, env, fhome = product_repo()
    cfg = json.loads((fhome / "notify.json").read_text())
    cfg["launch"] = f'"{sys.executable}" -c "import time; time.sleep(20)" {{prompt}}'   # a "run" that lasts 20s
    (fhome / "notify.json").write_text(json.dumps(cfg))
    real = {k: v for k, v in dict(os.environ, **env).items() if k != "FACTORY_GH_FIXTURE"}  # really start it
    code = "import sys; sys.path.insert(0, sys.argv[1]); import watch; print(watch.launch('/factory:build next'))"
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, "-c", code, str(PLUGIN / "scripts")], cwd=tmp, env=real,
                       capture_output=True, text=True, timeout=15)
    assert p.stdout.strip() == "LAUNCH: /factory:build next", (p.stdout, p.stderr)
    assert time.monotonic() - t0 < 8, "the caller waited for the launched run"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_watch_check_sweeps_ci_and_alerts_a_stuck_run_once():
    import datetime as dt
    long_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=50)).strftime("%Y-%m-%dT%H:%M:%SZ")
    runs = "run list --repo me/bk-{} --workflow ci.yml --limit 30 --json databaseId,status,event,headBranch,headSha,createdAt,url"
    gh = {f"run list --repo {r} --branch main --workflow ci.yml --limit 1 --json databaseId,status,conclusion,workflowName,url,displayTitle,updatedAt": []
          for r in (R, "me/bk-web")}
    gh.update({f"pr list --repo {r} --state merged --limit 10 --json number,title,url": [] for r in (R, "me/bk-web")})
    gh.update({f"issue list --repo {r} --label factory:blocked --state open --json number,title,url,comments": []
               for r in (R, "me/bk-web")})
    gh.update({runs.format("api"): [
                   {"databaseId": 9, "status": "in_progress", "event": "pull_request", "headBranch": "factory/t-02",
                    "headSha": "old", "createdAt": "2026-12-06T10:00:00Z", "url": "https://x/9"},
                   {"databaseId": 10, "status": "queued", "event": "push", "headBranch": "main",
                    "headSha": "m", "createdAt": long_ago, "url": "https://x/10"}],
               runs.format("web"): [],
               "pr list --repo me/bk-api --state open --limit 100 --json number,headRefName,headRefOid":
                   [{"number": 40, "headRefName": "factory/t-02", "headRefOid": "new"}],
               "run cancel 9 --repo me/bk-api": ""})
    tmp, env, fhome = product_repo(gh)
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    cfg["autonomy"] = {"preset": "manual"}
    cfgp.write_text(json.dumps(cfg))
    out = gate(tmp, env, "watch", "check")
    assert out.startswith("WATCH CHECK: main, merged, blocked, sweep"), out
    assert "sweep failed" not in out, out
    ev = (fhome / "events-bk-product.jsonl").read_text()
    assert "cancelled api run 9: superseded (PR #40 is at new)" in ev, ev
    texts = [c["params"]["text"] for c in calls(tmp, "sendMessage")]
    assert sum("still waiting for a runner" in t and "run 10" in t for t in texts) == 1, texts
    gate(tmp, env, "watch", "check")
    texts = [c["params"]["text"] for c in calls(tmp, "sendMessage")]
    assert sum("still waiting for a runner" in t for t in texts) == 1, texts        # alerted once per run


def test_the_launcher_runs_this_plugin_when_it_is_read_from_its_own_folder():
    tmp, env, fhome = product_repo()
    gate(tmp, env, "watch", "install")
    launcher = fhome / "factory-gate.py"
    text = launcher.read_text()
    assert repr(str(GATE.resolve())) in text, text                     # points at the plugin that wrote it
    launcher.write_text("# an old launcher\n")
    gate(tmp, env, "watch", "install")
    assert launcher.read_text() == text                                # an old one is replaced
    home = Path(tmp) / "home"                                          # no ~/.claude/plugins copy at all
    p = subprocess.run([sys.executable, str(launcher), "ci", "sweep", "--dry-run"], cwd=tmp, capture_output=True,
                       text=True, env=dict(os.environ, **env, HOME=str(home), USERPROFILE=str(home)))
    assert p.stdout.startswith("SWEEP"), (p.stdout, p.stderr)          # ran this folder's gate.py
