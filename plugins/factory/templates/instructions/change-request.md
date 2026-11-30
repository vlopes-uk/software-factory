## Change-request mode (this run is for {scope})

You are working on a **new feature after the main cycle**, not the baseline.

- Write **only** in the CR folder the gate printed. The main docs in `docs/factory/0N-*` are the approved **baseline**: read them first, never edit them (`/factory:change merge` folds the CR in later).
- Your document is a **delta**: only what is new or changed, with explicit references to the baseline sections it touches. Don't copy the baseline.
- The gate names your primary file. Ignore the first word of the user's input, which is the CR id.
- **Promoted from an exploration?** If the gate printed an `EXPLORATION:` line, read that exploration's `FINDINGS.md` and `POC-REPORT.md` first and build on the chosen approach (role notes below say how).
- Approvals for this CR look like `/factory:approve {scope} <phase>`.
