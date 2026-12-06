# CI time and runner load

The factory saves CI time and protects the shared runner VM in two places: the **CI slot limit**, which
is built into the gate and needs nothing in the product repos, and some changes to each code repo's
`ci.yml`. The templates in `templates/ci/` already have those changes. Repos created before them
need the steps below. Changes under `.github/` always come to you, so make them as a normal PR that
you review.

## 1. CI slot limit (in the gate, nothing to install)

Every push that starts CI first takes a slot with `gate ci slot`: a developer's PR or fix push,
`gate ci fix-format`, and the automatic re-run after a load failure.

- **Limit:** at most `max_ci_runs` runs queued or running across the api and web repos. The default is 2.
- **After a load failure:** the limit drops to 1 for an hour (`ci.load_cooldown_min` in `.factory/config.json`).
- **Changing the limit:** only you can, with `/factory:autonomy set max_ci_runs N` (1 to 6).
- **Which workflow counts:** `ci.slot_workflow` (default `ci.yml`).

## 2. Skip the repeat test run on `main`

A squash merge produces exactly the code the PR's CI tested, unless `main` moved in between.

- **On the PR:** each test job leaves a `tested-tree <tree hash>` notice. The notice is stored with
  that check run on GitHub, so no artifact or cache is needed.
- **On the push to `main`:** a small `plan` job looks up the PR's passing test jobs and compares their
  tree with the commit. If every job tested exactly this tree, the tests are skipped. Build, deploy
  and the smoke checks still run.
- **Docs-only changes:** a docs-only PR (`*.md`, `docs/`) skips its tests, and a docs-only commit on
  `main` skips them too.
- **When it can't tell:** on any doubt (no PR found, an API error) the tests run.

How to add it to an existing repo:

1. Copy the `plan` job from the template. It needs the job permissions
   `{ contents: read, checks: read, pull-requests: read }`.
2. Set its `TEST_JOBS`:
   - **api:** `unit integration`.
   - **web:** `unit` only. Web's `e2e` job runs a larger Playwright set on `main` than on PRs (the axe
     matrix at 768 px and in pt-PT, and the password-leak self-test), so `main` must keep running it.
3. In each listed job:
   - add `needs: [plan]` (keep `wake-runner` in `needs` if it is there);
   - change the job's `if` to `!cancelled() && …`;
   - put `if: ${{ needs.plan.outputs.test != 'false' }}` on its test steps, but keep the build steps
     that deploy needs;
   - as the job's last step, add the `tested-tree` notice step from the template.
4. Deploy jobs: replace their `if` with
   `${{ !cancelled() && needs.<test job>.result == 'success' && … }}`, so a skipped test step doesn't
   skip the deploy.

## 3. Out-of-date runs

Out-of-date runs cost runner time and, worse, hold CI slots, so the factory's own pushes wait behind
them. Three things stop them: the workflow's concurrency groups, job timeouts, and the gate's sweep.

**In the workflow (templates already have it):**

- **PRs:** a new push cancels the PR's running run, and so does closing or merging the PR (the
  `closed` event joins the PR's group; in web it then only runs `close-preview`, in api nothing).
- **`main` and `hotfix/**`:** a newer push cancels the older push's test job. Deploys have their
  own group that never cancels a running deploy; GitHub keeps only the newest waiting one, so a burst
  of merges is deployed once. Web's dev smoke checks run inside the deploy job, so a newer deploy
  can't swap the version under a smoke check that is still running.
- **Timeouts:** every job has `timeout-minutes` (tests 25–30, deploys 20, prod 30, counted from your
  approval). Without one, a hung run holds the runner for GitHub's default 6 hours.

How to add it to an existing repo (one PR per repo, as with every `.github/` change):

1. **Workflow concurrency:** group on `${{ github.event.pull_request.number || github.run_id }}`
   with `cancel-in-progress: true`. `run_id` gives each push run its own group, so push runs no
   longer queue behind each other there; the job groups below do that instead.
2. **api only:** add `types: [opened, synchronize, reopened, closed]` to `pull_request`, and
   `github.event.action != 'closed'` to the `if` of `plan` and of every test job. Web already
   listens for `closed`: just drop the `-close`/`-run` suffix from its group.
3. **Each test job** (`unit`, `integration`, `e2e`, or `build-test`): a job-level group
   `<repo>-<job>-${{ github.event.pull_request.number || github.ref }}` with
   `cancel-in-progress: true`, and `timeout-minutes` at about 1.5× its normal time. Keep
   `wake-runner` as it is: it is short, and the VM must still wake for the newest run.
4. **Each deploy job:** a job-level group `<repo>-deploy-dev` (`-prod` for prod, the PR number for
   previews) with `cancel-in-progress: false`, plus `timeout-minutes`. If web's smoke checks are a
   separate job after the deploy, move their steps into the deploy job, as in the template.
5. Required checks keep their job names, so branch protection needs no change.

**In the gate (nothing to install): `gate ci sweep`.** The watcher runs it every check, and `gate
ci slot` runs it whenever the slots are full. It cancels `pull_request` runs whose PR has a newer
commit, or that started before the PR was merged or closed, and posts a 🧹 line for each in the
channel. A run queued longer than `ci.queued_alert_min` (default 30) is not cancelled, it is still
needed, but you get one ⏳ alert, since it usually means the runner VM didn't wake. It never
touches `main`, hotfix, release or manual runs, or a PR's run for its current commit. Try it with
`gate ci sweep --dry-run`; turn it off with `"ci": {"sweep": false}`. It catches what the
workflow can't: repos not yet updated, and runs that started before a concurrency change.

## 4. Workers sized to the VM

Set a repository variable `CI_TEST_WORKERS` and use it for:

- Vitest: `--maxWorkers`;
- Playwright: `--workers`, or `workers:` in `playwright.config.ts` when `CI` is set;
- `dotnet test`: `-maxcpucount:`.

The current values are hard-coded: Vitest 3 and Playwright 2.

## 5. How many CI runs at once: recommendation for the current VM

Current setup:

- `vm-familyplanner-ci` is a `Standard_D8as_v5` (8 vCPUs, 32 GB).
- Each CI run uses two runner jobs on it: api `unit` + `integration` (Testcontainers), and web `unit`
  (Vitest) + `e2e` (Playwright, a browser and the preview server).
- Every load failure in the factory's history (9 between 30 Nov and 4 Dec) was on web: the jsdom 5 s
  test timeout and Playwright. That is the CPU-bound pair.

Recommendation:

| VM | `max_ci_runs` | `CI_TEST_WORKERS` | Runners on the VM |
|---|---|---|---|
| D8as_v5 (now) | **2** | 2 (Vitest and Playwright) | at most 4 (2 per repo) |
| D16as_v5 (ADR 0051's step up) | 3 | 3 | at most 6 |

- **Why 2 fits the D8:** 2 runs means up to 4 jobs at once on 8 vCPUs, which works if each test
  runner uses 2 workers.
- **If it still fails on load:** the cool-down drops the limit to 1 by itself. If that happens more
  than about once a day, either set `max_ci_runs 1` or move the VM to D16as_v5 and use 3. The VM
  only runs while CI has work, so the bigger size costs about twice as much per CI hour, partly
  offset by shorter runs.
- **Runners on the VM:** if more runners are registered than the table says, jobs from outside the
  factory (manual runs, the security scan) can still overload it. Keep the number of runners on the
  VM at 2 × `max_ci_runs`.
