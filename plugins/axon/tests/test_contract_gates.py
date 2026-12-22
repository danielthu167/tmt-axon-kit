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


class ApprovalGateOwnership(unittest.TestCase):
    """A gate recorded by two actors gets overwritten — only one owner per gate."""

    def test_orchestrate_does_not_record_beforeexecute(self):
        # executing-tasks owns beforeExecute; orchestrate *issuing* the approval
        # too would overwrite that audit. (Explaining the ownership is fine; what
        # must not appear is the approval command itself.)
        self.assertNotIn("--gate beforeExecute", read("commands/orchestrate.md"))

    def test_executing_tasks_owns_beforeexecute(self):
        self.assertIn("beforeExecute", read("skills/executing-tasks/SKILL.md"))

    def test_executing_tasks_refuses_to_self_approve_scope(self):
        # The shared skill must never record `scope` itself (that would let
        # /execute silently approve a fast-track/debug task's scope); it refuses
        # when scope is missing and takes an explicit approvalActor for the one
        # gate it owns.
        body = read("skills/executing-tasks/SKILL.md")
        self.assertIn("never records", body.lower())
        self.assertIn("refuse", body.lower())
        self.assertIn("approvalActor", body)

class PolicyFiringPointsContract(unittest.TestCase):
    """TASK-27: every workflow step fires `policy check` so rules can hook in."""

    EXPECTED = {
        "discuss.md": ["spec.before:approve", "spec.after:approve"],
        "plan.md": ["plan.before:approve", "plan.after:approve"],
        "execute.md": ["execute.before:dispatch", "execute.after:complete"],
        "review.md": ["review.before:start", "review.after:verdict"],
        "verify.md": ["verify.before:run", "verify.after:evidence"],
    }

    def test_each_command_fires_its_policy_events(self):
        for cmd, events in self.EXPECTED.items():
            body = read(f"commands/{cmd}")
            self.assertIn("policy check --when", body, cmd)
            for ev in events:
                self.assertIn(ev, body, f"{cmd} missing {ev}")

    def test_block_stops_the_step(self):
        for cmd in self.EXPECTED:
            body = read(f"commands/{cmd}")
            self.assertIn("block", body, cmd)

    def test_spec_and_plan_pass_changed_context(self):
        for cmd in ("discuss.md", "plan.md"):
            body = read(f"commands/{cmd}")
            self.assertIn("--changed", body, cmd)
            self.assertIn("fileScope", body, cmd)

    def test_plan_policy_check_precedes_plan_review(self):
        # TASK-308: a block found only after plan-review forces a plan edit, which
        # invalidates the review (sha-bound) and costs a whole extra round.
        for cmd, review_anchor in (("plan.md", "dispatch agent `plan-reviewer`"),
                                   ("orchestrate.md", "dispatch `plan-reviewer`")):
            body = read(f"commands/{cmd}")
            check = body.find("policy check --when plan.before:approve")
            review = body.find(review_anchor)
            self.assertNotEqual(check, -1, f"{cmd}: no plan.before:approve policy check")
            self.assertNotEqual(review, -1, f"{cmd}: plan-reviewer dispatch anchor moved")
            self.assertLess(check, review,
                            f"{cmd}: policy check must precede the plan-reviewer dispatch")
            # Moved, not duplicated: exactly one executable call per command.
            self.assertEqual(
                body.count("--repo . policy check --when plan.before:approve"), 1, cmd)

    def test_contract_documents_step_events_and_effect(self):
        body = read("skills/interaction-contract/SKILL.md")
        for ev in ("spec.before:approve", "plan.before:approve",
                   "execute.before:dispatch", "review.before:start",
                   "verify.before:run"):
            self.assertIn(ev, body)
        self.assertIn("check-multi-ai-support", body)

    def test_rule_ship_project_docs_mention_policy_effect_health(self):
        for rel in ("commands/rule.md", "commands/ship.md", "commands/project.md"):
            self.assertIn("policy-effect health", read(rel), rel)

class ShipGateContract(unittest.TestCase):
    """TASK-33: bump/verify enforcement must route through the engine `ship create-mr`
    gate, not a hand-runnable policy-check + glab/gh prose sequence any host can skip."""

    def test_skill_routes_mr_creation_through_engine_gate(self):
        body = read("skills/finishing-a-development-branch/SKILL.md")
        self.assertIn("ship create-mr", body)
        # The gate must be the engine subcommand, not the old standalone policy check.
        self.assertNotIn(
            "policy check --when ship.step.before:create-mr", body,
            "pre-MR bump must go through `ship create-mr`, not a skippable policy check")
        self.assertIn("shipGate", body)

    def test_ship_command_references_create_mr_gate(self):
        body = read("commands/ship.md")
        self.assertIn("ship create-mr", body)
        self.assertIn("shipGate", body)

    def test_skill_does_not_create_mr_before_the_gate(self):
        body = read("skills/finishing-a-development-branch/SKILL.md")
        gate = body.find("ship create-mr")
        self.assertNotEqual(gate, -1)
        # Every MR/PR creation instruction must appear after the gate is invoked.
        for marker in ("glab mr create --repo", "gh pr create --base"):
            idx = body.find(marker)
            self.assertNotEqual(idx, -1, f"{marker!r} not found")
            self.assertGreater(idx, gate,
                               f"{marker!r} must come after the `ship create-mr` gate")

    def test_provider_ref_is_recorded_before_any_merge_attempt(self):
        body = read("skills/finishing-a-development-branch/SKILL.md")
        create = body.find("gh pr create --base")
        record = body.find("--outcome open-pr --pr-ref", create)
        merge = body.find("gh pr merge --merge --auto", create)

        self.assertGreaterEqual(create, 0)
        self.assertGreater(record, create)
        self.assertGreater(merge, record)
        self.assertIn(
            "immediately after provider creation",
            " ".join(body.lower().split()))

    def test_effect_commit_stages_only_engine_reported_paths(self):
        body = read("skills/finishing-a-development-branch/SKILL.md")
        effect_section = body[
            body.find("After the authorized apply call"):
            body.find('git commit -m "chore(release): bump version + release date"')
        ]

        self.assertIn("effectPaths", effect_section)
        self.assertIn("git add -- <literal-effect-paths>", effect_section)
        self.assertNotIn("\ngit add -A\n", effect_section)

    def test_post_merge_gate_documents_automatic_firing_and_debt_fallback(self):
        body = read("skills/finishing-a-development-branch/SKILL.md")
        post_merge = body[body.find("Post-merge rule gate"):]
        self.assertIn("fires automatically", post_merge.lower())
        self.assertIn("ship-l3-debt list", post_merge)
        self.assertIn("ship-l3-debt retry", post_merge)
        self.assertIn("ship-l3-debt resolve", post_merge)
        # The manual escape hatch still exists and is still documented, just not
        # as the primary instructed path.
        self.assertIn(
            "policy check --when ship.l3 --task-id TASK-NNN",
            post_merge,
        )

    def test_l3_local_default_sync_is_engine_owned_and_host_independent(self):
        command = read("commands/ship.md")
        skill = read("skills/finishing-a-development-branch/SKILL.md")
        for body in (command, skill):
            flattened = " ".join(body.split())
            self.assertIn("ship --outcome pr-merged", body)
            self.assertIn("engine-owned", body)
            self.assertIn("fast-forward", body)
            self.assertIn("ship-l3-debt", body)
            for host in (
                    "Claude", "Codex", "Cursor", "Antigravity", "Gemini",
                    "Copilot"):
                self.assertIn(host, flattened)


