---
name: about
description: Show AXON identity, creator contacts, installed version, host, release channel, and plugin root
user-invocable: false
---

# About AXON

Resolve the plugin root two levels above this file and retain its literal absolute path in memory.
Pass that literal path directly to shared AXON helpers when needed; do not export or execute a
shell variable. `CLAUDE_PLUGIN_ROOT` is the historical compatibility name for this resolved root,
but it is documentation context here, not a command shape.

Read `commands/about.md` completely and follow it. This command is read-only and does not require an
initialized AXON project.
