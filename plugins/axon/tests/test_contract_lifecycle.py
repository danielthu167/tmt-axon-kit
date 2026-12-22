"""Static contract checks for command/skill markdown and the marketplace manifest.

The Python engine suite exercises task_state.py but cannot catch contract drift in
the markdown that drives the commands: a duplicated approval gate, a broken
install path, an execution-mode mismatch, or a command re-introducing an
interactive skill into the autonomous path. These string-level invariants encode
exactly the regressions reviewers kept finding.
"""

import json
import importlib.util
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import unicodedata

ROOT = pathlib.Path(__file__).parents[1]
REPO_ROOT = ROOT.parents[1]  # marketplace root (contains .claude-plugin/)
TASK_STATE_SCRIPT = ROOT / "scripts" / "task_state.py"
sys.path.insert(0, str(TASK_STATE_SCRIPT.parent))
task_state_spec = importlib.util.spec_from_file_location("task_state_contracts", TASK_STATE_SCRIPT)
task_state = importlib.util.module_from_spec(task_state_spec)
assert task_state_spec.loader
task_state_spec.loader.exec_module(task_state)


_AXON_REF = re.compile(r"^<!-- axon-ref: (references/[a-z0-9-]+\.md) -->\n[^\n]*\n\n?", re.M)


def splice_skill(path: pathlib.Path) -> str:
    """Return a SKILL.md with each on-demand reference spliced back where its marker sits."""
    text = path.read_text(encoding="utf-8")
    if path.name != "SKILL.md":
        return text
    return _AXON_REF.sub(
        lambda m: (path.parent / m.group(1)).read_text(encoding="utf-8").split("\n", 3)[3], text)


def read(rel: str) -> str:
    return splice_skill(ROOT / rel)


def markdown_cell_count(line: str) -> int:
    """Count table cells, ignoring escaped pipes and pipes inside code spans."""
    pipes = 0
    escaped = False
    in_code = False
    for char in line:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == "`":
            in_code = not in_code
        elif char == "|" and not in_code:
            pipes += 1
    return max(0, pipes - 1)


def text_width(value: str) -> int:
    return sum(
        0 if unicodedata.combining(char)
        else 2 if unicodedata.east_asian_width(char) in {"W", "F"}
        else 1
        for char in value
    )


class AutonomousAuthoringContract(unittest.TestCase):
    def test_early_documentation_preview_is_consumed_before_authoring(self):
        command = read("commands/orchestrate.md")
        self.assertIn("--include evidence,planReview,documentation", command)
        self.assertIn("documentation.requiredDocs", command)
        self.assertIn("after `create`", command)
        authoring = read("skills/orchestrated-authoring/SKILL.md")
        self.assertLess(authoring.index("documentation.requiredDocs"),
                        authoring.index("## Authoring `spec.md`"))
        self.assertIn("verification", authoring[authoring.index("documentation.requiredDocs"):])
        self.assertIn("unknownScope", authoring)
        self.assertIn("ship remains authoritative", authoring)

    def test_orchestrate_authors_via_orchestrated_authoring(self):
        self.assertIn("orchestrated-authoring", read("commands/orchestrate.md"))

    def test_authoring_skill_forbids_interactive_skills(self):
        body = read("skills/orchestrated-authoring/SKILL.md")
        # Must explicitly forbid the hard-gated skills that would prompt the user.
        self.assertIn("brainstorming", body)
        self.assertIn("writing-plans", body)
        self.assertRegex(body, r"[Dd]o\s+\*?\*?not\*?\*?\s+invoke")

    # The brainstorming terminal-state exception is stated in three separate
    # places. A reader reaches only one of them, so each must carry the explore
    # exception on its own. A whole-file count cannot express that: deleting one
    # site and adding an incidental mention elsewhere keeps the count intact.
    # Each region is therefore sliced and asserted separately.
    BRAINSTORMING_EXCEPTION_SITES = {
        # Checklist item 9 — from the step heading to the next `##` section.
        "checklist item 9": (
            "9. **Transition to implementation**", "\n## "),
        # The prose directly under the Process Flow digraph fence.
        "process flow prose": (
            "**The terminal state is invoking writing-plans**", "\n## "),
        # The Implementation bullet list under *After the Design*.
        "after the design": (
            "**Implementation:**", "\n## "),
    }

    def brainstorming_site(self, name: str) -> str:
        start, end = self.BRAINSTORMING_EXCEPTION_SITES[name]
        body = read("skills/brainstorming/SKILL.md")
        self.assertIn(start, body, f"{name}: anchor moved")
        region = body.split(start, 1)[1]
        self.assertIn(end, region, f"{name}: region has no terminator")
        # Keep the anchor in the region: it carries wording the assertions pin.
        return start + region.split(end, 1)[0]

    def test_brainstorming_exception_covers_explore_at_every_site(self):
        for name in self.BRAINSTORMING_EXCEPTION_SITES:
            with self.subTest(site=name):
                self.assertIn("/axon:explore", self.brainstorming_site(name))

    def test_brainstorming_explore_terminal_state_is_the_outcome_menu(self):
        for name in self.BRAINSTORMING_EXCEPTION_SITES:
            with self.subTest(site=name):
                site = self.brainstorming_site(name)
                self.assertIn("outcome menu", site)
                self.assertIn("writing-plans", site)

    def test_brainstorming_explore_exception_forbids_creating_a_task(self):
        # Only the checklist states the no-task rule in full; pin it there so
        # the sentence cannot be dropped while the other two sites carry it.
        site = self.brainstorming_site("checklist item 9")
        self.assertIn("do not create a task", site.lower())

