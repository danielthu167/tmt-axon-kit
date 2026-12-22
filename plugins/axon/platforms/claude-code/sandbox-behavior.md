# Claude Code Sandbox & Permission

AXON Kit behavior notes specific to Anthropic Claude Code.

## Auto-approval via PreToolUse hook

The plugin ships a `PreToolUse` hook (`hooks/pre-tool-use`) that **auto-approves**
narrow, statically classifiable commands for every user without any `settings.json` edits:

1. **Local-safe AXON state CLI operations** through `scripts/axon-state.cmd`, or an equivalent
   direct invocation resolving to this plugin's canonical `scripts/task_state.py`. Classification
   is verb-aware and fail-closed. Unknown verbs and effect-capable operations pass through to the
   host. Examples that are not auto-approved include `policy check`, task `create`, spec/plan
   approval, verify evidence recording, `ship create-mr`, rule/event mutation, `doctor --network`,
   remote sync/init, retry-push/resume, config-git writes, and `profile set`/`profile write`
   mutations because they change the global audit identity.
2. **Read-only git verbs**: `status`, `log`, `diff`, `branch`, `rev-parse`, `show`,
   the listing form of `remote`, **`merge-base`**, and **`rev-list`**. After an optional
   `--no-pager`, one safe **`git -C <path>`** under the repo root or an AXON
   `.worktrees/` / `worktrees/` checkout may be peeled before those verbs (and before
   the narrow fetch / worktree / check-ignore shapes). `--git-dir`, multiple `-C`, or
   `-C` outside those roots still ask. A fetch is eligible only with a literal configured remote
   name and a non-updating literal ref. A worktree call is eligible only for its narrow local-safe
   forms. Dangerous environment or Git config routing—such as external diff/fsmonitor helpers,
   remote upload-pack overrides, URL rewrites, or filter helpers—forces host approval. Environment
   that redirects the repository or Git's own execution (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_EXEC_PATH`,
   `GIT_CONFIG*`, …) disqualifies every shape. Credential/transport helpers (`GIT_ASKPASS`,
   `SSH_ASKPASS`, `GIT_SSH`, `GIT_SSH_COMMAND`, `GIT_PROXY_COMMAND`) disqualify only the shapes that
   can reach a remote—`fetch` in an ordinary full clone—because a local read there never consults
   them, and editor-hosted sessions export them by default. In a **partial clone**
   (`remote.*.promisor`, `remote.*.partialclonefilter`, or `extensions.partialclone`) a read can
   lazy-fetch a filtered-out object, so those helpers disqualify **every** shape; an unreadable
   config is treated as partial.
3. **Read-only file/search commands** (`ls`, `cat`, `head`, `tail`, `grep`, `rg`,
   `find`, `wc`) when every path argument stays inside the repo root, plus bare **`pwd`** /
   **`date`** (no args). `RIPGREP_CONFIG_PATH` must be unset or empty for `rg` auto-approval.
   The canonical **`run_tests.py`** runner is also eligible under the plugin copy or a
   repo/worktree path ending in `plugins/axon/scripts/run_tests.py` (same tier / `affected`
   argument rules as the Claude matcher).

**NOT platform-auto-approved** — these use Claude Code's normal host permission
flow. AXON's semantic confirmation is separate and may already be satisfied:
- `git commit`, `git push`, `git merge`, `git checkout`, `git reset`, `git rebase`
- `glab` and `gh` (MR/PR operations)
- `rm`, `mv`, file edits and writes

The hook fails closed to host approval on an unknown or unsafe shape. It does not block the
command itself; the worst case is Claude Code's normal permission prompt.

## Invocation hygiene (keep auto-approval working)

The hook matches by **static analysis** of the literal command string. To keep
the auto-approval active:

1. **Resolve the plugin root to a literal path in memory** before running. Never execute a shell
   variable or substitution.
2. **No chaining, pipes, background execution, or redirects** (`&&`, `;`, `|`, lone `&`, output
   redirection, input redirection, backticks, or command substitution). The hook deliberately
   passes through so it cannot green-light a piggy-backed command.
3. **No unquoted glob expansion** (`*`, `?`, or `[...]`). Quote a pattern when the called tool is
   meant to receive it literally.
4. **No hidden routing configuration.** Keep dangerous Git config/environment absent and leave
   `RIPGREP_CONFIG_PATH` empty for an eligible `rg` call.
5. Issue each operation as its own tool call.

If Claude Code exposes saved command rules, use only verb-scoped narrow
reusable prefixes for routine state probes, such as one ending in `status`,
`preflight`, or `show`.
Never persist a saved prefix that ends at `axon-state.cmd --repo .`.
Keep approvals, forced transitions, ship, cancel, and archive as one-time host
approvals.

See `skills/task-state/references/invocation-hygiene.md` § "Invocation hygiene" for the full rules.

## Sandbox error handling

For tools that Claude Code's hook does NOT auto-approve (glab, gh, git push),
sandbox-style blocks can still occur when the user's Claude Code settings restrict
those commands.

Apply the same error classification from `platforms/codex/sandbox-behavior.md`
§ "Sandbox error classification". See `skills/task-state/references/sandbox-errors.md` §
"Sandbox / tool-not-available error handling" for per-tool fallback details.
