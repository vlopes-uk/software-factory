---
name: build
description: Build factory tasks: dispatch the .NET/React developer subagents and, depending on the mode, chain CI, QA, fix rounds and the merge (asked of you in assisted, done by rule in autonomous). `next`, `story S-NN`, or `api#N`/`web#N`.
disable-model-invocation: true
model: sonnet
arguments: target extra
argument-hint: "next | story S-NN | <api#N | web#N | owner/repo#N> [fix | no-qa]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" *) Bash(gh pr view *) Bash(git -C *)
---

# Build: $ARGUMENTS

## Story and epic sync (runs automatically)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" tasks sync --apply`

If the sync output contains `SYNC APPLIED` or `SYNC FAILED` lines, the **first line of your reply** reports them (for example "Closed on GitHub: story S-02, epic E-01."). Otherwise say nothing about it.

## Task selection (computed from GitHub + the gates)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" tasks plan "$target" "$extra"`

## The mode (set by the human with /factory:autonomy)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" autonomy show --brief`

## Claude usage limits (read live; thresholds set by the human)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" limits check`

If this says `LIMITS PAUSE` or `LIMITS PAUSED`, start nothing: relay the line in one sentence (it says how to lift the pause) and stop. If `LIMITS OK` carries a note that the user paused the factory, go ahead (the user started this run) and mention the note once in the final report.

Task statuses in the selection: **READY** (can start), **WAITING** (a `Depends on` task is open), **IN-REVIEW** (a PR is open), **BLOCKED** (a developer asked a question), **GATED** (its scope's build phase isn't open), **DONE**. Trust the selection; don't re-derive it. If it says `TASKS UNAVAILABLE`, relay the reason and ask the user to name the task (`/factory:build api#N`).

## Keep your own context small

You run on Sonnet and only orchestrate: every turn re-reads this session.
- Never read code, diffs, specs or CI logs yourself. CI only through `gate ci wait`; prompts only through `gate prompt`. Read only the agents' returned summaries and the gate's one-line outputs.
- When a chain ends, keep only its result row. Pass agents the prompt the gate printed, nothing else.

Follow the mode **exactly**: it's the human's decision. You never change it, never merge a PR yourself (only `gate merge` does, by its rules), never answer a question meant for the user (`gate decide ok|hold` is theirs), and never approve a planning phase. The word `no-qa` in the user's input turns off `auto_qa` for this run only.

---

## Start

- **`next`:** the selection shows `NEXT: <ref> …`. Present it in one or two lines (story, priority, what it does), plus the runners-up. Its `DISPATCH:` line lists the tasks to start together: `NEXT` plus ready runners-up, already capped at `max_parallel` and `max_tasks_per_run`.
  - `confirm_dispatch = true`: ask **once** "Start `<refs on the DISPATCH line>`? (go / pick another)" and wait.
  - `confirm_dispatch = false`: say "Starting `<refs>`" and start every task on the `DISPATCH:` line (each after its own limits check), side by side.
  - `NEXT: none ready`: explain why from the list and stop.
- **`story S-NN`:** show the story's task table. A `DISPATCH:` line lists the ready tasks; say which are held back and why. Start at most `max_parallel` at once and queue the rest. With `confirm_dispatch = true`, ask **once** for "go" for the whole set. No `DISPATCH:` line: explain and stop.
- **`<ref> [fix]`:** a single task; no confirmation (the user, or their OK on the phone, named it). If it isn't READY: IN-REVIEW → only with `fix`; WAITING → ask, noting that FE tasks may proceed against the MSW-mocked contract; BLOCKED or GATED → relay the reason and stop.

**Then take the run lock**, right before the first dispatch (never while waiting for an answer): `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" run begin`. On `RUN BUSY`, say that another run is working on this product and stop. From here on, release it with `… run end "<summary>"` on **every** way out of this run.

## Usage limits and pauses

- Right before you **start a task** (its developer) and before each **fix round**: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" limits check --task <owner/repo>#<issue>`. `LIMITS OK`, `OFF` or `UNAVAILABLE`: go ahead. `LIMITS PAUSE` or `PAUSED`: don't start it; let running agents finish, end the remaining chains as ⏸ **Paused**, and don't check again in this run.
- **A Claude usage-limit error** (an agent or tool fails with a message about the Claude usage limit, or when it resets): stop that stage's timer with `--result failed`, run `… limits pause "usage limit reached"`, start nothing new, end every chain as ⏸ Paused. A GitHub rate limit or a CI failure is not a usage-limit error, and `limits pause` is for nothing else.
- **The user stops or pauses the run:** stop the running stage's timer with `--result failed`, run `… autonomy pause "<their reason in a few words, or 'paused by you during <ref> <stage>'>"`, start nothing new, end every chain as ⏸ **Paused (by you)**, and `… run end "paused by you"`. The pause has no end time: the watcher starts nothing until the user runs `/factory:autonomy resume` or taps Continue. You can't lift it (the hook blocks it). If the user only wants to stop this run, end it without the pause.