class EngineLifecycleContract(unittest.TestCase):
    """Commands that transition to executing must satisfy the engine's gates/lease."""

    def test_debug_records_scope_beforeexecute_and_lease(self):
        body = read("commands/debug.md")
        self.assertIn("--gate scope", body)
        self.assertIn("--gate beforeExecute", body)
        self.assertIn("lease", body)
        self.assertIn("release", body)  # cleanup on exit

    def test_explore_records_gates_before_transitions(self):
        body = read("commands/explore.md")
        for gate in ("--gate scope", "--gate design", "--gate spec"):
            self.assertIn(gate, body, f"explore must record {gate} before its transition")

    def test_explore_offers_multi_task_outcome_with_shared_note_and_parallel_safety(self):
        body = read("commands/explore.md")
        self.assertIn("Create multiple tasks", body)
        self.assertIn(".planning/research/explorations/", body)
        self.assertIn("--scope", body)
        self.assertIn("must not run in parallel", body)
        self.assertIn("not a fake\n      `--depends-on`", body)
        docs = read("../../docs/vi/05-commands.md")
        self.assertIn("Create multiple tasks", docs)

    def test_explore_multi_task_create_template_preserves_session_context(self):
        body = read("commands/explore.md")
        outcome = body.split("4. `Create multiple tasks`", 1)[1]
        # Boundary = the next top-level numbered outcome, whatever its number.
        nxt = re.search(r"^\d+\. `", outcome, re.MULTILINE)
        self.assertIsNotNone(nxt, "outcome 4 must be followed by another outcome")
        outcome = outcome[: nxt.start()]
        templates = re.findall(r"`(create\s+[^`]+)`", outcome)
        self.assertTrue(templates, "outcome 4 must include a create template")
        for template in templates:
            self.assertRegex(template, r"--context\s+<literal-context-id>")

    @staticmethod
    def outcome_block(body: str, label: str) -> str:
        """The text of one explore outcome, bounded by the next outcome.

        One idiom for every slice in this file. A literal `"\\n6. "` boundary
        silently runs to EOF once outcomes are renumbered, which makes the
        assertions inside pass against unrelated text; the generic boundary
        cannot.
        """
        tail = body.split(label, 1)[1]
        nxt = re.search(r"^\d+\. `", tail, re.MULTILINE)
        return tail[: nxt.start()] if nxt else tail

    def test_explore_offers_untracked_implementation_outcomes(self):
        body = read("commands/explore.md")
        self.assertIn("`Implement with /axon:work`", body)
        self.assertIn("`Tiny fix with /axon:quick`", body)
        # Neither outcome may create or attach task state.
        work = self.outcome_block(body, "`Implement with /axon:work`")
        self.assertIn("no task is created", work.lower())
        self.assertIn("compact", work)

    def test_explore_quick_outcome_is_size_gated_and_fails_closed(self):
        body = read("commands/explore.md")
        quick = self.outcome_block(body, "`Tiny fix with /axon:quick`")
        self.assertIn("`tiny`", quick)
        self.assertIn("3 changed files", quick)
        # Not offered at all when the brief is too big; and if picked anyway,
        # it degrades to /axon:work rather than silently truncating the work.
        self.assertIn("do not offer", quick)
        self.assertIn("/axon:work", quick)

    def test_explore_orders_outcomes_by_the_shared_size_taxonomy(self):
        body = read("commands/explore.md")
        self.assertIn("Soft size taxonomy", body)
        # Explore references the single source; it must not restate thresholds.
        self.assertNotIn("| `medium` |", body)

    def test_explore_discard_is_still_the_last_outcome(self):
        body = read("commands/explore.md")
        numbers = re.findall(r"^(\d+)\. `([^`]+)`", body, re.MULTILINE)
        self.assertTrue(numbers)
        self.assertEqual(numbers[-1][1], "Discard")
        self.assertEqual([n for n, _ in numbers], [str(i + 1) for i in range(len(numbers))])

    def test_work_is_untracked_execute_command(self):
        body = read("commands/work.md")
        skill = read("skills/work/SKILL.md")
        self.assertIn("without creating a task", body)
        self.assertIn("does not touch `state.json`", body)
        self.assertIn("brief preview", body)
        self.assertIn("verification-before-completion", body)
        self.assertIn("commands/work.md", skill)
        self.assertIn("work", read("skills/menu/SKILL.md"))
        self.assertIn("/axon:work", read("skills/using-axon/SKILL.md"))
        self.assertIn("/work", read("skills/task-state/SKILL.md"))

    def test_do_records_scope_and_delegates_without_nested_slash(self):
        body = read("commands/do.md")
        self.assertIn("--gate scope", body)
        self.assertIn("executing-tasks", body)
        # /do delegates beforeExecute to executing-tasks; recording it here would
        # duplicate the owner.
        self.assertNotIn("--gate beforeExecute", body)

    def test_real_create_verb_in_task_creating_commands(self):
        for name in ("commands/do.md", "commands/debug.md", "commands/explore.md"):
            body = read(name)
            self.assertNotIn("task new --preset", body, f"{name}: use CLI `create`, not `task new`")

    def test_debug_does_not_retransition_on_resume(self):
        # The engine rejects executing -> executing; /debug must only transition a
        # ready task and continue an already-executing one.
        body = read("commands/debug.md")
        self.assertIn("executing → executing", body)
        self.assertRegex(body.lower(), r"resume|already")

    def test_do_scope_expansion_blocks_and_makes_new_full_task(self):
        # preset cannot change once execution started; the recovery is block +
        # new full task, not an in-place conversion.
        body = read("commands/do.md")
        self.assertIn("block", body.lower())
        self.assertIn("--preset full", body)
        self.assertNotIn("step=draft", body)  # the old broken mid-flight repair

    def test_debug_resume_restores_active_status(self):
        # executing -> review requires status=active; a paused/blocked/failed
        # debug task must be resumed before continuing.
        body = read("commands/debug.md")
        self.assertIn("resume TASK-NNN", body)
        self.assertIn("status=active", body)

    def test_debug_without_id_requires_an_explicit_choice(self):
        body = read("commands/debug.md")
        self.assertIn("never silently attach", body.lower())
        self.assertIn("choose another compatible task", body)
        self.assertIn("create a new `type=bugfix, preset=debug` task", body)
        self.assertIn("selection is mandatory", body)

    def test_do_routes_to_new_task_by_id_not_a_new_description(self):
        # Routing the wider work must pass the new task id; a quoted description
        # would create a third task.
        body = read("commands/do.md")
        self.assertIn("/axon:discuss <new-id>", body)
        self.assertNotIn('orchestrate "<wider scope>"', body)

    def test_discuss_resumes_without_retransitioning(self):
        # The engine rejects discuss -> discuss. A resumed discussion must keep
        # the current step and only transition tasks that are still in draft.
        body = read("commands/discuss.md")
        self.assertIn("If `step=draft`", body)
        self.assertIn("If `step=discuss`", body)
        self.assertIn("discuss → discuss", body)
        self.assertIn("do **not** issue another transition", body)

    def test_discuss_records_scope_gate_before_transition(self):
        # The full preset gates draft -> discuss on `scope`; a defined scope plus the
        # invocation authorizes it, so discuss must record the gate before transitioning.
        body = read("commands/discuss.md")
        a = body.find("approval TASK-NNN --gate scope --decision approved --by user")
        t = body.find("transition TASK-NNN --to discuss")
        self.assertGreaterEqual(a, 0)
        self.assertLess(a, t)
        docs = (REPO_ROOT / "docs/vi/05-commands.md").read_text(encoding="utf-8")
        self.assertIn("approval --gate scope", docs)


