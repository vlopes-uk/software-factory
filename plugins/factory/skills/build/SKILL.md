---
name: build
description: Build factory tasks: dispatch the .NET/React developer subagents and, depending on the autonomy setting, chain QA review and fix rounds. `next`, `story S-NN`, or `api#N`/`web#N`.
disable-model-invocation: true
model: sonnet
arguments: target extra
argument-hint: "next | story S-NN | <api#N | web#N | owner/repo#N> [fix | no-qa]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" *) Bash(gh issue view *) Bash(gh pr list *) Bash(gh pr view *) Bash(git -C *)
---

# Build: $ARGUMENTS

## Run lock (one run per product at a time)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" run begin`

If this says `RUN BUSY`, another run is working on this product: say so in one line and stop. Otherwise you hold the lock: release it with `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" run end "<summary>"` on **every** way out of this run, including when nothing is ready or the user picks nothing. The watcher clears a lock whose run went silent for 30 minutes.

## Story and epic sync (runs automatically)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" tasks sync --apply`

A story closes when every task that implements it is closed, which happens when you merge its PR. An epic closes when all its stories are closed. If new open work later points at a closed story or epic (for example a change-request task), it is reopened. **If the sync output above contains `SYNC APPLIED` or `SYNC FAILED` lines, the first line of your reply must report them**, for example "Closed on GitHub: story S-02 (all tasks done), epic E-01." Say nothing about the sync when it's up to date or unavailable.


## Gate status

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" status --brief`

## Task selection (computed from GitHub + the gates)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" tasks plan "$target" "$extra"`

## Build autonomy (set by the human with /factory:autonomy)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" autonomy show --brief`

## Claude usage limits (read live; thresholds set by the human)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" limits check`

If this says `LIMITS PAUSE` or `LIMITS PAUSED`, start nothing: relay the line in one sentence (it says how to lift the pause), run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" run end "paused for limits"` and stop. If `LIMITS OK` carries a note that the user paused the factory, go ahead (the user started this run) and mention the note once in the final report.

## Factory config

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" config --brief`

Task statuses in the selection above:
- **READY:** can start now
- **WAITING:** a `Depends on` task is still open
- **IN-REVIEW:** a PR is already open
- **BLOCKED:** a developer stopped with a question on the issue
- **GATED:** the build phase of its scope (main, or its change request) isn't open
- **DONE:** the issue is closed

Trust this selection; don't re-derive it by hand. If it says `TASKS UNAVAILABLE`, relay the reason and ask the user to name the task (`/factory:build api#N`).

## Keep your own context small

You run on Sonnet and only orchestrate: every turn re-reads this whole session, so what you pull in costs tokens for the rest of the run.
- Never read code, diffs or specs yourself; the agents do that. Read CI only through `gate ci wait` (step 2), never `gh pr checks` or run logs. Otherwise read only the agents' returned summaries and the gate's one-line outputs.
- When a chain ends, keep only its result row for the final report; don't repeat the agents' summaries back.
- Pass agents paths and refs, not file contents.

Follow the **autonomy settings above exactly**. They're the human's decision. You never change them, never merge a PR yourself (only `gate merge` does, by its rules), and never approve a planning phase, whatever they say. The word `no-qa` in the user's input turns off `auto_qa` for this run only.

---

## Which mode

- **`next`:** the selection shows `NEXT: <ref> …`. Present it in one or two lines (story, priority, what it does), plus the runners-up.
  - `confirm_dispatch = true`: ask "Start `<ref>`? (go / pick another)" and wait.
  - `confirm_dispatch = false`: say "Starting `<ref>`", then run its chain.
  - `NEXT: none ready`: explain why from the list and stop.
- **`story S-NN`:** show the story's task table. A `DISPATCH:` line lists the ready tasks; say which are held back and why. Start at most `max_parallel` of them at once, and queue the rest until a slot frees.
  - `confirm_dispatch = true`: ask **once** for "go" for the whole set.
  - `confirm_dispatch = false`: start straight away.
  - No `DISPATCH:` line: explain and stop.
- **`<api#N | web#N | owner/repo#N> [fix]`:** a single task. If its status is not READY:
  - IN-REVIEW: proceed only with `fix`.
  - WAITING: ask, noting that FE tasks may proceed against the MSW-mocked contract.
  - BLOCKED or GATED: stop and relay the reason.

  The user named the task, so no confirmation is needed.

## Usage limits (before starting work)

