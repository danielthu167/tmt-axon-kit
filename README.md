# tmt-plugins-official

> Version: `1.185.14-beta`
> Release date: 2026-12-22

> **Naming:** the marketplace **identifier** is `tmt-plugins-official` (used in
> `/plugin install axon@tmt-plugins-official`). The **repository** is named `tmt-axon-kit`, so clone
> URLs and local paths below use that name. The plugin identifier stays `axon`.

AI coding tools are fast, but team delivery still breaks when context lives in chat windows,
ownership is unclear, review evidence is scattered, and every assistant follows a different
workflow. Managers see activity, but not a dependable answer to: **who owns the work, what is
blocked, what was verified, and what is safe to ship?**

**AXON Kit** turns AI-assisted coding from isolated conversations into a controlled execution
system. It gives every task persistent state, an accountable owner, an audit trail, approval and
quality gates, and a clear route from request to shipment—consistently across **Claude Code,
OpenAI Codex, GitHub Copilot CLI, Google Antigravity, Cursor, and Gemini CLI**.

> **AXON** = _Agent eXecution & Orchestration Node_ — the unified coordination layer between the
> developer, the AI agent, the source code, and every tool in the workflow. Commands are prefixed
> `/axon:`; run `/axon:axon` to wake the AXON assistant for a friendly, context-aware start.

### Why AXON

- **One workflow across six assistants.** The same commands, state, and review gates run on Claude
  Code, Codex, Copilot, Antigravity, Cursor, and Gemini CLI.
- **Fewer redundant prompts.** A command invocation or returned selection authorizes its exact
  routine action. AXON uses a native picker only when the capability is callable, falls back to a
  lossless numbered-text menu, and asks again only for a genuinely high-impact decision.
- **Control.** Scope, approvals, isolated branches/worktrees, review, verification, and ship gates
  keep speed from becoming uncontrolled change.
- **Continuity.** State, decisions, progress, and evidence survive session changes, context
  compaction, handoffs, and switching AI assistants.
- **Visibility.** Owner, last actor, Jira/custom reference, progress, blockers, and audit history
  make engineering work understandable beyond the active chat window.
- **Personal and team.** `.planning` can stay **local** (fast, single machine) or sync over a **Git
  remote** (personal backup _or_ a shared team planning repo — the same mechanism, no extra concept).
- **Linked to your tracker.** Each task carries an optional external id (Jira/custom, e.g. `IOT-123`)
  for easy audit and tracking; commands accept either the canonical task id or the alias.
- **Fewer mistakes, less overlap.** Branch/worktree isolation, review/verify/ship gates, and small,
  continuous planning commits keep changes auditable and easy to revert.
- **Token-efficient.** Only the task and artifacts needed for the current step are loaded.

Flow: `Request → AXON coordinates → Plan → Execute → Review/Verify → Ship → Audit`.

## Requirements

- **Python 3**, **Bash**, and **Git** — required (the task-state engine and hooks).
- **Node.js** — only for the `brainstorming` visual companion (optional).
- **Host CLI/app** — AXON installs *into* an existing assistant; it does not install the assistant.
  The **marketplace-managed** hosts (Claude Code, OpenAI Codex, GitHub Copilot CLI) require their
  CLI on `PATH` **at install time** — the wizard shells out to `<host> plugin …`, so a missing CLI
  fails with `Command not found: <host>`. The **thin-adapter** hosts (Cursor, Antigravity, Gemini
  CLI) only write adapter files; you need the tool to *use* the commands, not to install them.
- POSIX (macOS/Linux) is the supported runtime; on Windows the SessionStart hook and the state
  lock fall back to best-effort paths (see `docs/vi/06-architecture.md`).

## Install

Clone the repository; the host sections below install from that local clone:

```bash
git clone https://github.com/danielthu167/tmt-axon-kit.git
```

### Claude Code

First install the Claude Code CLI (it provides the `claude` command) by following Anthropic's
official install docs, then verify `claude --version` before running the wizard.

Use the absolute path to the clone:

```text
/plugin marketplace add /absolute/path/to/tmt-axon-kit
/plugin install axon@tmt-plugins-official
```

> **Namespace + new session:** every command is prefixed `/axon:` (e.g. `/axon:discuss`,
> not `/discuss`). After installing or updating, **open a new Claude Code session** for the commands
> to appear; type `/axon:` to autocomplete the list.

