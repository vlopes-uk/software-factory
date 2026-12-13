---
name: init
description: Initialise the software factory in the product repo (state, config for the product/api/web GitHub repos, folders, labels, code-repo scaffolding).
disable-model-invocation: true
argument-hint: "[owner] [product-name]"
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" *) Bash(gh repo view *) Bash(gh repo create *) Bash(gh repo clone *) Bash(gh auth status *) Bash(git *) Bash(dotnet --version) Bash(bash "${CLAUDE_PLUGIN_ROOT}/scripts/py" --version) Bash(node --version) Bash(npm --version) Read Write Edit
---

# Initialise the factory

Run this from the **product repo**, the one that will hold the specs. It works best as a fresh repo named `<product>-product`.

## Result of initialisation

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" init`

## Current config

!`bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" config`

## Your job

1. **Repos.** The factory uses three GitHub repos: `product` (specs and stories, which is this repo), `api` (.NET backend) and `web` (React frontend). Ask the user for the GitHub owner and product name (args: `$0` `$1`) and confirm the names. Suggest `<product>-product`, `<product>-api` and `<product>-web`, with local clones as siblings (`../<product>-api`, `../<product>-web`). Then update `.factory/config.json` with the real names, using the Edit tool on the `repos` values only. Keep `"stack"`, `"label": "be"/"fe"` and the **`autonomy` section unchanged**: agents can't change autonomy, and the hook refuses edits to it. Tell the user that the mode defaults to **assisted** (the factory runs each task's steps and asks for their OK before it starts a task and before it merges) and that `/factory:autonomy` shows or changes it.
   If the user wants specs inside the API repo instead, set `repos.product` equal to `repos.api` and keep `path: "."`.
2. **GitHub.** `gh auth status`. For each repo in the config, check it exists (`gh repo view <repo>`). Offer to create any that are missing (`gh repo create <repo> --private`) and to clone `api` and `web` to their configured paths. Ask before creating anything.
3. **Folder access.** Claude Code only sees the product repo by default. Add the code clones to the product repo's `.claude/settings.json`, merging with any existing content:
   ```json
   { "permissions": {
       "additionalDirectories": ["<repos.api.path>", "<repos.web.path>"],
       "allow": ["mcp__plugin_factory_playwright", "mcp__plugin_factory_mslearn", "mcp__plugin_factory_context7"] } }
   ```
   The `allow` entries let unattended runs use the factory's MCP servers without stopping to ask: a headless browser that the hook keeps on localhost (the FE visual check) and two read-only docs servers. Any other MCP server is refused in the product repo unless the user lists it under `"mcp": {"allow": [...]}` in `.factory/config.json`. Also add `.factory-screens/` to the product repo's `.gitignore` (the gate creates that folder with its own `.gitignore` anyway).
   Then tell the user to restart Claude Code so the change takes effect. As a one-off alternative, they can run `claude --add-dir <api path> --add-dir <web path>`.
4. **Labels.** `bash "${CLAUDE_PLUGIN_ROOT}/scripts/gate" labels ensure` creates every label the factory uses in **all three** repos (epics, stories, tasks, `be`/`fe`, priorities, `factory:blocked`, `qa:*`, `bug`, `severity:*`, `hotfix`, `hold`). Relay its one line.
5. **Code repo guidance.** In each local code clone, offer to add a `CLAUDE.md` from `${CLAUDE_PLUGIN_ROOT}/templates/code-repo/CLAUDE.api.md` or `CLAUDE.web.md`, filling in the product repo name, and commit it on a branch with a PR. Don't scaffold application code here; that is task T-00 of the plan.
6. **Toolchain check.** Report the output of `bash "${CLAUDE_PLUGIN_ROOT}/scripts/py" --version` (Python 3.9+, which the factory's gates need; on Windows `python` or `py` is fine, `python3` isn't required), `dotnet --version` (needs 10.x), `node --version` (LTS) and `npm --version`. Missing tools only matter on the machine where `/factory:build` runs.
7. In the product repo, add to `CLAUDE.md` (offer to do it):
   ```
   ## Software factory
   - Specs live in docs/factory/ and are owned by their role; developers never edit them.
   - Code lives in <api repo> (.NET 10) and <web repo> (React + TS); see .factory/config.json.
   - Phase state: `/factory:status`. Only humans approve phases (`/factory:approve <phase>`).
   ```
8. Finish with: "Factory ready. Start with `/factory:po <your product idea>`. On this machine, `/factory:setup` connects your usage limits, your phone and the watcher (once per machine)."
