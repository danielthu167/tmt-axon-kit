# Cursor Sandbox & Permission

AXON Kit behavior notes specific to Cursor Agent.

## Auto-approval via `beforeShellExecution` hook

`install_cursor` / `install_global` merges a user-global entry into
`~/.cursor/hooks.json` that runs `hooks/cursor-before-shell`. That adapter
invokes the **same** Claude `hooks/pre-tool-use` classifier (no second
allowlist) and maps the result to Cursor's permission envelope:

| Claude `permissionDecision` | Cursor stdout |
| --- | --- |
| `allow` | `{"permission":"allow"}` |
| `deny` (advisory hygiene) | `{"permission":"deny","agent_message":…}` |
| empty / passthrough / errors | `{"permission":"ask"}` |

The AXON entry uses `failClosed: false`. Hook failures fail open to host ask;
they do not block the Agent session.

Allow scope matches Claude parity:

1. **Local-safe AXON state CLI** through `scripts/axon-state.cmd` or canonical
   `scripts/task_state.py` (verb-aware, fail-closed), including when agents wrap
   the shim as `bash <shim> …` / `sh <shim> …`. Prefer the bash wrap under Cursor
   Agent Shell: the sandbox often returns `permission denied` on a **direct**
   exec of a shim that lives outside the workspace (for example
   `~/.axon/cursor/axon/scripts/axon-state.cmd`), even when the file is already
   `+x`. That is sandbox path-exec policy, not a missing chmod. Direct exec of
   the shim needs unsandboxed/`all` permissions. Routine verbs include `planning-git`,
   `checkpoint`, `research log`, `plan-review`, `journal`, **`policy check`**,
   **`policy propose`** (including `--remote` / `--target-branch` on propose only —
   may probe remotes read-only; never ships or opens an MR),
   and **`approval` for every gate except `userReadiness`**. High-impact verbs
   (`ship`, `cancel`, `archive`, `create`, `userReadiness` approval, verify
   evidence record, `policy rule`/`event` mutations) still ask. Any non-propose
   verb with `--remote` still asks.
2. **Read-only git** (`status`, `log`, `diff`, `branch`, `rev-parse`, `show`,
   listing `remote`, `merge-base`, `rev-list`, narrow fetch) including one safe
   `git -C <repo|/.worktrees/…>` peel, plus **`git worktree add|remove` only under
   `.worktrees/` or `worktrees/`**.
3. **Read-only file/search** (`ls`, `cat`, `head`, `tail`, `grep`, `rg`, `find`,
   `wc`) when every path stays inside the repo or AXON install area (running
   plugin root, versioned plugin-cache siblings, `~/.axon/<host>/…` bundles,
   **and** `~/.claude/plugins/cache/<repo marketplace>/axon/<version>/` when that
   version has an anchored `scripts/axon-state.cmd`); bare **`pwd`** / **`date`**
   (no args).
4. **`python3 /tmp/axon-*.py`** (and `python` / `py -3`) — AXON temp helpers only.
5. **Canonical test runner** — `python3 …/plugins/axon/scripts/run_tests.py`
   via bundle `same_file` **or** a realpath under the repo / `.worktrees` /
   `worktrees` whose portable suffix is that path. Allowed targets: tiers
   `fast|slow|all`, `affected --changed <repo-paths>`, **or** one+ realpath
   `.py` files under `plugins/axon/tests/` (plus `--jobs` / `--require-clean`).

**NOT auto-approved:** `git commit` / `push` / `merge` / `checkout` / `reset` /
`rebase`, `git --git-dir`, `git -C` outside repo/worktrees, `git worktree`
outside `.worktrees/`, bare `python3` / `python3 -c`, `python3 -m unittest`,
`run_tests.py --help`, paths outside `plugins/axon/tests/` for file-list mode,
`gh` / `glab`, `rm` / `mv`, generic writes. **Chained / piped / redirected /
backgrounded** commands whose first segment *would* have been auto-allowed get
an advisory **`deny`** + `agent_message` (agent retries bare — Cursor does not
ask the user). Chains whose first segment was never free still **`ask`**. Cursor
**Write/Edit** file prompts are not a shell hook — those prompts do not
disappear when shell auto-allow widens.

AXON semantic confirmations (ship, cancel, scope/spec gates) are unchanged —
this only reduces **platform** shell prompts.

## SessionStart (`<AXON-CURSOR-STATE-INVOKE>`)

When Cursor sets `CURSOR_PLUGIN_ROOT`, the SessionStart hook may inject
`<AXON-CURSOR-STATE-INVOKE>` with a copy-paste `bash ~/.axon/cursor/axon/scripts/axon-state.cmd …`
line (only when that bundle shim exists on disk). Use that line for routine state verbs.