Run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" limits check --task <owner/repo>#<issue>` right before you **start a task** (its developer) and before each **fix round**. It reads the live usage and predicts the task's share from its estimate.
- `LIMITS OK`, `LIMITS OFF` or `LIMITS UNAVAILABLE`: go ahead.
- `LIMITS PAUSE` or `LIMITS PAUSED`: don't start it. Let agents that are already running finish (QA of a PR that's already open may run), then end the remaining chains as ⏸ **Paused** and write the final report. Don't run the check again in this run.
- **A usage-limit error** (an agent or tool fails with a message about the **Claude** usage limit, or when it resets): stop that stage's timer with `--result failed`, run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" limits pause "usage limit reached"`, start nothing new, and end every chain as ⏸ Paused, so no timer is left running. A GitHub API rate limit or a CI failure is not a usage-limit error.
- `limits pause` is **only** for that Claude usage-limit error. Never use it for anything else.

## When the user stops or pauses the run

If the user interrupts the run or tells you to stop, pause or hold off: stop the running stage's timer with `--result failed`, run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" autonomy pause "<the user's reason in a few words, or 'paused by you during <ref> <stage>'>"`, start nothing new, end every chain as ⏸ **Paused (by you)**, and release the lock with `… run end "paused by you"`. This pause has no end time; the watcher starts no runs until the user runs `/factory:autonomy resume` or taps Continue on Telegram. You can't lift it yourself (the hook blocks it): if the user asks you to resume, tell them to run `/factory:autonomy resume`. If the user only wants to stop this run and keep the factory going, just end the run without the pause.

## The chain (per task)

**Time tracking (always, whatever the autonomy).** Wrap every stage with the gate, using the task's issue ref (`<owner/repo>#<issue>`, never the PR number):
`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" time start <task> <dev|qa|fix>` right before you dispatch the agent, and `… time stop <task> <dev|qa|fix> --result <pr|blocked|failed|passed|changes> --tokens <N>` as soon as it returns. `<N>` is the subagent's total token count as the Agent tool's result reports it (for example `45.2k`); leave `--tokens` out only if the result shows none. The agents record their own start and stop too; duplicates are ignored, and your `--tokens` is still recorded when the agent already stopped its timer. Only you record tokens. Stop a stage even when the agent failed or was blocked, so no timer is left running.

Run this for each started task. Separate tasks' chains can run in parallel, up to `max_parallel` developers at once.

1. **Develop.** Dispatch the developer as described under *Dispatch* below. Keep the returned PR number. If the developer reports `factory:blocked` or no PR, the chain ends with **needs you**.
2. **CI (the full-suite gate; the agents run only affected tests).** Before QA spends tokens, wait for CI with the gate, which polls and classifies by script: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" ci wait <owner/repo> <pr>`, with the Bash call at its maximum timeout (10 minutes). Never poll `gh pr checks` or read CI logs yourself. Act on its first line:
   - `CI PENDING` or `CI RERUN` (a load failure was re-run once): run the same command again, up to about 40 minutes in total (5 calls). Still pending after that: end state ⚠️ Needs you, "CI pending".
   - `CI PASSED`: go on.
   - `CI FORMAT`: only format or lint failed. Run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" ci fix-format <owner/repo> <pr>` (Bash at its maximum timeout). On `FIX-FORMAT: pushed …`, wait for CI again; this is **not** a fix round. On any other `FIX-FORMAT` line, treat it like `CI REAL`, with its lines as the failures.
   - `CI REAL`: **counts as a fix round.** If fewer than `max_fix_rounds` rounds have run, dispatch the developer in **fix** mode with the indented failure lines in the prompt (`CI failure: <test>: <error>`), then this CI step again. No rounds left: end state ⚠️ Needs you.
   - `CI LOAD`: a load failure again after the automatic re-run. Not a defect of the PR: go on, and note "re-run the failed CI jobs before merging".
   - `CI NONE` or `CI UNAVAILABLE`: go on, and note "CI not checked: <reason>".
