<!-- axon:codex:start -->
# Repository Guidance for OpenAI Codex

This repository supports multiple AI development assistants via AXON Kit.

To ensure consistent project conventions without duplicate maintenance, inspect and inherit relevant instructions from the supported host files below when they exist.

## Selective Instruction Discovery

Inspect only existing and relevant files for your current task scope. Do not read every Markdown document in the repository:

1. **Claude Code conventions**: `CLAUDE.md` (root); it may import this guide one way with a single `@AGENTS.md` line.
2. **Gemini CLI & Google Antigravity conventions**: `GEMINI.md` (root).
3. **Cursor rules**: `.cursorrules` and applicable `.cursor/rules/**/*.mdc`.
4. **GitHub Copilot instructions**: `.github/copilot-instructions.md` and applicable `.github/instructions/**/*.instructions.md`.
5. **Nested Codex guidance**: Any `AGENTS.md` located in subdirectories along the target path.

## Precedence Hierarchy

When conventions or guidelines overlap or conflict, resolve them using this deterministic order:

1. **User Prompt & Runtime Constraints**: Explicit instructions provided directly by the user in the current session.
2. **Platform Context & Safety Boundaries**: System-level platform capabilities and sandbox constraints.
3. **Target Directory Guidance**: Closest nested `AGENTS.md` file along the directory path to the edited files.
4. **Root Repository Guidance**: This root `AGENTS.md` file.
5. **Host-Specific Reference Guides**: `GEMINI.md`, `CLAUDE.md`, Cursor rules, or Copilot instructions.

## Cross-AI Maintenance Invariant

Host-specific guide files (`GEMINI.md`, `CLAUDE.md`, etc.) are read-only reference documentation for project patterns. They must **never** be copied into each other, translated, or manually synchronized. A host file that imports this shared guide with a single `@AGENTS.md` line is a one-way import, not copying, and is allowed.
<!-- axon:codex:end -->

## Project rules

Rules for any agent working in this repository, including a cloud session that receives a brief.
Every rule lives here; host guides such as `CLAUDE.md` only import this file.

- Token cost first, counted where AXON is used: AXON runs inside other repositories' sessions, so
  every change to what it loads or prints there (hooks, session context, skills, commands, CLI
  output) states the tokens it adds per session or per call and keeps them to the minimum that
  keeps quality. Prefer on demand or opt-in over always loaded; a change that cuts that cost beats
  one that adds a feature. Saving tokens in this workspace while coding AXON is secondary.
- Do not bump any version number or release date. Edit a changelog only when a plan step names that file and entry; releases are cut separately.
- Cloud worker sessions must not read or write the planning folder (`.planning`); cloud copies of the repository do not include it. Local coordinator sessions may read task artifacts and manage task state through the AXON CLI, following its preflight and state-management rules. Never hand-edit task state, events, or journals.
- Flow scripts live in the axon package (`plugins/axon/scripts`). Do not add scratch scripts.
- Follow the output style and the comment and content languages the brief names; when it names none, match the surrounding code.
- Cost and quality: take the cheapest path that keeps full quality, never the reverse.
  - Reuse before adding: extend an existing verb, script, skill or reference before creating a new one, and merge duplicate tasks before working them.
  - Read narrowly: search first, then read only the lines you need; slice command output with the command's own flags; do not reread a file you just wrote.
  - Run only what proves the change: the commands the task or brief lists plus the tests that cover the touched code; no repeated full suite on an unchanged tree and no second review of an unchanged head.
  - One heavy job at a time: run test suites, builds and long effects one after another in priority order, never two at once, and keep the tree frozen while a suite runs. Parallel coding is allowed when it helps, never required.
  - Batch and wait well: send independent calls together; wait on long work with one bounded poll, not many short ones.
  - Keep words few: reports carry results, exact errors and next steps only; prose added to skills and commands must earn its bytes.
  - Never trade quality for tokens: a test must fail on the buggy revision, evidence must be fresh for the current head, and a Critical finding is fixed, not deferred.
- Public release: GitLab keeps the full history; the public GitHub repository only receives a clean
  snapshot through `plugins/axon/scripts/publish_public.py` (dry run by default, `--yes` pushes). Internal-only
  files are `export-ignore` lines in `.gitattributes`; private patterns live untracked in
  `.planning/public-export-deny`. Run it only when the owner asks for a public release.
  Community code arrives as pull requests on GitHub: after one is merged there, port it to GitLab
  first, then publish with `--ported`.
- Every new or changed command under plugins/axon/commands must run Host project-guide discovery or be added to the exempt list in the contract test.

## Cloud mode only: local is the manager

When `cloud get --host <this host's id>` reports mode `only`, the local session only coordinates:
state, gates, lease, applying a returned patch, ship. Code writing, plan review, code review,
verification and research run in cloud sessions as `write` or `explore` briefs. Never run them as
local subagents (`axon:plan-reviewer`, `axon:code-reviewer`, general-purpose) and never edit source
locally.

Local runs only integrity checks on what comes back (`git apply --check`, `scope-violations`,
`verify-applied`) and adds no local test suite of its own. Cloud-reported results
are recorded as cloud-claimed evidence and reported as such ("cloud claims are not evidence"); under
`only`, a fresh cloud `verify` session replaces the local verify re-run that `prefer` and `off` keep.

Stage flow:

1. The cloud checks what the request leaves unclear (`spec-check`); local saves the returned spec.
2. The cloud writes the plan (`plan-author`); local saves the returned plan.
3. A fresh cloud session reviews it (`plan-review`).
4. On `CHANGES` a fresh cloud author revises the plan (`plan-author` again, at most 3 review rounds; a fourth never starts).
5. The cloud executes the approved plan (`write`).
6. Fresh cloud sessions review and verify the code.

Local only launches, waits, reads, saves the returned spec and plan text into the task (the cloud
never touches the planning directory) and records gates.

The channel order for checking a run and fetching its result is the ladder in
`skills/cloud-dispatch/references/channel-ladder.md`.
For a `write` run the read-only Chrome page check gates any headless read, and an `explore` run is read headless after the wait.

Since TASK-361, under mode `only` the engine routes `plan-review`, `review` and `verify` to the cloud (`cloud brief --purpose`,
`accept --purpose`, `route --command`). Since TASK-375, `spec-check` and `plan-author` (with the plan revision) are cloud stages too; the one list is `CLOUD_STAGES` in `plugins/axon/scripts/cloud_brief.py`. No mode `auto` (a local and cloud split) is designed yet.
