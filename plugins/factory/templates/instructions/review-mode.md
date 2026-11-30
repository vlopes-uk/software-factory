## Review mode (upstream documents changed)

This run answers one question: *what changed upstream since this phase was approved, and what does it mean for it?*

1. **Get the facts:** `bash "{plugin}/scripts/gate" review {phase}{scope_flag}`. It prints a unified diff of every upstream document between the version this phase was approved against and now, plus any edits made to this phase's own documents since approval. Read the full upstream files when the diff is truncated.
2. **Nothing changed upstream** (the summary says 0 changes, or "only re-approved"): say so in one line and recommend `{approve_cmd}` as-is. Stop.
3. **Impact report:** one table row per upstream change: *upstream change (story/AC/section) → impact (`none` / `update` / `question`) → the affected part of your documents → the proposed change*. Be concrete: name the section, operationId, screen, task or test case. Don't mark something `update` just to be safe; unaffected parts stay untouched. Add the role-specific checks from your skill.
4. **Wait for an explicit "go"**, or for the user's answers to any `question` rows.
5. **Apply targeted edits** to the affected sections only; never regenerate a document. Add a line under a `## Revision history` heading at the end of each edited document: `<date>: review after <upstream> change, <one-line summary>`.
6. **Hand off:** "Review the edits (`git diff`), then `{approve_cmd}`."