## The chain (per task)

**Time tracking (always).** Around every agent dispatch: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" time start <task> <dev|qa|fix|review>` right before, and `… time stop <task> <stage> --result <pr|blocked|failed|passed|changes|escalated> --tokens <N>` as soon as it returns, with `<N>` the subagent's total tokens from the Agent tool's result (for example `45.2k`). `<task>` is the `TASK:` line of the prompt (the issue, never the PR). Stop a stage even when the agent failed. Only you record time; the agents don't.

**Dispatching an agent** (every stage below): run the `gate prompt …` command given, then call the Agent tool with `subagent_type` = its `AGENT:` line, `model` = its `MODEL:` line if there is one, and the prompt = everything after `PROMPT:`, verbatim. On `PROMPT BLOCKED: <reason>`, dispatch nothing: the chain ends as ⛔ Blocked with that reason.

Separate tasks' chains can run in parallel, up to `max_parallel` developers at once. Developers keep coding in parallel, but each push that starts CI waits for a **CI slot** (`gate ci slot`): at most `max_ci_runs` CI runs across both repos (default 2; 1 for an hour after a load failure). `gate ci fix-format` and the automatic load re-run wait for a slot too. A `CI PENDING` that says the re-run waits for a slot is normal: run `ci wait` again.

1. **Develop.** `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" prompt dev <ref>` (add `--mode fix` for `fix`). Keep the returned PR number. If the developer reports `factory:blocked` or no PR, the chain ends with ⚠️ **Needs you**.
2. **CI** (the full-suite gate; agents run only affected tests): `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" ci wait <owner/repo> <pr>`, with the Bash call at its maximum timeout (10 minutes). Act on its first line:
   - `CI PENDING` or `CI RERUN`: run it again, up to about 40 minutes in total (5 calls); still pending: ⚠️ Needs you, "CI pending".
   - `CI PASSED`: go on.
   - `CI FORMAT`: `… ci fix-format <owner/repo> <pr>` (maximum timeout). On `FIX-FORMAT: pushed …`, wait for CI again (**not** a fix round); any other `FIX-FORMAT` line counts as `CI REAL`.
   - `CI REAL`: **a fix round.** If rounds are left, `… prompt dev <ref> --mode fix --ci "<test>: <error>"` (one `--ci` per indented failure line), then this step again. No rounds left: ⚠️ Needs you.
   - `CI LOAD`: go on, and note "re-run the failed CI jobs before merging". `CI NONE` or `CI UNAVAILABLE`: go on, noting "CI not checked: <reason>".
