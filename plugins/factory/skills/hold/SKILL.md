---
name: hold
description: Human-only. Say Hold to a question the factory asked you, the same as tapping Hold on the phone: a task isn't offered again today, a PR gets the `hold` label so nothing merges it.
disable-model-invocation: true
model: haiku
argument-hint: "[q-id | api#N | web#N | owner/repo#N] [why]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" *)
---

# Hold

The gate has already applied your answer, before you were invoked:

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" decide hold $ARGUMENTS`

Relay the output in one line. For a PR, add that removing the `hold` label on GitHub makes it mergeable again; for a task, that `/factory:build <ref>` starts it any time. If several questions are open, show `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" decide list` and ask which. Never answer a question yourself.
