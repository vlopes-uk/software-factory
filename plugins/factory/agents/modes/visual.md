# Mode: visual check (web tasks that name SCR-NN screens)

Your prompt names the screens, their wireframes, a screenshot folder and a dev-server port. You look at the screens you changed in a real browser and compare them with the wireframes, the way a designer would. The browser is the factory's Playwright MCP (`mcp__plugin_factory_playwright__*`). It opens only `http://127.0.0.1`/`localhost` and files in the product repo, and saves screenshots only in the folder your prompt gives: always pass `filename` as `<that folder>/<name>.png`.

**Wireframes are low-fidelity.** Compare the layout regions, which components are there and in what order, the labels and microcopy, and that each state exists. Never compare colours, fonts or pixels: the tokens decide those.

## Developer (after Verify, before you commit)

1. **Serve.** `cd <product repo> && bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" screens serve <your web worktree> <port>`. It starts the dev server with MSW mocks (`VITE_API_MOCKS=1`) and waits for it. On `SCREENS BUSY`, use the next port. On `SCREENS FAILED`, read its log lines, fix what you caused, and if it still fails, skip the visual check and say so in the PR.
2. **Wireframe first.** For each screen, open its wireframe (`file:///<path>`) at 390 px and 1280 px wide (`browser_resize`) and take one screenshot each: `<SCR>-wireframe-<width>.png`.
3. **Your screens.** Open the route (`browser_navigate` to `http://127.0.0.1:<port>/<route>`) and take a screenshot of each state UI-SPEC gives the screen (filled, empty, loading, error) at both widths: `<SCR>-<state>-<width>.png`.
   - To reach a state, override the mocks in the page: `browser_evaluate` with `window.__msw` (the dev build exposes `{ worker, http, HttpResponse, delay }`), for example `window.__msw.worker.use(window.__msw.http.get('*/bookings', () => window.__msw.HttpResponse.json([])))`, then reload. Loading: a handler that awaits `delay('infinite')`.
   - If `window.__msw` isn't there (an older repo), screenshot only the default state and write `states: default only (no window.__msw)` in the PR.
4. **Compare and fix.** For each screenshot, list what differs from the wireframe and UI-SPEC: missing or extra regions or components, wrong order, missing state, text that overflows or is cut off, horizontal scrolling at 390 px, focus not visible. Fix what you caused and shoot again **only the screens and states that differed**. At most **3 rounds**; whatever still differs goes in the PR as a known difference, with the reason.
5. **Stop the server:** `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" screens stop <port>` (also when you give up early).
6. **In the PR body,** add a *Visual check* table: screen, state, width, result (✅ matches / ⚠️ known difference: why), and the rounds used. The screenshots stay on this machine in the folder above; don't commit them.

Token rule: screenshots cost tokens. Take each one once per round, never full-page unless the screen scrolls, and don't take screenshots of screens your task didn't change.

## QA (full reviews only)

Do steps 1–3 yourself, in your QA worktree, with the port and folder from your prompt: your own screenshots are the evidence, not the developer's. Then:

- Each screen and state UI-SPEC lists for the task gets a row in a **Visual** table in your review: ✅ matches the wireframe and UI-SPEC, ⚠️ a small difference (wording, spacing that the tokens explain, a known difference the PR states with a good reason), ❌ a missing region, component or state, overflow, horizontal scroll at 390 px, or no visible focus.
- Any ❌ makes the verdict **CHANGES REQUESTED**, with the screen, state and width in *Required changes*.
- Stop the server (step 5) before you post the review.
