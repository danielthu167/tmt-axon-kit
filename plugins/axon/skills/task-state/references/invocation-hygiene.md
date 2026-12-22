# task-state — invocation hygiene
Loaded on demand from skills/task-state/SKILL.md.

2. **One bare command — no chaining, no redirects, no pipes.** Do **not** wrap calls in
   `A && B`, `A; B`, `2>&1`, or `| head/grep/tail`. Issue each state call as its own tool call.
   When you need a slice of the output, use the CLI's own flags (`--json`, the documented
   `status`/`grep`-free summaries) rather than piping — the script already prints scoped output.

   **On Claude Code this is enforced, not merely advised.** `hooks/pre-tool-use` re-classifies the
   segment before the first pipe/redirect; when that segment is a state call it *would* have
   auto-approved, it returns `permissionDecision: "deny"` with a reason telling you to re-issue the
   call bare. The call is blocked rather than escalated to the user, because escalating is the bug:
   for a single unchained call a host prompt answered with "don't ask again" saves that whole
   command string — plugin path and version included — and that saved rule dies at the next
   version bump, so the prompt returns forever. (For a *chain*, the same button saves only the one
   segment it was offered for; see the command hygiene section below.) Mutating verbs
   (`profile set`, `ship`, `approval`) still pass through to the host's normal approval flow —
   that is by design, not an exemption from the rule below.
   The other hosts differ: **Cursor** runs `beforeShellExecution` →
   `hooks/cursor-before-shell` → the **same** shared `pre-tool-use` classifier
   (no second allowlist). Codex, Antigravity, Gemini CLI, and Copilot CLI still
   rely on static allow-rules plus the stable `~/.axon/<host>/axon` bundle.
   Following the rule keeps every host prompt-free; Claude Code and Cursor both
   classify through the shared hook, and Claude also returns an advisory deny
   when you forget and chain a would-have-been-allowed call.
3. **Keep `--repo` stable.** Pick one form for the whole session (prefer `--repo .` run from the
   repo root) and never alternate between `.` and an absolute path for the same workspace; each
   spelling is a separate rule.
4. **Never `cd` with a relative subdir.** Worktree/execute steps change cwd, so `cd plugins/...`
   or `ls .worktrees/` fail (see the "no such file or directory" errors). Use repo-root-relative
   or absolute paths, or resolve the repo root first with `axon-state.cmd --repo . root`.

5. **Save only a verb-scoped narrow reusable prefix.** Safe examples end in a
   routine verb such as `<literal-shim> --repo . status`,
   `<literal-shim> --repo . preflight`, or
   `<literal-shim> --repo . show`.
   Never persist a saved prefix that ends at `axon-state.cmd --repo .`.
   Do not persist prefixes ending in `approval`,
   `cancel`, `archive`, or `ship`, nor in `continue`, `resume`, `lease`, or
   `transition` because a later `--force` suffix can materially change their
   effect. Those calls retain one-time host approval. Never save a bare Python
   interpreter, `git`, `gh`, or `glab` rule. Fetch/worktree commands use their
   own narrow categories; push/merge/ship/destructive commands keep platform
   approval.

**Codex-specific note.** Codex matches allow-rules statically. A versioned
plugin-cache path changes on upgrade and invalidates the saved rule, so prefer
the stable common-bundle path when installed. An unexpanded variable or chained
command also forces a new prompt. See
`platforms/codex/sandbox-behavior.md` for the full Codex sandbox model and one-time trust
setup instructions.

**Cursor-specific note.** Cursor Agent Shell often cannot **exec** a path outside
the workspace (including `~/.axon/cursor/axon/scripts/axon-state.cmd`) even when
the file is already executable — the symptom is `(eval):1: permission denied`,
not a missing `+x`. Prefer `bash <literal-shim> …` (auto-allowed via the shared
classifier); use unsandboxed/`all` only when you must invoke the shim path
directly. On Cursor, SessionStart may inject `<AXON-CURSOR-STATE-INVOKE>` with the
copy-paste bash line — use it before bare `<AXON-STATE-CLI>` exec. See
`platforms/cursor/sandbox-behavior.md`. Cursor classifies shell via
`beforeShellExecution` → `cursor-before-shell` → the same `pre-tool-use`
classifier as Claude — do not assume Cursor has only static allow-rules. Spoiled
would-allow commands map to Cursor **`deny`** + `agent_message` (agent retries
bare — the user is not asked). Claude marketplace
`~/.claude/plugins/cache/<repo marketplace>/axon/<version>/` is a free read root
for `ls`/`cat`/… when that version has an anchored `scripts/axon-state.cmd`.

This matters because the plugin ships a `PreToolUse` hook (`hooks/pre-tool-use`) that classifies
canonical `scripts/axon-state.cmd` calls without any `settings.json` edit. It auto-approves only
the explicitly recognized, local-safe state verbs. **Routine `policy check`, `policy propose`
(including `--remote` on propose — may `ls-remote`/fetch/provider-query read-only, never ship
or open an MR), and `approval` for any gate except `userReadiness` are auto-allowed** — AXON
semantic confirmations still apply; this only drops the host shell prompt. Operations that still
pass through to the host approval flow include task `create`, `userReadiness` approval, verify
evidence record, `ship` / MR creation, `policy rule`/`event` mutation, and other
network/retry/config-git verbs. Direct interpreter calls receive the same verb-aware
classification only when they resolve to this plugin's real `task_state.py`. Unknown and future
verbs fail closed to host approval.

The hook stops auto-approving when a call is chained, piped, redirected, backgrounded, contains
command substitution, or contains an unquoted glob. When the **first segment would have been
auto-approved bare**, the hook returns an advisory **`deny`** with a reason telling the agent to
re-issue one bare command (state wording for state CLI; slicer wording when the tail only trims
output; otherwise a generic spoil message). When the first segment would **not** have been
auto-approved, the hook falls through silently and the host asks as usual. Following the literal
single-call rules keeps safe routine probes prompt-free without granting effect or network
execution.

**No-duplicate-confirm rule (cross-ref).** Same rule as `axon:interaction-contract`'s HARD-GATE 3:
a satisfied scope/spec/plan/mode/ship-level selection (or an explicit flag standing in for it)
authorizes that exact step once; commands and skills reading/writing state through this CLI must
not re-ask the same go-ahead again downstream.

