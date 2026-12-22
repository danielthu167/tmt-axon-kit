# interaction-contract — autonomous
Loaded on demand from skills/interaction-contract/SKILL.md.

## Autonomous — exactly one authorization

`orchestrate` and any `--autonomous` flow take **exactly one authorization** for the whole bounded
run: **Delegation by invocation**. Running the command is the authorization, so show **scope · tasks ·
stop point · budget · timeout · attempts · impact** for transparency and proceed without a confirm
menu. The run never asks a second time. Safety holds because read-only guards refuse up front and
authoring blocks on genuine ambiguity/scope expansion rather than guessing. At ship, an `autonomous`
run reaching an L3 auto-merge skips the final confirm **only** on the fail-closed
`autonomous-permitted` path (provider merge permission + all correctness gates fresh); otherwise the
ship confirm stands, and the engine's `shipGate`/merge-proof binds the merge regardless.

Record the scope approval `by=user` (interactive or delegated). After this, the spec/plan gates
auto-pass and `beforeExecute` is machine-approved for the bounded run (see executing-tasks).