3. **QA** (only if `auto_qa` is true and `no-qa` wasn't given). First triage the PR once per task: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" tasks triage <owner/repo> <pr>`. It prints `TRIAGE: LIGHT (…)` for small PRs that touch nothing sensitive, otherwise `TRIAGE: FULL (…)`. Then dispatch the **qa-reviewer** subagent (`subagent_type: "factory:qa-reviewer"`) with the same prompt `/factory:qa review` uses: the PR `<owner/repo>#<pr>`, the clone path, the product repo path, the stack profile, and the binding contract / CR folder. Add "CI: `<the CI verdict line from step 2>`" so QA uses it instead of waiting for CI again. For a hotfix, add "Hotfix PR: base `hotfix/vX.Y.Z`". On `LIGHT`, pass `model: "haiku"` in the Agent call and add "Review depth: light (`<reason>`)" to the prompt; on `FULL` (or if triage printed anything else), use the agent's default model. Re-checks in the fix loop use the same depth. If a light review returns `ESCALATE: full review (…)`, stop its `qa` timer with `--result escalated`, then dispatch QA again at full depth without the model override.
4. **Fix loop.** While QA says **CHANGES REQUESTED** and fewer than `max_fix_rounds` fix rounds have run for this task in this run:
   - dispatch the same developer in **fix** mode (`mode: fix`, same PR); it reads the QA review on the PR
   - then the CI step (2) again on the new commits, then QA again on the same PR (a re-check)

   Count the rounds yourself (QA rounds and real CI failures together) and **never exceed `max_fix_rounds`**. If a fix round makes no progress (the same failures again), stop early.
5. **Merge** (when QA passed, or QA is off and the developer's checks passed, and the last CI verdict is `CI PASSED` or `CI LOAD`). The setting `auto_merge` is in the autonomy line above.
   - `auto_merge = off`: run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" merge <owner/repo> <pr>` (it prints `MERGE OFF` and sends the "ready to merge" alert), then the end state is ✅ Ready to merge.
   - Otherwise, first **conflicts**: `gh pr view <pr> --repo <owner/repo> --json mergeable`. Only `CONFLICTING` matters (being behind main is fine). Then run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" rebase <owner/repo> <pr>`, at most once per PR per run:
     - `REBASE: … approvals carry over`: back to the CI step (2), then this step again (no new merge review needed).
     - `REBASE: … re-run the merge review on git range-diff …`: CI step (2), then the merge review below with that range.
     - `REBASE NEEDS DEV: <files>`: dispatch the developer with `mode: rebase` (same PR, same timers as a fix, `fix` stage; not counted as a fix round), then CI (2), QA again (3, a re-check), and the merge review on the new commit. A second conflict in this run: ⚠️ Needs you.
   - **5a. Merge review.** `gate time start <task> review`, then dispatch `subagent_type: "factory:merge-reviewer"` with: the PR `<owner/repo>#<pr>`, its head sha (`gh pr view <pr> --repo <owner/repo> --json headRefOid,additions,deletions`), the product repo path, the binding contract and the task ref; add "Re-review after rebase: `git range-diff <old>...<new>`" when the rebase said so. If additions + deletions exceed 300, pass `model: "opus"` in the Agent call. Then `gate time stop <task> review --result <passed|changes> --tokens <N>` (passed = APPROVE). Never record a verdict yourself.
   - **5b.** Run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" merge <owner/repo> <pr>`. It decides by rule and sends the phone alert itself:
     - `MERGED`: end state 🔀 Merged.
     - `MERGE SHADOW: would merge | would hold …`: end state ✅ Ready to merge; put the shadow call in the report.
     - `MERGE HOLD: <reasons>`: end state ⚠️ Needs you, with those reasons (no extra alert: the gate sent it).
     - `MERGE UNAVAILABLE`: ⚠️ Needs you.
   - When several chains reach this step together, merge one PR at a time, lowest PR number first.
6. **End state.** Record exactly one of, and send its phone alert right away (each does nothing if Telegram isn't set up; keep the text to one or two lines):
   - ✅ **Ready to merge** (its alert comes from `gate merge` in step 5b): QA passed (or QA is off and the developer's checks passed) **and the last CI verdict for the PR's head is `CI PASSED` or `CI LOAD`**. Give the PR link. After `CI LOAD`, add "re-run the failed CI jobs before merging". Being behind `main` doesn't matter; only a real conflict (`gh pr view --json mergeable` = `CONFLICTING`) needs `/factory:build fix <repo>#N`, which applies the cheap-rebase rules.
   - ⚠️ **Needs you** (alert: `… notify alert needs-you --task <owner/repo>#<issue> --pr <owner/repo>#<pr> "<the open issues, at most 3 lines>"`): QA still requests changes, or CI still has a real failure, after the allowed rounds; or CI hasn't finished after ~40 minutes (say "CI pending"). Give the open issues in 3 lines max and the PR link.
   - ⛔ **Blocked:** the developer asked a question or the gate refused. Give the reason. A question (label `factory:blocked`) reaches the user's phone through the watcher, which lets them answer it there; for a gate refusal, send `… notify alert needs-you --task <owner/repo>#<issue> "<the reason>"`.
   - 🔀 **Merged:** `gate merge` merged it (squash). Give the PR link. Dependent tasks are now ready for the next chain.
   - ⏸ **Paused:** the usage limits (or the user) stopped the chain before its next agent. Say where it stopped (for example "QA not run yet" or "fix round 2 not started") and, for a limits pause, the reset time from the `LIMITS` line.
7. **Continue** (only if `auto_continue` is true). When a chain ends and fewer than `max_tasks_per_run` tasks have started in this run, run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" tasks plan next` and start its `NEXT:` task the same way, without asking. Tasks that wait on unmerged work won't show as ready, so the run stops naturally. Stop when nothing is ready or the cap is reached.

## Dispatch (developer, per task)

1. **Route by repo:** api → `factory:be-dev` (.NET); web → `factory:fe-dev` (React).
2. **Load the issue:** `gh issue view N --repo <repo> --json number,title,body,labels,state`.
   - **Hotfix?** If the body starts with `Hotfix: vX.Y.Z` (label `hotfix`), the **base branch** is `hotfix/vX.Y.Z`, and the build gate doesn't apply: skip the gate check below. The fix is for production, against the approved specs. Check that the branch exists (`git -C <clone> ls-remote --heads origin hotfix/vX.Y.Z`); if it doesn't, end as ⛔ Blocked with "run `/factory:hotfix <ref>` first".
   - **Gate check:** if the body contains `Change request: CR-NNN`, run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" check build --scope CR-NNN`; otherwise run `… check build`. On `GATE BLOCKED`, end this chain as ⛔ Blocked.
   - **Binding contract:** for an *open* CR, `docs/factory/changes/CR-NNN-*/02-architecture/openapi.yaml` (the full contract). Otherwise, including merged CRs, `docs/factory/02-architecture/openapi.yaml`.
3. **Check the local clone:** `git -C <path> status --porcelain` and `git -C <path> fetch origin`. It must exist and be clean; if not, stop and tell the user. Developers use their own worktrees, so one clean clone serves parallel tasks.
4. **Launch** with the Agent tool:

   > Task: implement `<owner/repo>#N` (mode: `<fix or empty>`; empty means new work, `fix` means address the QA review and comments on the existing PR).
   > Product repo (specs, read-only for you): `<absolute path of the current directory>`
   > Code repo clone: `<absolute path of the clone>` (GitHub: `<owner/repo>`)
   > Stack profile: `${CLAUDE_PLUGIN_ROOT}/stack/dotnet-react-azure.md`
   > Binding contract: `<absolute path chosen in step 2>`; change request: `<CR-NNN or none>`
   > Base branch (hotfix tasks only; otherwise leave this line out): `hotfix/vX.Y.Z`. Follow your Hotfixes section.
   > CI failure (fix mode after a real CI failure only; otherwise leave this line out): `<test name>: <error>`, one line per failing test
   > Follow your instructions exactly. Return at most 12 lines: the PR URL, a 2–3 line summary of the changes, one line of test results, and anything you could not do.

## Final report

Finish with one table, one row per task started in this run:

| Task | PR | Result | Rounds | Agent time (est → actual) | Next step for you |
| --- | --- | --- | --- | --- | --- |
| api#12 T-02 | #31 | ✅ Ready to merge | QA ✓ after 1 fix | 2h → 2.6h | Review & merge on GitHub |

Take the times from `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" time report all --export`, run once after the last chain ends (it also refreshes the dashboard data). Then commit the time log, and only that file, in the product repo: `git -C <product repo> add .factory/timelog.jsonl` and `git -C <product repo> commit -m "factory: time log" -- .factory/timelog.jsonl` (skip it if git says there is nothing to commit; never push). Flag any task that went more than 50% over its estimate in one line.

If the run was paused, add one line with the reason (usage limits with the reset time, or paused by you), and say that paused tasks continue with `/factory:build <ref> fix` (an open PR) or `/factory:build next`: after the reset for a limits pause, after `/factory:autonomy resume` for the user's pause (resume also lifts a limits pause early).

Then release the run lock with a one-line summary for the progress channel: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" run end "<n> task(s): <n> ready to merge, <n> need you, <n> blocked, <n> paused"`.

Then add one line: "Merging the ✅ ones is yours (🔀 ones the factory merged). After a merge, `/factory:status` closes finished stories and epics, and `/factory:build next` continues." For a hotfix task, say instead: "Merge the PR into `hotfix/vX.Y.Z` on GitHub, then run `/factory:hotfix release`."

You only orchestrate. Don't write code in this session.