ALL_COMMANDS = [
    "clarify.md", "debug.md", "discuss.md", "do.md", "execute.md", "explore.md",
    "orchestrate.md", "plan.md", "project.md", "quick.md", "report.md", "review.md",
    "ship.md", "task.md", "tasks.md", "verify.md",
]

class LifecyclePolicyCommandContract(unittest.TestCase):
    """TASK-39: lifecycle commands consume AXON policy results without reimplementing rules."""

    COMMANDS = ("discuss.md", "plan.md", "execute.md", "review.md", "ship.md")
    NEXT_ACTIONS = {
        "discuss.md": "/axon:work TASK-NNN",
        "plan.md": "/axon:execute TASK-NNN",
        "execute.md": "/axon:review TASK-NNN",
        "review.md": "/axon:ship TASK-NNN",
        "ship.md": "/axon:tasks",
    }

    def test_commands_delegate_rule_logic_to_axon_policy_cli(self):
        for command in self.COMMANDS:
            body = read(f"commands/{command}")
            normalized = " ".join(body.split())
            self.assertIn(
                "Consume the AXON CLI result directly; do not inspect external rules "
                "or reimplement policy logic in this command.",
                normalized,
                command,
            )
            policy_subcommands = set(
                re.findall(
                    r"(?:task_state\.py[^`\n]*\s+)?policy\s+([a-z-]+)(?=\s+--|`)",
                    body,
                )
            )
            self.assertTrue(policy_subcommands, command)
            self.assertLessEqual(
                policy_subcommands, {"check", "enforce", "propose"}, command)

    def test_commands_use_canonical_next_lifecycle_action(self):
        for command, next_action in self.NEXT_ACTIONS.items():
            body = read(f"commands/{command}")
            normalized = " ".join(body.split())
            self.assertIn(
                f"Primary next lifecycle action: `{next_action}`.",
                normalized,
                command,
            )
            primary_actions = re.findall(
                r"Primary\s+next\s+lifecycle\s+action:\s*`([^`]+)`\.", body
            )
            self.assertEqual(primary_actions, [next_action], command)
            self.assertNotIn("(primary:", body, command)
            self.assertNotRegex(
                body,
                r"End with\s+[`/][^.\n]+(?:primary|recommended)",
                command,
            )

    def test_plan_only_offers_parallel_execution_when_safe(self):
        body = " ".join(read("commands/plan.md").split())
        self.assertIn(
            "Offer parallel execution only when dependencies and file scopes allow it.",
            body,
        )
