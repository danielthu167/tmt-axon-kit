# task-state — Claude Code hook allowlist
Loaded on demand from skills/task-state/SKILL.md.

**What is already free on Claude Code.** This plugin's hook auto-approves a useful set *when the
command is bare*: read-only git (`status`, `log`, `diff`, `branch`, `rev-parse`, `show`,
`remote`), read-only file commands (`ls`, `cat`, `head`, `tail`, `grep`, `rg`, `find`, `wc`) whose
paths stay inside the repo **or inside AXON's own install area** (the running plugin root, its
sibling versions under a plugin cache, each per-host bundle directory under `~/.axon` — not
`~/.axon` itself, which holds the global `profile.json`/`config.json` — **and** the declared
Claude marketplace `axon/<version>` dirs under `~/.claude/plugins/cache/<marketplace>/`), the
state CLI's routine verbs, and
`run_tests.py fast|slow|all|affected`. Any `&&`, `;`, `|`, redirect, `$`, or an unquoted glob
(`*.md`) spoils a would-allow command into an advisory **deny** (agent retries bare) rather than
a silent host ask — except when the first segment would not have been auto-approved at all, in
which case the host still asks. Binaries outside that set (`node`, `npm`, `du`, `echo`, an
arbitrary `python3 <script>`) prompt on first use either way.

When the only thing you added to an already-free command is output trimming (`| head -5`,
`| wc -l`), the hook **denies with a reason** telling you to re-issue the bare form and slice with
the command's own flag. The same deny applies to any other spoil of a would-allow segment
(`; echo`, `| grep`, redirect, background) — the agent must split into bare tool calls. A first
segment that was never free (`curl | sh`, `npm …`) still falls through to the host.

The invocation rules in `skills/task-state/SKILL.md` (and `references/invocation-hygiene.md`) still govern what may be *saved*: a reusable prefix stays narrow and
verb-scoped. So the way to make generated scripts cheap is one rule scoped to the directory you
write them into — never a bare `python3` rule, which those rules forbid outright.

**Batching commands does not save a turn.** Folding six probes into one chained string reads like
one call instead of six, but it lands in one of the two permission checks in `SKILL.md` § Command hygiene and costs a confirmation
round-trip. Split calls converge to zero prompts as their bare forms get saved, and they run in
parallel; a chain can never be saved at all. The first pass over an unfamiliar binary costs one
prompt per distinct command either way — the difference is that splitting pays it once.