> **Updating:** every build keeps the version `1.0.0-beta`, so `/plugin update` may keep the cached
> copy. To pick up a new pull, reinstall and start a new session:
>
> ```text
> /plugin uninstall axon
> /plugin install axon@tmt-plugins-official
> ```

Claude Code can also add the marketplace straight from the URL:
`/plugin marketplace add https://github.com/danielthu167/tmt-axon-kit`.

### OpenAI Codex

First install the Codex CLI (it provides the `codex` command) by following OpenAI's official install
docs, then verify `codex --version` before running the wizard.

Run the canonical installer from the local marketplace clone:

```bash
python3 /absolute/path/to/tmt-axon-kit/plugins/axon/scripts/install_wizard.py --host codex --mode global --yes
```

The wizard refreshes the Codex native-plugin registration and, only after that succeeds, mirrors the
executable runtime to the release-stable path `~/.axon/codex/axon`. If the Codex CLI is unavailable,
the wizard prints the underlying native-plugin commands but does not claim the stable runtime was
created; install the CLI and rerun the same wizard command.

Start a new thread, then invoke the shared command router or ask in natural language:

```text
$menu project init
$tasks
$execute TASK-1
```

Codex already displays the plugin namespace as `AXON Kit:`, so bundled skills use short command
names. In the Codex App, type `/` or `@` and search for `Discuss`, `Plan`, or `Execute`:

```text
/discuss
@discuss
$discuss TASK-1
$plan TASK-1
$execute TASK-1
```

### Google Antigravity

Open a terminal in the project you want to use, then run:

```bash
python3 /absolute/path/to/tmt-axon-kit/plugins/axon/scripts/install_antigravity.py --target /absolute/path/to/project
```

The installer shows the current project path and asks for confirmation before changing anything.
It then merges a marked TMT block into `GEMINI.md`, refreshes the shared runtime under the user's
AXON common home, and generates local workflows. Reload Antigravity, then call the assistant
with `/axon`, use the `/axon` menu, or run a namespaced workflow such as `/axon-project`,
`/axon-task`, or `/axon-execute`.

Generated `.agent/` content is added to the repository's local `.git/info/exclude`, not the shared
`.gitignore`. If the installer creates a new `GEMINI.md`, that file is locally excluded too.
Existing or already tracked `GEMINI.md` files remain under the project's normal Git policy.

See [platform installation and compatibility](docs/vi/10-platform-support.md).

### Cursor

```bash
python3 /absolute/path/to/tmt-axon-kit/plugins/axon/scripts/install_cursor.py --target /absolute/path/to/project
```

After reloading Cursor, call the assistant with `/axon`. Other workflows keep the
`/axon-*` namespace.

The installer keeps generated AXON files local through `.git/info/exclude`; it does not modify the
shared `.gitignore` or remove existing Cursor rules/commands. Reload Cursor after installation.

### Gemini CLI

Install the distinct Gemini CLI adapter into the current project:

```bash
python3 /absolute/path/to/tmt-axon-kit/plugins/axon/scripts/install_gemini.py --target /absolute/path/to/project
```

It installs `.gemini/commands/` plus a scoped `GEMINI.md` block. Gemini CLI custom commands use TOML
(`axon.toml`, `axon-*.toml`); the installer removes only AXON-owned Markdown legacy commands.
Run `/commands reload` or start a new Gemini CLI session after installation.

Optional local host smoke diagnostics need no credentials or network:

```bash
python3 plugins/axon/scripts/platform_smoke.py
```

### GitHub Copilot CLI

First install the GitHub Copilot CLI (it provides the `copilot` command); it needs Node.js 22 or
newer:

```bash
npm install -g @github/copilot
```

Then verify it is on your `PATH` by running `copilot --version`.

> **Windows:** open a **new** terminal after installing so `PATH` refreshes before running the
> wizard. Windows remains best-effort (see Requirements).

Run the canonical installer from the local marketplace clone:

```bash
python3 /absolute/path/to/tmt-axon-kit/plugins/axon/scripts/install_wizard.py --host copilot --mode global --yes
```

The wizard uses Copilot's native plugin manager, then mirrors the executable runtime to the
release-stable path `~/.axon/copilot/axon`. If the Copilot CLI is unavailable, the printed manual
plugin commands are only a fallback hint; rerun the wizard after the CLI is available to finish
creating the stable runtime.

Start a new Copilot CLI session. Choice transport still follows callable runtime capability
detection; the numbered text fallback is correct when no native picker is exposed.

