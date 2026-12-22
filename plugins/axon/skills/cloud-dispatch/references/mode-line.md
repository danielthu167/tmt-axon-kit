# Cloud mode line

Fragment: `cloud <mode> (<label>)`, label from preflight `cloud.source` + `cloud.scope`:
`local` -> `project <scope>`, `global` -> `machine <scope>`, `sidecar` -> `repo <scope>`,
`builtin` -> `built-in default`.

Print only when `mode` is not `off`. Print a non-null `warning` whatever the mode. `off` with no
warning prints nothing. The dispatch gate still decides; this line only informs.

Phase split, by mode:
- `prefer`: cloud used when its preconditions pass, else local with the reason. `execute`, `do`,
  `work`, `debug`, `quick`: code writing cloud-or-local. `plan`, `discuss`: exploration
  cloud-or-local. `review`, `verify`, plan-review, spec-check, plan-author: local. Each step,
  no asking: local (one-line reason) for a host-OS build/test (cloud is Linux), device or app
  evidence, or a failed cloud try; `accept` failing only `verify` for a missing platform →
  `accept --local-verify` (keeps nonce, proof, scope and patch checks), verify locally.
- `only`: spec-check, plan-author, plan-review, write, review and verify run in the cloud;
  dialogue, menus, state, gates, lease, apply and ship run local.
- `ship`: all local, any mode.

When this line was printed and the gate returns `local`, print only a `warning` or `reason` the
line lacked, not the gate `line` again.
