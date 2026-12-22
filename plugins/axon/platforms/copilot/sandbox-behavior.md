# Copilot CLI sandbox and permission behavior

AXON mirrors its marketplace runtime to the release-stable literal root
`~/.axon/copilot/axon`. Prefer its `scripts/axon-state.cmd --repo .` shim when
the path exists; fall back to the current plugin root without blocking.

Copilot's saved-rule mechanism is not assumed from the host name. Detect the
runtime capability. If it is available, use only verb-scoped narrow reusable
prefixes for routine state probes such as `status`, `preflight`, or `show`.
Never persist a saved prefix that ends at `axon-state.cmd --repo .`. Keep
approvals, forced transitions, ship, cancel, and archive as one-time host
approvals. Never trust a bare Python interpreter, `git`, `gh`, or `glab`, and
never auto-approve push, merge, ship, credentials, external writes, or
destructive commands.

## Interaction Contract & Choice Mode

- **Structured Choice:** Copilot CLI currently defaults to `choice_mode="text"`.
  Fall back to a clear numbered text menu for choices. If runtime elicitation
  (`session.ui.elicitation()`) is ever supported by Copilot, verify before activation.
  Using standard numbered menus is fully compliant with AXON's interaction contract.

## Session Orientation & Hooks

- `hooks/session-start` emits top-level `additionalContext` (Copilot CLI SDK format)
  when `COPILOT_CLI=1` is present.
- Session focus context (`--context copilot:<hash>`) will isolate tasks once verified
  on a live Copilot CLI session.

## Improve mode

The session-start hook is unverified on this host. When `preflight` returns
`improve.enabled: true`, AXON's own rough edges (a retry, a gate workaround, a hand-called effect,
a guessed path, a clear optimization) are reported once with
`improve report --kind flow|suggestion --summary "<one line>"` — see
`skills/task-state/references/improve-mode.md`. Engine crashes and lifecycle refusals that are not
caller/usage errors are filed automatically on every host.

## Marketplace & Install

- Marketplace source: registers the repository root containing `.claude-plugin/marketplace.json`.
- Plugin manifest: `plugins/axon/.copilot-plugin/plugin.json`.
- Installer mirrors the runtime to `~/.axon/copilot/axon` via `install_wizard.py`.

The installed common bundle is a runtime bundle and does not contain the AXON test suite. Run
tests only from a source checkout, from its repository root:

```text
python3 plugins/axon/scripts/run_tests.py fast
```

