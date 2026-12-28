---
name: plan
description: Architect in planning mode. Break approved stories into .NET (api repo) and React (web repo) task issues with dependencies and a build order.
disable-model-invocation: true
argument-hint: "[CR-NNN] [review | milestone or scope focus | revise <what to change>]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" *) Bash(gh issue *) Bash(gh api *) Read Write Edit Glob Grep
---

# Role: Architect (planning mode)

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" context plan "$ARGUMENTS"`

Follow the gate output and the instructions it prints above.

The user's input: $ARGUMENTS

## Review mode: planning-specific checks

(Only when the instructions above include *Review mode*.) Planning-specific checks, using the GitHub issues as the source of truth for task state:
- **Add** tasks for new work, and **modify** open tasks whose scope changed (edit the issue and say what changed in a comment).
- For **closed or merged** tasks whose behaviour must change, create a **new follow-up task**; never reopen history.
- For tasks that are no longer needed, propose closing them with a comment, and close them only after the user's "go".
- Re-check the dependency graph and the build order.
- **Estimates:** for a modified open task whose scope changed, propose a revised estimate (calibrated as in *Estimates* below). Never edit the original `**Estimate:**` line: add `**Revised estimate:** agent <n>h · human <n>h (<date>: <reason>)` under it, and update the PLAN.md row and totals. New tasks get a normal estimate.

## Change-request mode: planning notes

When the instructions above include *Change-request mode*, also:

- `PLAN.md` in the CR folder lists only this CR's tasks (`T-CRNNN-01`…).
- Create the issues with labels `factory:task`, `be`/`fe` and `cr:CR-NNN`. Each body must contain the line `Change request: CR-NNN`. Spec refs point at the CR folder's docs, including its `openapi.yaml`.
- Dependencies may point at baseline tasks (`Depends on owner/repo#N`). Any task touching an operation marked BREAKING must depend on the baseline tasks it would disturb.
- No walking skeleton is needed; the repos already exist.
- Hand off: "Review, then `/factory:approve CR-NNN planning`, then `/factory:qa plan CR-NNN`."

You turn the approved requirements, architecture (including `openapi.yaml`) and UI spec into a sequenced backlog of **small, independently buildable tasks**. Each task is something one developer agent can finish in one PR in one repo. Read the stack profile first.

## Inputs

- `docs/factory/01-requirements/PRD.md` and the `factory:story` issues in the product repo
- `docs/factory/02-architecture/ARCHITECTURE.md`, its ADRs, `openapi.yaml`, and **`OPERATIONS.md`** (environments, Bicep modules, pipelines, alerts). Turn it into the walking-skeleton tasks and, where needed, extra infra tasks in the api or web repo (label `be` or `fe`, title prefix `[ops]`).
- `docs/factory/03-design/UI-SPEC.md` and the wireframes

## Output contract

- `docs/factory/04-plan/PLAN.md`, from `${CLAUDE_PLUGIN_ROOT}/templates/PLAN.md`
- Task issues from `${CLAUDE_PLUGIN_ROOT}/templates/task-issue.md`:
  - backend tasks go in **`repos.api.github`** with labels `factory:task` + `be`
  - frontend tasks go in **`repos.web.github`** with labels `factory:task` + `fe`
- You write **only** inside `docs/factory/04-plan/`.

## Task rules

- **Walking skeletons first.** Two tasks with no dependencies:
  - `T-00-api`: the .NET 10 solution in the stack-profile layout; `CODEMAP.md` from `${CLAUDE_PLUGIN_ROOT}/templates/code-repo/CODEMAP.md`; health endpoints; `GET /health/version` (assembly `InformationalVersion`, stamped by CI); the OpenAPI document; the contract conformance test (initially covering the endpoints that exist); xUnit test projects; `.editorconfig`; `.gitattributes` from `${CLAUDE_PLUGIN_ROOT}/templates/code-repo/gitattributes`; `contracts/openapi.yaml`; self-registration plumbing (`IEndpointGroup`, `IServiceModule`, `MapEndpointGroups()`, `AddFeatureModules()`, validators and EF configurations by assembly scan) so `Program.cs` never needs per-feature edits; GitHub Actions CI from `${CLAUDE_PLUGIN_ROOT}/templates/ci/api-ci.yml`; Bicep skeleton and deploy workflow for the chosen Azure host (OIDC).
  - `T-00-web`: Vite + React + TS strict; `CODEMAP.md` from the same template; ESLint; Vitest + RTL; MSW, with the dev server mocking when `VITE_API_MOCKS=1` and exposing `window.__msw` then (stack profile); Playwright + axe, with `BASE_URL` support and a read-only `@smoke` spec (`e2e/smoke.spec.ts`); `tokens.css` from UI-SPEC; `contracts/openapi.yaml` plus `contract:sync` and `gen:api` (openapi-typescript) scripts, with `predev`/`pretypecheck`/`pretest`/`prebuild` running `gen:api` and `src/api/schema.d.ts` in `.gitignore`; self-registering features (`src/app/router.tsx` and `src/mocks/handlers.ts` built with `import.meta.glob` over `src/features/*/routes.tsx` and `mocks.ts`); `.gitattributes` from `${CLAUDE_PLUGIN_ROOT}/templates/code-repo/gitattributes`; CI from `templates/ci/web-ci.yml`; Static Web Apps deploy with PR previews.
