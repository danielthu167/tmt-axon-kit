---
name: menu
description: Use to open the AXON Kit command menu or route a named TMT workflow command in Codex
user-invocable: false
---

# AXON Kit command router

This is the Codex entrypoint for the shared AXON Kit command set.

## Invocation

```text
$menu project init
$menu task new "Add invoice export"
$menu execute TASK-001
```

Natural-language requests for the same operations are also supported.

## Routing

1. Treat the first token as the command name. Supported commands are:
   `axon`, `about`, `project`, `tasks`, `task`, `stop`, `clarify`, `work`, `discuss`, `explore`, `plan`,
   `execute`, `review`, `verify`, `ship`, `quick`, `do`, `orchestrate`, `debug`, `report`, `rule`,
   `cloud`, and `diff`.
2. Resolve this skill's plugin root as the directory two levels above this `SKILL.md`.
3. Read `<plugin-root>/commands/<command>.md` completely and follow it as the command contract.
4. When the contract says to invoke `axon:<skill>`, load
   `<plugin-root>/skills/<skill>/SKILL.md`.
5. Before running the shared state engine, resolve the plugin root to a literal absolute path and
   pass that literal path directly to the helper. `CLAUDE_PLUGIN_ROOT` is the historical
   compatibility name for the resolved root, but do not export or execute it as a shell variable.
6. Pass all remaining user arguments as the command arguments.

For an unknown or missing command, show a numbered command menu. Follow the shared
`interaction-contract`; do not perform a significant mutation before its preview and authorization.

Codex does not interpret the Claude `commands/` directory as native slash commands. This router is
the canonical bridge, so do not maintain an independent copy of command behavior.
