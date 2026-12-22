# task-state — engine and git
Loaded on demand from skills/task-state/SKILL.md.

## Git subprocess trust boundary

The state engine treats inherited environment, executable lookup, and
pre-existing repository Git configuration as untrusted. Its hermetic Git
adapter scrubs or shadows those execution surfaces before each command.
It is not an OS sandbox: `.git` metadata must remain stable for the duration of
one engine Git call. A concurrently active process running as the same user can
replace configuration, refs, the index, or objects after inspection and is
outside this boundary. Do not claim that advisory lock files or after-the-fact
hash checks close that race; deployments needing that adversary model must run
AXON in an OS sandbox or replace command-line Git with a non-executing library.

## Engine source and targeted verification

`scripts/task_state.py` is the stable CLI façade. Load the smallest relevant implementation
surface first:

| Concern | Source | Focused test |
| --- | --- | --- |
| Constants, task-id/external-ref validation, slugging | `scripts/axon_state/core.py` | `tests/test_core.py` |
| Unicode terminal width and tables | `scripts/axon_state/rendering.py` | `tests/test_rendering.py` |
| Cross-cutting state, Git, journal, lease, lifecycle, parser | `scripts/task_state.py` | `tests/test_task_state_*.py` |
| Command/skill prose contracts | `commands/`, `skills/` | `tests/test_contract_*.py` |

Use the standard-library runner from a source checkout's repository root. The following are
alternatives: select exactly one line, replace any placeholder with literal changed-file paths,
and issue it as one bare tool call:

Windows fast:

```text
py -3 plugins/axon/scripts/run_tests.py fast
```

Windows affected:

```text
py -3 plugins/axon/scripts/run_tests.py affected --changed <literal-changed-files>
```

Windows slow:

```text
py -3 plugins/axon/scripts/run_tests.py slow
```

Windows all:

```text
py -3 plugins/axon/scripts/run_tests.py all
```

Unix/macOS fast:

```text
python3 plugins/axon/scripts/run_tests.py fast
```

Unix/macOS affected:

```text
python3 plugins/axon/scripts/run_tests.py affected --changed <literal-changed-files>
```

Unix/macOS slow:

```text
python3 plugins/axon/scripts/run_tests.py slow
```

Unix/macOS all:

```text
python3 plugins/axon/scripts/run_tests.py all
```

Windows serial:

```text
py -3 plugins/axon/scripts/run_tests.py all --jobs 1
```

Unix/macOS serial:

```text
python3 plugins/axon/scripts/run_tests.py all --jobs 1
```

`affected` is conservative: an unknown or cross-cutting file selects `all`. Focused/fast tests are
appropriate during implementation; run `all` before review or completion. Do not run the source
test runner from an installed common bundle.

Every tier above splits the suite across worker processes by default (one per core, minus one),
sharding by **test** rather than by file. Pass `--jobs N` to pick the width yourself. `--jobs 1`
is not "a pool of one" — it is the plain serial path, unchanged, and it is what to reach for when
a failure might be the sharding rather than the test. A run started by another run defaults to
serial on its own, so a suite that shells out to the runner cannot fan out recursively.

Run commands from the repository root unless a command explicitly passes `--repo`.
By default `/project init` registers the current workspace, so state lives at
`<workspace>/.planning`. An explicitly configured control worktree can register another root.
To inspect the resolved root, replace the placeholder in memory and issue one bare tool call:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . root
```

