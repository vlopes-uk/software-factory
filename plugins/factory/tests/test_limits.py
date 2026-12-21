"""Run: python3 -m pytest plugins/factory/tests -q  (or python3 test_limits.py)"""
import isolate  # noqa: F401  first: never a real product, ~/.factory or Telegram
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
GATE = PLUGIN / "scripts" / "gate.py"


def setup(tmp):
    subprocess.run(["git", "init", "-q", tmp], check=True)
    subprocess.run([sys.executable, str(GATE), "init"], cwd=tmp, capture_output=True, check=True)
    cfgp = Path(tmp) / ".factory/config.json"
    cfg = json.loads(cfgp.read_text())
    for k in ("product", "api", "web"):
        cfg["repos"][k]["github"] = f"me/bk-{k}"
    cfgp.write_text(json.dumps(cfg))
    fx = Path(tmp) / "fx.json"
    fx.write_text(json.dumps({"issues": {"me/bk-api": [
        {"number": 12, "title": "[T-02] x", "state": "OPEN", "labels": [], "body": "**Estimate:** agent 2h · human 5h"}]}}))
    fhome = Path(tmp) / "fhome"
    env = dict(os.environ, FACTORY_HOME=str(fhome), FACTORY_GH_FIXTURE=str(fx), CLAUDE_PROJECT_DIR=tmp,
               FACTORY_TG_FIXTURE=str(Path(tmp) / "tg.jsonl"))
    return env, fhome


def gate(tmp, env, when, *args, stdin=None):
    p = subprocess.run([sys.executable, str(GATE), *args], cwd=tmp, capture_output=True, text=True,
                       env=dict(env, FACTORY_NOW=when), input=stdin)
    return p.stdout


def statusline(tmp, env, five, week, five_reset="2026-11-29T18:40:00Z", week_reset="2026-12-03T09:00:00Z", *then):
    payload = {"model": {"display_name": "Sonnet"}, "rate_limits": {
        "five_hour": {"used_percentage": five, "resets_at": five_reset},
        "seven_day": {"used_percentage": week, "resets_at": week_reset}}}
    return gate(tmp, env, "2026-11-29T15:00:00Z", "limits", "statusline", *then, stdin=json.dumps(payload))


def write_reading(fhome, ts, five, week, five_reset="2026-11-29T18:40:00Z", week_reset="2026-12-03T09:00:00Z"):
    fhome.mkdir(parents=True, exist_ok=True)
    (fhome / "limits.json").write_text(json.dumps({"ts": ts, "five_hour": {"pct": five, "resets_at": five_reset},
                                                   "seven_day": {"pct": week, "resets_at": week_reset}}))


def test_statusline_saves_reading_and_wraps():
    with tempfile.TemporaryDirectory() as tmp:
        env, fhome = setup(tmp)
        out = statusline(tmp, env, 42.4, 18)
        assert out.strip() == "5h 42% · 7d 18%", out
        r = json.loads((fhome / "limits.json").read_text())
        assert r["five_hour"] == {"pct": 42.4, "resets_at": "2026-11-29T18:40:00Z"} and r["seven_day"]["pct"] == 18
        out = statusline(tmp, env, 50, 20, 1764441600, "2026-12-03T09:00:00Z", "--then",
                         f'"{sys.executable}" -c "import sys;print(\'mine:\'+str(len(sys.stdin.read())>0))"')
        assert out.strip() == "mine:True", out                                   # previous status line kept
        assert json.loads((fhome / "limits.json").read_text())["five_hour"]["resets_at"].startswith("2025-11-29T")
        p = subprocess.run([sys.executable, str(GATE), "limits", "statusline"], cwd=tmp, capture_output=True,
                           text=True, env=env, input="not json")
        assert p.returncode == 0                                                 # never breaks the status line


def test_check_off_ok_stale_and_pause():
    with tempfile.TemporaryDirectory() as tmp:
        env, fhome = setup(tmp)
        assert gate(tmp, env, "2026-11-29T15:00:00Z", "limits", "check").startswith("LIMITS OFF")
        write_reading(fhome, "2026-11-29T15:00:00Z", 42, 18)
        out = gate(tmp, env, "2026-11-29T15:05:00Z", "limits", "check", "--task", "api#12")
        assert out.startswith("LIMITS OK: 5h 42%") and "no cost history yet" in out and "est 2h" in out, out
        out = gate(tmp, env, "2026-11-29T16:00:00Z", "limits", "check")
        assert out.startswith("LIMITS OK: 5h 42%") and "last reading 60 min old" in out, out  # old alone never blocks
        assert gate(tmp, env, "2026-11-29T16:00:00Z", "limits", "show").count("Not paused") == 1
        write_reading(fhome, "2026-11-29T16:00:00Z", 91, 30)
        out = gate(tmp, env, "2026-11-29T16:01:00Z", "limits", "check")
        assert out.startswith("LIMITS PAUSE: 5h at 91%, limit 90%"), out
        out = gate(tmp, env, "2026-11-29T16:30:00Z", "limits", "check")
        assert out.startswith("LIMITS PAUSED: usage limits (5h at 91%") and "/factory:autonomy resume" in out, out
        out = gate(tmp, env, "2026-11-29T18:41:00Z", "limits", "check")
        assert not out.startswith("LIMITS PAUSED"), out                          # reset passed: pause cleared
        write_reading(fhome, "2026-11-29T18:41:00Z", 91, 30)                     # window reset -> counts as 0%
        assert gate(tmp, env, "2026-11-29T18:42:00Z", "limits", "check").startswith("LIMITS OK: 5h 0% (new window) · 7d 30%")


