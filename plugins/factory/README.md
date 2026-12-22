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
| review | `/factory:qa pr api#31` (or automatic) | QA reviewer subagent | Review + `qa:*` label |

**Yours (human only):** `/factory:approve <phase>` / `CR-NNN <phase>` / `merge CR-NNN` / `EXP-NNN <approach|poc>`, `/factory:ok` and `/factory:hold` (answer the factory's questions), `/factory:autonomy` (the mode, pause, resume), `/factory:status`, `/factory:init` (the product) and `/factory:setup` (this machine). New features: `/factory:change`. Ideas you're not sure are possible: `/factory:explore`. Bugs: `/factory:bug`. Urgent prod fixes: `/factory:hotfix`.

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
# assisted (the default): dev → CI → QA → fix, then it asks your OK to merge (phone or /factory:ok)
# manual: /factory:qa pr api#2, then you merge on GitHub
```

## Interviews and concerns for the approver

- **Grilling.** The PO, the Architect, the UI Designer and the Explorer interview you **one question at a time**, each with a recommended answer you can take with "ok". They ask the decisions others depend on first, read the docs and code instead of asking, show a numbered decision log every few answers, and stop when every decision is made (or when you say "draft it"). A change request is grilled only about that feature; one promoted from an exploration only about what its findings and PoC leave open. Review mode doesn't interview.
- **Self-grill.** Before you see a draft, every role questions it itself: contradictions, untestable criteria, missing error/empty/permission states, unstated assumptions, what could break, rejected options. It fixes what it can.
- **Concerns for the approver.** What needs your decision goes in the document's last section (at most 5, each with a suggested decision). The hand-off shows them first, the phone alert lists them (`gate concerns <phase> [--scope CR-NNN] --alert`, or `gate concerns EXP-NNN --alert`), and `/factory:approve` prints them again and records how many were open. They never block an approval.

## Choosing what gets built

```text
/factory:build next          # the next ready task: story priority (must > should > could), then plan order
/factory:build story S-03    # every ready task of one story, BE and FE in parallel
/factory:build api#12        # one specific task (add "fix" to address QA feedback on its PR)
```

`gate.py tasks` reads the task issues, their `Depends on` links, open PRs and story priorities from GitHub, and the build gates from `.factory/`. It classifies every task as READY, WAITING (dependency open), IN-REVIEW (PR open), BLOCKED (developer asked a question), GATED (build phase closed for its scope) or DONE. Typed in a session, `next` and `story` show you the selection and start after your "go" (manual and assisted); autonomous starts straight away. In assisted mode the watcher also offers ready tasks on your phone (OK / Hold). `/factory:status` includes the same task overview.

## MCP: a browser for the visual check, and current docs

The plugin brings three MCP servers (`.mcp.json`). GitHub stays on `gh` and the gate's scripts, which cost no tokens.

| Server | For | Who uses it |
| --- | --- | --- |
| `playwright` (Playwright MCP, headless, pinned) | the **visual check**: screenshots of the screens a web task changed, compared with the wireframes | the FE developer, and QA on full reviews |
| `mslearn` (Microsoft Learn) | current .NET 10, ASP.NET Core, EF Core, Azure and Bicep docs | BE developer, Architect, Explorer, only when unsure |
| `context7` | current docs for React 19, Vite, TanStack Query, MSW, Vitest, xUnit and other libraries | developers, Architect, Explorer, only when unsure |

- **Visual check.** When a web task names `SCR-NN` screens, `gate prompt dev` adds the screens, their wireframes, a screenshot folder and a port. The developer starts the app with mocks (`gate screens serve`), screenshots each UI-SPEC state at 390 and 1280 px, compares them with the wireframes (layout, components, states and copy, not pixels), fixes what differs, for at most 3 rounds, and adds a *Visual check* table to the PR. QA takes its own screenshots on full reviews; a missing region, component or state, overflow or horizontal scrolling is ❌. Screenshots stay on the machine in `<product repo>/.factory-screens/`, never committed.
- **States need `window.__msw`.** The dev build exposes the MSW worker when `VITE_API_MOCKS=1` (stack profile), so agents can show the empty, loading and error states. **Existing web repos:** add it once (a small task in `src/mocks/browser.ts`); until then the check covers the default state only and says so.
- **Locked down by the hook.** In a factory product repo, the browser may open only `localhost`/`127.0.0.1` and files in the product repo, and save files only under `.factory-screens/`. Any MCP server other than these three is refused, so no MCP tool can get around a rule (a GitHub server's merge tool, for example). You can allow more by name in `.factory/config.json`: `"mcp": {"allow": ["<server>"]}`; agents can't change that key.
- **Setup.** Node LTS (for `npx`) and Chrome for the browser. For unattended runs, allow the three servers in the product repo's `.claude/settings.json` (`/factory:init` step 3); `/factory:setup check` says what's missing. Context7 works without a key, with rate limits.

## Lessons: mistakes QA finds twice go into CLAUDE.md

- QA ends each required change with `lesson: <key>` when a rule in the code repo's `CLAUDE.md` would have prevented it (or `lesson: none` for a one-off), reusing the repo's known keys, which its prompt lists. It records each with `gate lessons record <repo> <pr> <key> "<the rule>"`.
- When the same key turns up in a **second PR** in that repo, the watcher opens a `lessons:` PR (by script, no tokens) that adds one line per lesson under `## Things agents get wrong` in that repo's `CLAUDE.md`. More lessons while it's open go into the same PR. In manual mode it only tells you, once a day; `gate lessons pr` opens it on demand.
- `CLAUDE.md` is always yours to merge. Closing the PR declines its lessons: those keys aren't proposed again. Past 15 lessons, the PR suggests pruning.
- `gate lessons list` shows every key, its PRs and its status. The records (`.factory/lessons.jsonl`, `lessons-state.json`) are written only through the gate.

## Factory health

`gate health` (and a section of `/factory:status`, and a *Factory health* table in the Grafana dashboard) answers "is the factory getting better?", by script with no tokens:

| Number | From |
| --- | --- |
| Lead time per phase (first committed draft → approval, median) | git history and the approvals |
| Requirement changes after planning was approved | git history of the PRD / REQUIREMENTS |
| First-pass CI (share of PRs whose first verdict passed) | `gate ci wait` verdicts |
| Fix rounds per finished task, and tasks with none | the timelog |
| QA escalations (light reviews escalated to full) | `gate prompt qa` |
| Merge-review HOLDs | the merge-review records |
| Repeated lessons, and whether they're due, proposed, merged or declined | `gate lessons` |
| Visual check: tokens per screen task vs other web tasks | the visual-check prompts and the timelog |

Event-based numbers cover the last 60 days, and one with fewer than 3 samples says "not enough data yet" instead of guessing. The few events nothing else kept (CI verdicts, QA prompts, escalations, visual checks) go to `~/.factory/health-<product>.jsonl`, written only by the gate; they start counting from this version.

## Token efficiency

| Measure | How |
| --- | --- |
| **Model per role** | Planning roles (PO, Architect, Designer, planning, bug triage) use your session model. `/factory:build` orchestration, the BE/FE developers and the QA reviewer run on **Sonnet** (agents at medium effort); small, low-risk PRs get a **light QA review on Haiku** (see QA depth). `/factory:status` uses Sonnet and `/factory:autonomy` uses Haiku. Change it with `model:` / `effort:` in `agents/*.md` or `skills/*/SKILL.md`. |
| **Spec pack** | `bash <plugin>/scripts/gate spec api#12` prints only what that task references: its story ACs, the contract operations plus the schemas they use, the `§N` architecture sections, ADRs, `SCR-NN` screens and `TC-NNN` test rows. The open CR's docs come first. Developers and QA read the pack, and open full docs only for items listed under MISSING. |
| **QA depth** | Before QA, `gate tasks triage <repo> <pr>` decides from the PR's files and size, with no tokens: **LIGHT** for docs/tests/styles-only PRs or small changes (≤ 60 lines, ≤ 4 files) that touch nothing sensitive (contract, migrations, auth, `Program.cs`, CI, infra, dependencies, config, mocks); **FULL** otherwise, and always for bugs, hotfixes and back-merges. A light review may answer `ESCALATE: full review`, and then runs again in full. |
| **Lean orchestration** | The orchestrator never reads code, diffs or logs itself, agents return at most 12 lines (the detail goes in the PR and the review), and skills load the short forms of the gate's output (`autonomy show --brief`, `config --brief`). |
| **Usage limits** | The factory reads your real Claude usage (5-hour and weekly windows) and never assumes a plan. One-off setup: `/factory:setup limits` installs a small status line script (it keeps your existing status line) and prints the line to add to `~/.claude/settings.json`. `/factory:build` runs `gate limits check` before each task and fix round: it pauses at `pause_at_5h_pct` (default 90%) of the 5-hour window, keeps `weekly_reserve_pct` (default 10%) of the week for you, and predicts each task's share from its estimate, the tokens past tasks used per agent hour, and the % per token learned from readings (re-learned if your plan changes). Only a Claude Code session refreshes the reading, so an **old reading never blocks work by itself**: its last known values decide (a window whose reset has passed counts as 0%). Running work finishes; a real usage-limit error pauses until the reset. A task predicted to need more than a whole window (it could never pass the check) starts while the window is fresh, under 20% used, with a note; the real limit still stops it. A pause *you* ask for is separate (`/factory:autonomy pause`, no end time); `/factory:autonomy resume` or Continue on the phone lifts either. Both thresholds are settings only you change (`/factory:autonomy set pause_at_5h_pct 90`). `/factory:status` shows the usage and any pause. |
| **Merging** | The mode decides who gives the OK (see *Modes* below). Every merge passes the same rules, checked by script, never by the AI: open, not a draft, base main; CI green and QA passed on the head commit; not conflicting; no `hold`; no deleted or skipped tests; main green; and size and sensitive paths in two tiers (`merge_relaxed`, on by default). **Size** counts production code only (tests, docs, translations, lockfiles and generated files don't count): up to `merge.max_lines` (400) merges as usual, up to `merge.review_max_lines` (1500) after the stricter merge review, more is yours. **Always yours:** CI/infra, auth and security, CORS, the contract, factory and agent files, CODEOWNERS, `.env`, production app settings, and migrations that drop, rename, alter, run SQL or edit an existing migration (extend with `merge.sensitive`). **Stricter review** (Opus, an extra checklist in the merge reviewer) instead of you: `Program.cs`, `Middleware/`, `Validation/`, dependencies and lockfiles, other app settings, `vite.config`, `.gitignore`/`.gitattributes`, new migrations the diff proves only add, and tests of an always-yours area (for example `tests/**/Auth/`). These always get a full QA review. `/factory:autonomy set merge_relaxed off` restores the strict rules (≤ 400 changed lines, every sensitive path yours). **Assisted:** the factory asks your OK (phone OK/Hold or `/factory:ok`), bound to that exact commit: if the PR changes, it asks again. **Autonomous:** an independent **merge reviewer** (fresh context; it reads only the diff, the task's acceptance criteria, the story and the contract, never the developer's or QA's reasoning; Opus for diffs over 300 lines) must also say APPROVE for that commit, recorded with `gate merge-review record` (only while its timer runs), which sets the `factory/merge-review` commit status. Merges are `--squash --match-head-commit` with a PR comment saying why; if GitHub only queues the merge, it says so. The always-yours paths come to you, on GitHub. A merge-review **HOLD gets one fix round**: the developer gets the reviewer's reasons, then CI, QA and a fresh merge review run again; a second HOLD comes to you. Conflicts: `gate rebase` resolves the contract (main's) and `CODEMAP.md` (both sides) by rule and carries approvals over when nothing else changed; real code conflicts go to the developer in rebase mode. Agents can't merge (`gh pr merge`, or the merge API) or set the review status (the hook). Optional backstop: `gate merge protect <repo>` prints the branch-protection command that makes GitHub require the status. |
| **CI slots** | (Details and the steps for existing product repos: `docs/ci-time-and-load.md`.) The self-hosted runner VM is shared by both repos, and too many runs at once made tests fail on load. Every push that starts CI (a developer's PR or fix, `gate ci fix-format`, the automatic load re-run) first takes a **CI slot** with `gate ci slot`, by script with no tokens: at most `max_ci_runs` runs queued or running across the api and web repos (default 2, a setting only you change). For an hour after a load failure the limit drops to 1 (`ci.load_cooldown_min`). Each slot is reserved for up to 3 minutes, until its CI run shows on GitHub, so parallel developers don't all push at once. If GitHub can't be asked, it pushes anyway. Out-of-date runs never hold a slot: the workflows cancel a PR's run on a newer push or its merge (deploys are never cut off), every job has a timeout, and `gate ci sweep` (run by the watcher, and by `ci slot` when full) cancels any that slip through. Developers keep coding in parallel; only the push waits. |
| **Watcher and phone** | An always-on script (`gate watch`, no tokens) keeps the factory in control between runs: every 2 minutes it checks main's CI in the api and web repos, merged PRs, blocked tasks and the run lock. When nothing is running, the factory isn't paused and the usage limits allow it, it follows the mode: **assisted** asks your OK for the next ready task, **autonomous** starts a fresh Claude Code session with `/factory:build next`, **manual** only watches. A launch that never becomes a run is counted: an alert after 2, and it stops after 3. Main's health comes from the CI workflow only, and a red run that is re-run green clears "main is broken" by itself. The watcher writes a heartbeat every cycle; a `/factory:build` run that starts while it is more than 10 minutes old tells you and restarts the watcher (ending a hung one first). Each check's output goes to a file, not a pipe, so a process the check started can't freeze the loop. It talks to you through a Telegram **bot chat** (alerts with sound and one-tap replies: OK/Hold, Rerun, Stop today, Continue/Pause, and typed answers to a blocked developer's question) and a silent **progress channel** that logs every step (`channel_detail`: `steps` or `milestones`). Replies are obeyed only from your chat. One `/factory:build` run per product at a time (`gate run begin|end`), taken only after the go-ahead. Setup: `/factory:setup` (see *Phone and watcher* below). |
| **Agents load only what they need** | Each role skill makes one injection, `gate context <role>`: the gate check, the short config and only the shared instructions that apply to that run (review mode, change-request mode), written once in `templates/instructions/`. Subagent prompts come from `gate prompt dev|qa|merge-review <ref>`, which works out the agent, clone, binding contract, hotfix base, CR, CI line and QA depth in code. The developer agents keep only the normal workflow; the rare modes (bug, hotfix, backport, rebase, spike) are in `agents/modes/` and are read only when the prompt names them. The test commands live once, in the stack profile's *Verify* section. |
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
- **The failing test is locked** as soon as it's committed (`gate bug lock`): the hook refuses edits to it on the fix branch, and `gate merge` refuses a PR whose copy differs (compared by content, so rebases are fine). If the test itself is wrong, the developer stops and asks you; only you unlock it (`gate bug unlock <task>`). QA checks the lock with `gate bug check`.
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

