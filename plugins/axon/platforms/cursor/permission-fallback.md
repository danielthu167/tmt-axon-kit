# Cursor permission-fallback parity (TASK-229 audit)

## Finding

Cursor is the only non-Claude AXON host with a programmatic permission hook. `hooks/cursor-before-shell`
wraps the same classifier Claude Code uses (`hooks/pre-tool-use`) and maps its verdict to Cursor's
`beforeShellExecution` envelope:

- explicit `allow` → `{"permission": "allow"}`
- explicit `deny` → `{"permission": "deny", "agent_message": ...}`
- **no decision** (the shared classifier's silent passthrough for anything outside its three
  narrow auto-allow matchers: read-only git verbs, in-repo `ls/cat/head/tail/grep/rg/find/wc`,
  and the AXON state CLI) → `{"permission": "ask"}`, unconditionally.

Claude Code's own permission system has a fourth layer this adapter has no equivalent for: when
`pre-tool-use` returns no decision, Claude Code falls back to *its own* settings.json allow-rules
and permission mode, which can silently approve a clean bare command (e.g. `npm test`, `pytest`)
that never touches AXON's matchers at all. Cursor has no such second layer, so the same command
always asks on Cursor even when it would not have asked on Claude.

Locked in as `test_bare_command_outside_matchers_asks_not_allows` in
`plugins/axon/tests/test_cursor_before_shell_hook.py`.

## Why this is not being fixed

Two ways to close the gap were considered and rejected:

1. **Widen the shared `pre-tool-use` auto-allow matchers.** Rejected: a mistake in a matcher
   shared by every host (Claude, Cursor, and any future adapter) has a far wider blast radius than
   the friction it would remove for Cursor alone. The existing matchers already carry extensive
   trust-root and PATH-shadowing hardening (see the comments throughout `hooks/pre-tool-use`);
   adding a fourth for "any clean bare command" would either have to reproduce that rigor for an
   open-ended set of programs, or skip it and reopen exactly the risk the other three were careful
   to close.
2. **Give `cursor-before-shell` its own settings-like allowlist.** Rejected: Cursor's own native
   permission settings (its "don't ask again" per-command rules) already play this role at the
   Cursor-application layer, outside AXON's control. Duplicating that inside the adapter would be a
   second, AXON-owned source of truth that can drift from Cursor's own and would need its own
   storage, UI, and audit trail — disproportionate to the actual cost (one extra prompt on
   commands outside AXON's own scope).

## Other hosts: no gap, because no PreToolUse-equivalent hook

- **Codex** explicitly documents "Codex has no hook mechanism" in
  `platforms/codex/sandbox-behavior.md` — every shell command goes through Codex's own
  sandbox/trust-list, never through `pre-tool-use`.
- **Copilot** does have an active hook (`hooks/session-start`, emits `additionalContext` when
  `COPILOT_CLI=1` — see `platforms/copilot/sandbox-behavior.md`), but nothing equivalent to
  `PreToolUse`/`pre-tool-use`. Its own doc never claims blanket "no hook mechanism"; the accurate
  statement is narrower: no classifier hook, so no fallback-layer question applies to it either.
- **Gemini and Antigravity** have no host-specific `hooks.json` anywhere in the repository. The
  only `hooks/hooks.json` that exists is Claude Code's own plugin manifest
  (`plugins/axon/hooks/hooks.json`), which registers `SessionStart` and `PreToolUse` scoped to
  Claude's plugin loader — it is not evidence about Gemini or Antigravity, which simply have no
  file of this kind wiring them to `pre-tool-use` at all.

None of the four hosts has a `PreToolUse`-equivalent classifier hook, for whatever host-specific
reason, so none was ever integrated with the shared classifier and there is no fallback layer to
bring into parity for them — the "audit cross-host sync" question from the original exploration is
answered by this absence, not by a fix.

## What this gap is not

Routine AXON state verbs are expected to allow through the shared classifier on Cursor. If they
prompt, that is a classifier or hook-delivery fault, not this accepted asymmetry — follow the smoke
note in `sandbox-behavior.md`. A fix there must never use Cursor's unenforced `preToolUse` `"ask"`.

## If this changes later

Revisit only if a specific AXON-recognized command class (not a one-off) is shown to cost Cursor
users a disproportionate number of prompts relative to Claude, with concrete frequency data — not
from a single reported instance.
