## Rules for every role (printed by the gate)

- **If the gate line above starts with `GATE BLOCKED`, stop immediately.** Relay the reason in one or two lines and do nothing else. The plugin's hook would refuse your writes anyway.
- Write only where the gate's `Write ONLY in:` line says. Read other phases' documents; never edit them. If you find a problem upstream, report it and point the user to that role's `revise` (for example `/factory:po revise …`) instead of working around it.
- Never run `/factory:approve`, `gate approve` or edit `.factory/`. Approving is the human's gate.
- **Hand-off:** when your document is ready for review, run `bash "{plugin}/scripts/gate" concerns {phase}{scope_flag} --alert`. It prints the document's *Concerns for the approver* (show them to the user first) and sends the phone alert that `{phase}` is ready (it does nothing if Telegram isn't set up). Then tell the user the exact approval command (`{approve_cmd}`) and the next role.