## Modes: who gives the go-ahead

![The three modes](docs/modes.svg)

The mode **is** the go-ahead. The factory runs the same loop in assisted and autonomous mode; the only difference is who says OK. Phase approvals, production deploys, merges of sensitive paths and lifting a pause are **always** yours, in every mode. Only you change the mode (the hook blocks agents):

```text
/factory:autonomy                      # show the current mode
/factory:autonomy assisted             # manual | assisted (default) | autonomous
/factory:autonomy set max_fix_rounds 2 # fine-tune one setting (switching mode clears them)
/factory:autonomy pause [reason]       # no new runs until resume; /factory:autonomy resume
```

| | manual | **assisted** (default) | autonomous |
| --- | --- | --- | --- |
| Start a ready task | you run `/factory:build …` | asks your OK | starts it |
| QA and fix rounds | you run `/factory:qa pr …` | automatic, 1 round | automatic, 2 rounds |
| Merge a ready PR | you, on GitHub | asks your OK | merges it if the merge review and the rules pass; otherwise asks you |
| The next task | you | asks your OK | starts it (max 5 per run, 3 in parallel) |
| The watcher | watches and alerts | offers ready tasks | starts runs |

**Answering:** every question comes to your phone with ✅ OK and ✋ Hold, and the same question can be answered in VS Code: `/factory:ok [ref]` and `/factory:hold [ref] [why]`. The first answer wins. A run never waits for you: it records the question and ends, and your OK starts the next step (the watcher opens a run). An OK to merge is bound to the commit you were asked about. `/factory:status` lists what is waiting for you.

