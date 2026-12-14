# Mode: bug fix (issue labelled `bug`)

1. **Reproduce first.** Follow the issue's steps locally, or in a test, until you see the failure. If you can't reproduce it, comment on the issue with what you tried, add `factory:blocked`, and stop.
2. **Regression test first.** Write a test that reproduces the bug and **fails** on the current code, and commit it on its own (`test: reproduce BUG-NNN`) before the fix, so the history shows red then green.
   - **api:** an xUnit test (a unit test with Moq, or a `WebApplicationFactory` integration test, whichever reproduces it most directly).
   - **web:** a Vitest + RTL test (or a Playwright e2e test for cross-screen flows).
   - **Lock it** right after that commit: `cd <product repo> && bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" bug lock <repo>#<n> <your worktree> <test file…>` (paths relative to the worktree). From then on the hook refuses edits to those files, and a PR whose copy differs won't merge. On `LOCK FAILED`, commit the test first and run it again.
   - **If the locked test turns out to be wrong** (it tests the wrong thing, or QA asks for a stronger one), don't work around the lock: comment on the issue with what's wrong, add `factory:blocked`, and stop. Only the user unlocks it (`gate bug unlock <task>`).
3. **Fix the root cause**, not the symptom, in the smallest change that makes the new test pass while the affected tests stay green (the stack profile's *Verify* rule; the full suite is left to CI).
4. **The PR body** adds `Root cause:` (2–3 sentences), `Regression test:` (the test name and file) and `Fixes: BUG-NNN`. It still contains `Closes #<n>`.
5. If the fix would need a contract or UI-SPEC change, it isn't a code bug. Stop and flag `factory:blocked`, with the spec line that needs changing.
