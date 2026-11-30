---
name: setup
description: Human-only. One-off setup of this machine for the factory: read your Claude usage limits, connect your phone (Telegram), and install the always-on watcher. With no argument it shows what's set up.
disable-model-invocation: true
model: haiku
arguments: what token
argument-hint: "[check | limits | phone <bot token> | phone test | watcher]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" *)
---

# Setup

The gate has already run the step, before you were invoked:

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" setup "$what" "$token"`

Relay the output in a short code block, then the next step in one or two lines:

- **check:** for each line that isn't set up, the command that sets it up. Suggested order: `limits`, then `phone`, then `watcher`.
- **limits:** add the printed `statusLine` block to `~/.claude/settings.json` (merge it with what's there), then start a new Claude Code session. The factory then sees the real 5-hour and weekly usage.
- **phone:** before the token, the user needs a bot and a channel: open @BotFather in Telegram, `/newbot`, copy the token; open the new bot and send it `/start`; create a private channel for the progress log, add the bot as an admin and post anything in it. Then `/factory:setup phone <token>` and `/factory:setup phone test`.
- **watcher:** run the printed lines in a terminal (they put a small launcher in the Windows Startup folder and start it). For unattended runs, `"remoteControlAtStartup": true` in `~/.claude/settings.json` and the factory's commands in the permission allowlist, or a run stops at a prompt.

Never run any setup step yourself beyond this injection; the hook keeps them for the user.
