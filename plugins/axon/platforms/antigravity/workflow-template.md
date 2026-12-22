---
description: "Run the AXON Kit {{COMMAND}} workflow"
---

Use AXON Kit command `{{COMMAND}}` with the arguments supplied after this workflow name.

First read `{{COMMON_BUNDLE}}/skills/using-axon/SKILL.md` and
`{{COMMON_BUNDLE}}/skills/interaction-contract/SKILL.md` completely.
Then read `{{COMMON_BUNDLE}}/commands/{{COMMAND}}.md` completely and follow it. Load referenced
skills from `{{COMMON_BUNDLE}}/skills/`. Treat `{{COMMON_BUNDLE}}` as the stable literal AXON
root and invoke `{{COMMON_BUNDLE}}/scripts/axon-state.cmd --repo . ...` without shell variables.

If the `Conversation ID` is present in `<user_information>`, prefix it as
`antigravity:<conversation-id>` and pass it as `--context <id>` on every state call.
See `{{COMMON_BUNDLE}}/platforms/antigravity/GEMINI.md` § "Session focus context" for full rules.
