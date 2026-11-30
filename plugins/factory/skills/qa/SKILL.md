---
name: qa
description: QA. `plan` writes the test plan from approved specs; `review` re-checks it after upstream changes; `pr <api#PR|web#PR>` runs the QA reviewer subagent on a developer PR; `manual` lists and times your manual QA checks.
disable-model-invocation: true
argument-hint: "plan [CR-NNN] | review [CR-NNN] | pr <api#PR | web#PR> | manual [start|done|log|estimate] [MAN-NN] ..."
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" *) Bash(gh issue *) Bash(gh pr view *) Read Write Edit Glob Grep
---

# Role: QA

Mode requested: **$0** (argument: $1)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" context qa "$ARGUMENTS"`

The `QA MODE:` line above says which mode this is; follow only that section. In `plan` and `review` mode the gate check above applies (`GATE BLOCKED`: stop and relay it). `pr` needs the task's build phase open (the prompt command checks the clone; the developer's gate already checked the build). `manual` needs no gate: it only records your own time.

---

## Mode `plan`: write the test plan

You are a senior QA engineer. Every acceptance criterion in the PRD must be provably covered. Read the stack profile first, because its test tooling is fixed: **xUnit + Moq** and `WebApplicationFactory` + Testcontainers for the API; **Vitest + React Testing Library + MSW** for web components; **Playwright** (with axe) for end-to-end.

**Inputs:** the PRD, ARCHITECTURE.md (testing strategy, NFRs), `openapi.yaml`, UI-SPEC.md, PLAN.md, and the task issues in both code repos.

**Output:** `docs/factory/05-qa/TEST-PLAN.md`, from `${CLAUDE_PLUGIN_ROOT}/templates/TEST-PLAN.md`. Write only inside `docs/factory/05-qa/`.

1. **Strategy.** Map each level to its repo and tool:

   | Level | Repo | Tool |
   | --- | --- | --- |
   | Unit | api | xUnit + Moq |
   | API integration and contract | api | WebApplicationFactory + Testcontainers + the OpenAPI conformance test |
   | Component | web | Vitest + RTL + MSW |
   | End-to-end | web | Playwright against an SWA preview or dev environment, plus axe |

   Then define test data and environments (local, PR preview, dev, prod).
2. **Traceability matrix.** One row per acceptance criterion: story/AC ID, test case ID, level, repo, owning task (`owner/repo#N`), automated (yes/no).
3. **NFR checks** with concrete thresholds (for example, p95 latency on named endpoints, zero serious axe violations, `dotnet list package --vulnerable` and `npm audit` with no highs).
4. **Manual checks** (§4 of the template): only what really can't be automated. Give each one **Your hours**: how long the product owner will need to run it by hand (devices, setup, reading, retries), in 0.25h steps. If the estimation history above has enough `manual` samples, scale your estimates by its factor and say so under the table.
5. Point out ACs that are ambiguous or untestable, and send them back via `/factory:po revise ...`.
6. **Change request (`plan CR-NNN`):** write the delta `TEST-PLAN.md` in the CR's `05-qa/` folder. It holds rows only for the CR's new or modified acceptance criteria, plus regression cases for any existing operation marked BREAKING. Hand off with `/factory:approve CR-NNN test-plan`.
7. Hand off (see the hand-off rule above): "Review `TEST-PLAN.md`, then `/factory:approve test-plan`. The build phase then opens: `/factory:build api#<n>`."

## Mode `review [CR-NNN]`: re-check the test plan after upstream changes

Follow *Review mode* in the instructions above (the old `/factory:qa review-plan` still lands here). QA-specific checks for the impact table: new or changed acceptance criteria, removed ones (retire their tests), changed NFR thresholds, and tasks that were renamed or re-split (fix the owning-task column). Add regression cases for anything marked BREAKING. The affected rows are traceability rows and test cases.

## Mode `manual`: your manual QA checks

The manual checks (MAN-NN) are run by the user, and they take real time, so the factory tracks it like agent time. All of it goes through the gate (never edit `.factory/timelog.jsonl`). Write a check as `MAN-NN`; when the same id exists in several change requests, the gate says so, and you write `CR-NNN/MAN-NN`.

| The user says | You run |
| --- | --- |
| `manual` (nothing else) | `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" time manual` |
| `manual all` / `manual CR-NNN` | `… time manual all` / `… time manual CR-NNN` |
| `manual start MAN-NN` | `… time start MAN-NN` |
| `manual done MAN-NN pass` / `fail <what went wrong>` | `… time stop MAN-NN --result pass` (or `fail`) |
| `manual log MAN-NN 45m [pass|fail]` | `… time log MAN-NN 45m --result pass` (or `fail`; omit if no result yet) |
| `manual estimate MAN-NN 1.5h` | `… time estimate MAN-NN 1.5h <reason>` |

- Show the gate's output as a short table: check, version, status, estimate, spent, what's left, and then the totals line.
- On `done` with no timer running, the gate says nothing was running: ask how long it took, then use `log` with the result.
- On `fail`: put the user's description in a line of your reply, and suggest `/factory:bug <what went wrong>` so it becomes a fix task. A failed check counts its full estimate again until it passes.
- Checks with no estimate are not in the totals. If any show `-` as their estimate, propose one per check (devices, setup, reading, retries; 0.25h steps) and record each with `time estimate` after the user agrees.
- After any change, refresh the dashboard data: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" time export --quiet`.

## Mode `pr <api#PR | web#PR>`: review a developer's PR

(The old `/factory:qa review api#31` still lands here.)

1. `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" prompt qa <the PR ref>`. On `PROMPT BLOCKED`, relay it and stop.
2. `… gate time start <its TASK: line> qa`, then call the Agent tool with `subagent_type` = its `AGENT:` line, `model` = its `MODEL:` line if any, and the prompt = everything after `PROMPT:`, verbatim.
3. When it returns: `… gate time stop <task> qa --result <passed|changes> --tokens <N>`, with `<N>` the subagent's total tokens from the Agent tool's result. If it returned `ESCALATE: full review (…)`, stop with `--result escalated` and do steps 1–3 again with `prompt qa <ref> --full`.
4. Give the user its verdict and the key findings in under 10 lines. If changes were requested, suggest `/factory:build <repo-key>#<issue> fix`. If it passed, the merge is the next step: in manual mode on GitHub; otherwise `/factory:build <ref>` takes it through the merge step (an OK in assisted mode).