**Fine-tuning:** `max_fix_rounds`, `max_parallel`, `max_tasks_per_run`, `auto_qa`, `pause_at_5h_pct`, `weekly_reserve_pct`, `watcher` (off: no offers or starts, alerts only) and `merge` (autonomous only; off: autonomous, but every merge asks you). Stored as `"autonomy"` in `.factory/config.json`; a config that still names an older preset is read as the nearest mode, with a warning. Add `no-qa` to a build command to skip QA for that run.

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

One-off setup per machine, about 10 minutes, with `/factory:setup` (human-only: the hook keeps it from agents). `/factory:setup` alone shows what's set up.

1. **Usage limits:** `/factory:setup limits`, then add the printed `statusLine` block to `~/.claude/settings.json`.
2. **Phone:** in Telegram, open @BotFather, `/newbot`, copy the token; open your new bot and send it `/start`; create a private channel (the progress log), add the bot as an admin and post anything in it. Then `/factory:setup phone <token>` and `/factory:setup phone test`.
3. **Watcher:** in each product repo, `/factory:setup watcher`: it registers the product and prints the lines that put a small launcher in your Windows Startup folder (no admin needed). The watcher runs in a minimised window called `factory-watch`; each run it starts opens its own console, which closes when the run ends.

For unattended runs: set `"remoteControlAtStartup": true` in `~/.claude/settings.json` so each run also shows in the Claude app, and put the factory's commands in your permission allowlist, or a run will stop at a prompt (you'll get it on your phone). `~/.factory/notify.json` takes `summary_hour` (default 8, the morning summary, which also lists what is waiting for your OK) and `launch` (a command template with `{dir}` and `{prompt}`).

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
/factory:architect review          # also: /factory:design review, /factory:plan review, /factory:qa review
/factory:architect CR-001 review   # same for change requests; /factory:po CR-001 review if main moved under a CR
```

1. `gate.py review <phase>` prints the exact diff of each upstream document between the version this phase was approved against and now. Every approval stores a snapshot in `.factory/snapshots/`; older approvals fall back to git history.
2. The role produces an **impact report** with one row per upstream change: `none` / `update` / `question`, the exact section, operationId, screen or task affected, and the proposed change. The Architect also classifies contract changes as additive or **BREAKING**. Planning never reopens closed tasks; it adds follow-ups instead.
3. Nothing is edited until you say "go". Edits are targeted, and a `Revision history` line is added. If upstream was only re-approved with no content change, the review says re-approving as-is is safe.

## Not sure it's possible? Explorations

Use an exploration when you have an idea but don't know whether the app can do it, or how. You discuss it with an Explorer agent, it builds a working proof of concept, and you decide. Explorations can start at any time, even during the first cycle. They never block anything and are never blocked by anything.

```text
/factory:explore new Offline mode for patients   # creates EXP-001 and starts the discussion
#   the Explorer reads the PRD, architecture, contract and code maps, grills you one question at a time,
#   researches options and writes FINDINGS.md: feasibility, 2-4 approaches, a recommendation,
#   and what a PoC must prove. You pick one; it records "Chosen approach:".
/factory:approve EXP-001 approach
/factory:explore EXP-001 poc                     # POC-BRIEF.md, then after your "go" the BE/FE devs
                                                 # build it in spike mode; POC-REPORT.md + a demo script
