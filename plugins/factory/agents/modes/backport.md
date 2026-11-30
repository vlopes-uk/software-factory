# Mode: backport (`mode: backport`)

The hotfix is merged on `hotfix/vX.Y.Z`. You bring the same fix to `main`. Your prompt lists the merged hotfix PRs and their merge commits. This replaces Workflow steps 1–5; commit, PR and clean-up still apply.

1. **Worktree from `main`:** `cd <clone> && git fetch origin && git worktree add ../.factory-worktrees/<api|web>-<n> -b factory/<n>-backport origin/main`, then `git config rerere.enabled true`. **web:** `cd` into it and `npm ci`.
2. **Cherry-pick** each merge commit in order: `git cherry-pick -x <sha>`. If a commit has two parents (`git rev-list --parents -n 1 <sha>` prints three shas), it's a merge commit: use `git cherry-pick -x -m 1 <sha>`.
3. **Conflicts:** list them with `git diff --name-only --diff-filter=U`. During a cherry-pick, `--ours` is your branch (**main**) and `--theirs` is the **hotfix commit**.
   - **api:** `Migrations/*`: if the hotfix added a migration, **stop**: comment on the issue that the migration order between the hotfix and `main` needs a decision, add `factory:blocked`, and return.
   - **web:** `package-lock.json`: take main's and regenerate it (`npm install --package-lock-only --no-audit --no-fund`).
   - `CODEMAP.md`: keep both rows, alphabetical.
   - Code: keep main's surrounding code, and re-apply the fix's intent. Read only the conflicted hunks.
   - Then `git cherry-pick --continue`.
4. **Already on main?** If a pick is empty (`git cherry-pick --skip`) and every pick was empty, comment `Already on main: <commit>` on the issue, remove the worktree, and return without a PR.
5. **Verify** as in your Workflow, with the merge-base against `origin/main`: the affected tests, which must include the regression test from the hotfix, plus the tests for any code you changed while resolving conflicts.
6. **PR to `main`:** title `[BUG-NNN] back-merge hotfix vX.Y.Z`. Body: `Closes #<n>`, `Back-merge of hotfix vX.Y.Z: #<hotfix pr>`, the cherry-picked commits, each conflict you resolved and how, and the test summary.
