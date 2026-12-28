#!/usr/bin/env python3
"""PreToolUse guard: the deterministic half of the factory's human gates.

Blocks (exit 2, reason on stderr):
  1. any edit of .factory/state.json, and any Bash use of `gate.py approve`
     (which also covers `approve merge`). Approval runs only through
     /factory:approve, whose `!` injection executes before the model is involved
     and never passes through this hook.
  2. writes into a phase's artifact folder - main (docs/factory/0N-*) or a change
     request (docs/factory/changes/CR-NNN-*/0N-*) - while that phase's upstream
     phases are not approved, or into an unregistered CR folder.
  3. `gh pr create` while neither main nor any open change request has build open.
  4. agents changing build autonomy (.factory/config.json "autonomy", `gate autonomy set|preset`)
  5. destructive Azure commands (delete/purge, Complete-mode deployments) and direct
     production deploys (they must go through a GitHub release + prod environment approval),
     including approving a pending deployment (`gh api .../pending_deployments` writes):
     the prod approval is the human's, in GitHub.
  6. explorations (docs/factory/explorations/EXP-NNN-*): writes into unregistered or closed
     (promoted/rejected) explorations, PoC docs before the approach is approved, DECISION.md,
     and the model running `gate explore reject|pre` (rejecting is the human's call).
  7. spike branches (spike/EXP-NNN-*): no PR, no merge/cherry-pick/pull of them, no push to main.
  8. .factory/timelog.jsonl (time spent per task): written only through `gate time ...`, never
     edited directly, so the actuals used for deviations and learning can't be massaged.
  9. hotfix branches (hotfix/vX.Y.Z): changed only through reviewed PRs, so nothing is pushed to them
     directly. A PR into a hotfix branch (`gh pr create --base hotfix/...`) is allowed even when no
     build phase is open: it fixes production against the already-approved specs.
 10. the human's controls over unattended work: lifting a pause (`gate limits resume`, `gate autonomy resume`;
     an agent may record a pause the user asks for with `gate autonomy pause`),
     acting as a phone reply (`gate notify reply`), and the watcher/Telegram setup (`gate notify setup`,
     `gate watch install`). The watcher runs replies itself, outside Claude, so it never passes this hook.
     Files under ~/.factory (limits, run state, pauses, decisions, notify.json) are written only by the gate,
     whether by the shell or by Write/Edit. Human-only gate commands (approve, decide ok|hold, the mode,
     resume, setup) are refused however the gate is invoked (a path, a variable, `python -c "import gate"`).
 11. merges: agents never run `gh pr merge` or merge through `gh api` (only `gate merge` may, by its rules
     and the mode) and never set the `factory/merge-review` status directly (only `gate merge-review record`,
     during the merge reviewer's timer, and `gate rebase` do).
 12. MCP tools in a factory product repo: only the factory's own servers (a localhost-only browser, two read-only docs
     servers) and any the human allows in .factory/config.json "mcp" (see scripts/mcpguard.py). The "mcp" key, like
     "autonomy", is the human's to change.
 13. a bug fix's locked regression test (`gate bug lock`, .factory/test-locks.json): no edits to those files on the
     fix branch, no writes to the lock file, and `gate bug unlock` is the human's. `gate merge` re-checks the
     content, so an edit that slips past this hook still can't merge.
 14. the lessons records (.factory/lessons.jsonl, lessons-state.json): written only through `gate lessons`.
Applies to the main session and to subagents alike.
"""
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:  # Windows consoles default to a legacy code page; never crash on non-ASCII paths/messages
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def block(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(2)


def check_target(gate, state, phase, scope, how: str) -> None:
    if isinstance(scope, str) and scope.startswith("unregistered:"):
        block(f"Blocked: {scope.split(':', 1)[1]} is not a registered change request. "
              "Create CRs with /factory:change new <title>.")
    bl = gate.blockers(phase, scope, state)
    if bl and scope is gate.MAIN and gate.mergeable_crs(state):
        # A fully approved CR is being folded into main (/factory:change merge): main docs
        # are 'changed' by the merge itself. The human still accepts it via /factory:approve merge.
        return
    if bl:
        block(f"Blocked by factory gate: cannot {how} {gate.label(scope)} '{phase}' artifacts yet: "
              + "; ".join(bl) + ". Ask the user to approve upstream phases.")


_HEREDOC = re.compile(r"(<<-?\s*(['\"]?)(\w+)\2[^\n]*)\n.*?\n[ \t]*\3[ \t]*(?=\n|$)", re.S)
_SEPARATOR = re.compile(r"^[;&|()]+$")
_TARGET_ARGS = {"tee", "touch", "rm", "rmdir", "mkdir", "truncate", "chmod", "chown"}  # every path argument
_DEST_ARG = {"cp", "mv", "install", "ln", "rsync"}                                     # the last one (or -t DIR)
_OPAQUE = {"python", "python3", "py", "node", "perl", "ruby", "bash", "sh", "zsh", "dash", "pwsh",
           "powershell", "cmd", "eval", "source", ".", "xargs", "parallel"}
_GIT_WRITES = {"mv", "rm", "checkout", "restore", "apply", "am", "cherry-pick", "merge", "pull",
               "reset", "stash", "revert", "rebase", "clean", "switch"}
_WRAPPERS = {"sudo", "env", "command", "exec", "time", "nohup", "nice"}


_RUNS_TEXT = re.compile(
    r"\b(?:python[\d.]*|py|node|perl|ruby|bash|sh|zsh|dash|pwsh|powershell)(?:\.exe)?\b[^|;&\n]*?\s"
    r"(?:-c|-e|--eval|-Command|-EncodedCommand)\b"
    r"|\b(?:python[\d.]*|py|node|perl|ruby|bash|sh|zsh)(?:\.exe)?\s+(?:-\s+)?<<"
    r"|\beval\b", re.I)


_LIST_SEP = re.compile(r"[\"']\s*,\s*[\"']")


def as_words(cmd: str) -> str:
    """Code that calls the gate with a list (gate.main(['setup', 'limits'])) reads as `setup limits`:
    the quote-comma-quote between list items becomes a space, so the subcommand rules see the words."""
    return _LIST_SEP.sub(" ", cmd)


def outside_free_text(cmd: str) -> str:
    """The command without its free text: quoted arguments that hold spaces and heredoc bodies (a review,
    a commit message, a time-log reason, an alert). Words there are prose, not gate subcommands, so a
    reason that says "setup writes CI_RUNNER" doesn't read as `gate setup`. Quoted single words ("$G",
    "setup") stay, unquoted. A command that runs code from a string (python -c, bash -c, eval, pwsh
    -Command, a heredoc fed to an interpreter) is returned whole, list items read as words (as_words):
    its quoted text is code."""
    if _RUNS_TEXT.search(cmd):
        return as_words(cmd)
    s = _HEREDOC.sub(r"\1", cmd)
    one_word = lambda m: m.group(1) if not re.search(r"\s", m.group(1)) else " "
    s = re.sub(r'"((?:[^"\\]|\\.)*)"', one_word, s)
    return re.sub(r"'([^']*)'", one_word, s)


def write_targets(cmd: str) -> str:
    """The paths a shell command can write, as text for the phase checks.

    Naming a path is not writing it: a copy's source, a `git commit -m` message that quotes a folder
    or a heredoc fed to a reader must not trip the gate. Redirections, the destination of cp/mv/
    install/ln, the files of tee/touch/rm/mkdir/sed -i and dd's of= count. A command the hook cannot
    follow (an interpreter or shell, xargs, find -exec/-delete, git subcommands that rewrite files)
    falls back to the whole command, as before.
    """
    try:
        lex = shlex.shlex(_HEREDOC.sub(r"\1", cmd), posix=True, punctuation_chars=";&|<>()")
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:                      # unbalanced quotes: don't guess
        return cmd
    targets: list[str] = []
    segment: list[str] = []
    expect = None                           # "target" after > or >>, "skip" after < or <<

    def flush() -> bool:
        i = 0
        while i < len(segment) and (re.match(r"^\w+=", segment[i]) or segment[i] in _WRAPPERS):
            i += 1
        if i >= len(segment):
            return True
        name = re.split(r"[/\\]", segment[i])[-1].lower()
        name = re.sub(r"\.exe$", "", name)
        args = segment[i + 1:]
        plain = [a for a in args if not a.startswith("-")]
        if name in _OPAQUE or re.fullmatch(r"python\d[\d.]*", name):
            return False
        if name == "find" and any(a in ("-exec", "-execdir", "-delete", "-ok", "-fprint") for a in args):
            return False
        if name == "git":
            sub = next((a for a in args if not a.startswith("-")), "")
            return sub not in _GIT_WRITES
        if name in _TARGET_ARGS:
            targets.extend(plain)
        elif name in _DEST_ARG:
            t = next((args[k + 1] for k, a in enumerate(args[:-1]) if a in ("-t", "--target-directory")), None)
            t = t or next((a.split("=", 1)[1] for a in args if a.startswith("--target-directory=")), None)
            if t or plain:
                targets.append(t or plain[-1])
        elif name == "sed" and any(a == "--in-place" or re.match(r"^-[a-zA-Z]*i", a) for a in args):
            targets.extend(plain)
        elif name == "dd":
            targets.extend(a[3:] for a in args if a.startswith("of="))
        elif name in ("curl", "wget"):
            targets.extend(args[k + 1] for k, a in enumerate(args[:-1]) if a in ("-o", "--output", "-O"))
        return True

    for tok in tokens:
        if expect:
            if expect == "target":
                targets.append(tok)
            expect = None
            continue
        if ">" in tok and set(tok) <= set("&|>"):       # >, >>, &>, >|, >&
            expect = "target"
        elif set(tok) <= set("<"):                       # <, <<, <<<
            expect = "skip"
        elif _SEPARATOR.match(tok):
            if not flush():
                return cmd
            segment = []
        else:
            segment.append(tok)
    if not flush():
        return cmd
    return " ".join(targets)


def branch_of(cmd: str, cwd: str) -> str:
    """Best-effort current branch of the directory the command runs in (last `cd` wins)."""
    dirs = re.findall(r"\bcd\s+(\"[^\"]+\"|'[^']+'|[^\s;&|]+)", cmd)
    d = Path(cwd or ".")
    if dirs:
        d = d / Path(dirs[-1].strip("\"'")).expanduser()
    try:
        return subprocess.run(["git", "-C", str(d), "rev-parse", "--abbrev-ref", "HEAD"],
                              capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        return ""


try:
    event = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
except Exception:
    sys.exit(0)

tool = event.get("tool_name", "")
inp = event.get("tool_input", {}) or {}

try:
    import gate
    state = gate.load()
except Exception:
    gate, state = None, {}

def factory_home_file(path: str) -> bool:
    """A file under ~/.factory (or FACTORY_HOME): limits, run state, pauses, decisions, Telegram."""
    import os
    try:
        home = Path(os.environ.get("FACTORY_HOME") or Path.home() / ".factory").resolve()
        target = Path(os.path.expanduser(path)).resolve()
    except (OSError, RuntimeError):
        return False
    return target == home or home in target.parents


if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
    path = str(inp.get("file_path") or inp.get("notebook_path") or "")
    if path and factory_home_file(path):
        block("Blocked: the factory's limits, run state, pauses, decisions and Telegram files (~/.factory) are "
              "written only by the gate.")
    if path.replace("\\", "/").endswith(".factory/state.json"):
        block("Blocked: .factory/state.json is managed by gate.py. "
              "Only the human can approve phases via /factory:approve.")
    if "/.factory/snapshots/" in path.replace("\\", "/") or path.replace("\\", "/").startswith(".factory/snapshots/"):
        block("Blocked: .factory/snapshots/ holds the approved versions used for reviews; "
              "only gate.py writes there.")
    norm = path.replace("\\", "/")
    if re.search(r"\.factory/lessons(\.jsonl|-state\.json)$", norm):
        block("Blocked: the lessons records are written only by `gate lessons record` and `gate lessons pr`.")
    if norm.endswith(".factory/test-locks.json"):
        block("Blocked: .factory/test-locks.json is written only by `gate bug lock`.")
    if gate and state:
        try:
            import testlock
            locked = testlock.locked_paths()
        except Exception:
            locked = []
        for task, branch, rel_path in locked:
            if norm.endswith("/" + rel_path) and branch and branch_of(
                    f"cd {Path(norm).parent.as_posix()!r}", "") == branch:
                block(f"Blocked: {rel_path} is the locked regression test of {task}. Fix the code, not the test. "
                      "If the test itself is wrong, stop, comment on the issue and add factory:blocked; only "
                      "the user can unlock it (`gate bug unlock`).")
    if norm.endswith(".factory/timelog.jsonl"):
        block("Blocked: .factory/timelog.jsonl is the factory's time record; only `gate time ...` "
              "writes it (start/stop/human).")
    if norm.endswith(".factory/config.json") and gate:
        keys = ["autonomy", "preset", *gate.AUTONOMY_KEYS, *gate.AUTONOMY_PRESETS]
        if tool == "Write":
            try:
                new_cfg = json.loads(inp.get("content") or "{}")
                cur_cfg = json.loads(gate.CONFIG.read_text(encoding="utf-8")) if gate.CONFIG.exists() else {}
                new_auto, cur = new_cfg.get("autonomy"), cur_cfg.get("autonomy")
                mcp_changed = new_cfg.get("mcp") != cur_cfg.get("mcp")
            except Exception:
                new_auto, cur, mcp_changed = None, None, False
            if new_auto != cur and not (new_auto is None and cur is None):
                block("Blocked: build autonomy is the human's decision. Ask the user to run "
                      "/factory:autonomy (preset or set) themselves.")
            if mcp_changed:
                block("Blocked: which MCP servers agents may use (\"mcp\" in .factory/config.json) is the human's "
                      "decision. Ask the user to edit it themselves.")
        else:
            edits = inp.get("edits") or [inp]
            text = " ".join(str(e.get("old_string", "")) + " " + str(e.get("new_string", "")) for e in edits)
            if any(k in text for k in keys):
                block("Blocked: build autonomy is the human's decision. Ask the user to run "
                      "/factory:autonomy themselves.")
            if re.search(r'"mcp"\s*:', text):
                block("Blocked: which MCP servers agents may use (\"mcp\" in .factory/config.json) is the human's "
                      "decision. Ask the user to edit it themselves.")
    if gate and state:
        hit = gate.path_scope_phase(path, state)
        if hit:
            check_target(gate, state, hit[0], hit[1], "write")
        why = gate.exploration_write_blocker(path, state)
        if why:
            block("Blocked by factory gate: " + why)

if tool.startswith("mcp__") and gate and state:
    import mcpguard
    try:
        allow = (json.loads(gate.CONFIG.read_text(encoding="utf-8")).get("mcp") or {}).get("allow") or []
    except Exception:
        allow = []
    why = mcpguard.check(tool, inp, gate.ROOT, allow if isinstance(allow, list) else [])
    if why:
        block(why)

if tool == "Bash":
    cmd = str(inp.get("command", ""))
    # Azure guardrails: agents never delete/purge resources or deploy Bicep in Complete mode.
    if re.search(r"\baz\b[^|;&]*\b(delete|purge)\b", cmd) or re.search(r"--mode\s+[Cc]omplete\b", cmd):
        block("Blocked: destructive Azure command (delete/purge or Complete-mode deployment). "
              "Propose it to the user; they run deletions themselves.")
    # Production deploys happen only via a published GitHub release + the prod environment approval.
    if re.search(r"\bgh\s+workflow\s+run\b.*\bprod\b", cmd) or (re.search(r"\baz\s+deployment\b.*\benv=prod\b", cmd) and "what-if" not in cmd):
        block("Blocked: production changes go through `gh release create` and the GitHub `prod` "
              "environment approval, never directly from this session.")
    if re.search(r"pending_deployments", cmd) and re.search(
            r"(-X|--method)\s*['\"]?(POST|PUT|PATCH)|\s-[fF]\s|--(raw-)?field\b|--input\b", cmd):
        block("Blocked: approving a deployment is the human's job. Give them the run URL; they approve "
              "the `prod` environment in GitHub (Review deployments).")
    # Human-only gate commands. Matched loosely: any command that mentions the gate (by any path, variable
    # or `python -c "import gate"`) together with a human-only subcommand word is refused.
    mentions_gate = re.search(r"(scripts[/\\]+gate\b|\bgate\.py\b|\bgate[\"']?\s|import\s+gate\b|from\s+gate\b)", cmd) is not None
    if mentions_gate and re.search(r"\bbug\s+unlock\b", cmd):
        block("Blocked: unlocking a regression test is the human's call. If the test is wrong, comment on the "
              "issue, add factory:blocked and stop; the user runs `gate bug unlock <task>`.")
    if re.search(r"lessons(\.jsonl|-state\.json)", cmd) and re.search(
            r">|\btee\b|\bcp\b|\bmv\b|\bsed\s+-i|\btouch\b|\brm\b|\btruncate\b|\bpython3?\b|\bperl\b|\bdd\b|\bgit\s+(checkout|restore|reset)\b", cmd) \
            and not re.search(r"scripts[/\\\\]gate", cmd):
        block("Blocked: the lessons records are written only by `gate lessons record` and `gate lessons pr`.")
    if "test-locks.json" in cmd and re.search(
            r">|\btee\b|\bcp\b|\bmv\b|\bsed\s+-i|\btouch\b|\brm\b|\btruncate\b|\bpython3?\b|\bperl\b|\bdd\b|\bgit\s+(checkout|restore|reset)\b", cmd) \
            and not re.search(r"scripts[/\\\\]gate", cmd):
        block("Blocked: .factory/test-locks.json is written only by `gate bug lock`.")
    if gate and state:
        try:
            import testlock
            locked = testlock.locked_paths()
        except Exception:
            locked = []
        flat = cmd.replace("\\", "/")
        for task, _branch, rel_path in locked:
            q = re.escape(rel_path)
            if re.search(rf">{{1,2}}\s*[\"']?[^\s\"'|;&]*{q}", flat) or re.search(
                    rf"\b(sed\s+-i|perl\s+-[pi]\w*|tee|truncate|rm|cp|mv|dd|git\s+(checkout|restore|rm|mv|apply))\b"
                    rf"[^|;&]*{q}", flat):
                block(f"Blocked: {rel_path} is the locked regression test of {task}; it can't be changed from "
                      "the shell either. Fix the code, not the test.")
    if mentions_gate and re.search(r"\bdecide\s+(ok|hold)\b", as_words(cmd)):
        block("Blocked: an OK or Hold is the human's answer. Ask the user to tap it on the phone or run "
              "/factory:ok or /factory:hold.")
    if mentions_gate and re.search(r"\bautonomy\s+(set|preset|resume|manual|assisted|autonomous)\b", as_words(cmd)):
        block("Blocked: the mode, its settings and lifting a pause are the human's. Ask the user to run "
              "/factory:autonomy themselves.")
    if mentions_gate and re.search(r"\b(limits\s+resume|notify\s+(reply|setup)|watch\s+install|setup\s+\w+)\b",
                                   outside_free_text(cmd)):
        block("Blocked: lifting a pause, answering as the user and the machine setup are the human's. "
              "Ask the user to do it (/factory:setup, /factory:autonomy resume).")
    if mentions_gate and re.search(r"\bapprove\b", outside_free_text(cmd)) and not re.search(
            r"\bgit\s+commit\b|merge-review\s+record|\bnotify\s+(alert|event)\b", cmd):  # alerts may name the command
        block("Blocked: phase approval is a human gate. "
              "Ask the user to run /factory:approve ... themselves.")
    if re.search(r"\bgate(?:\.py)?[\"']?\s+approve\b", cmd):
        block("Blocked: phase approval is a human gate. "
              "Ask the user to run /factory:approve ... themselves.")
    if re.search(r"\bgate(?:\.py)?[\"']?\s+explore\s+(reject|pre|EXP-\d+\s+reject)\b", cmd, re.I):
        block("Blocked: rejecting an exploration is the human's decision. Ask the user to run "
              "/factory:explore reject EXP-NNN <why> themselves.")
    # Spike branches hold PoC code for an exploration: reference only, never reviewed or merged.
    spike_msg = ("Blocked: spike branches (spike/EXP-NNN-*) are PoC reference code. They never get a PR "
                 "and are never merged, cherry-picked or pushed to main; push the spike branch itself and report back.")
    if re.search(r"\bgit\s+(merge|cherry-pick|pull|rebase)\b[^|;&]*\bspike/", cmd):
        block(spike_msg)
    if re.search(r"\bgit\s+push\b[^|;&]*spike/[^\s:]*:(refs/heads/)?(main|master)\b", cmd):
        block(spike_msg)
    if re.search(r"\bgh\s+pr\s+(create|merge)\b", cmd) and (
            re.search(r"\bspike/", cmd) or branch_of(cmd, event.get("cwd", "")).startswith("spike/")):
        block(spike_msg)
    # Hotfix branches ship to prod: they change only through reviewed PRs (the skill creates them
    # from the release tag with `gh api .../git/refs`, never with a push).
    if re.search(r"\bgit\s+push\b[^|;&]*(?:[\s:+]|refs/heads/)hotfix/", cmd):
        block("Blocked: hotfix/* branches change only through reviewed PRs. Push your own "
              "factory/<n>-<slug> branch and open the PR with --base hotfix/vX.Y.Z.")
    if re.search(r"\bgate(?:\.py)?[\"']?\s+(limits\s+resume|notify\s+(reply|setup)|watch\s+install)\b", cmd):
        block("Blocked: lifting a pause, answering as the user and the watcher/Telegram setup are the human's. "
              "Ask the user to do it (a pause lifts by itself at the reset).")
    if re.search(r"\.factory[/\\](limits|run-state|notify|messages|watch|decisions|health)[^\s]*\.json", cmd) and re.search(
            r">|\btee\b|\bcp\b|\bmv\b|\bsed\s+-i|\brm\b|\bpython3?\b|\bperl\b|\bjq\b", cmd):
        block("Blocked: the factory's limits, run state and Telegram files are written only by the gate.")
    if re.search(r"\bgh\s+pr\s+merge\b", cmd) or (re.search(r"\bgh\s+api\b", cmd) and (
            re.search(r"pulls/\d+/merge\b", cmd) or re.search(r"(?i)mergePullRequest|enablePullRequestAutoMerge", cmd))):
        block("Blocked: agents don't merge. `gate merge <repo> <pr>` merges by its rules in autonomous mode, or "
              "asks the user for their OK; otherwise the merge is the user's.")
    if re.search(r"\bgh\s+api\b", cmd) and re.search(r"statuses", cmd) and "merge-review" in cmd:
        block("Blocked: the factory/merge-review status is set only by `gate merge-review record`.")
    if re.search(r"\bgate(?:\.py)?[\"']?\s+autonomy\s+resume\b", cmd):
        block("Blocked: lifting a pause is the human's. Ask the user to run /factory:autonomy resume "
              "(or tap Continue on Telegram).")
    if re.search(r"\bgate(?:\.py)?[\"']?\s+autonomy\s+(set|preset)\b", cmd):
        block("Blocked: build autonomy is the human's decision. Ask the user to run "
              "/factory:autonomy themselves.")
    if ".factory/config.json" in cmd.replace("\\", "/") and re.search(
            r">|\btee\b|\bcp\b|\bmv\b|\bsed\s+-i|\bpython3?\b|\bperl\b|\bjq\b", cmd):
        block("Blocked: edit .factory/config.json with the Write/Edit tools (autonomy settings are "
              "human-only via /factory:autonomy).")
    if ".factory/snapshots" in cmd and re.search(r">|\btee\b|\bcp\b|\bmv\b|\bsed\s+-i|\btouch\b|\brm\b|\bpython3?\b|\bperl\b", cmd) \
            and not re.search(r"scripts[/\\\\]gate", cmd):
        block("Blocked: .factory/snapshots/ is managed by gate.py (read it, never write it).")
    if "timelog.jsonl" in cmd and re.search(
            r">|\btee\b|\bcp\b|\bmv\b|\bsed\s+-i|\btouch\b|\brm\b|\btruncate\b|\bpython3?\b|\bperl\b|\bdd\b|\bgit\s+(checkout|restore|reset)\b", cmd) \
            and not re.search(r"scripts[/\\\\]gate", cmd):
        block("Blocked: .factory/timelog.jsonl is written only through `gate time start|stop|human`.")
    if "state.json" in cmd and ".factory" in cmd:
        block("Blocked: do not read or modify .factory/state.json directly; "
              "use `gate.py status` or `gate.py check <phase>`.")
    if gate and state:
        writes = re.search(r">|\btee\b|\bcp\b|\bmv\b|\bsed\s+-i|\btouch\b|\brm\b|\bpython3?\b|"
                           r"\bnode\b|\bperl\b|\bdd\b|\binstall\b|\bmkdir\b", cmd)
        if writes and not re.search(r"scripts[/\\\\]gate", cmd):
            cr_path = re.compile(r"changes/(CR-\d{3,}[^/\s'\"]*)/(0\d-[a-z-]+)")
            # only the paths the command can write: naming a folder (a copy's source, a commit
            # message) isn't writing into it
            tgt = write_targets(cmd).replace("\\", "/")
            # 1) change-request folders written by the command
            for folder, sub in cr_path.findall(tgt):
                hit = gate.path_scope_phase(f"docs/factory/changes/{folder}/{sub}", state)
                if hit:
                    check_target(gate, state, hit[0], hit[1], "shell-write")
            # 2) exploration folders written by the command
            for folder, rest in re.findall(r"explorations/(EXP-\d{3,}[^/\s'\"]*)/?([^\s'\";&|>]*)", tgt):
                why = gate.exploration_write_blocker(f"docs/factory/explorations/{folder}/{rest}".rstrip("/"), state)
                if why:
                    block("Blocked by factory gate: " + why)
            # 3) main phase folders written anywhere else
            rest = cr_path.sub(" ", tgt)
            for phase in gate.DOC_PHASES:
                if re.search(rf"\b{re.escape(gate.PHASES[phase]['dir'])}\b", rest):
                    check_target(gate, state, phase, gate.MAIN, "shell-write")
        hotfix_pr = re.search(r"(?:--base|-B)[\s=]+['\"]?hotfix/v\d+\.\d+\.\d+\b", cmd)
        if re.search(r"\bgh\s+pr\s+create\b", cmd) and not hotfix_pr:
            scopes = [gate.MAIN] + [k for k, v in state.get("changes", {}).items()
                                    if v.get("status") == "open"]
            memo: dict = {}
            if not any(gate.status_of("build", s, state, memo) == "ready" for s in scopes):
                block("Blocked by factory gate: no build phase is open (main or any change request).")

sys.exit(0)