/factory:explore EXP-001 poc <feedback>          # optional iterations
/factory:approve EXP-001 poc                     # after you ran the demo locally
/factory:explore EXP-001 promote                 # creates CR-NNN, pre-filled from the exploration
/factory:explore EXP-001 reject <why>            # or: keep the findings on file and stop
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
  - merges by agents (`gh pr merge`, or the merge API), and the merge-review status outside `gate merge-review record`
  - your answers and controls: `gate decide ok|hold`, the mode and its settings, `resume`, `/factory:setup`, however the gate is invoked
  - writes to `~/.factory` (limits, run state, pauses, decisions, Telegram), by the shell or by Write/Edit
- If you edit an approved doc, that phase becomes `changed`. Re-approving it marks every downstream phase `stale`. Both states block the phases that depend on them.
- `/factory:approve` prints the document's open *Concerns for the approver* and records their count in the approval; concerns never block it.
- `/factory:approve` works only for you, because its `!` injection runs outside the tool pipeline and the skill has `disable-model-invocation: true`.
- For team use, add GitHub branch protection plus a CODEOWNERS entry on `docs/factory/` and `.factory/`, so approvals are also reviewed in PRs.

## Test

```bash
python3 plugins/factory/tests/run_all.py              # every test, one line each
python3 plugins/factory/tests/run_all.py merge watch  # some files
python3 plugins/factory/tests/run_all.py gate:1/2     # half of test_gate.py (it's the slow one)
claude plugin validate ./plugins/factory
```

