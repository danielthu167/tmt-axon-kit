# finishing-a-development-branch — effect drift outcomes
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

  This call can itself detect that another session changed a policy effect between `create-mr`
  and this call. Two additional outcomes, distinct from the `ship create-mr` outcomes below:
  - **Exit 3, `status: "rolled-back"`:** the engine confirmed the drift AND confirmed the just-made
    bump/effect commit was never pushed anywhere — it auto-`git reset --hard`'d it away and moved
    the task back to `step=review`. Nothing to clean up by hand. Read `driftedRules` only for the
    report; then start over from `policy propose` (a fresh fingerprint — never reuse the old one)
    and `ship create-mr` again from scratch.
  - **Exit 2, `status: "block"`, `code: "effect-drift-unrecoverable"`:** drift was confirmed but
    could not be safely auto-recovered (most commonly: the commit already reached a remote).
    **STOP.** Report `driftedRules` and `reason` to the user; do not attempt a manual `git reset`
    on a guess.