### VS Code Copilot Chat (optional)

Install all AXON command prompts in the current command catalog for the VS Code default profile
from the marketplace clone:

```bash
python3 /absolute/path/to/tmt-axon-kit/plugins/axon/scripts/install_wizard.py --host vscode-chat --yes
```

This installs prompt adapters, not an additional canonical AI host, and is separate from the
Copilot CLI integration. It does not require the `copilot` CLI and is not included in `--host all`.
The `/axon` front door remains available alongside command prompts such as `/axon-execute`,
`/axon-plan`, and `/axon-tasks`. Rerun the command to refresh them. Reload the VS Code window if
needed. In VS Code Chat, select the **Local** chat harness; these prompts are available only when
Local is selected.

## Quick use

Not sure where to start? Wake **AXON**, the friendly front door — it greets you, reads the project
context, checks unfinished tasks, and suggests the next move (read-only, never auto-mutates):

```text
/axon:axon
/axon:axon "what should I do next?"
```

Run a complete task:

```text
/axon:project init
/axon:task new "Add invoice PDF export"
/axon:discuss TASK-1
/axon:plan TASK-1
/axon:execute TASK-1
/axon:review TASK-1
/axon:ship TASK-1
```

`/axon:project init` stores state at `<current-workspace>/.planning` by default. Use
`/axon:project info` to show the exact path; a separate control worktree is opt-in through
`--control-path <path>`.

Run a full task end-to-end with one command (stops at review, never ships):

```text
/axon:orchestrate "Add invoice PDF export" --autonomous --until review
```

Run a small, clear change:

```text
/axon:do "Fix invoice date formatting"
```

Run one tiny untracked fix:

```text
/axon:quick "Fix typo in login error message"
```

Resume unfinished work:

```text
/axon:tasks
```

Explore a new idea without changing the active task:

```text
/axon:explore "Should we replace REST with GraphQL?"
```

Show the read-only project dashboard:

```text
/axon:report
```

Run a context-isolated review from one or all perspectives:

```text
/axon:review TASK-1 --independent --perspective qa
/axon:review TASK-1 --independent --all
```

`.planning` is a separate Git repository. By default it is **local** and auto-commits each completed
planning mutation; turn auto-commit off with `config-git --auto-commit off`. To share or back up
planning state, switch to **remote** sync at init (`project init --sync remote --remote <url>`) or
later (`config-git --sync remote --remote <url>`): the engine fetches and rebases onto `origin/main`
before each mutation and pushes after committing (never force-push). Remote sync requires auto-commit
on; disabling it needs `config-git --sync local --confirm-disable-remote`. A committed-but-unpushed
commit is recoverable with `sync --retry-push` (HEAD unchanged) or `sync --resume-after-rebase`
(after you rebased) — neither replays the mutation. Local recovery inspection is available through
`planning-git status|log|diff|verify|restore-preview`. Delete/tombstone, relation graphs, and
submodule mode are not included.

## Documentation

Documentation (in Vietnamese) is available in [`docs/`](docs/README.md):

- [Vietnamese landing and quick use](docs/vi/README.md)
- [Overview](docs/vi/01-overview.md)
- [Getting started](docs/vi/02-getting-started.md)
- [Workflows](docs/vi/03-workflows.md)
- [Task management](docs/vi/04-task-management.md)
- [Command reference](docs/vi/05-commands.md)
- [Architecture](docs/vi/06-architecture.md)
- [Parallel & team](docs/vi/07-parallel-and-team.md)
- [Context & token](docs/vi/08-context-and-token.md)
- [Detailed command flows](docs/vi/09-command-flows.md)
- [Platform support: Claude Code, Codex, Copilot, Antigravity, Cursor, Gemini CLI](docs/vi/10-platform-support.md)

## Contributing

Contributions are welcome: open a pull request against `main`
(see [`CONTRIBUTING.md`](CONTRIBUTING.md)). Report security problems
privately as [`SECURITY.md`](SECURITY.md) describes.

## License

[Apache License 2.0](LICENSE). Copyright 2026 Thu Tran (TMT Electronic). The TMT and AXON names
and logos are not covered by the license; see [`NOTICE`](NOTICE). Third-party components keep
their original licenses and attribution; see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

## Support

Issues and questions: <https://github.com/danielthu167/tmt-axon-kit/issues> · contact@tmtelectronic.com

## Beta

`1.0.0-beta` is a pre-release. Commands and data structures may change before the stable release.
