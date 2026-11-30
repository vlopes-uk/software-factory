# Mode: hotfix (your prompt gives `Base branch: hotfix/vX.Y.Z`)

A hotfix fixes **production**, which runs the release tag the hotfix branch was cut from, not `main`. Everything in the bug-fix mode file applies (your prompt names it too), plus:

1. **Base branch everywhere.** Replace `origin/main` with `origin/hotfix/vX.Y.Z` in your instructions: the worktree start point (`git worktree add ../.factory-worktrees/<api|web>-<n> -b factory/<n>-<slug> origin/hotfix/vX.Y.Z`), the merge-base for the affected tests, and any rebase. Open the PR with `--base hotfix/vX.Y.Z`. Never push to the hotfix branch itself (the hook blocks it).
2. **The regression test fails on the hotfix base** (what prod runs), and passes with your fix.
3. **The smallest change that stops the harm.** No contract edits, no new packages, no refactors or clean-ups (list those under "Follow-ups" in the PR). **api:** only an additive, backward-compatible migration, and only if there is no other way: say why in the PR. Update `CODEMAP.md` only if you added a file it should list.
4. If the fix can't stay that small (it needs a contract, UI-SPEC or breaking schema change), it isn't a hotfix. Comment `Not a hotfix: needs <what>; roll back instead` on the issue, add `factory:blocked`, and stop.
5. **PR:** title `[HOTFIX vX.Y.Z][BUG-NNN] <symptom>`. The body starts with `Hotfix: vX.Y.Z`, and keeps `Closes #<n>`, `Root cause:`, `Regression test:` and `Fixes: BUG-NNN`. (GitHub closes the issue only when the back-merge reaches `main`; that's expected.)