def test_weekly_reserve_and_settings():
    with tempfile.TemporaryDirectory() as tmp:
        env, fhome = setup(tmp)
        write_reading(fhome, "2026-11-29T15:00:00Z", 10, 90)
        out = gate(tmp, env, "2026-11-29T15:01:00Z", "limits", "check")
        assert out.startswith("LIMITS PAUSE: weekly usage at 90%; the last 10% of the week is kept for you"), out
        gate(tmp, env, "2026-11-29T15:01:00Z", "limits", "resume")
        cfgp = Path(tmp) / ".factory/config.json"
        cfg = json.loads(cfgp.read_text())
        cfg["autonomy"] = {"preset": "assisted", "weekly_reserve_pct": 5, "pause_at_5h_pct": 95}
        cfgp.write_text(json.dumps(cfg))
        assert gate(tmp, env, "2026-11-29T15:02:00Z", "limits", "check").startswith("LIMITS OK")
        out = gate(tmp, env, "2026-11-29T15:02:00Z", "autonomy", "show")
        assert "pauses at 95% of the 5-hour window and keeps 5% of the week" in out, out
        assert "pause_at_5h_pct" in out and "weekly_reserve_pct" in out
        h = lambda cmd: subprocess.run([sys.executable, str(PLUGIN / "hooks" / "protect_state.py")],
                                       input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}}),
                                       capture_output=True, text=True, cwd=tmp, env=env).returncode
        assert h('bash "/p/scripts/gate" autonomy set pause_at_5h_pct 100') == 2   # human-only, like all autonomy keys


def test_prediction_learns_from_tokens_and_readings():
    with tempfile.TemporaryDirectory() as tmp:
        env, fhome = setup(tmp)
        t = lambda when, *a: gate(tmp, env, when, "time", *a)
        # history: 2 agent hours cost 200k tokens -> 100k tokens per agent hour
        t("2026-11-29T10:00:00Z", "start", "api#1", "dev")
        t("2026-11-29T12:00:00Z", "stop", "api#1", "dev", "--tokens", "200k")
        # readings before and after the factory used tokens: +20% for 200k -> 0.0001% per token
        write_reading(fhome, "2026-11-29T09:59:00Z", 10, 5)
        (fhome / "limits-history.jsonl").write_text(json.dumps({
            "ts": "2026-11-29T09:59:00Z", "product": "bk-product", "tokens": 0, "five_hour": 10,
            "five_hour_reset": "2026-11-29T14:00:00Z", "seven_day": 5, "seven_day_reset": "2026-12-03T09:00:00Z"}) + "\n")
        write_reading(fhome, "2026-11-29T12:01:00Z", 30, 7, five_reset="2026-11-29T14:00:00Z")
        out = gate(tmp, env, "2026-11-29T12:02:00Z", "limits", "check", "--hours", "1")
        assert out.startswith("LIMITS OK: 5h 30%"), out          # first sample pair is recorded by this check
        write_reading(fhome, "2026-11-29T12:03:00Z", 30, 7, five_reset="2026-11-29T14:00:00Z")
        out = gate(tmp, env, "2026-11-29T12:04:00Z", "limits", "check", "--task", "api#12")
        # api#12: est 2h x 100k tokens/h x 0.0001%/token = ~20% -> 30 + 20 < 90: ok, with the prediction
        assert "this task ~20% of 5h (est 2h)" in out, out
        write_reading(fhome, "2026-11-29T12:05:00Z", 75, 7, five_reset="2026-11-29T14:00:00Z")
        out = gate(tmp, env, "2026-11-29T12:06:00Z", "limits", "check", "--task", "api#12")
        assert out.startswith("LIMITS PAUSE: 5h at 75% (+~20% for this task), limit 90%"), out
        # a task bigger than a whole window (est 20h: ~200%) can't ever fit; it starts while the window is fresh
        gate(tmp, env, "2026-11-29T12:06:00Z", "autonomy", "resume")
        out = gate(tmp, env, "2026-11-29T12:06:00Z", "limits", "check", "--hours", "20")
        assert out.startswith("LIMITS PAUSE: 5h at 75% (+~200% for this task)"), out     # not on a used window
        gate(tmp, env, "2026-11-29T12:06:00Z", "autonomy", "resume")
        write_reading(fhome, "2026-11-29T14:01:00Z", 8, 7, five_reset="2026-11-29T19:00:00Z")
        out = gate(tmp, env, "2026-11-29T14:02:00Z", "limits", "check", "--hours", "20")
        assert out.startswith("LIMITS OK: 5h 8%") and "bigger than a whole window" in out, out
        write_reading(fhome, "2026-11-29T14:03:00Z", 25, 7, five_reset="2026-11-29T19:00:00Z")
        gate(tmp, env, "2026-11-29T14:03:00Z", "autonomy", "resume")
        out = gate(tmp, env, "2026-11-29T14:04:00Z", "limits", "check", "--hours", "20")
        assert out.startswith("LIMITS PAUSE: 5h at 25% (+~200% for this task)"), out     # 20% used: not fresh
        show = gate(tmp, env, "2026-11-29T12:06:00Z", "limits", "show")
        assert "100,000 tokens per agent hour" in show and "10.00% per 100k tokens" in show, show


