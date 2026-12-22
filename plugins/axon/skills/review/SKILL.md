---
name: review
description: Use to review a tracked TMT task before shipping, or an open merge request on the forge
user-invocable: false
---

# Review

Resolve the plugin root two levels above this file. Read `commands/review.md` completely and follow
it with the user's arguments. Load referenced skills from `skills/`. Before invoking the engine,
set `CLAUDE_PLUGIN_ROOT` to the plugin root.

For independent review, start from source artifacts and do not inherit implementation conclusions.
Dispatch one fresh reviewer per requested perspective. Reviewers are read-only and must report
findings before verdicts, attach severity plus `file:line` evidence, distinguish defects from risks
and missing tests, and identify anything they could not verify. For `--all`, run the five
perspectives concurrently, verify their evidence, and deduplicate overlapping findings.

For MR review (`--mr`), the target is someone else's open merge request, so there is no task and no
task state is touched. Read the diff first and stop at the gate when it carries a Critical finding;
only a diff clean of Critical earns the expensive second stage, where a throwaway detached worktree
merges the target branch to test the integration result rather than the MR branch alone. Clean that
worktree up on every exit path. Report back as one comment per finding anchored to its line plus one
summary comment, and never approve, request changes, or merge — that signature belongs to the user.
