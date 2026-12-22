# API Backend for Delegated Cloud Stages

## Overview

The API backend executes delegated AXON stages (`write` and `explore`) locally using
Claude Code CLI (`claude --safe-mode --restricted --print`) inside a disposable, isolated Git checkout
authenticated via an Anthropic API key (`ANTHROPIC_API_KEY` or configured environment
variable). It operates without requiring macOS Terminal, browser sessions, or claude.ai
web authentication.

## Configuration & Readiness

Cloud backend and credential sources are configured per AI host:

```text
cloud set --field backend --value api --host <id>
```

```text
cloud set --field apikey --value env:ANTHROPIC_API_KEY --host <id>
```

- `backend`: `session` (default) or `api`.
- `apikey`: Named environment variable in `env:NAME` format. Stored only as the variable
  name, never the secret value.
- Writes for `backend` and `apikey` require `--host <id>`.

Check status with `cloud get --host <id> [--json]`. It reports the backend, key source,
presence, and local validation status. Optional live validation:

```text
cloud get --host <id> --live
```

Live validation makes exactly one API models request; it is never run implicitly.

## Runner Command

Build the brief with `cloud brief … --host <host-id>`: on backend `api` that lifts the 20000/40000-char
session paste cap (a 400000-char runaway guard stays), so a long spec and plan still fit.

The API execution runner handles both `write` and `explore` kinds across all purposes:

```text
python3 <literal-axon-root>/scripts/cloud_api.py run --repo <repo-root> --host <host-id> --brief <brief-file> --verify <verify-file> --kind <kind> [--nonce <nonce>] [--purpose <purpose>] [--head <head-sha>] [--scope <file-scope>] [--doc-out <output-file>] [--findings-out <findings-file>] [--out <patch-or-report-out>] [--delete-brief]
```

Replace `<kind>` with `write` or `explore`; `<purpose>` is `spec-check`, `plan-author`,
`plan-review`, `review`, `verify`, or `research`.

The API runner is not bound by `waitBudgetMinutes` (session-only); optional caps: `AXON_API_WORKER_TIMEOUT` (minutes; on expiry a clean in-scope partial diff is saved to `<out>.partial.patch`, never applied) and `AXON_API_VERIFY_TIMEOUT` (minutes per verification command, default 60).

## Isolation & Execution Pipeline

1. **Filtered Source Snapshot:** Materializes tracked committed and tracked dirty source into
   a disposable Git directory with fresh Git metadata. Untracked files are rejected before
   dispatch. No `.planning/`, credential files, or historical Git objects are cloned.
2. **Environment Filtering:** The subprocess inherits only the target API key (passed as
   `ANTHROPIC_API_KEY`), model/effort, and system essentials. All other provider and cloud
   tokens are purged.
3. **Execution & Proof:** Runs `claude --safe-mode --restricted --print` with allowed tools and
   timeouts. Safe mode disables all customizations (CLAUDE.md, skills, installed plugins, hooks,
   MCP servers, custom commands and agents, output styles) while auth, model and built-in tools
   work normally, so the `--tools` list is honored. `--bare` was dropped (measured 2026-11-30):
   it sets `CLAUDE_CODE_SIMPLE=1`, which removed every named tool except Bash and Read, so
   explore runs had no WebFetch/WebSearch/Glob/Grep. The prompt therefore names the source guides.
   Auth stays API-key-only: the CLI documents no separate switch for it, so the runner relies on
   `ANTHROPIC_API_KEY` taking precedence over any claude.ai login, never runs without that key
   (readiness refuses a missing key), and gives the worker a temporary `HOME` and an allowlisted
   environment with no OAuth, Bedrock or Vertex variables.
   Every run gets Read/Glob/Grep and allowlisted Bash; `write` adds Edit/Write; `explore`
   adds WebSearch/WebFetch (TASK-410). A `write` run has no web access, so research first.
   Provenance is runner-held and recorded directly.
4. **Output Verification:**
   - `explore`: Output reports are validated for purpose-specific contracts (`DOC-SHA256`,
     `REVIEWED-HEAD`, findings, or verdicts). No source files are modified.
   - `write`: Generates a unified diff patch including newly created files. Validates scope
     boundaries, checks for secret leakage, verifies against caller snapshot, tests with
     `git apply --check`, applies with `--unidiff-zero`, and verifies file hashes with
     `cloud_launch.py verify-applied`.
5. **Cleanup:** Disposable checkouts, temporary environments, and metadata are cleaned up
   in all exit paths.

## Coordinator Invariants

All approvals, task transitions, leases, git pushes, PR/MR creation, and `/axon:ship`
remain strictly coordinator-owned on the primary host. The API runner never modifies
planning state or commits to persistent project branches directly.