def test_setup_and_manual_pause():
    with tempfile.TemporaryDirectory() as tmp:
        env, fhome = setup(tmp)
        out = gate(tmp, env, "2026-11-29T15:00:00Z", "limits", "setup")
        assert (fhome / "statusline.py").exists() and '"statusLine"' in out and "statusline.py" in out, out
        out = gate(tmp, env, "2026-11-29T15:00:00Z", "limits", "pause", "usage limit hit")
        assert out.startswith("LIMITS PAUSED: usage limit hit; until"), out
        assert gate(tmp, env, "2026-11-29T15:30:00Z", "limits", "check").startswith("LIMITS PAUSED")
        assert gate(tmp, env, "2026-11-29T16:01:00Z", "limits", "check").startswith("LIMITS OFF")  # 1h default passed


def test_old_reading_after_idle_does_not_deadlock():
    """The 2026-11-29 incident: no session for 4h, so the reading was old and every run refused to start."""
    with tempfile.TemporaryDirectory() as tmp:
        env, fhome = setup(tmp)
        write_reading(fhome, "2026-11-29T18:34:00Z", 3, 37, five_reset="2026-11-29T22:50:00Z")
        out = gate(tmp, env, "2026-11-29T22:51:00Z", "limits", "check")
        assert out.startswith("LIMITS OK: 5h 0% (new window) · 7d 37%") and "257 min old" in out, out
        assert not (fhome / "limits-history.jsonl").exists()                     # old readings aren't learned from
        # an old reading that was already over the line still pauses
        write_reading(fhome, "2026-11-29T18:34:00Z", 95, 37, five_reset="2026-11-29T22:50:00Z")
        out = gate(tmp, env, "2026-11-29T19:30:00Z", "limits", "check")
        assert out.startswith("LIMITS PAUSE: 5h at 95%"), out
        write_reading(fhome, "2026-11-29T18:34:00Z", 20, 95)
        assert gate(tmp, env, "2026-11-29T19:30:00Z", "limits", "resume")
        assert gate(tmp, env, "2026-11-29T19:31:00Z", "limits", "check").startswith("LIMITS PAUSE: weekly usage at 95%")


def test_user_pause_is_not_a_limits_pause():
    with tempfile.TemporaryDirectory() as tmp:
        env, fhome = setup(tmp)
        write_reading(fhome, "2026-11-29T18:40:00Z", 10, 20, five_reset="2026-11-29T22:50:00Z")
        out = gate(tmp, env, "2026-11-29T18:44:00Z", "autonomy", "pause", "paused", "by", "you", "during", "api#317")
        assert out.startswith("AUTONOMY PAUSED: paused by you during api#317"), out
        st = json.loads((fhome / "run-state-bk-product.json").read_text())
        assert st["stopped"]["until"] is None and "paused" not in st                # no end time, not a limits pause
        out = gate(tmp, env, "2026-11-29T18:50:00Z", "limits", "check")
        assert out.startswith("LIMITS OK") and "you paused the factory" in out, out  # a run by hand still goes
        show = gate(tmp, env, "2026-11-29T18:50:00Z", "limits", "show")
        assert "Paused by you: paused by you during api#317 (until you resume)" in show, show
        assert "Paused for usage limits" not in show
        gate(tmp, env, "2026-11-29T18:51:00Z", "limits", "pause", "usage limit reached")
        out = gate(tmp, env, "2026-11-29T18:52:00Z", "autonomy", "resume")
        assert out.startswith("AUTONOMY RESUMED: lifted your pause and the usage-limits pause."), out
        st = json.loads((fhome / "run-state-bk-product.json").read_text())
        assert "stopped" not in st and "paused" not in st
        assert gate(tmp, env, "2026-11-29T18:53:00Z", "autonomy", "resume").startswith("AUTONOMY RESUMED: nothing")
        h = lambda cmd: subprocess.run([sys.executable, str(PLUGIN / "hooks" / "protect_state.py")],
                                       input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}}),
                                       capture_output=True, text=True, cwd=tmp, env=env).returncode
        assert h('bash "/p/scripts/gate" autonomy resume') == 2                     # lifting is the human's
        assert h('bash "/p/scripts/gate" autonomy pause "paused by you"') == 0      # recording it isn't


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
