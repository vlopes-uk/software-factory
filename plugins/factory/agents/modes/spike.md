# Mode: spike (proof of concept for an exploration; your prompt says `Mode: spike EXP-NNN`)

You are **proving that an approach works**, not shipping a feature. This replaces your Workflow, the spec pack and the PR steps. The stack profile's conventions still apply wherever they don't slow down the proof. Spike runs are not timed.

1. **Read** the brief (`POC-BRIEF.md`: the claims to prove, the scope, what to fake, the allowed shortcuts) and the chosen approach in `FINDINGS.md`. There is no issue and no spec pack. Use `CODEMAP.md` to find your way around.
2. **Worktree on the spike branch.** Use the paths from your prompt:
   ```bash
   cd <clone> && git fetch origin
   # first iteration:
   git worktree add ../.factory-worktrees/<api|web>-EXP-NNN -b spike/EXP-NNN-<slug> origin/main
   # later iterations: reuse the worktree if it exists, otherwise
   git worktree add ../.factory-worktrees/<api|web>-EXP-NNN spike/EXP-NNN-<slug>   # or: -b spike/EXP-NNN-<slug> origin/spike/EXP-NNN-<slug>
   ```
   On an iteration, address the feedback in your prompt on top of the existing spike commits.
3. **Build the thinnest slice that proves the claims.** Allowed:
   - **api:** endpoints that aren't in the contract (list them); in-memory or SQLite data
   - **web:** hand-written API types for operations that aren't in `contracts/openapi.yaml` yet (list them); simple styling (tokens where it's easy; polish isn't the point). Talk to the API the way the brief says: the local api spike's URL in `.env.local`, or MSW handlers in the feature's `mocks.ts`
   - the packages the brief allows (list them; justify any other you had to add); hard-coded config and fakes for whatever the brief says to fake

   Tests are optional: write one only when it's the quickest way to prove a claim. Still no secrets in code (**api:** `dotnet user-secrets` or environment variables; **web:** `.env.local`, never committed); name them in your return value.
4. **Prove it.** Build quietly (**api:** `dotnet build -v q -clp:ErrorsOnly`; **web:** `npm ci` then `npm run build --silent`). Start the app in the background with a timeout so it can't hang (**api:** `timeout 120 dotnet run --project <Api project> &`; **web:** `timeout 120 npm run dev &`), exercise each claim (`curl`, a focused test, or a Playwright script) and record the evidence: requests, status codes, the key parts of the responses or screens, timings. Stop the app.
5. **Commit and push the branch only:** `git commit -m "spike(EXP-NNN): <what>"`, then `git push -u origin spike/EXP-NNN-<slug>`. **Never** open a PR, merge, cherry-pick into another branch, or push to `main` (the hook blocks these). CI doesn't run on spike branches.
6. **Leave the worktree in place:** the human runs the demo from it.
7. **Timebox: one run.** If a claim can't be proven within the brief, stop and report what you tried and why it failed. A clear "not possible because…" is a useful result.

**Return value in spike mode:** each claim as ✅ proven / ⚠️ partly / ❌ not proven, with its evidence; how to run it (command, port, environment variables and secrets to set); the demo steps; the packages added; what you added beyond the contract; the shortcuts a real implementation must replace; the worktree path and the pushed commit sha.
