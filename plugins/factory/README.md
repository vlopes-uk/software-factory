# Software Factory: a Claude Code plugin

Role-based agents that take a product from conversation to merged PRs, with a **human gate on every phase**.
Stack: **.NET 10 (C#) API + React 19/TypeScript web, on Azure, built with GitHub Actions.** See `plugins/factory/stack/dotnet-react-azure.md`.

## Repositories

| Repo | Holds | Issues | PRs |
| --- | --- | --- | --- |
| `<product>-product` (you run Claude Code here) | `docs/factory/**`, `.factory/**` | epics, stories | — |
| `<product>-api` | .NET solution, Bicep | `be` tasks | backend |
| `<product>-web` | React app, Bicep | `fe` tasks | frontend |

Clone `api` and `web` next to the product repo; `/factory:init` grants Claude Code access to them via `.claude/settings.json` (`permissions.additionalDirectories`) (`../<product>-api`, `../<product>-web`). Names and paths live in `.factory/config.json`.
The Architect's `openapi.yaml` is the binding contract between the two code repos: the API is tested against it, and the web app generates its types from it.

| Phase | Command | Role | Output |
| --- | --- | --- | --- |
| requirements | `/factory:po <idea>` | Product Owner | `PRD.md` + epics/stories (product repo) |
| architecture | `/factory:architect` + `/factory:devops plan` | Architect + DevOps | `ARCHITECTURE.md`, ADRs, **`openapi.yaml`**, `OPERATIONS.md` |
| design | `/factory:design` | UI Designer | `UI-SPEC.md` (React components, tokens) + HTML wireframes |
| planning | `/factory:plan` | Architect | `PLAN.md` + `be` issues in api, `fe` issues in web |
| test-plan | `/factory:qa plan` | QA | `TEST-PLAN.md` (AC → xUnit / Vitest / Playwright) |
| build | `/factory:build next` / `story S-03` / `api#12` | .NET / React dev subagents | Branch + PR in that repo |
| review | `/factory:qa review api#31` | QA reviewer subagent | Review + `qa:*` label |

Gate commands (human only): `/factory:approve <phase>` / `CR-NNN <phase>` / `merge CR-NNN`, `/factory:autonomy`, `/factory:status`, `/factory:init`. New features: `/factory:change`. Ideas you're not sure are possible: `/factory:explore`. Bugs: `/factory:bug`.

## Install

```bash
claude plugin marketplace add ./software-factory
claude plugin install factory@software-factory
```
Or push this folder to GitHub, then run `/plugin marketplace add <owner>/<repo>` and `/plugin install factory@software-factory`.

Requirements: Claude Code, **Git** (on Windows: Git for Windows, which provides Git Bash), **Python 3.9+**, and the `gh` CLI authenticated (`gh auth login`).

**Windows notes**
- Install Python from python.org and tick "Add python.exe to PATH". The plugin finds `python3`, `python` or `py -3`, so the missing `python3` command on Windows is fine, and the Microsoft Store placeholder alias is skipped.
- Install Git for Windows. The plugin's gates and hooks run in Git Bash, which Claude Code uses on Windows when it is installed.
- Keep LF line endings for this repo (`.gitattributes` does this) so the bash launchers keep working.
- All documents are read and written as UTF-8, so accents and symbols are safe on Windows consoles. Where builds run, you also need the .NET 10 SDK, Node LTS, and Docker (for Testcontainers).

## Use

```text
cd ~/code/myapp-product && claude
/factory:init <owner> myapp       # config, the 3 repos, labels, CLAUDE.md files
/factory:po A booking app for independent physiotherapists
/factory:approve requirements
/factory:architect                # and /factory:design, in either order
/factory:approve architecture
/factory:design
/factory:approve design
/factory:plan
/factory:approve planning
/factory:qa plan
/factory:approve test-plan
/factory:build api#1              # T-00-api walking skeleton; in parallel: /factory:build web#1
/factory:qa review api#2
# you review and merge the PR
```

## Choosing what gets built

```text
/factory:build next          # the next ready task: story priority (must > should > could), then plan order
/factory:build story S-03    # every ready task of one story, BE and FE in parallel
/factory:build api#12        # one specific task (add "fix" to address QA feedback on its PR)
```

`gate.py tasks` reads the task issues, their `Depends on` links, open PRs and story priorities from GitHub, and the build gates from `.factory/`. It classifies every task as READY, WAITING (dependency open), IN-REVIEW (PR open), BLOCKED (developer asked a question), GATED (build phase closed for its scope) or DONE. `next` and `story` show you the selection and start only after your "go". `/factory:status` includes the same task overview.

## Token efficiency

| Measure | How |
| --- | --- |
| **Model per role** | Planning roles (PO, Architect, Designer, planning, bug triage) use your session model. `/factory:build` orchestration, the BE/FE developers and the QA reviewer run on **Sonnet** (agents at medium effort); small, low-risk PRs get a **light QA review on Haiku** (see QA depth). `/factory:status` uses Sonnet and `/factory:autonomy` uses Haiku. Change it with `model:` / `effort:` in `agents/*.md` or `skills/*/SKILL.md`. |
| **Spec pack** | `bash <plugin>/scripts/gate spec api#12` prints only what that task references: its story ACs, the contract operations plus the schemas they use, the `§N` architecture sections, ADRs, `SCR-NN` screens and `TC-NNN` test rows. The open CR's docs come first. Developers and QA read the pack, and open full docs only for items listed under MISSING. |
| **QA depth** | Before QA, `gate tasks triage <repo> <pr>` decides from the PR's files and size, with no tokens: **LIGHT** for docs/tests/styles-only PRs or small changes (≤ 60 lines, ≤ 4 files) that touch nothing sensitive (contract, migrations, auth, `Program.cs`, CI, infra, dependencies, config, mocks); **FULL** otherwise, and always for bugs, hotfixes and back-merges. A light review may answer `ESCALATE: full review`, and then runs again in full. |
| **Lean orchestration** | The orchestrator never reads code, diffs or logs itself, agents return at most 12 lines (the detail goes in the PR and the review), and skills load the short forms of the gate's output (`autonomy show --brief`, `config --brief`). |
| **Usage limits** | The factory reads your real Claude usage (5-hour and weekly windows) and never assumes a plan. One-off setup: `bash <plugin>/scripts/gate limits setup` installs a small status line script (it keeps your existing status line) and prints the line to add to `~/.claude/settings.json`. `/factory:build` runs `gate limits check` before each task and fix round: it pauses at `pause_at_5h_pct` (default 90%) of the 5-hour window, keeps `weekly_reserve_pct` (default 10%) of the week for you, and predicts each task's share from its estimate, the tokens past tasks used per agent hour, and the % per token learned from readings (re-learned if your plan changes). A stale reading pauses rather than guesses; running work finishes; a usage-limit error pauses until the reset. Both settings are autonomy keys (`/factory:autonomy set pause_at_5h_pct 90`), so only you change them. `/factory:status` shows the usage and the pause. |
| **Auto-merge** | Set by you with `/factory:autonomy set auto_merge off|shadow|low|normal` (`off` in every preset: switching presets never turns it on; with `off` the merge reviewer doesn't run either). After QA and CI pass, an independent **merge reviewer** (fresh context; it reads only the diff, the task's acceptance criteria, the story and the contract, never the developer's or QA's reasoning; Opus for diffs over 300 lines) says APPROVE or HOLD for the exact head commit and records it with `gate merge-review record`, which also sets the `factory/merge-review` commit status. Then `gate merge` decides by rule, not the AI: CI green and QA passed on that commit, approved, not conflicting, no `hold`, ≤ 400 changed lines, no sensitive path (CI/infra, auth and security, migrations, factory files, the contract, dependencies, app config, repo plumbing; extend with `merge.sensitive`), no deleted or skipped tests, main green. It merges with `--squash --match-head-commit` and comments why; `shadow` only says would merge / would hold (`gate merge shadow-report` compares that with what you did); `low` merges only docs/tests or front-end PRs up to 150 lines. Conflicts: `gate rebase` resolves the contract (main's) and `CODEMAP.md` (both sides) by rule and carries approvals over when nothing else changed; real code conflicts go to the developer in rebase mode. Agents can't run `gh pr merge` or set the review status (the hook). Optional backstop: `gate merge protect <repo>` prints the branch-protection command that makes GitHub require the status. |
| **Watcher and phone** | An always-on script (`gate watch`, no tokens) keeps the factory in control between runs: every 2 minutes it checks main's CI in the api and web repos, merged PRs, blocked tasks and the run lock, and when nothing is running, the preset lets it (`watcher`: `start` in the autonomous preset; `suggest` asks Go/Skip first), the factory isn't paused and the usage limits allow it, it starts a fresh interactive Claude Code session with `/factory:build next` (or asks Go/Skip first when `confirm_dispatch` is on). It talks to you through a Telegram **bot chat** (alerts with sound and one-tap replies: Merge/Hold, Rerun, Go/Skip, Stop today, Continue/Pause, and typed answers to a blocked developer's question) and a silent **progress channel** that logs every step (`channel_detail`: `steps` or `milestones`). Replies are obeyed only from your chat; Merge from the phone refuses PRs that touch sensitive files or delete tests, have `hold`, or land on a broken main. One `/factory:build` run per product at a time (`gate run begin|end`). Setup: see *Phone and watcher* below. |
| **Tokens per task** | `/factory:build` records each subagent's total tokens with its stage (`gate time stop … --tokens 45.2k`). `/factory:status` shows tokens per task, per agent hour and by stage (dev / QA / fix); the dashboard's Tasks table has a Tokens column. These numbers will drive the usage-limits check. |
| **Incremental QA** | Every QA review records `Reviewed commit: <sha>`. A re-check after a fix reviews only the diff since then plus the rows that were ❌/⚠️, carrying ✅ rows over. |
| **Quiet output** | Agents run `dotnet` and `npm` in quiet mode, read failures only, and run focused tests while working. `gh` calls use `--json` with only the fields needed. |
| **CI is the full-suite gate** | Developers and QA never run the full suite locally (CI runs on a self-hosted runner on the same machine, and parallel local full runs made CI time out). Their final check is the **affected tests**: api `dotnet test --filter` on the touched feature namespaces plus the guard tests; web `vitest related` on the changed files, with `--maxWorkers=3`; widened to importers when shared code changes. Nobody polls CI with tokens: `gate ci wait <repo> <pr>` waits by script (up to 9 minutes per call, called again up to ~40 minutes) and prints one verdict: PASSED, REAL (with each failing test and its error), LOAD (timeouts, timing tests, the job limit; re-run once automatically, then reported as not a blocker), FORMAT, or PENDING. `/factory:build` waits for CI **before** QA, so real failures are fixed before QA spends tokens, and passes the verdict to QA. Format/lint-only failures are fixed by `gate ci fix-format <repo> <pr>` (formatter in a throwaway worktree, commit `style: auto-format (factory)`, push), which costs no fix round. A PR is ✅ only when CI passed (or failed on load only); a real CI failure costs a fix round. |
| **Code map** | Each code repo keeps a short `CODEMAP.md` (created by the walking skeletons, updated in PRs, checked by QA), so agents go straight to the right files instead of searching. |

Tip: start a fresh Claude Code session between build runs. All state lives in the repos, so nothing is lost. Measure with `/cost` or `/usage`.

## Fewer merge conflicts (and rebases)

Parallel PRs used to collide on the same few files, and every rebase cost the developer agents tokens. The factory now designs those hotspots out:

- **Generated API types aren't committed.** `src/api/schema.d.ts` is gitignored and regenerated by `npm run gen:api` (run automatically before dev, typecheck, test and build).
- **The vendored contract changes only in a sync-contract task** (`[T-NN] sync contract`), which the planner creates when the contract changes; feature tasks depend on it and never touch `contracts/`.
- **Features self-register.** Web routes and MSW mocks live in each feature folder and are collected with `import.meta.glob`; API endpoint groups, DI modules, validators and EF configurations are found by assembly scanning. No feature edits `Program.cs`, the router or a central handlers list. `tokens.css` is off-limits to feature tasks.
- **CODEMAP.md merges itself:** one row per feature, alphabetical, with `merge=union` in the code repo's `.gitattributes`.
- **No "branch must be up to date" rule.** DevOps sets branch protection with `strict: false` (or a merge queue). Developers rebase only on a real conflict, resolve lockfiles, migrations and generated files by taking `main`'s version and regenerating, with `git rerere` on. QA never fails a PR for being behind.
- **The planner sequences hotspots:** tasks touching the same screen, feature, shared component, entity or migration get a `Depends on` so they don't run in parallel.

Existing repos: run the "adopt conflict-free layout" task once per code repo (see the release notes).

## Reporting bugs

```text
/factory:bug On dev, two patients both got a confirmation for the same 10:00 slot
```

1. **Intake:** at most 4 questions (steps, expected vs actual, environment, evidence). Say "just file it" to skip.
2. **Triage against the approved specs:**
   - **code bug:** violates an acceptance criterion, the contract, a UI state or an NFR, so it becomes a fix task
   - **spec gap:** the code does what the spec says, so it suggests `/factory:change new` (or `/factory:explore new` if it's unclear how it could work)
   - **infra:** suggests `/factory:devops diagnose`
3. **Severity** (critical / high / medium / low) and a duplicate check.
4. **Draft, then "go":** creates `[BUG-NNN]` in the api or web repo with labels `factory:task`, `bug`, `be`/`fe`, `severity:*`. It links the story and AC it violates, includes the reproduction steps, and requires a **regression test that fails before the fix**.

**Priority:** critical and high bugs come before all feature work in `/factory:build next`. Medium ranks with "should" stories, low with "could".

**Fixing:**
- The developer reproduces the bug, commits the failing test first, fixes the root cause, and explains it in the PR.
- QA checks that the test fails on the base branch and passes on the PR.
- A closed story with an open bug fix is reopened by the sync until the fix is merged.

## Production hotfixes

A normal bug fix ships with the next release from `main`, together with everything else merged since. When prod can't wait for that:

```text
/factory:hotfix On prod, two patients both got a confirmation for the same 10:00 slot
/factory:hotfix api#31                  # or an existing bug
```

1. **What runs in prod:** the version prod reports (`/health/version`, `/version.json`), for example `v1.4.0`.
2. **The bug:** the same intake and triage as `/factory:bug`. Only `critical` or `high` bugs qualify.
3. **Roll back or fix forward?** If the bug came with the last release and rolling back is safe (no migration that isn't backward compatible), it recommends re-running the previous release's `deploy-prod`, which you approve in GitHub. The fix then goes through `main` as a normal bug. Otherwise it fixes forward:
4. **The hotfix branch:** `hotfix/v1.4.1`, created from the `v1.4.0` tag. The task gets the label `hotfix` and the body line `Hotfix: v1.4.1`.
5. **`/factory:build api#31`:** the developer branches from `hotfix/v1.4.1`, writes a regression test that fails on what prod runs, and makes the smallest fix (no contract changes, packages, refactors or breaking migrations). QA checks that, as usual. Hotfix tasks rank first, and the build gate doesn't apply to them. **You merge the PR into `hotfix/v1.4.1`.**
6. **`/factory:hotfix release`:** checks that the branch holds only the fix and CI is green, then publishes `v1.4.1` from the hotfix branch (`--target hotfix/v1.4.1`). The other repo is tagged only. It ships api first, then web, and verifies each one in prod, plus the bug itself. **You approve `deploy-prod` in GitHub.** If your repos start `deploy-prod` by hand (`workflow_dispatch` with a tag), it gives you the exact inputs to start it with. If `main` has unreleased `infra/` changes and the workflow takes its Bicep from `main`, it flags them, and uses an input such as `infraFrom: tag` if the workflow has one.
7. **`/factory:hotfix backport`:** a developer cherry-picks the fix onto `main` in its own PR (`[BUG-NNN] back-merge hotfix v1.4.1`). QA checks that it's the same fix. Merging it closes the issue.

Until the back-merge lands, the task shows as `BACKPORT` in `/factory:status`, and `/factory:devops release` refuses to ship `main`, because that would bring the bug back. `/factory:hotfix status` shows every hotfix in flight.

**Existing repos:** add `'hotfix/**'` to `push.branches` in each `ci.yml`, and in the web repo, limit the `deploy` job to PRs and `main` (see `templates/ci/`), so a push to a hotfix branch never lands on dev. Then add a ruleset on `hotfix/**` with the same rules as `main`.

## Build autonomy: how much happens without you

Planning approvals, merging PRs and production deploys **always** need you. Autonomy only shapes the build phase, and only you can change it (the hook blocks agents):

```text
/factory:autonomy                      # show the current setting
/factory:autonomy preset assisted      # manual | assisted (default) | autopilot
/factory:autonomy set max_fix_rounds 2 # fine-tune one setting
```

| Preset | QA after each PR | Auto-fix rounds | Asks before starting | Continues to next ready task |
| --- | --- | --- | --- | --- |
| manual | no (run `/factory:qa review` yourself) | 0 | yes | no |
| **assisted** (default) | yes | 1 | yes | no |
| autopilot | yes | 2 | no | yes (max 5 per run, 3 in parallel) |

With auto QA on, each task runs as a chain: **developer → QA → (fix → QA) × rounds → stop**. Every run ends with a table showing ✅ ready to merge, ⚠️ needs you, or ⛔ blocked. Stored as `"autonomy"` in `.factory/config.json`. Add `no-qa` to a build command to skip QA for that run.

## Stories and epics close themselves

Every `/factory:status` and `/factory:build` first runs `gate.py tasks sync --apply`:
- a **story** closes when every task that implements it (`Implements <product>#N`) is closed. Merging a PR with `Closes #N` closes its task.
- an **epic** closes when all its stories (`Part of #N`) are closed
- if new open work later points at a closed story or epic (for example a change-request task), it is **reopened**
- each close or reopen leaves a comment saying why. Stories without tasks are left alone.

Preview without changing anything: `bash <plugin>/scripts/gate tasks sync`.

## Estimates, time spent and learning

**How long will it take?** `/factory:plan` gives every task an estimate in two units, written in the issue body and in PLAN.md (§2 per task, §3 totals per milestone and story):

```
**Estimate:** agent 2h · human 6h
```

- **agent**: hours the factory's agents spend on the task: developer + QA review + fix rounds. These are measured.
- **human**: what an experienced human developer would need, for comparison. Nobody builds the task by hand, so after each PR the QA reviewer re-estimates this from the finished work (`Human-dev estimate (after the work): 7h` in the review). The gap shows how far the plan's sense of scope was off.

**Where am I?** `/factory:build` (and the developer and QA agents themselves) record when each stage starts and stops: `gate time start|stop <task> <dev|qa|fix>`. That goes into `.factory/timelog.jsonl`, which only the gate writes (the hook blocks direct edits). `/factory:build` commits it in the product repo at the end of each run (only that file), because it is the product's estimation history. `/factory:status` then shows:
- tasks done, hours spent vs estimated, and hours still needed, both by estimate and as a **calibrated forecast**
- the biggest deviations, and which stage the extra time went to (dev, QA or fix rounds)
- open tasks already over their estimate, and tasks currently running

The build's final report also shows estimate → actual per task.

**Your manual QA checks.** The manual checks in the test plans (MAN-NN: real phones, screen readers, reading the translations) are your time, and they're tracked the same way, kept apart from agent hours. `/factory:qa plan` gives each one a "Your hours" estimate. You time them yourself:

```text
/factory:qa manual                    # your checks: to do / in progress / failed / passed, estimate, time left
/factory:qa manual start MAN-21       # timer on
/factory:qa manual done MAN-21 pass   # timer off (or: fail <what went wrong>)
/factory:qa manual log MAN-22 45m     # if you forgot the timer
/factory:qa manual estimate MAN-23 1h # add or change an estimate
```

A failed check counts its full estimate again until it passes. MAN ids repeat across change requests; write `CR-009/MAN-21` when the gate says an id is ambiguous. Checks are tracked for open change requests (and the baseline before the first CR merges), or as soon as they have an estimate or time recorded.

**Learning.** `gate time calibration` computes, per product, how actual agent time compares with the estimate (median actual/estimate) per category: `be|fe` / `feature|ops|sync|skeleton|bug` / `S|M`. Your manual checks have their own `manual` category. A category needs 3 finished items before it is used; until then the broader category applies, then `all`, then no correction. `/factory:plan` and `/factory:bug` read these factors plus recent similar tasks before estimating, so new estimates build on what really happened. Forecasts use the same factors. Re-estimates never overwrite the original line: review mode adds `**Revised estimate:** … (<date>: <reason>)`, so scope changes and estimating errors can be told apart.

**Dashboard.** `gate time export` (run automatically by `/factory:status` and `/factory:build`) writes `~/.factory/metrics/factory.db`. `dashboard/` in this repo holds a ready-made Grafana for it: `cd dashboard && docker compose up -d`, then http://localhost:3000. It shows your hours and agent hours (estimate, spent, remaining, forecast), one Tasks table with factory tasks and manual checks (including agent tokens) that you can filter by version, status and type, and a burn-down. A change request's version comes from its `Version` field (or "Version X.Y.Z" in its title). See `dashboard/README.md`.

Commands: `gate time report [all|main|CR-NNN]`, `gate time tokens <task> <stage> <N>`, `gate time manual`, `gate time calibration`, `gate time unlogged` (closed tasks with no recorded time), `gate time export`.

### Phone and watcher

One-off setup, about 10 minutes, in a terminal (not through Claude: the hook keeps these for you):

1. Install Telegram, open @BotFather, `/newbot`, and copy the token.
2. Open your new bot and send it `/start` (setup finds your chat from it).
3. Create a private channel (the progress log), add the bot as an admin, and post anything in it.
4. `bash <plugin>/scripts/gate notify setup <token>`: finds your chat and the channel, saves `~/.factory/notify.json`. Then `gate notify test`.
5. In each product repo: `bash <plugin>/scripts/gate watch add`.
6. `bash <plugin>/scripts/gate watch install`: writes `~/.factory/factory-gate.py` (always runs the newest installed plugin) and prints three lines that put a small launcher in your Windows Startup folder (no admin needed) and start it. The watcher runs in a minimised window called `factory-watch`.

For unattended runs: set `"remoteControlAtStartup": true` in `~/.claude/settings.json` so each run also shows in the Claude app, and make sure the factory's commands are in your permission allowlist, or a run will stop at a prompt (you'll get it on your phone). What the watcher does with ready tasks follows the autonomy preset: `manual`, `assisted` and `autopilot` only watch and alert (you start runs); `/factory:autonomy preset suggest` offers each ready task on Telegram (Go/Skip); `/factory:autonomy preset autonomous` starts runs by itself. Both of those also start the watcher if it isn't running. Fine-tune with `set watcher off|suggest|start`. `~/.factory/notify.json` takes `summary_hour` (default 8, the morning summary) and `launch` (a command template with `{dir}` and `{prompt}`; the Windows default opens a new console running `claude "<prompt>"`).


## DevOps (GitHub + Azure), kept lean

One command, no extra gate. `OPERATIONS.md` is approved together with the architecture.

| Command | When | What |
| --- | --- | --- |
| `/factory:devops plan [CR-NNN]` | after `/factory:architect` | `OPERATIONS.md`: environments, Azure resources and naming, Bicep modules, CI/CD, secrets, alerts, backups and rollback, monthly cost estimate |
| `/factory:devops setup` | once, before the walking skeletons | generates `ops/bootstrap-azure.sh` (RGs, app registration + OIDC federated credentials, RG-scoped role, Key Vault, budget alert) and `ops/bootstrap-github.sh` (dev/prod environments with you as prod reviewer, variables, branch protection), then walks you through them |
| `/factory:devops preview <dev\|prod>` | before infra changes ship | Bicep `what-if`: create / modify / delete per resource |
| `/factory:devops release` | to ship | the whole release to prod: readiness, one product version, api then web, each verified in prod (see below) |
| `/factory:devops diagnose [run]` | when CI/CD or Azure fails | reads failed logs (+ App Insights), classifies the failure, offers a fix PR |

Guardrails (hook-enforced):
- no `az ... delete/purge`, no Complete-mode deployments
- no direct prod deploys; prod goes only through a GitHub release plus the `prod` environment approval
- the agent never approves a pending deployment (`pending_deployments` writes are blocked); you approve in GitHub
- the agent never holds prod credentials, and secrets are never printed

### Releasing to prod

```text
/factory:devops release
```

1. **Tooling check.** Both repos must report their version: the api's `GET /health/version` and the web's `/version.json`, both stamped by CI. The web also needs a read-only `@smoke` Playwright spec. If something is missing, the agent offers a `factory/ops-release-checks` PR per repo.
2. **Readiness.** CI is green on `main`. Dev runs the `main` sha, and its smoke checks passed. There are no `factory:blocked` PRs and no open critical or high bugs. Every EF migration since the last release is marked backward compatible, or you confirm it.
3. **Plan, then your "go".**
   - **One product version** (`vX.Y.Z`) for both repos: major for BREAKING contract changes, minor for features, patch for fixes.
   - A changelog per repo.
   - A repo with no changes is **tagged only, not redeployed**.
4. **API first.**
   - The agent creates the release and posts the run link.
   - **You approve `deploy-prod` in GitHub.**
   - The agent follows the run, then verifies prod: the smoke step in the deploy job, `/health/version == vX.Y.Z`, and the error rate in App Insights before vs. after.
5. **Then web.** It starts only after the API is verified, and goes through the same steps. Its smoke step runs the `@smoke` Playwright specs against prod. They are read-only and never create data.
6. **Result.** A summary table, plus an entry in `ops/RELEASES.md`.

If any check fails, the release stops before the next repo. The agent proposes a rollback (re-running the previous release's `deploy-prod`), which you approve in GitHub again.

**Existing repos:** add `API_URL` and `WEB_URL` as variables on the `dev` and `prod` environments. Then let the first `/factory:devops release` open the release-checks PRs.

## When upstream documents change: review mode

When you re-approve a document (for example the PRD after `/factory:po revise ...`), everything downstream becomes **stale**. Don't just re-approve; run the owning role's review mode:

```text
/factory:architect review          # also: /factory:design review, /factory:plan review, /factory:qa review-plan
/factory:architect CR-001 review   # same for change requests; /factory:po CR-001 review if main moved under a CR
```

1. `gate.py review <phase>` prints the exact diff of each upstream document between the version this phase was approved against and now. Every approval stores a snapshot in `.factory/snapshots/`; older approvals fall back to git history.
2. The role produces an **impact report** with one row per upstream change: `none` / `update` / `question`, the exact section, operationId, screen or task affected, and the proposed change. The Architect also classifies contract changes as additive or **BREAKING**. Planning never reopens closed tasks; it adds follow-ups instead.
3. Nothing is edited until you say "go". Edits are targeted, and a `Revision history` line is added. If upstream was only re-approved with no content change, the review says re-approving as-is is safe.

## Not sure it's possible? Explorations

Use an exploration when you have an idea but don't know whether the app can do it, or how. You discuss it with an Explorer agent, it builds a working proof of concept, and you decide. Explorations can start at any time, even during the first cycle. They never block anything and are never blocked by anything.

```text
/factory:explore new Offline mode for patients   # creates EXP-001 and starts the discussion
#   the Explorer reads the PRD, architecture, contract and code maps, asks up to 4 questions,
#   researches options and writes FINDINGS.md: feasibility, 2-4 approaches, a recommendation,
#   and what a PoC must prove. You pick one; it records "Chosen approach:".
/factory:approve EXP-001 approach
/factory:explore EXP-001 poc                     # POC-BRIEF.md, then after your "go" the BE/FE devs
                                                 # build it in spike mode; POC-REPORT.md + a demo script
/factory:explore EXP-001 poc <feedback>          # optional iterations
/factory:approve EXP-001 poc                     # after you ran the demo locally
/factory:explore promote EXP-001                 # creates CR-NNN, pre-filled from the exploration
/factory:explore reject EXP-001 <why>            # or: keep the findings on file and stop
```

| Step | Output (in `docs/factory/explorations/EXP-NNN-<slug>/`) | Gate |
| --- | --- | --- |
| Discuss | `FINDINGS.md` | `approve EXP-NNN approach` needs a filled-in `Chosen approach:` |
| PoC | `POC-BRIEF.md`, `POC-REPORT.md`, code on `spike/EXP-NNN-<slug>` in api/web | writable only after the approach is approved; `approve EXP-NNN poc` |
| Decide | `DECISION.md` (written by the gate) | `promote` needs both approvals, both still current; `reject` is human-only |

- **Spike mode:** the developer subagents (Sonnet) build the thinnest slice that proves the brief's claims. Tests and QA are optional, and shortcuts and extra packages are allowed but listed. They push the `spike/...` branch (CI doesn't run on it) and leave a local worktree under `.factory-worktrees/<api|web>-EXP-NNN` for you to run the demo from.
- **Spike code is reference only.** The hook refuses PRs from spike branches, merging or cherry-picking them, and pushing them to `main`. After promotion, the CR's developers rebuild the feature properly, with tests and the contract.
- **Promoted CRs know their origin.** Every CR role's gate check prints the exploration. The PO drafts from the findings and asks only what's left open, and the Architect records the chosen approach as an ADR.
- **Drift:** editing `FINDINGS.md` after approval marks the approach `changed`. Re-approving it marks the PoC `stale`. Either blocks promotion until you re-approve.
- Rejected explorations stay on file with the reason, so the same idea isn't explored again blind. `/factory:status` lists every exploration.
- If you already know what you want, skip all this and use `/factory:change new`.

## New features after the cycle started: change requests

```text
/factory:change new Online payments     # creates CR-001 (docs/factory/changes/CR-001-online-payments/)
/factory:po CR-001                       # requirements delta: new + modified stories
/factory:approve CR-001 requirements
/factory:architect CR-001                # delta + full CR openapi.yaml; flags BREAKING changes
/factory:design CR-001                   # or "No UI changes"
/factory:approve CR-001 architecture
/factory:approve CR-001 design
/factory:plan CR-001                     # tasks labelled cr:CR-001
/factory:approve CR-001 planning
/factory:qa plan CR-001
/factory:approve CR-001 test-plan
/factory:build api#40                    # CR tasks build like any other
/factory:change merge CR-001             # folds the deltas into the main docs
/factory:approve merge CR-001            # human: main is re-baselined, CR closed
```

- Each CR is gated on its own phases **and** on the approved main baseline. A CR in progress never blocks main builds or other CRs.
- The CR's `openapi.yaml` is the full contract (baseline plus the change), so developers on CR tasks build against one file.
- **Merge safety:** the gate refuses `approve merge` unless main's contract is byte-identical to the CR's. It also refuses if another CR changed the main contract after this CR's architecture was approved; run `/factory:architect CR-001 rebase` and re-approve.
- To change requirements that are still in the *first* cycle, use `/factory:po revise ...` as before.

## How the gates work

- `scripts/gate.py` keeps `.factory/state.json`. An approval stores the SHA-256 of the phase's artifact folder.
- Each role skill runs `gate.py check <phase> --soft` through `!` injection before the model sees the prompt. When blocked, it prints `GATE BLOCKED` plus the reason, and the role stops.
- `hooks/protect_state.py` (PreToolUse, applies to subagents too) is the hard enforcement. It refuses:
  - writes into a phase's `docs/factory/0N-*` folder while upstream isn't approved, whether by Write/Edit or by a shell write
  - `gh pr create` while the build phase is closed (a PR into `hotfix/vX.Y.Z` is the exception)
  - pushes to `hotfix/*` branches: they change only through reviewed PRs
  - any edit to the state file
  - any model-initiated `gate.py approve`, or `gate.py explore reject`
  - writes into closed or unregistered explorations, and PoC docs before the approach is approved
  - PRs, merges, cherry-picks or pushes to `main` from `spike/EXP-*` branches
  - direct writes to `.factory/timelog.jsonl` (time records go only through `gate time`)
- If you edit an approved doc, that phase becomes `changed`. Re-approving it marks every downstream phase `stale`. Both states block the phases that depend on them.
- `/factory:approve` works only for you, because its `!` injection runs outside the tool pipeline and the skill has `disable-model-invocation: true`.
- For team use, add GitHub branch protection plus a CODEOWNERS entry on `docs/factory/` and `.factory/`, so approvals are also reviewed in PRs.

## Test

```bash
python3 plugins/factory/tests/test_gate.py
python3 plugins/factory/tests/test_timelog.py
claude plugin validate ./plugins/factory
```
