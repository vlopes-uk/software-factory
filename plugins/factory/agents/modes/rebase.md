# Mode: rebase (and the cheap-rebase rules for any mode)

Read this when your prompt says `mode: rebase`, or before you rebase in any other mode. Conflicts cost tokens; avoid them.

**Rebase mode** (`mode: rebase`): `/factory:build` ran `gate rebase`, which resolved what it could by rule and left you real code conflicts. Rebase the PR branch onto `origin/main` with the rules below, change nothing else, run the affected tests for the files you resolved, push with `--force-with-lease`, and return the files you resolved and how.

- **Never rebase just because the branch is behind `main`.** Branch protection doesn't require up-to-date branches. Check first: `gh pr view <pr> --repo <repo> --json mergeable,mergeStateStatus`. Rebase **only** if `mergeable` is `CONFLICTING` (`mergeStateStatus: DIRTY`). `BEHIND`, `BLOCKED` (waiting for review) or `UNSTABLE` are not your problem.
- Turn on conflict memory once per worktree: `git config rerere.enabled true`.
- Rebase with `git fetch origin && git rebase origin/main`, list the conflicted files with `git diff --name-only --diff-filter=U`, and resolve **by file type, without reading them**:
  - `contracts/openapi.yaml`: never edited in feature tasks. Take main's (`git checkout --ours`). **web:** then `npm run gen:api`.
  - **api:** `Migrations/*ModelSnapshot.cs` or a migration clash: take main's snapshot and migrations (`git checkout --ours`), delete your own migration files, finish the rebase, then re-run `dotnet ef migrations add <YourName>` and commit it. Never hand-merge the snapshot.
  - **api:** `Program.cs` should not conflict, because features self-register. If it does, keep main's version and move your registration into your feature's `IEndpointGroup`/`IServiceModule`.
  - **web:** `package-lock.json`: `git checkout --ours package-lock.json`, then `npm install --package-lock-only --no-audit --no-fund` and `git add` it. Never hand-merge a lockfile.
  - **web:** `src/api/schema.d.ts` is gitignored and can't conflict. If it shows up, the branch committed it by mistake: `git rm --cached` it.
  - `CODEMAP.md`: union merge (`.gitattributes`) normally avoids conflicts; if one remains, keep both rows, alphabetical.
  - Anything else is a real conflict: resolve only the hunks (`git diff` on that file), then run the affected tests for the files you resolved (the stack profile's *Verify* commands), never the full suite.
- During a rebase, `--ours` is **main** and `--theirs` is **your commit**. Finish with `git rebase --continue`, run the affected tests once, then wait for a CI slot (`gate ci slot`, as in your main instructions) and `git push --force-with-lease`.
- If the same files keep conflicting with another open task, say so in your return value: the planner should have sequenced them (shared hotspot).
