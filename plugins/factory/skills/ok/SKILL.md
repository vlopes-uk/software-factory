---
name: ok
description: Human-only. Say OK to a question the factory asked you (start a task, merge a PR), the same as tapping OK on the phone. With no argument it answers the only open question, or lists them.
disable-model-invocation: true
model: haiku
argument-hint: "[q-id | api#N | web#N | owner/repo#N]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" *)
---

# OK

The gate has already applied your answer, before you were invoked:

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" decide ok $ARGUMENTS`

Relay the output in one or two lines. If it says several questions are open, show them (`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" decide list`) and tell the user to run `/factory:ok <id or ref>`. If a merge was refused, say why in one line and that they can merge it on GitHub if they still want it. If a task started, say it started in a new window. Never answer a question yourself.
