# Software Factory

A Claude Code plugin that takes a product from conversation to merged PRs with role-based agents (Product Owner, Architect, UI Designer, planner, .NET and React developers, QA, DevOps) and a **human gate on every phase**. Stack: .NET 10 API + React 19/TypeScript web, on Azure, built with GitHub Actions.

**The full guide is the plugin's README: [plugins/factory/README.md](plugins/factory/README.md).**

## The three modes

![The three modes](plugins/factory/docs/modes.svg)

The mode is the go-ahead: **manual** (you start each step), **assisted** (the factory runs each task and asks your OK before it starts a task and before it merges, on your phone or with `/factory:ok`), **autonomous** (it keeps going, merging only what passes the merge rules and an independent review). Phase approvals, production deploys and merges of sensitive paths are always yours. Switch with `/factory:autonomy <mode>`.

## Install

```bash
claude plugin marketplace add ./software-factory
claude plugin install factory@software-factory
```

Then, in a product repo: `/factory:init <owner> <product>`, and once per machine `/factory:setup`. Requirements and the walkthrough: [plugins/factory/README.md](plugins/factory/README.md).

## Repository layout

| Path | What |
| --- | --- |
| `plugins/factory/` | the plugin: skills, agents (`agents/modes/` for rare modes), scripts (the gate), hooks, templates, the stack profile, tests |
| `dashboard/` | a ready-made Grafana for the factory's time and estimate data (`docker compose up -d`) |
| `.claude-plugin/marketplace.json` | the local marketplace entry |

Tests: `python3 plugins/factory/tests/run_all.py`.
