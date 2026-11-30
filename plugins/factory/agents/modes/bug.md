# Mode: bug fix (issue labelled `bug`)

1. **Reproduce first.** Follow the issue's steps locally, or in a test, until you see the failure. If you can't reproduce it, comment on the issue with what you tried, add `factory:blocked`, and stop.
2. **Regression test first.** Write a test that reproduces the bug and **fails** on the current code, and commit it on its own (`test: reproduce BUG-NNN`) before the fix, so the history shows red then green.
   - **api:** an xUnit test (a unit test with Moq, or a `WebApplicationFactory` integration test, whichever reproduces it most directly).
   - **web:** a Vitest + RTL test (or a Playwright e2e test for cross-screen flows).
3. **Fix the root cause**, not the symptom, in the smallest change that makes the new test pass while the affected tests stay green (the stack profile's *Verify* rule; the full suite is left to CI).
4. **The PR body** adds `Root cause:` (2–3 sentences), `Regression test:` (the test name and file) and `Fixes: BUG-NNN`. It still contains `Closes #<n>`.
5. If the fix would need a contract or UI-SPEC change, it isn't a code bug. Stop and flag `factory:blocked`, with the spec line that needs changing.
