# CI time and runner load

The factory saves CI time and protects the shared runner VM in two places: the **CI slot limit**, which
is built into the gate and needs nothing in the product repos, and four changes to each code repo's
`ci.yml`. The templates in `templates/ci/` already have those four changes. Repos created before them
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

Both repos already have `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`:

- **PRs:** a new push cancels the PR's older run.
- **`main`:** GitHub keeps only the newest waiting run per group, so a burst of merges is tested and
  deployed once.

Nothing to change.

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
