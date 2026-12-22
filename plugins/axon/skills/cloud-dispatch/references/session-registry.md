# Session registry

`cloud session` keeps the cloud sessions of a task in the ignored `runtime/cloud-sessions.json`.

- Record at launch, in the same step as the launch: `cloud session record TASK --session <id> --url <url> --kind <kind> --nonce <nonce> --state launched`.
- After `wait` or a page `check`, record `running`, `done` or `unknown` with the same `--session`. States: `launched`, `running`, `done`, `closed`, `unknown`.
- `closed` is final; `record` cannot set or undo it.
- `cloud session scan [TASK] [--json]` is offline and read-only. It lists non-closed sessions, oldest first, and flags `orphan` when the task is done, cancelled or discarded. Local never probes a session for it.
- `cloud session close TASK [--session ID] [--reason TEXT]` sets `closed`, `closedAt` and `closeReason`. Closing a closed session is a no-op.
- When a task completes, is cancelled or is discarded, its open sessions close on their own with reason `task-done`, `task-cancelled` or `task-discarded`. If the registry cannot be written, a warning prints and the task state stands; run `scan`, then `close`.
- Close is a registry fact only. It does not archive on claude.ai: the command prints the urls, and the user archives those sessions there (no CLI command archives a cloud session).
