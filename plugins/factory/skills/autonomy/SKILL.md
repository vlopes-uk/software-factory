---
name: autonomy
description: Human-only. Show or change how autonomously the build phase runs (auto QA, fix rounds, confirmations, auto-continue, usage limits, auto-merge). Planning approvals, prod releases and sensitive-path merges always stay with the human.
disable-model-invocation: true
model: haiku
arguments: action key value
argument-hint: "[show | preset <manual|assisted|autopilot|suggest|autonomous> | set <key> <value> | pause [reason] | resume]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" *)
---

# Build autonomy

The gate script has already applied the request, before you were invoked:

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" autonomy "$action" "$key" "$value"`

## Your job

1. Relay the output above in a short code block. For `pause` or `resume` (output `AUTONOMY PAUSED` / `AUTONOMY RESUMED`), relay it in one sentence and stop: `pause` stops the watcher starting runs until `resume` (a `/factory:build` the user starts by hand still runs); `resume` lifts that pause and any usage-limits pause (the limits are still checked live, so a real limit pauses again).
2. Explain the current setting in two or three plain sentences: what `/factory:build` will now do on its own, and where it will stop for the user.
3. If the user seems unsure, describe the presets in one line each (one command switches all of it):
   - **manual:** the developer opens a PR, then you run QA yourself. Nothing is chained. You start every run.
   - **assisted** (default): QA runs automatically on each PR, with 1 automatic fix round. Starting tasks still asks for "go". You start every run.
   - **autopilot:** QA runs automatically, with up to 2 fix rounds. Ready tasks start without asking, and the run continues to the next ready task (max 5 per run, 3 in parallel). You start the run.
   - **suggest** (also `autonomy-suggest`): like assisted, plus the always-on watcher suggests each ready task on Telegram (Go/Skip) and starts the run when you tap Go. Starts the watcher if it isn't running.
   - **autonomous:** like autopilot, plus the watcher starts runs by itself whenever nothing is running, the factory isn't paused and the usage limits allow it. Starts the watcher if it isn't running.

   No preset turns auto-merge on: every preset sets `auto_merge off` (and no merge review runs) until the user runs `set auto_merge shadow` (then `low` or `normal`). A preset clears earlier overrides, so after switching preset the user sets it again. If the output has a `WATCHER:` line, relay it.
   Fine-tune with `/factory:autonomy set <key> <value>`, for example `set max_fix_rounds 2`.
4. Always add: "Planning approvals, production deploys and merges of PRs that touch sensitive files always need you, whatever the setting. `auto_merge` (off / shadow / low / normal) decides the rest; `bash <plugin>/scripts/gate merge shadow-report` shows how shadow mode's calls compare with yours."

You must never change autonomy yourself. The plugin's hook blocks agents from doing so.