class NoDuplicateConfirmContract(unittest.TestCase):
    """TASK-86: a satisfied scope/spec/plan/mode/ship-level selection (or an explicit
    flag) authorizes that exact step; the command/downstream skills must not re-ask
    the same go-ahead."""

    def test_commands_state_no_duplicate_confirm_rule(self):
        for name in ("execute", "plan", "discuss", "review", "verify", "ship",
                     "orchestrate"):
            body = read(f"commands/{name}.md").lower()
            self.assertIn("do not", body, name)
            self.assertIn("confirm", body, name)

    def test_interaction_contract_defines_authorization_precedence(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("## Authorization precedence", body)
        self.assertIn("explicit command invocation", body)
        self.assertIn("returned next-action selection", body)
        self.assertIn("routine or reversible action", body)
        self.assertIn("scope expansion", body)
        self.assertIn("credentials or external writes", body)
        self.assertIn("ship, push, merge, or MR/PR", body)
        self.assertNotIn("**Confirm choice** for every significant action", body)

    def test_interaction_contract_names_all_six_supported_hosts(self):
        for rel in ("skills/interaction-contract/SKILL.md", "skills/task-state/SKILL.md"):
            body = read(rel)
            self.assertIn("all six supported hosts", body, rel)
            self.assertNotIn("all four hosts", body, rel)

    def test_vietnamese_docs_describe_one_authorization(self):
        for rel in (
            "../../docs/vi/03-workflows.md",
            "../../docs/vi/05-commands.md",
            "../../docs/vi/09-command-flows.md",
        ):
            body = read(rel)
            self.assertIn("một lần ủy quyền", body, rel)
            # `/execute` no longer asks a mode question at all, so the docs must
            # say the decision is made and reported -- pinning the old "lựa chọn
            # mode" wording would keep describing a menu that is gone.
            self.assertIn("mode và placement đều không hỏi", body, rel)
            self.assertIn("không hỏi confirm chung lần hai", body, rel)

    def test_routine_command_wording_honors_invocation_authorization(self):
        expected = {
            "plan.md": "explicit `/plan TASK-NNN` invocation authorizes",
            "quick.md": "invocation authorizes this exact routine change",
            "work.md": "invocation authorizes that exact routine implementation",
            "debug.md": "invocation or returned task selection authorizes",
            "diff.md": "`--project` invocation authorizes",
            "review.md": "`--loop` invocation already delegates",
            "task.md": "create, update, pause, block, and non-force resume",
            "project.md": "explicit invocation or returned configuration choice authorizes",
            "rule.md": "explicit invocation or returned field choice authorizes",
        }
        for name, marker in expected.items():
            self.assertIn(marker, read(f"commands/{name}"), name)

    def test_local_command_wording_drops_stale_generic_confirms(self):
        obsolete = {
            "plan.md": "Writing the plan is a\nsignificant action",
            "quick.md": "then the interaction-contract **confirm**",
            "debug.md": "Starting a debug run is significant",
            "diff.md": "`--project` and `--clean` are significant and require a preview + confirm",
            "review.md": "If Critical or Important findings exist, **preview** the planned fixes and show the **confirm** menu\nbefore dispatching",
            "task.md": "`pause`, `block`, `resume`, `cancel`, `archive` are **significant**",
            "project.md": "show the **confirm** menu before running them",
            "rule.md": "**adding, editing, or removing a rule is significant**",
        }
        for name, marker in obsolete.items():
            self.assertNotIn(marker, read(f"commands/{name}"), name)

    def test_destructive_external_and_ship_gates_remain_mandatory(self):
        task = read("commands/task.md")
        self.assertIn("cancel", task)
        self.assertIn("archive", task)
        self.assertIn("`--force`", task)
        self.assertIn("mandatory confirm", task)

        diff = read("commands/diff.md")
        self.assertIn("`--clean` remains destructive", diff)
        self.assertIn("explicitly confirms", diff)

        project = read("commands/project.md")
        self.assertIn("linked peer is an external write", project)
        self.assertIn("mandatory confirm", project)

    def test_review_loop_stale_base_requires_high_impact_confirmation(self):
        body = read("commands/review.md")
        self.assertIn("routine in-scope fixes only", body)
        self.assertIn("stale-base rebase/merge", body)
        self.assertIn("mandatory high-impact confirmation", body)
        self.assertNotIn(
            "rebuild an integration candidate (rebase/merge onto the new base) and re-run",
            body,
        )

    def test_journal_lifecycle_follows_authorization_precedence(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("pause, block, and non-force resume", body)
        self.assertIn("invocation/selection authorization", body)
        self.assertIn("cancel remains destructive", body)
        self.assertNotIn(
            "task pause/block/resume/cancel`, `ship`) the engine entry **is**\n"
            "  the record — preview-and-confirm interactively",
            body,
        )

    def test_using_axon_transport_and_multitask_authorization_are_current(self):
        body = read("skills/using-axon/SKILL.md")
        for marker in (
            "Antigravity = `ask_question`",
            "Gemini CLI = `ask_user`",
            "Copilot = text fallback",
            "exact returned task set",
            "preview is informational",
            "no generic confirmation",
        ):
            self.assertIn(marker, body)
        self.assertNotIn("Antigravity = `suggested_responses`", body)
        self.assertNotIn("asks for confirmation before dispatch", body)

    def test_vietnamese_docs_cover_resolved_do_and_routine_flows(self):
        workflows = read("../../docs/vi/03-workflows.md")
        commands = read("../../docs/vi/05-commands.md")
        flows = read("../../docs/vi/09-command-flows.md")

        for body in (workflows, commands):
            self.assertIn("strategy đã chốt", body)
            self.assertIn("lời gọi `/do`", body)
            self.assertIn("preview chỉ để minh bạch", body)

        self.assertIn("lời gọi `/axon:quick` là ủy quyền", commands)
        self.assertIn("lời gọi hoặc lựa chọn task", commands)
        self.assertIn("lời gọi hoặc lựa chọn field", commands)
        self.assertNotIn("hành động significant → preview + confirm", commands)
        self.assertNotIn("luôn xác nhận và ghi cổng **scope**", commands)

        self.assertIn("lời gọi/lựa chọn task ủy quyền scope", flows)
        self.assertNotIn("hiện reason → xác nhận đã xử lý → resume", flows)

    def test_vietnamese_host_transport_names_all_six_hosts(self):
        body = read("../../docs/vi/05-commands.md")
        for marker in (
            "Claude Code = `AskUserQuestion`",
            "Codex = `request_user_input`",
            "Cursor = `AskQuestion`",
            "Antigravity = `ask_question`",
            "Gemini CLI = `ask_user`",
            "Copilot = text fallback",
        ):
            self.assertIn(marker, body)

    def test_ship_rule_auto_never_bypasses_high_impact_confirmation(self):
        body = read("commands/ship.md")
        commands_doc = read("../../docs/vi/05-commands.md")
        self.assertIn("lock selects the ship value only", body)
        self.assertIn("`mode=auto` MUST NOT bypass", body)
        self.assertIn("outcome, push, merge, or MR/PR confirmation", body)
        self.assertIn("rule chỉ chọn giá trị ship", commands_doc)
        self.assertIn("vẫn phải confirm chính xác hành động", commands_doc)
        self.assertNotIn(
            "locked/default ship action may proceed without an extra outcome or merge",
            body,
        )

    def test_plain_orchestrate_is_delegated_without_prompt(self):
        body = read("skills/using-axon/SKILL.md")
        authoring = read("skills/orchestrated-authoring/SKILL.md")
        executing = read("skills/executing-tasks/SKILL.md")
        workflows = read("../../docs/vi/03-workflows.md")
        flows = read("../../docs/vi/09-command-flows.md")
        normalized = " ".join(body.split())
        self.assertIn(
            "plain `/axon:orchestrate` invocation is delegated authorization",
            normalized,
        )
        self.assertIn("no scope prompt", normalized)
        self.assertNotIn("or treats\n`--autonomous` as the user delegating", body)
        self.assertIn(
            "plain `/axon:orchestrate` invocation already delegated",
            " ".join(authoring.split()),
        )
        self.assertIn(
            "`/orchestrate` (plain or `--autonomous`)",
            " ".join(executing.split()),
        )
        self.assertIn(
            "lời gọi plain `/axon:orchestrate` tự ủy quyền scope",
            " ".join(workflows.split()),
        )
        self.assertIn(
            "lời gọi plain `/axon:orchestrate` ủy quyền scope",
            " ".join(flows.split()),
        )

    def test_returned_routine_result_selections_do_not_reconfirm(self):
        surfaces = {
            "commands/explore.md": (
                "`Create a new task` selection authorizes",
                "preview is informational",
            ),
            "commands/review.md": (
                "returned follow-up/save-report selection authorizes",
                "no generic second confirm",
            ),
        }
        for rel, markers in surfaces.items():
            body = read(rel)
            for marker in markers:
                self.assertIn(marker, body, rel)

        self.assertNotIn(
            "Creating or attaching a task is significant",
            read("commands/explore.md"),
        )
        self.assertNotIn(
            "Creating a follow-up or saving a report is significant",
            read("commands/review.md"),
        )

        workflows = " ".join(read("../../docs/vi/03-workflows.md").split())
        commands_doc = " ".join(read("../../docs/vi/05-commands.md").split())
        flows = " ".join(read("../../docs/vi/09-command-flows.md").split())
        self.assertIn("Lựa chọn lưu report hoặc tạo follow-up task ủy quyền", workflows)
        self.assertIn("lựa chọn đó ủy quyền đúng routine mutation", commands_doc)
        self.assertIn("lựa chọn ủy quyền exact result", flows)
        self.assertIn("Lựa chọn outcome ủy quyền đúng routine result", flows)
        self.assertNotIn("lưu report mới cần preview + confirm", commands_doc)
        self.assertNotIn("follow-up task / lưu report (preview+confirm)", flows)

    def test_vietnamese_quick_and_work_use_invocation_authorization(self):
        workflows = read("../../docs/vi/03-workflows.md")
        flows = read("../../docs/vi/09-command-flows.md")
        self.assertIn("lời gọi `/axon:quick` ủy quyền", workflows)
        self.assertIn("preview chỉ để minh bạch", workflows)
        self.assertNotIn("preview → confirm trước khi sửa", workflows)
        self.assertIn(
            "lời gọi `/axon:work` ủy quyền đúng work summary",
            flows.lower(),
        )
        self.assertIn("không hỏi confirm chung", flows)
        self.assertNotIn("preview + confirm rồi dừng chờ chọn", flows)

    def test_ordinary_resolver_uses_sole_candidate_without_confirmation(self):
        ordinary_commands = (
            "commands/discuss.md",
            "commands/plan.md",
            "commands/execute.md",
            "commands/review.md",
            "commands/verify.md",
            "commands/ship.md",
        )
        for rel in ordinary_commands:
            body = read(rel)
            normalized = " ".join(body.split())
            self.assertIn("use the sole compatible task directly", normalized, rel)
            self.assertNotIn("confirm the sole compatible task", body, rel)
            self.assertNotIn("show it and ask before", body, rel)

        task_state = " ".join(read("skills/task-state/SKILL.md").split())
        overview = " ".join(read("skills/using-axon/SKILL.md").split())
        flows = " ".join(read("../../docs/vi/09-command-flows.md").split())
        self.assertIn("one compatible task → show and use it directly", task_state)
        self.assertIn("use sole compatible task directly", overview)
        self.assertIn(
            "1 task tương thích → hiện và dùng trực tiếp",
            flows,
        )
        self.assertIn(">1 task tương thích → hiện bảng đánh số → bắt buộc chọn", flows)
        self.assertIn("Resolve active / use sole directly / choose among multiple", flows)
        self.assertNotIn(
            "1 task tương thích → hiện task → hỏi xác nhận chọn",
            flows,
        )
        self.assertIn("`/debug` never auto-attaches without an ID", task_state)

    def test_ship_choice_is_authorized_and_carried_before_any_mutation(self):
        command = " ".join(read("commands/ship.md").split())
        finishing = " ".join(
            read("skills/finishing-a-development-branch/SKILL.md").split()
        )

        self.assertIn("resolvedShipChoice", command)
        self.assertIn("authorizationSource", command)
        self.assertIn("no Git or task-state mutation", command)
        # Anchor on the numbered step markers, not on the first loose mention of a
        # phrase anywhere in the file: an inline task must be materialized BEFORE the
        # read-only proposal. A proposal computed on an unmaterialized inline task is
        # blind (`changedFiles` empty, `finalTaskHeadSha` == authorized base) and its
        # fingerprint can never match the one `ship create-mr` recomputes afterwards.
        # These pin literal step numbers on purpose: renumbering ship.md is exactly the
        # kind of edit that silently reorders the contract. Deliberately renumbering the
        # steps therefore requires updating these markers — a red here after a
        # renumbering means "re-check the order", not "you broke something".
        markers = {
            "materialize": "2. **Materialize inline work",
            "authorize": "3. **Resolve and authorize the exact ship choice",
            "target": "4. Show the **default branch target**",
            "execute": "5. **Execute exactly the carried choice.**",
            # The call this whole ordering exists to protect.
            "propose": "policy propose --when ship.step.before:create-mr",
        }
        # Locate every marker with an assertion first, so a renamed step fails with
        # the name of the contract that broke instead of `ValueError: substring not
        # found` out of the `.index` below. `assertTrue` rather than `assertIn` keeps
        # the message readable: `assertIn` would dump all ~13 KB of normalized ship.md
        # ahead of the sentence that says what actually broke.
        for label, marker in markers.items():
            self.assertTrue(
                marker in command,
                f"commands/ship.md lost its {label} marker: {marker!r}")
        materialize_step = command.index(markers["materialize"])
        authorize_step = command.index(markers["authorize"])
        target_step = command.index(markers["target"])
        execute_step = command.index(markers["execute"])
        propose_call = command.index(markers["propose"])
        self.assertLess(materialize_step, authorize_step)
        # Pinning the step HEADINGS is not enough: the proposal call itself must sit
        # after materialization and inside step 3. Without these two bounds the whole
        # `policy propose` bullet can be moved into step 1 with every heading intact
        # and this test stays green — which is exactly the bug it exists to catch.
        self.assertLess(
            materialize_step, propose_call,
            "the ship-authorization proposal must be computed AFTER "
            "`ship materialize-inline`, or an inline task's fingerprint can never "
            "match the one `ship create-mr` recomputes")
        self.assertLess(
            authorize_step, propose_call,
            "the proposal belongs inside step 3, not ahead of it")
        self.assertLess(
            propose_call, target_step,
            "the proposal belongs inside step 3, not after it")
        # Authorization still precedes every later step, including execution.
        self.assertLess(authorize_step, target_step)
        self.assertLess(target_step, execute_step)
        # Materializing is the SOLE exception; every outward action stays behind the
        # gate. Bound the window by step markers so a reworded sentinel fails as an
        # assertion instead of raising ValueError out of `.index`. The top-level
        # assertIn above only proves the phrase exists somewhere — it says nothing
        # about an occurrence inside step 3, so guard this search separately.
        self.assertTrue(
            "no Git or task-state mutation" in command[authorize_step:],
            "commands/ship.md step 3 no longer states the no-mutation rule")
        forbidden_start = command.index(
            "no Git or task-state mutation", authorize_step)
        self.assertLess(forbidden_start, target_step)
        forbidden = command[forbidden_start:target_step]
        for outward in ("push", "merge", "create an MR/PR", "record an outcome"):
            self.assertIn(outward, forbidden)
        self.assertIn("is the sole exception", forbidden)
        # Whatever the surrounding punctuation, materialize must not be listed among
        # the actions this window forbids.
        self.assertNotIn(
            "ship materialize-inline",
            forbidden[:forbidden.index("is the sole exception")],
        )
        # The skill /axon:ship hands `resolvedShipChoice` to must not still forbid
        # materializing before that choice exists, or a host reading both would
        # reinstate the pre-materialize proposal this ordering exists to prevent.
        pre_choice_anchors = (
            "Until `resolvedShipChoice` exists",
            "Return the object and authorization source unchanged",
        )
        for anchor in pre_choice_anchors:
            self.assertTrue(
                anchor in finishing,
                "skills/finishing-a-development-branch/SKILL.md lost its "
                f"pre-choice no-mutation anchor: {anchor!r}")
        pre_choice_start = finishing.index(pre_choice_anchors[0])
        self.assertTrue(
            pre_choice_anchors[1] in finishing[pre_choice_start:],
            "the SKILL.md no-mutation list no longer closes with its hand-back "
            "sentence, so its bounds cannot be established")
        pre_choice_end = finishing.index(
            pre_choice_anchors[1], pre_choice_start)
        self.assertNotIn(
            "ship materialize-inline",
            finishing[pre_choice_start:pre_choice_end],
        )
        # It must be named as the exception instead, not merely omitted.
        self.assertIn("`ship materialize-inline` is the sole exception", finishing)
        self.assertNotIn(
            "now runs `ship materialize-inline` between resolution and execution",
            finishing,
        )
        # The Overview is the line a skimming host acts on, so it must carry the same
        # order as the body — the body alone is not enough.
        self.assertIn(
            "**Core principle:** Materialize inline work if needed → resolve one "
            "exact authorized choice",
            finishing,
        )
        self.assertNotIn(
            "Resolve one exact authorized choice → materialize if needed", finishing)
        self.assertIn("consume `resolvedShipChoice` without reopening", finishing)
        self.assertIn(
            "the returned L2/L3 choice is the merge/MR confirmation",
            finishing,
        )
        self.assertNotIn("always confirm this step first", finishing)
        self.assertNotIn("Confirm with user, then schedule auto-merge", finishing)
        self.assertNotIn("Standard 4 options", finishing)
        self.assertNotIn("Reduced 3 options", finishing)
        self.assertNotIn("Present exactly 4 options", finishing)
        self.assertNotIn("Options 2 and 3", finishing)

    def test_ship_decline_path_names_a_reachable_recovery(self):
        """Materializing before the choice means "decline" leaves the task at
        `step=ship` on its own branch. Every route ship.md offers from there must
        be one the engine actually accepts — `/axon:execute` alone is not, because
        it guards on `--steps ready,executing` and resolves the task as
        `incompatible`. Documenting an unreachable recovery is the defect this
        whole ordering change exists to avoid reintroducing.
        """
        command = " ".join(read("commands/ship.md").split())
        vietnamese = " ".join(read("../../docs/vi/05-commands.md").split())

        # Every window bound is established with an assertion BEFORE the `.index`
        # that depends on it, and each `.index` that takes an offset is guarded
        # against that same offset — searching the whole file would let a
        # relocated paragraph raise `ValueError: substring not found` instead of
        # naming the contract that broke.
        anchors = {
            "decline": "**Say what step 2 already changed when the user declines.**",
            "dead-end": "Do **not** offer `mode switch TASK-NNN --to inline`",
            # Step 4 closes the dead-end paragraph. Without this bound the
            # dead-end window runs to EOF, and the error codes it pins can be
            # satisfied by an unrelated mention anywhere later in the file.
            "step-4": "4. Show the **default branch target**",
        }
        for label, anchor in anchors.items():
            self.assertTrue(
                anchor in command,
                f"commands/ship.md lost its {label} anchor: {anchor!r}")
        decline_start = command.index(anchors["decline"])
        for label in ("dead-end", "step-4"):
            self.assertTrue(
                anchors[label] in command[decline_start:],
                f"commands/ship.md moved its {label} anchor above the decline "
                "paragraph, so the decline window has no end bound")
        dead_end_start = command.index(anchors["dead-end"], decline_start)
        self.assertTrue(
            anchors["step-4"] in command[dead_end_start:],
            "commands/ship.md moved its step-4 heading above the dead-end "
            "paragraph, so the dead-end window has no end bound")
        step_4_start = command.index(anchors["step-4"], dead_end_start)
        decline = command[decline_start:dead_end_start]
        dead_end = command[dead_end_start:step_4_start]

        # The route, in the exact order the engine accepts it. `ship -> review ->
        # executing` are the only legal transitions out of a parked ship
        # (ALLOWED_TRANSITIONS), and `transition --to executing` additionally
        # fails closed without an active lease (enforce_transition_guards) — a
        # task at `step=ship` has none, so naming the hops without the lease
        # documents a route that stops at the second step.
        # `--scope default-branch` is load-bearing for the primary window: lease
        # keeps the exclusive primary-checkout lock, while the engine preserves
        # `workspace.executionScope=primary` (must not rewrite it to default-branch).
        route = (
            "transition TASK-NNN --to review",
            "lease TASK-NNN acquire",
            "--scope default-branch",
            "transition TASK-NNN --to executing",
            "lease TASK-NNN release",
            # The documented way out when a hop fails and strands the task at
            # `review`, which is a state no command's guard accepts.
            "transition TASK-NNN --to ship",
        )
        for hop in route:
            self.assertTrue(
                hop in decline,
                f"the decline paragraph must name `{hop}` — without it the "
                "documented recovery is one the engine refuses, and the task is "
                "stranded at a step no command accepts")
        # `rindex` for the earlier hop, `index` for the later one: comparing two
        # `index` calls is satisfied by any incidental earlier mention, which is
        # how a reversed, unusable route can keep this green.
        for earlier, later in zip(route, route[1:]):
            self.assertLess(
                decline.rindex(earlier), decline.index(later),
                f"`{earlier}` must be documented before `{later}`; in the other "
                "order the route does not work")
        # Naming the guard is what makes the route self-evidently correct rather
        # than folklore a later edit can drop.
        self.assertTrue(
            "guards on `--steps ready,executing`" in decline,
            "the decline paragraph must name the `--steps ready,executing` "
            "guard that makes the route necessary")
        self.assertTrue(
            "No `--force`" in decline,
            "the decline paragraph must state that no hop needs `--force`")

        # These two counts are tripwires, not proofs: no string test can show
        # that surrounding prose does not contradict itself. They are pinned at
        # what the current text needs so that ADDING a mention is a deliberate
        # edit that has to come here and say why — which is how the round-4
        # advice ("just run /axon:execute") and a "then add --force" escape hatch
        # both got in and stayed green against a single blacklisted literal.
        # A legitimate new mention should raise the expected count here.
        # The span covers the dead-end paragraph too: bounding either count to
        # the decline window alone lets the same sentence be re-added one
        # paragraph later.
        span = command[decline_start:step_4_start]
        self.assertEqual(
            span.count("/axon:execute"), 1,
            "`/axon:execute` appears in the decline and dead-end paragraphs "
            "exactly once, in the clause explaining why it refuses a task at "
            "`step=ship`; a second mention reads as a route and sends the host "
            "back into that refusal. If you added a correct one, update this "
            "count and say why in the commit")
        self.assertEqual(
            span.count("--force"), 1,
            "`--force` appears in the decline and dead-end paragraphs exactly "
            "once, in the claim that no hop needs it; a second mention is how a "
            "\"just add --force\" escape hatch gets in, and --force skips the "
            "dependency and approval checks the route relies on")
        self.assertNotIn("--to executing --force", span)

        # The dead-end warning must cite the failure the engine actually raises
        # first: `enforce_ship_evidence` runs ahead of the branch check, so a
        # post-switch materialize stops on readiness, not on the branch.
        # `assertTrue` over `assertIn` on purpose — `assertIn` would dump the
        # whole paragraph ahead of the sentence that says what broke.
        for code in ("stale_evidence: userReadiness", "branch_already_exists"):
            self.assertTrue(
                code in dead_end,
                "the dead-end warning must cite the engine's real failure "
                f"`{code}`, or a host debugs the wrong error")
        self.assertLess(
            dead_end.rindex("stale_evidence: userReadiness"),
            dead_end.index("branch_already_exists"),
            "the readiness failure is what a host hits first; citing the branch "
            "error alone sends them looking at the wrong thing")

        # The Vietnamese surface is the one a host on this repo actually reads.
        # `docs-in-sync-axon` only forces the file to be touched, not to agree,
        # so pin the same route there or it drifts silently. Bound the window to
        # the decline bullet first: 05-commands.md documents the whole CLI, so
        # every one of these tokens also occurs in unrelated sections and a
        # whole-file search passes even with the paragraph deleted outright.
        vi_anchors = {
            "decline": '- **Nếu người dùng từ chối ở bước 3, "dừng" không có '
                       'nghĩa là "y như cũ":**',
            "next-bullet": "- **Artifacts:**",
        }
        for label, anchor in vi_anchors.items():
            self.assertTrue(
                anchor in vietnamese,
                f"docs/vi/05-commands.md lost its {label} anchor: {anchor!r}")
        vi_start = vietnamese.index(vi_anchors["decline"])
        self.assertTrue(
            vi_anchors["next-bullet"] in vietnamese[vi_start:],
            "docs/vi/05-commands.md moved its Artifacts bullet above the "
            "decline bullet, so the decline window has no end bound")
        vi_decline = vietnamese[
            vi_start:vietnamese.index(vi_anchors["next-bullet"], vi_start)]
        vi_required = route + (
            "ready,executing",
            "mode switch --to inline",
            # Both engine error codes: the English paragraph exists because two
            # review rounds proved a host debugs the wrong error without them,
            # and this is the surface a host on this repo actually reads.
            "stale_evidence: userReadiness",
            "branch_already_exists",
        )
        for token in vi_required:
            self.assertTrue(
                token in vi_decline,
                f"the decline bullet in docs/vi/05-commands.md must carry "
                f"`{token}` too, or the Vietnamese decline path drifts from "
                "commands/ship.md")
        for earlier, later in zip(route, route[1:]):
            self.assertLess(
                vi_decline.rindex(earlier), vi_decline.index(later),
                f"docs/vi/05-commands.md documents `{later}` before "
                f"`{earlier}`; in that order the route does not work")
        # The two surfaces must not disagree about `--force`, the one claim that
        # decides whether a host bypasses the dependency and approval checks the
        # route relies on. Same tripwire rationale as the English count above.
        self.assertTrue(
            "Không cần `--force` ở bất kỳ chặng nào" in vi_decline,
            "the Vietnamese decline bullet must keep its no-`--force` claim")
        self.assertEqual(
            vi_decline.count("--force"), 1,
            "`--force` appears in the Vietnamese decline bullet exactly once, "
            "in the claim that no hop needs it; a second mention is how a "
            "\"just add --force\" escape hatch gets in on the surface a host on "
            "this repo reads")

    def test_ship_autonomous_permitted_skips_confirm_only_when_safe(self):
        command = " ".join(read("commands/ship.md").split())
        finishing = " ".join(
            read("skills/finishing-a-development-branch/SKILL.md").split())
        contract = " ".join(read("skills/interaction-contract/SKILL.md").split())

        # The conditional exception is stated everywhere the ship confirm lives.
        for body in (command, finishing, contract):
            self.assertIn("autonomous-permitted", body)
        self.assertIn("ship merge-permission", command)
        self.assertIn("canMerge:true", command)
        self.assertIn("canMerge:true", finishing)

        # Fail-closed fallback to the confirm is explicit.
        self.assertIn("fail-closed `canMerge:false`", command)
        self.assertIn("fall back to `confirmed-preview`", finishing)

        # Safety floor preserved: off the permitted path mode=auto still MUST NOT
        # bypass, and the correctness/destructive stops remain.
        self.assertIn("MUST NOT bypass the mandatory exact outcome", command)
        self.assertIn("checkpoints`/`manual", command)
        self.assertIn("Base movement, conflict, and stale-evidence", command)
        self.assertIn(
            "`userReadiness` gate is enforced before `step=ship`", command)
        self.assertIn("to a discard or any destructive outcome", finishing)

        # High-impact precedence names this as the ONE fail-closed exception.
        self.assertIn(
            "The **one** narrow exception is the ship `autonomous-permitted` path",
            contract)
        self.assertIn("It is fail-closed", contract)

    def test_readiness_ship_choice_is_the_ship_authorization(self):
        review = " ".join(read("commands/review.md").split())
        command = " ".join(read("commands/ship.md").split())
        finishing = " ".join(
            read("skills/finishing-a-development-branch/SKILL.md").split())

        # review offers readiness + exact ship as ONE question
        self.assertIn("carried ship choice", review)
        self.assertIn(
            "`userReadiness` and the exact ship choice in one question", review)
        # ship consumes it without a second confirm...
        self.assertIn("carried ship choice", command)
        self.assertIn("authorizationSource=returned-choice", command)
        self.assertIn("carried ship choice", finishing)
        # ...but only when it still matches; any drift falls back to the preview
        self.assertIn("does not match the carried ship choice", command)
        self.assertIn("fall back to `confirmed-preview`", command)
        # every carried field must match; a missing field is a mismatch
        self.assertIn("same outcome, level, and target branch", command)
        self.assertIn("A carried ship choice missing any of these fields", command)
        # "bump theo đề xuất" covers bump/effects only when unambiguous
        self.assertIn("bump theo đề xuất", review)
        # the predicate is written against literal propose JSON keys
        for key in ("top-level `status: \"ok\"`", "an empty `decisionIssues`",
                    "`needs-confirmation` or `block`",
                    "`proposable: true`",
                    "Take the top-level `effectDecisions`",
                    "`proposable: false` and `status: \"ok\"` needs no decision"):
            self.assertIn(key, command)
        self.assertIn(
            "a semver/effect decision the predicate above does not cover", command)
        # review must not call propose (engine requires step=ship)
        self.assertNotIn("<literal-axon-root>/scripts/axon-state.cmd --repo . policy propose",
                         review)
        self.assertIn("`policy propose` requires `step=ship`", review)
        # readiness stays a human question; the combined choice replaces step 4
        self.assertIn("never auto-approves `userReadiness`", review)
        self.assertIn("Skip step 4's menu", review)
        # each new-impact trigger is named
        for trigger in ("base movement or a rebuild", "a conflict",
                        "stale evidence", "a new default-branch candidate",
                        "`canMerge:false` for L3 auto-merge"):
            self.assertIn(trigger, command)
        # direct invocation keeps its one confirm
        self.assertIn(
            "A direct `/axon:ship` invocation has no carried ship choice", command)
        # safety floor untouched
        self.assertIn("MUST NOT bypass the mandatory exact outcome", command)
        self.assertIn("Base movement, conflict, and stale-evidence", command)

    def test_ship_stale_base_is_confirmed_before_rebase_or_merge(self):
        command = " ".join(read("commands/ship.md").split())
        worktrees = " ".join(read("skills/using-git-worktrees/SKILL.md").split())

        for body in (command, worktrees):
            self.assertIn("base-movement confirmation", body)
            self.assertIn("before any rebase or merge mutation", body)
            self.assertIn("old base", body)
            self.assertIn("new base", body)

    def test_do_scope_expansion_approval_precedes_new_task_creation(self):
        command = " ".join(read("commands/do.md").split())
        scope_expansion = command[command.index("If scope expands") :]

        self.assertIn("preview the broader full-task scope", scope_expansion)
        self.assertIn("exact returned approval authorizes creation and routing", scope_expansion)
        self.assertLess(
            scope_expansion.index("ask for exact approval"),
            scope_expansion.index("create --preset full"),
        )
        self.assertIn(
            "declining leaves the original task blocked and creates no new task",
            scope_expansion,
        )

    def test_clean_task_local_worker_integration_is_routine(self):
        interaction = " ".join(
            read("skills/interaction-contract/SKILL.md").split()
        )
        subagents = " ".join(
            read("skills/subagent-driven-development/SKILL.md").split()
        )
        worktrees = " ".join(read("skills/using-git-worktrees/SKILL.md").split())

        for marker in (
            "default, release, or protected branch",
            "cross-task or user-owned branch",
            "conflict resolution",
            "destructive cleanup",
        ):
            self.assertIn(marker, interaction)
        self.assertIn(
            "clean integration of a committed isolated worker branch",
            interaction,
        )
        self.assertIn("routine and does not ask", interaction)
        self.assertIn("no confirmation prompt", subagents)
        self.assertIn("conflicts require an exact confirmation", subagents)
        self.assertIn("dirty worktree removal requires", worktrees)
        self.assertNotIn(
            "resolving any merge conflict before the next",
            subagents,
        )

    def test_project_local_event_effect_gets_standing_authorization_once(self):
        rule = " ".join(read("commands/rule.md").split())
        interaction = " ".join(
            read("skills/interaction-contract/SKILL.md").split()
        )

        for body in (rule, interaction):
            self.assertIn("project-local unsandboxed event effect", body)
            self.assertIn("exact effect path, event, and parameters", body)
            self.assertIn("creation-time standing authorization", body)
            self.assertIn("later execution does not ask again", body)
            self.assertIn("undeclared or expanded scope stops", body)
        self.assertIn("built-in local decision rules remain routine", rule)

    def test_external_code_review_reply_is_confirmed_exactly_once(self):
        review = " ".join(
            read("skills/receiving-code-review/SKILL.md").split()
        )

        self.assertIn("external `gh`/API reply", review)
        self.assertIn("preview the exact outgoing message and target", review)
        self.assertIn("confirm it once before sending", review)
        self.assertIn("returned confirmation authorizes that exact send", review)
        self.assertIn("no second generic confirmation", review)

    def test_resolved_choices_are_not_reasked_by_downstream_layers(self):
        project = " ".join(read("commands/project.md").split())
        setup = " ".join(read("skills/setup/SKILL.md").split())

        self.assertIn("resolvedSyncMode", project)
        self.assertIn("explicit `--sync` skips the sync-mode question", project)
        self.assertIn("consume `resolvedSyncMode` without asking again", setup)

    def test_vietnamese_docs_keep_only_real_confirmation_boundaries(self):
        commands = " ".join(read("../../docs/vi/05-commands.md").split())
        flows = " ".join(read("../../docs/vi/09-command-flows.md").split())

        for body in (commands, flows):
            self.assertIn("cancel luôn phải confirm", body)
            self.assertIn("archive và `--force` luôn phải confirm", body)
            self.assertIn("research còn mới được tái sử dụng tự động", body)
            self.assertIn("không hỏi confirm chung cho `/work` hoặc `/plan`", body)
            self.assertNotIn("research → hỏi", body)
            self.assertNotIn("plan → confirm chung", body)
            self.assertNotIn("work → confirm chung", body)

    def test_vietnamese_host_matrix_names_six_distinct_hosts(self):
        getting_started = " ".join(read("../../docs/vi/02-getting-started.md").split())
        reference = " ".join(read("../../docs/vi/10-platform-support.md").split())

        for body in (getting_started, reference):
            for marker in (
                "Claude Code",
                "Codex",
                "Cursor",
                "Antigravity",
                "Gemini CLI",
                "GitHub Copilot",
            ):
                self.assertIn(marker, body)
            self.assertIn("Antigravity = `ask_question`", body)
            self.assertIn("Gemini CLI = `ask_user`", body)
            self.assertIn("GitHub Copilot = text fallback", body)
            self.assertNotIn("bốn host", body)
            self.assertNotIn("mọi hành động đáng kể", body)

    def test_l2_ship_authorizes_only_after_base_and_evidence_are_final(self):
        command = " ".join(read("commands/ship.md").split())
        finishing = " ".join(
            read("skills/finishing-a-development-branch/SKILL.md").split()
        )

        for body in (command, finishing):
            self.assertIn("authorizedBaseSha", body)
            self.assertIn("any later base movement invalidates", body)
            self.assertIn("resolve again", body)
        self.assertIn(
            "fetch, rebuild the integration candidate, review, and verify before",
            command,
        )
        self.assertIn("versionBumpDecision", command)
        self.assertIn("effectDecisions", command)
        self.assertIn("part of the original exact ship choice", command)
        self.assertNotIn("git pull", finishing)
        self.assertIn("ship validate-target TASK-NNN --json", finishing)
        self.assertIn("must equal `resolvedShipChoice.authorizedBaseSha`", finishing)

    def test_l2_validate_target_passes_the_resolved_base(self):
        # TASK-293: L2 writes no shipGate marker, so validate-target has no
        # base to fall back on unless the L2 call passes it explicitly.
        finishing = " ".join(
            read("skills/finishing-a-development-branch/SKILL.md").split()
        )
        start = finishing.index("**L2 —")
        l2 = finishing[start:finishing.index("**L3 —", start)]
        self.assertIn(
            "ship validate-target TASK-NNN --authorized-base-sha "
            "<literal-resolvedShipChoice.authorizedBaseSha> --json",
            l2,
        )

    def test_l2_records_validated_outcome_before_workspace_cleanup(self):
        finishing = read("skills/finishing-a-development-branch/SKILL.md")
        start = finishing.index("**L2 —")
        l2 = finishing[start:finishing.index("**L3 —", start)]
        self.assertIn("ship TASK-NNN --outcome merge-local", l2)
        self.assertIn("before worktree cleanup", l2)
        cleanup = finishing[finishing.index("### Step 6:"):]
        self.assertIn("merge-local", cleanup)
        self.assertIn("recorded successfully", cleanup)
        command = read("commands/ship.md")
        self.assertIn("record merge-local before worktree cleanup", command)
        self.assertIn("policy check --when ship --task-id TASK-NNN", command)

    def test_remote_init_and_cross_repo_links_confirm_exact_external_writes_once(self):
        project = " ".join(read("commands/project.md").split())

        self.assertIn(
            "remote initialization always requires one exact external-write confirmation",
            project,
        )
        self.assertIn("explicit `--sync remote` does not bypass", project)
        self.assertIn("returned confirmation is carried into setup", project)
        self.assertIn(
            "explicit flags never bypass this cross-repository confirmation",
            project,
        )
        self.assertIn("do not ask a second generic confirmation", project)

    def test_routine_entrypoints_and_sole_task_do_not_reconfirm(self):
        discuss = " ".join(read("commands/discuss.md").split())
        axon = " ".join(read("commands/axon.md").split())
        interaction = " ".join(
            read("skills/interaction-contract/SKILL.md").split()
        )

        self.assertIn(
            "explicit invocation or sole compatible task authorizes the exact routine spec flow",
            discuss,
        )
        self.assertNotIn("Writing the spec is a significant action", discuss)
        self.assertIn("returned routing selection is the authorization", axon)
        self.assertNotIn("confirm before routing", axon)
        self.assertIn(
            "never dispatching before the user has made that selection", axon
        )
        self.assertIn(
            "do not ask the user to type or select the command again", axon
        )
        self.assertIn("preflight, lease/run, and approval guards", axon)
        self.assertIn(
            "high-impact boundary overrides invocation, explicit flags, defaults, locks, and `mode=auto`",
            interaction,
        )

    def test_execute_choice_transport_uses_runtime_capability_not_host_name(self):
        execute = " ".join(read("commands/execute.md").split())
        interaction = " ".join(
            read("skills/interaction-contract/SKILL.md").split()
        )

        self.assertIn("detect a callable multi-select capability at runtime", execute)
        self.assertIn("lossless numbered-text multi-select fallback", execute)
        self.assertNotIn("numbered-text fallback accepting space/comma-separated IDs on other hosts", execute)
        self.assertIn("runtime capability overrides the host label", interaction)
        self.assertNotIn("On **Copilot** there is no such control", interaction)
        self.assertNotIn("reliably callable on this host", interaction)

    def test_overview_using_axon_and_readme_cover_six_hosts_without_blanket_confirms(self):
        overview = " ".join(read("../../docs/vi/01-overview.md").split())
        using_axon = " ".join(read("skills/using-axon/SKILL.md").split())
        readme = " ".join((REPO_ROOT / "README.md").read_text(encoding="utf-8").split())

        for body in (overview, using_axon, readme):
            for host in (
                "Claude Code", "Codex", "Cursor", "Antigravity",
                "Gemini CLI", "Copilot",
            ):
                self.assertIn(host, body)
            self.assertNotIn("across four assistants", body)
            self.assertNotIn("preview→confirm for significant actions", body)
        self.assertIn("callable runtime capability", using_axon)
        self.assertIn("callable runtime capability", readme)

    def test_v5_ship_proposal_remote_revalidation_and_atomic_rule_edit_contracts(self):
        ship = " ".join(read("commands/ship.md").split())
        finishing = " ".join(
            read("skills/finishing-a-development-branch/SKILL.md").split()
        )
        rule = " ".join(read("commands/rule.md").split())
        vi_readme = " ".join(read("../../docs/vi/README.md").split())

        self.assertIn(
            "policy propose --when ship.step.before:create-mr", ship)
        self.assertIn("engine-owned read-only proposal", ship)
        self.assertIn("only `bump-version` and `bump-all`", ship)
        self.assertIn("never executes project-local effect code", ship)
        self.assertIn("ship validate-target", finishing)
        self.assertIn("immediately before MR/PR creation", finishing)
        self.assertIn("immediately before auto-merge", finishing)
        self.assertIn("policy rule replace", rule)
        self.assertIn("single atomic policy write", rule)
        self.assertNotIn(
            "policy rule remove <id>` followed by `policy rule add", rule)
        for host in (
            "Claude Code", "OpenAI Codex", "Google Antigravity", "Cursor",
            "Gemini CLI", "GitHub Copilot",
        ):
            self.assertIn(host, vi_readme)

    def test_v6_remote_validation_is_after_bump_commit_and_before_external_create(self):
        body = read("skills/finishing-a-development-branch/SKILL.md")
        bump_commit = body.find('git commit -m "<lang.git release commit message>"')
        validate = body.find("ship validate-target", bump_commit)
        gitlab_create = body.find("glab mr create --repo", bump_commit)
        github_create = body.find("gh pr create --base", bump_commit)

        self.assertGreaterEqual(bump_commit, 0)
        self.assertGreater(validate, bump_commit)
        self.assertGreater(gitlab_create, validate)
        self.assertGreater(github_create, validate)
        normalized = " ".join(body.split())
        self.assertIn("proposalFingerprint", normalized)
        self.assertIn("providerMergedSha", normalized)

    def test_glab_mr_create_never_uses_fill_or_push(self):
        # glab --fill sets push=true and pushes current HEAD; on executionScope=primary HEAD is
        # the default branch after ship-commit, so the push lands main on the task branch.
        body = read("skills/finishing-a-development-branch/SKILL.md")
        lines = [l for l in body.splitlines() if l.startswith("glab mr create ") and "--source-branch" in l]
        self.assertGreaterEqual(len(lines), 1)
        for line in lines:
            tokens = line.split()
            # glab takes the source project from the shell cwd unless both are named.
            self.assertIn("--repo", tokens, line)
            self.assertIn("--head", tokens, line)
            self.assertNotIn("--fill", tokens, line)
            self.assertNotIn("-f", tokens, line)
            self.assertNotIn("--push", tokens, line)
            self.assertIn("--title", tokens, line)
            self.assertIn("--description-file", tokens, line)

    def test_github_pr_create_uses_explicit_localized_title_and_body(self):
        paths = (
            "skills/finishing-a-development-branch/SKILL.md",
            "skills/finishing-a-development-branch/references/open-pr-and-keep.md",
        )
        for path in paths:
            body = (ROOT / path).read_text(encoding="utf-8")
            lines = [line for line in body.splitlines()
                     if line.strip().startswith("gh pr create --base")]
            self.assertEqual(len(lines), 1, path)
            tokens = lines[0].split()
            self.assertNotIn("--fill", tokens, path)
            self.assertIn("--title", tokens, path)
            self.assertIn("--body-file", tokens, path)
            self.assertIn('"<literal-title>"', lines[0], path)
            self.assertIn("<literal-description-path>", tokens, path)

    def test_l3_pushes_task_branch_by_name_after_ship_commit_before_create(self):
        body = read("skills/finishing-a-development-branch/SKILL.md")
        ship_commit = body.find("evidence TASK-NNN ship-commit")
        push = body.find("git push -u origin <literal-feature-branch>", ship_commit)
        validate = body.find("ship validate-target", ship_commit)
        gitlab_create = body.find("glab mr create --repo", ship_commit)
        open_pr_section = body.find("#### Resolved choice: Push and Create PR")
        self.assertGreaterEqual(ship_commit, 0)
        self.assertGreater(push, ship_commit)
        self.assertLess(push, open_pr_section)  # the L3 push, not the open-PR one
        self.assertLess(push, validate)
        self.assertLess(push, gitlab_create)

    def test_v8_engine_owns_exact_provider_query_and_ship_envelope(self):
        body = read("skills/finishing-a-development-branch/SKILL.md")
        normalized = " ".join(body.split())

        self.assertIn("--task-id TASK-NNN", normalized)
        self.assertIn("--ship-choice create-mr", normalized)
        self.assertIn("authorizationEnvelope", normalized)
        self.assertIn(
            "glab mr view <literal-exact-task-pr-number> "
            "--repo <literal-provider-repository> --output json",
            normalized,
        )
        self.assertIn(
            "gh pr view <literal-exact-task-pr-number> "
            "--repo <literal-provider-repository> "
            "--json state,mergeCommit,headRefOid,baseRefName,number,url",
            normalized)
        self.assertIn("squash_commit_sha", normalized)
        self.assertIn("providerTargetBranch", normalized)
        for flag in (
            "--provider-pr-ref", "--provider-state",
            "--provider-merged-sha", "--provider-head-sha",
        ):
            self.assertNotIn(flag, normalized)


class VerifyIsNotALifecycleForkTest(unittest.TestCase):
    """Ba tầng phải cùng nói một điều về verify.

    Engine không có bước verify trong LIFECYCLE_COMMANDS, còn cổng review→ship
    đòi cả hai evidence trên cùng headSha. Nên menu bàn giao không được bày
    verify như một cửa ngang hàng review."""

    def test_handoff_menu_does_not_offer_verify_beside_review(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("## Next-action menu", body)
        self.assertNotIn("chạy lại test/lint cho chắc", body)

    def test_menu_takes_option_one_from_engine_next_command(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("nextCommand", body)

    def test_review_runs_verification_on_the_clean_path(self):
        body = read("commands/review.md")
        self.assertIn("--kind verify", body)
        self.assertIn("verify.before:run", body)

    def test_verify_command_states_its_repair_role(self):
        body = read("commands/verify.md")
        self.assertIn("LIFECYCLE_COMMANDS", body)
        self.assertIn("stale-evidence", body)

    def test_independent_review_menu_drops_the_dead_save_verb(self):
        """`review save` dung 1 lan / 189 task. Rut khoi menu, giu lai verb."""
        body = read("commands/review.md")
        self.assertNotIn("lưu review report", body)
        self.assertIn("review TASK-NNN save", body)


class TrackedWorkflowCheckpointsInventoryTest(unittest.TestCase):
    """TASK-204: Authoritative inventory and contract enforcement for tracked workflow checkpoints."""

    TRACKED_HANDOFFS = [
        # (rel_path, milestone, expected_kind, expected_artifacts, has_pending_decision)
        ("commands/task.md", "task_creation", "task_created", ["task.md"], False),
        ("commands/task.md", "peer_link_selection", "peer_link", [], True),
        ("commands/do.md", "do_scope_handoff", "scope_handoff", ["task.md"], True),
        ("commands/debug.md", "debug_artifact_handoff", "debug_findings", ["debug.md"], False),
        ("commands/verify.md", "verify_evidence_handoff", "verify_evidence", [], False),
        ("commands/discuss.md", "spec_handoff", "spec_ready", ["spec.md", "summary.md"], True),
        ("commands/plan.md", "plan_handoff", "plan_ready", ["plan.md", "summary.md"], True),
        ("commands/execute.md", "execute_handoff", "execute_complete", ["summary.md"], False),
        ("commands/review.md", "review_handoff", "review_ready", ["summary.md"], True),
        ("commands/orchestrate.md", "orchestrate_handoff", "orchestrate_milestone", ["summary.md"], False),
        ("commands/ship.md", "ship_choice_handoff", "ship_choice", [], True),
        ("skills/executing-tasks/SKILL.md", "before_execute", "before_execute", [], False),
        ("skills/executing-tasks/SKILL.md", "progress_checkpoint", "progress", [], False),
        ("skills/finishing-a-development-branch/SKILL.md", "branch_finish_choice", "ship_choice", [], True),
    ]

    DELEGATED_SKILLS = [
        # (rel_path, delegated_to)
        ("skills/executing-plans/SKILL.md", "caller"),
        ("skills/subagent-driven-development/SKILL.md", "caller"),
        ("skills/orchestrated-authoring/SKILL.md", "orchestrate"),
        ("skills/requesting-code-review/SKILL.md", "review"),
    ]

    def test_interaction_contract_contains_authoritative_inventory(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("## Tracked workflow checkpoints inventory", body)
        self.assertIn("checkpoint TASK-NNN --kind", body)
        for _, milestone, kind, _, _ in self.TRACKED_HANDOFFS:
            self.assertIn(kind, body, f"Checkpoint kind {kind} missing in inventory table")

    def test_tracked_milestones_require_checkpoint_in_source_contracts(self):
        for rel_path, milestone, kind, artifacts, _ in self.TRACKED_HANDOFFS:
            body = read(rel_path)
            self.assertIn(
                "checkpoint",
                body.lower(),
                f"{rel_path} ({milestone}) must document checkpoint requirement",
            )
            self.assertIn(
                kind,
                body,
                f"{rel_path} ({milestone}) must mention checkpoint kind '{kind}'",
            )

    def test_delegated_skills_explicitly_delegate_checkpoint_responsibility(self):
        for rel_path, delegator in self.DELEGATED_SKILLS:
            body = read(rel_path)
            self.assertIn(
                "checkpoint",
                body.lower(),
                f"{rel_path} must mention checkpoint delegation",
            )
            self.assertTrue(
                "caller" in body.lower() or "delegate" in body.lower() or delegator.lower() in body.lower(),
                f"{rel_path} must state that checkpoint is delegated to {delegator}",
            )

    def test_task_created_checkpoint_declares_already_written_task_files(self):
        # TASK-291: agents draft spec.md before the baseline checkpoint and get refused.
        task = read("commands/task.md")
        idx = task.find("--kind task_created --artifacts")
        self.assertNotEqual(idx, -1)
        after = task[idx:idx + 700]
        self.assertIn("spec.md", after)
        self.assertIn("same `--artifacts`", after)
        self.assertIn("sync --manual", after)
        inventory = read("skills/interaction-contract/references/checkpoints.md")
        row = next(line for line in inventory.splitlines()
                   if line.startswith("| Task creation |"))
        self.assertIn("spec.md", row)
        improve = read("skills/task-state/references/improve-mode.md")
        self.assertIn("own dirty files out of `--artifacts`", improve)

    def test_untracked_quick_is_excluded_from_checkpoint(self):
        body = read("commands/quick.md")
        self.assertNotIn("checkpoint TASK-NNN", body)

    def test_review_checkpoints_evidence_before_user_readiness(self):
        body = read("commands/review.md")
        chk_idx = body.find("checkpoint TASK-NNN --kind review_ready")
        readiness_idx = body.find("approval TASK-NNN --gate userReadiness")
        self.assertNotEqual(chk_idx, -1)
        self.assertNotEqual(readiness_idx, -1)
        self.assertLess(chk_idx, readiness_idx, "checkpoint must precede userReadiness approval")

    def test_interaction_contract_checkpoint_precedes_menu(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("artifacts → checkpoint → human choice/menu", body)
        self.assertIn("Checkpoint failure stops the command immediately", body)

    def test_tracked_writers_document_checkpoint_before_human_choice(self):
        discuss_body = read("commands/discuss.md")
        chk_idx = discuss_body.find("checkpoint TASK-NNN --kind spec_ready")
        spec_appr = discuss_body.find("--gate spec --decision approved")
        self.assertNotEqual(chk_idx, -1)
        self.assertNotEqual(spec_appr, -1)
        self.assertLess(chk_idx, spec_appr)

        plan_body = read("commands/plan.md")
        chk_idx = plan_body.find("checkpoint TASK-NNN --kind plan_ready")
        plan_appr = plan_body.find("--gate plan --decision approved")
        self.assertNotEqual(chk_idx, -1)
        self.assertNotEqual(plan_appr, -1)
        self.assertLess(chk_idx, plan_appr)

        ship_body = read("commands/ship.md")
        chk_idx = ship_body.find("checkpoint TASK-NNN --kind ship_choice")
        self.assertNotEqual(chk_idx, -1)


class ReviewRoundCapContract(unittest.TestCase):
    """A review loop that never ends burns tokens without finding more (TASK-248)."""

    def test_whole_task_review_escalates_after_cap_across_invocations(self):
        body = " ".join(read("commands/review.md").split())
        self.assertIn("Round cap", body)
        self.assertIn("reviewIteration` is 3 or more", body)
        self.assertIn("stop and ask the user", body)

    def test_sdd_fix_loop_is_capped(self):
        body = " ".join(read("skills/subagent-driven-development/SKILL.md").split())
        self.assertIn("at most 3 fix rounds per task", body)
        self.assertIn("escalate to the user", body)
        self.assertIn("final whole-branch fix wave", body)
        self.assertIn("at most 3 rounds", body)
        self.assertNotIn("Repeat until approved", body)

    def test_explicit_loop_n_is_advance_approval(self):
        body = " ".join(read("commands/review.md").split())
        self.assertIn("advance approval for rounds up to N", body)
        self.assertIn("N more rounds within this invocation", body)

    def test_plan_review_rounds_are_capped(self):
        body = " ".join(read("commands/plan.md").split())
        self.assertIn("third `CHANGES` round", body)
        self.assertIn("plan_review_recorded", body)

    def test_orchestrate_revises_plan_on_changes_until_cap(self):
        body = " ".join(read("commands/orchestrate.md").split())
        self.assertIn("revise `plan.md` through `axon:orchestrated-authoring`", body)
        self.assertIn("re-dispatch `plan-reviewer`", body)
        self.assertIn("plan_review_recorded", body)
        self.assertIn("third `CHANGES` round", body)
        self.assertIn("do not consume `run attempt`", body)
        self.assertIn("widen the approved scope", body)
        self.assertIn("no prompt; the invocation already authorized fixing the plan", body)
        self.assertIn("every round's surviving Critical findings", body)
        self.assertNotIn("`CHANGES` verdict → `block` + stop", body)


class ReviewAutoSaveBeforeFixQuestionTest(unittest.TestCase):
    """TASK-298: verdict + findings are saved before the fix question, and resumed next time."""

    def section(self):
        body = read("commands/review.md")
        return body[body.index("## Whole-task shipping review"):]

    def test_save_happens_before_the_fix_question(self):
        body = self.section()
        anchor = body.index("Save the verdict before asking")
        self.assertLess(anchor, body.index("If Critical or Important findings exist"))
        save = body[anchor:body.index("If Critical or Important findings exist")]
        self.assertIn("review TASK-NNN save", save)
        self.assertIn("--head <literal-head-sha>", save)
        self.assertIn("--findings-file", save)
        self.assertIn(".planning/tasks/TASK-NNN/reviews/", save)

    def test_exactly_one_save_instruction_per_round(self):
        body = self.section()
        self.assertEqual(body.count("review TASK-NNN save"), 1)

    def test_resume_rules_are_spelled_out(self):
        body = self.section()
        resume = body[body.index("Resume saved findings"):]
        self.assertIn("review TASK-NNN list --json", resume)
        self.assertIn("<headSha>..HEAD", resume)
        self.assertIn("merge-base --is-ancestor", resume)
        self.assertIn("dispatch no reviewer", resume)
        self.assertIn("full review", resume)


if __name__ == "__main__":
    unittest.main()
