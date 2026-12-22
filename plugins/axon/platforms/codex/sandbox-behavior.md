# Codex Sandbox Behavior

AXON Kit behavior notes specific to OpenAI Codex (App and CLI).

## Sandbox model

Codex runs agent commands in a sandboxed environment with an allow-list model.
Unlike Claude Code (which ships a `PreToolUse` hook at `hooks/pre-tool-use` for
auto-approval of the state CLI and read-only commands), **Codex has no
auto-approval hook** — a Codex runtime may run the plugin's SessionStart hook, but
nothing approves a command for it. Every shell command the agent runs must either:

- Match a pre-approved pattern in Codex's trust settings (configured once by the
  user), or
- Be approved by the user at runtime via the Codex confirmation prompt.

## Invocation hygiene (avoid redundant confirms)

The Codex sandbox matches allow-rules **statically** against the literal command
string. Any unexpanded shell variable, pipe, redirect, command substitution, or
chaining (`&&`, `;`, `|`, `` ` ``, `$(...)`), defeats static analysis and forces a
per-step confirmation prompt — even after the user selects "don't ask again" for
similar commands.

**Rules every agent must follow on every AXON state call on Codex:**

1. **Use one release-stable literal path when available.**
   The installer mirrors the runtime to
   `~/.axon/codex/axon`; prefer the literal expanded path
   `~/.axon/codex/axon/scripts/axon-state.cmd` after verifying it exists.
   A versioned plugin-cache path changes on every plugin release and invalidates
   saved rules. If the stable bundle is absent, fall back without blocking to
   the current plugin root resolved as a literal absolute path. Never leave
   `${CLAUDE_PLUGIN_ROOT}` or any `$VAR` in the executed command.

   When a Codex runtime runs the plugin's SessionStart hook, the `<AXON-STATE-CLI>` path it
   hands out is this stable bundle shim whenever the bundle exists and is executable. A
   plugin-cache shim that answers "permission denied" is a sandbox exec block, not a file-mode
   problem: switch to the stable path (and say so) instead of escalating permissions.

   **Example (correct):**
   ```text
   <literal-axon-root>/scripts/axon-state.cmd --repo . status TASK-1 --json
   ```

   **Wrong pattern (will always prompt):** an unexpanded
   `CLAUDE_PLUGIN_ROOT` variable followed by `/scripts/axon-state.cmd`.

2. **One bare command — no chaining, no redirects, no pipes.**
   Do not use `A && B`, `A; B`, `2>&1`, or `| head/grep/tail`.
   Issue each state call as its own separate tool call. When you need a slice
   of output, use the CLI's own flags (`--json`, `--limit N`, `--status ...`)
   rather than piping — the script already prints scoped output.

3. **Keep `--repo` stable.** Prefer `--repo .` run from the repo root.
   Do not alternate between `.` and an absolute path for the same workspace;
   each spelling is a separate rule and they will not share an allow grant.

4. **Never `cd` into a subdirectory** for state calls. Use repo-root-relative
   or absolute paths. Worktree/execute steps change cwd, so `cd plugins/...`
   or `ls .worktrees/` will fail with "no such file or directory".
   Use `axon-state.cmd --repo . root` to resolve the repo root first.

## Improve mode

This host has no session-start block. When `preflight` returns `improve.enabled: true`, AXON's
own rough edges (a retry, a gate workaround, a hand-called effect, a guessed path, a clear
optimization) are reported once with `improve report --kind flow|suggestion --summary "<one line>"`
— see `skills/task-state/references/improve-mode.md`. Engine crashes and lifecycle refusals that are not caller/usage errors are
filed automatically on every host.

## `request_user_input` availability

- **Plan mode**: `request_user_input` is typically callable. Use it for native
  structured-choice menus (matches the interaction-contract specification).
- **Default mode**: `request_user_input` may not be exposed by the current
  runtime. When it is not callable, printing a numbered text menu is **correct
  behavior** — it is not a contract violation. Do not promise native ask when
  the capability is not callable.

The agent must detect the callable capability at runtime, not assume it based
on the platform name.

## Narrow reusable approvals

When Codex offers a saved rule, approve only a statically narrow, stable prefix.
These are separate categories; do not collapse them to a bare executable:

| Narrow prefix shape | Purpose |
|---|---|
| `/Users/alice/.axon/codex/axon/scripts/axon-state.cmd --repo . status` | Routine state status in the current repo |
| `/Users/alice/.axon/codex/axon/scripts/axon-state.cmd --repo . preflight` | Routine state preflight in the current repo |
| `/Users/alice/.axon/codex/axon/scripts/axon-state.cmd --repo . show` | Routine state detail lookup in the current repo |
| `git fetch --quiet origin <confirmed-default>` | Fetch one configured remote branch |
| `git worktree add <task-path> -b <task-branch>` | Create one task-scoped worktree |

State approvals must be verb-scoped.
Never persist a saved prefix that ends at `axon-state.cmd --repo .`.
Prefixes for approvals, forced transitions, ship, cancel, or archive are not
reusable safe categories and retain one-time host approval. Replace every
placeholder with a literal before execution. The fetch and worktree categories
remain separate because their risk and stable token prefix differ. If a task
path/branch is not stable enough for a reusable rule, use a one-time approval.

The stable-bundle guarantee covers the state shim, not the AXON self-test suite:
the runner depends on test modules that are not copied as runtime dependencies.
Run self-tests only from an AXON source checkout, with that checkout as the tool
working directory:

```text
python3 plugins/axon/scripts/run_tests.py <literal-fast-slow-or-all-tier>
```

Keep any approval scoped to that exact source-checkout command; never trust the
bare interpreter.

**Never trust a bare** `python`, `python3`, `py`, `git`, `gh`, or `glab`
executable. Never save a rule covering push, merge, ship, destructive Git,
credentials, arbitrary API calls, or external messages/writes. Those actions
retain their own platform approval after AXON's semantic authorization.

## Sandbox error classification

When a command is blocked by the sandbox or unavailable, classify the failure
before treating it as a logic error. See `skills/task-state/references/sandbox-errors.md`
§ "Sandbox / tool-not-available error handling" for the full per-tool fallback
table and recommended messages. Quick reference:

| Symptom | Cause | Do not |
|---|---|---|
| Exit 126 / "Permission denied" | Sandbox block (tool not trusted) | Retry silently |
| Exit 127 / "command not found" | Tool not installed | Guess an alternative binary |
| Hang / no output after start | stdin TTY required | Wait indefinitely |
| Network error in stderr | Outbound network denied | Retry without reporting |

Always surface what was blocked and provide the equivalent manual command
the user can run in their own terminal.