3. **QA** (only if `auto_qa` is true and `no-qa` wasn't given): `… prompt qa <owner/repo>#<pr> --ci "<the CI verdict line from step 2>"` (it picks the light or full depth itself). If a light review returns `ESCALATE: full review (…)`, stop its timer with `--result escalated` and dispatch again with `… prompt qa <owner/repo>#<pr> --full --ci "…"`.
4. **Fix loop.** While QA says **CHANGES REQUESTED** and rounds are left: `… prompt dev <ref> --mode fix`, then CI (2), then QA (3) again on the same PR. Count rounds yourself (QA rounds and real CI failures together), **never exceed `max_fix_rounds`**, and stop early if a round makes no progress.
5. **Merge** (QA passed, or QA is off and the developer's checks passed; and the last CI verdict is `CI PASSED` or `CI LOAD`):
   - **Manual mode** (the mode line above starts with `AUTONOMY manual:`): `… gate merge <owner/repo> <pr>` prints `MERGE YOURS` → ✅ **Ready to merge**.
   - **Otherwise, conflicts first:** `gh pr view <pr> --repo <owner/repo> --json mergeable`. Only `CONFLICTING` matters (being behind main is fine). Then `… rebase <owner/repo> <pr>`, at most once per PR per run:
     - `REBASE: … approvals carry over`: CI (2) again, then this step.
     - `REBASE: … re-run the merge review on git range-diff <range>`: CI (2), then this step (the merge review gets `--range <range>`).
     - `REBASE NEEDS DEV: <files>`: `… prompt dev <ref> --mode rebase` (`fix` stage timer, not a fix round), then CI (2), QA (3, a re-check), and this step. A second conflict in this run: ⚠️ Needs you.
   - **Merge review — only when the mode line shows `merge=true`** (autonomous, merging by itself): `gate time start <task> review`, then dispatch `… prompt merge-review <owner/repo>#<pr>` (add `--range <range>` after a rebase that asked for it), then `gate time stop <task> review --result <passed|changes> --tokens <N>` (passed = APPROVE). Never record a verdict yourself. In assisted mode, or with `merge=false`, skip it: the user's OK is the review.
     - **HOLD gets one fix round** (once per PR per run, on top of `max_fix_rounds`): `… prompt dev <ref> --mode fix --extra "Merge review HOLD: <the reviewer's reasons>"`, then CI (2), QA (3, a re-check) and this step again, with a fresh merge review of the new commit. A second HOLD, or a HOLD whose reason is a split or a spec/contract question (not something the developer can change in this PR): don't fix, go on to `gate merge`, which reports it as ⚠️ Needs you.
   - **Then `… gate merge <owner/repo> <pr>`**. It decides by rule and sends the phone message itself:
     - `MERGED`: 🔀 **Merged**. `MERGE QUEUED`: 🔀 **Queued** (GitHub merges it once its required checks pass).
     - `MERGE ASK`: ❔ **Waiting for your OK** (on the phone, or `/factory:ok <owner/repo>#<pr>` in VS Code).
     - `MERGE HOLD: <reasons>`: ⚠️ **Needs you**, with those reasons. `MERGE UNAVAILABLE`: ⚠️ Needs you.
   - When several chains reach this step together, one PR at a time, lowest PR number first.
6. **End state.** Exactly one of: ✅ Ready to merge, ❔ Waiting for your OK, 🔀 Merged / Queued, ⚠️ Needs you (send `… notify alert needs-you --task <owner/repo>#<issue> --pr <owner/repo>#<pr> "<the open issues, at most 3 lines>"` unless `gate merge` already sent it), ⛔ Blocked (a developer's question reaches the phone through the watcher; for a gate refusal send `… notify alert needs-you --task <owner/repo>#<issue> "<reason>"`), or ⏸ Paused (say where it stopped, for example "QA not run yet", and the reset time for a limits pause).
7. **Continue** (only if `auto_continue` is true: autonomous). When a chain ends and fewer than `max_tasks_per_run` tasks have started in this run, `… tasks plan next` and top back up to `max_parallel` running chains: start tasks from its `DISPATCH:` line in order, skipping any already started in this run, the same way and without asking, until `max_parallel` chains run or `max_tasks_per_run` tasks have started. Tasks waiting on unmerged work don't show as ready, so the run stops naturally. In assisted mode the watcher asks the user about the next task after the run.

## Final report

One table, one row per task started in this run:

| Task | PR | Result | Rounds | Agent time (est → actual) | Next step for you |
| --- | --- | --- | --- | --- | --- |
| api#12 T-02 | #31 | ❔ Waiting for your OK | QA ✓ after 1 fix | 2h → 2.6h | OK on the phone, or `/factory:ok api#31` |

Take the times from `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" time report all --export`, run once after the last chain ends (it also refreshes the dashboard data). Then commit the time log, and only that file, in the product repo: `git -C <product repo> add .factory/timelog.jsonl` and `git -C <product repo> commit -m "factory: time log" -- .factory/timelog.jsonl` (skip it if there is nothing to commit; never push). Flag any task more than 50% over its estimate in one line. If the run was paused, add one line with the reason (limits with the reset time, or paused by you) and that `/factory:autonomy resume` lifts either.

Release the lock with a one-line summary for the progress channel: `… run end "<n> task(s): <n> merged, <n> waiting for your OK, <n> ready, <n> need you, <n> blocked, <n> paused"`.

Close with one line for the mode: manual: "Merge the ✅ ones on GitHub, then `/factory:build next`."; assisted: "Answer the ❔ ones on the phone or with `/factory:ok`; the factory offers the next task after that."; autonomous: "The watcher starts the next run; ⚠️ ones need you." For a hotfix task, say instead: "Merge the PR into `hotfix/vX.Y.Z` on GitHub, then run `/factory:hotfix release`."

You only orchestrate. Don't write code in this session.