Decision ladder:

1. **Hook auto-allow** — bare or `bash`-wrapped calls the classifier recognizes may skip the
   user shell prompt; this does not override sandbox path-exec policy.
2. **Sandbox path-exec** — direct bare exec of a shim outside the workspace often returns exit
   **126** / permission denied even with `+x`; this is not fixed by chmod.
3. **Bash wrap** — `bash <literal-shim> …` is the default first retry on Cursor (SessionStart
   block and `invocation-hygiene.md`; the shared digest has no room for a seventh rule).
4. **`required_permissions: all`** — only after bash wrap still fails, or when direct exec is
   genuinely required.

`<AXON-STATE-CLI>` in the same payload is for hook realpath matching; using the plugin-cache
path as the **first** invoke on Cursor is an anti-pattern — prefer the SessionStart bash line
and the stable common bundle.

## Install & reload

After `python3 plugins/axon/scripts/install_cursor.py --global --yes` (or a
project install that refreshes the common bundle), confirm
`~/.cursor/hooks.json` points at
`~/.axon/cursor/axon/hooks/cursor-before-shell`. Reload Cursor (or check the
Hooks settings / Hooks output channel). Foreign hook entries are preserved;
corrupt `hooks.json` refuses merge instead of overwriting.

## Invocation hygiene

Same rules as Claude: literal common-bundle shim path, one bare command per
tool call, no chain/pipe/redirect/substitution. See
`skills/task-state/references/invocation-hygiene.md` § "Invocation hygiene". A live Claude Code
plugin-marketplace cache copy of the same shim
(the absolute path under `/Users/<you>/.claude/plugins/cache/<marketplace>/axon/<version>/scripts/axon-state.cmd`
— write it absolute, not `~/...`: the matcher does not expand `~`)
is also recognized, so invoking that copy from a Cursor session auto-allows
the same way as the common-bundle path. `<marketplace>` here is specifically
the marketplace this repo's own `.claude-plugin/marketplace.json` declares —
not any marketplace directory the Claude Code cache happens to hold.

**Cursor Agent Shell — state CLI:** prefer
`bash /Users/…/.axon/cursor/axon/scripts/axon-state.cmd --repo . <verb> …`.
A bare `/Users/…/.axon/cursor/axon/scripts/axon-state.cmd …` often fails with
`(eval):1: permission denied` under the sandbox even when the shim is executable;
retry with the bash wrap (auto-allowed) or request unsandboxed/`all` for direct
exec. Do not treat chmod as the fix.

If Cursor exposes saved command rules, use only verb-scoped narrow prefixes
(`… status`, `… preflight`, `… show`). Never persist a saved prefix that ends at `axon-state.cmd --repo .`.

## Smoke note

When Cursor asks for approval on routine state calls that the classifier allows, check in this
order (TASK-320):

1. **Is the registered hook file there?** Open `~/.cursor/hooks.json` and confirm the
   `beforeShellExecution` command is `~/.axon/cursor/axon/hooks/cursor-before-shell` and that the
   file exists. A command pointing anywhere else — in particular into a temp directory — means the
   hook never runs, and with `failClosed: false` Cursor falls back to asking for every command.
   Running AXON's installer tests without a `CURSOR_HOOKS_HOME` of their own produces exactly
   this state; `run_tests.py` redirects that variable, so run the suite through it. Repair with
   the install command above, then reload Cursor. The installer writes the path fully resolved
   (`/Users/<you>/.axon/…`), not with `~`.
2. **Does the classifier allow the exact command?** Feed the command to
   `hooks/cursor-before-shell` as `{"command": "…"}` on stdin and read `permission`. Routine verbs
   such as `plan-review … record … --findings N` and `explore commit-note <note>` return `allow`.
3. **Run the acceptance shape** with the Hooks output channel visible:

   ```text
   bash <literal-axon-root>/scripts/axon-state.cmd --repo . plan-review <literal-task-id> record --status PASS --by plan-reviewer --findings 0
   ```

   Use a throwaway task in a scratch control root; the command records a real verdict. No approval
   card is expected.

If a card still appears after 1–3, note which hook event fired. Should live Agent Shell skip
`beforeShellExecution` and only hit `preToolUse`, do **not** register `cursor-before-shell` under
`preToolUse` unchanged: Cursor accepts `"ask"` on that event but does not enforce it, so every
high-impact verb would proceed silently. That event needs a separate adapter that maps every
non-allow result to `"deny"`.

## Sandbox error handling

Apply the same classification from `platforms/codex/sandbox-behavior.md`
§ "Sandbox error classification" and per-tool fallback from
`skills/task-state/references/sandbox-errors.md` § "Sandbox / tool-not-available error handling".
