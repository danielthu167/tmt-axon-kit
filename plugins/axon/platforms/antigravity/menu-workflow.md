---
description: "Open the AXON Kit command menu"
---

Use AXON Kit in this repository.

Read `{{COMMON_BUNDLE}}/skills/using-axon/SKILL.md` and `{{COMMON_BUNDLE}}/skills/interaction-contract/SKILL.md`.

Offer these broad command categories as semantic choices: Wake AXON (friendly orientation), View/continue tasks, Create a task, Discuss a task, Plan a task, Execute a task, Review/verify a task, Show project report, Project setup/health, or Stop. This menu has more than 3 choices, so use the numbered text fallback unless a lossless searchable/paginated native picker is callable.

Ask the user to choose before running a command. Route the choice to the matching
`{{COMMON_BUNDLE}}/commands/<command>.md`. Treat `{{COMMON_BUNDLE}}` as the stable literal AXON
root and invoke its `scripts/axon-state.cmd --repo .` shim without shell variables.