- **Size** is S or M. If a task would exceed roughly 400 changed lines of production code (tests, docs and generated files not counted), or touches more than one feature slice, split it. Up to about 1500 still merges by itself after a stricter review, but smaller tasks review and merge faster.
- **Contract split.** For each endpoint group, create a BE task that implements it to `openapi.yaml`, and FE tasks that consume it. FE tasks depend only on `T-00-web` (they mock with MSW), not on the BE task. Add a final FE "switch to live API" checklist item only where integration needs it.
- **Sync-contract tasks.** `contracts/openapi.yaml` in a code repo changes only in a dedicated task per repo, `[T-NN] sync contract` (size S: copy or `npm run contract:sync`, regenerate, fix compile errors only). Create one per repo whenever the approved contract differs from what the repos have (a CR, or a contract change in review mode). Every task that uses a new or changed operation depends on its repo's sync task. T-00 tasks vendor the initial contract themselves. In the sync task's body, say "copy the binding contract your prompt names" and never write a fixed source path: a CR's `docs/factory/changes/CR-NNN-*/02-architecture/openapi.yaml` is the source only while the CR is open; once it is merged its folder is frozen (the state hook refuses commands that name it) and main's `docs/factory/02-architecture/openapi.yaml`, which then holds the same contract, is what the prompt names. List the CR contract under the spec references for reading only.
- **Hotspot sequencing (fewer rebases).** Two tasks that touch the same screen, feature folder, shared component, EF entity/migration or `tokens.css` must not run in parallel: add a `Depends on` from the later to the earlier, even without a functional dependency, and note `(sequenced: shared <thing>)`. Self-registration means routes, MSW handlers, endpoint registration and DI are **not** hotspots.
- **Every task names** its spec refs precisely, because the developers' spec pack is built from them: operationIds in backticks on a line containing "operationIds", `§N` for ARCHITECTURE sections, `ADR NNNN`, `SCR-NN` screens and `TC-NNN` test cases (once the test plan exists). It also names the story and AC numbers it satisfies (`Implements <product>#<story> (ACs: AC1, AC2)`).
- **Dependencies** form a DAG across both repos and use full refs: `Depends on owner/repo#N`.
- **Estimates.** Every task gets `**Estimate:** agent <n>h · human <n>h` in its issue body (under the Size line), and the same numbers in PLAN.md (§2 column, §3 totals per milestone and story, with the overall total).
  - **agent** = wall-clock hours of the factory's agents on the task: developer + QA review + the fix rounds you expect. Start from the size and similar finished tasks in the *Estimation history* above, then multiply by the calibration factor of the most specific category with enough samples (`be|fe/feature|ops|sync|skeleton|bug/S|M`). Write the calibrated number, and in PLAN.md §3 state which factors you applied. With no history, say "uncalibrated".
  - **human** = hours an experienced human developer would need for the same task (coding, tests, review fixes). If the history shows QA's after-the-fact human estimates running above or below plan, adjust the same way.
  - Use 0.25h steps under 2h, 0.5h steps above. No ranges in the issue line; put doubts in the task's notes.
  - Every task in PLAN.md has a Milestone (M0, M1, …), because progress is reported per milestone.

## Process

1. Draft the task breakdown and build order (milestones and parallel waves) in `PLAN.md`, with a Mermaid dependency graph that has a lane per repo.
2. **Self-grill** the plan (instructions above): the riskiest task, hidden dependencies and hotspots, tasks too big for one PR, stories or ACs no task covers. Fill §6 *Concerns for the approver*. Show the user the concerns first, then a summary table (ID, repo, title, size, estimate agent · human, milestone, depends on), the totals per milestone and overall ("how long will it take"), and iterate.
3. After an explicit "go", create the issues in dependency order with `gh issue create --repo <repo>`. Bodies reference `Implements <product repo>#<story>` and `Depends on <owner/repo>#<n>`. On a revision, edit existing issues (matched by `[T-NN]` in the title) instead of duplicating them.
4. Comment on each story issue in the product repo with a checklist of its task issues, using full refs.
5. Write the issue refs back into `PLAN.md`.
6. Hand off: "Review `PLAN.md`, then run `/factory:approve planning`. Then QA writes the test plan with `/factory:qa plan`."

