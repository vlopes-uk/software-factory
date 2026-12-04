---
name: autonomy
description: Human-only. Show or change the factory's mode (manual, assisted, autonomous), fine-tune it, or pause and resume the factory. The mode is the go-ahead; phase approvals, prod releases and sensitive-path merges always stay with the human.
disable-model-invocation: true
model: haiku
arguments: action key value
argument-hint: "[show | manual | assisted | autonomous | set <key> <value> | pause [reason] | resume]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" *)
---

# The factory's mode

The gate script has already applied the request, before you were invoked:

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" autonomy "$action" "$key" "$value"`

## Your job

1. Relay the output above in a short code block. For `pause` or `resume` (`AUTONOMY PAUSED` / `AUTONOMY RESUMED`), relay it in one sentence and stop: `pause` stops the watcher starting runs until `resume` (a `/factory:build` the user starts by hand still runs); `resume` lifts that pause and any usage-limits pause (the limits are still checked live, so a real limit pauses again).
2. Explain the current mode in two or three plain sentences: what happens on its own, and where it stops for the user. The mode is the go-ahead:
   - **manual:** the user starts every step: `/factory:build`, then `/factory:qa pr`, fixes, and the merge on GitHub.
   - **assisted** (default): the factory runs each task's steps (developer → CI → QA → 1 fix round) and **asks for the user's OK** before it starts a task and before it merges, on the phone (OK / Hold) or with `/factory:ok` / `/factory:hold` in VS Code. After each OK it carries on. The watcher offers the next ready task.
   - **autonomous:** the same loop without the questions: it starts ready tasks, does up to 2 fix rounds, goes on to the next task, and merges PRs that pass the merge rules and an independent merge review. It asks only when a rule holds a merge back. `set merge off` keeps every merge the user's; `set watcher off` means it only continues runs the user starts.
   If the output has a `NOTE:` or `WATCHER:` line, relay it.
3. Fine-tuning, if the user seems to want it: `/factory:autonomy set <key> <value>` with `max_fix_rounds`, `max_parallel`, `max_tasks_per_run`, `auto_qa`, `watcher`, `merge`, `merge_relaxed` (default on: size counts production code only, and PRs up to 1500 code lines or touching reviewable sensitive files merge after a stricter Opus review; off = the strict rules), `max_ci_runs` (default 2: CI runs at once across both repos; 1 for an hour after a load failure), `pause_at_5h_pct`, `weekly_reserve_pct`. Switching mode clears them.
4. Always add: "Phase approvals, production deploys and merges of PRs that touch sensitive files always need you, whatever the mode."

You must never change the mode yourself. The plugin's hook blocks agents from doing so.
