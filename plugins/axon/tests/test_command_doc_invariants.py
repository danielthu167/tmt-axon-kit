"""Guards the single-source invariant for command docs.

Scope note: this locks that every stateful command routes confirm/menu behavior to
the interaction-contract and that no command re-defines the risk-class matrix. It is
NOT a measure of prose-duplication reduction — the full Phase 1 sweep (trimming
duplicated confirm/menu prose across every command doc) is deferred to a follow-up
task. See TASK-105 spec.md Phase 1.
"""
import pathlib
import re
import unittest

CMDS = pathlib.Path(__file__).parents[1] / "commands"
# Identity/menu-only commands that never touch task state or run confirm menus.
NO_CONTRACT = {"about.md"}


class CommandDocInvariants(unittest.TestCase):
    def test_every_stateful_command_references_contract(self):
        for md in sorted(CMDS.glob("*.md")):
            if md.name in NO_CONTRACT:
                continue
            text = md.read_text(encoding="utf-8")
            self.assertIn(
                "interaction-contract", text,
                f"{md.name} must route confirm/menu behavior to interaction-contract")

    def test_no_command_redefines_confirmation_matrix(self):
        # The risk-class matrix is the single source of truth; it lives ONLY in
        # the interaction-contract skill, never copied into a command doc.
        for md in sorted(CMDS.glob("*.md")):
            text = md.read_text(encoding="utf-8")
            self.assertNotIn(
                "Confirmation matrix", text,
                f"{md.name} must not re-define the confirmation matrix")


class StopCommandContract(unittest.TestCase):
    """TASK-503: /axon:stop names every wrap-up duty the user asked for."""

    def test_stop_names_every_wrap_up_duty(self):
        text = " ".join((CMDS / "stop.md").read_text(encoding="utf-8").split())
        for phrase in ("axon:lean-core", "interaction-contract", "preflight --context",
                       "status first", "subagent", "background", "workflow", "monitor",
                       "one task", "wip push", "/axon:ship", "never --force", "no MR",
                       "Next steps", "Running work", "Waiting on", "Assumptions", "Files",
                       "end --context", "host memory"):
            self.assertIn(phrase, text, phrase)

    def test_router_sends_stop_phrases_to_stop(self):
        router = " ".join((CMDS / "axon.md").read_text(encoding="utf-8").split())
        self.assertIn('"dừng", "để làm sau", "kết thúc phiên", "stop", "wrap up") → `/axon:stop`',
                      router)


CALL_DOCS = ("discuss", "plan", "execute", "review", "verify", "ship", "do",
             "orchestrate")
MARKER_LINE = re.compile(r"^([ \t]*)<!-- axon-call -->\s*$")
CALL_PREFIX = "<literal-axon-root>/scripts/axon-state.cmd --repo "


def marked_fences(text):
    """(line_no, fence_open_or_None, first_body_line) for every marker."""
    lines = text.splitlines()
    out = []
    for i, line in enumerate(lines):
        m = MARKER_LINE.match(line)
        if not m:
            continue
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        fence = nxt if nxt == f"{m.group(1)}```text" else None
        body = lines[i + 2].strip() if fence and i + 2 < len(lines) else ""
        out.append((i + 1, fence, body))
    return out


class DocCallFenceTests(unittest.TestCase):
    """TASK-194 Step 2b: the happy-path state-CLI calls of the eight lifecycle
    command docs are machine-countable as `<!-- axon-call -->`-marked `text`
    fences, and the first one is always the mandatory preflight."""

    def test_every_call_doc_has_a_marker(self):
        for name in CALL_DOCS:
            text = (CMDS / f"{name}.md").read_text(encoding="utf-8")
            self.assertTrue(marked_fences(text), f"{name}.md has no axon-call marker")

    def test_every_marker_is_followed_by_a_text_fence(self):
        for name in CALL_DOCS:
            text = (CMDS / f"{name}.md").read_text(encoding="utf-8")
            for line_no, fence, body in marked_fences(text):
                self.assertIsNotNone(
                    fence, f"{name}.md:{line_no} marker not followed by ```text")
                self.assertTrue(body.startswith(CALL_PREFIX),
                                f"{name}.md:{line_no} fence body {body!r}")

    def test_executing_tasks_skill_has_marked_calls(self):
        """Execute-phase calls live in the skill; preflight-first applies to
        the eight command docs only."""
        skill = CMDS.parent / "skills" / "executing-tasks" / "SKILL.md"
        fences = marked_fences(skill.read_text(encoding="utf-8"))
        self.assertTrue(fences)
        for line_no, fence, body in fences:
            self.assertIsNotNone(fence, f"SKILL.md:{line_no}")
            self.assertTrue(body.startswith(CALL_PREFIX), f"SKILL.md:{line_no}")

    def test_first_marked_fence_is_preflight(self):
        for name in CALL_DOCS:
            text = (CMDS / f"{name}.md").read_text(encoding="utf-8")
            first = marked_fences(text)[0][2]
            rest = first[len(CALL_PREFIX):].split()
            self.assertEqual(rest[1], "preflight", f"{name}.md first call {first!r}")


# --- TASK-194 Step 8 (R6-R10): docs consume the `preflight --include` payload ---

INCLUDE_VALUES = {
    "evidence", "planReview", "requirements", "crossRepo", "documentation",
}
# `/do` creates its task after preflight, so every include block would be null.
NO_INCLUDE = {"do"}
# Reads R6 targets: they must not run before the first mutation.
REMOVABLE_READS = {("show", None), ("status", None), ("evidence", "status"),
                   ("plan-review", "status")}
MUTATING = {"transition", "approval", "journal", "create", "update", "run",
            "progress", "ship", "lease", ("evidence", "record"),
            ("plan-review", "record"), ("policy", "propose")}
# Reads that stay before the first mutation because the payload does not carry
# their data. Each needs a reason.
KEPT_READS = {("plan", ("status", None)): "testStrategy is not in the preflight payload"}

# Every read removed in Step 8 -> payload field(s) that replace it. The test below
# runs a real `preflight --include` and asserts each path exists.
FIELD_REPLACES = {
    ("ship", "evidence TASK-NNN status --json"): ["evidence.review.fresh",
                                                   "evidence.review.reason",
                                                   "evidence.verify.fresh",
                                                   "evidence.verify.reason"],
    ("ship", "status TASK-NNN (executionScope)"): ["requestedTask.executionScope"],
    ("verify", "evidence TASK-NNN status (prior verify)"): ["evidence.verify.status",
                                                            "evidence.verify.fresh",
                                                            "evidence.verify.bindingHash"],
    ("plan", "policy enforce --scope plan.review"): ["planReview.requirement",
                                                     "requirements.planReview"],
    ("orchestrate", "policy enforce --scope plan.review"): ["planReview.requirement"],
    ("review", "evidence TASK-NNN status (review reuse)"): ["evidence.review.fresh",
                                                           "evidence.review.status",
                                                           "evidence.review.headSha"],
}
REMOVED_FENCES = {
    "ship": "evidence TASK-NNN status --json",
    "plan": "policy enforce --scope plan.review",
    "orchestrate": "policy enforce --scope plan.review",
}


def call_rest(body):
    """Tokens after `--repo .` of one marked fence body."""
    return body[len(CALL_PREFIX):].split()[1:]


def verb_key(tokens):
    verb = tokens[0]
    rest = tokens[1:]
    if rest and re.fullmatch(r"TASK-(?:NNN|\d+)", rest[0]):
        rest = rest[1:]
    sub = rest[0] if rest and not rest[0].startswith("-") else None
    return verb, sub


def is_mutation(key):
    return key[0] in MUTATING or key in MUTATING


class DocPayloadConsumptionTests(unittest.TestCase):
    """TASK-194 Step 8 (R6): one `preflight --include` up front, no redundant read
    before the first mutation."""

    def bodies(self, name):
        return [b for _, _, b in marked_fences(
            (CMDS / f"{name}.md").read_text(encoding="utf-8"))]

    def test_preflight_include_exactly_once_and_first(self):
        for name in CALL_DOCS:
            bodies = self.bodies(name)
            preflights = [b for b in bodies if call_rest(b)[0] == "preflight"]
            self.assertEqual(len(preflights), 1, name)
            self.assertEqual(call_rest(bodies[0])[0], "preflight", name)
            tokens = call_rest(bodies[0])
            if name in NO_INCLUDE:
                self.assertNotIn("--include", tokens, name)
                continue
            self.assertIn("--include", tokens, name)
            values = tokens[tokens.index("--include") + 1].split(",")
            self.assertTrue(values, name)
            self.assertLessEqual(set(values), INCLUDE_VALUES, name)

    def test_no_redundant_read_before_first_mutation(self):
        for name in CALL_DOCS:
            for body in self.bodies(name)[1:]:
                key = verb_key(call_rest(body))
                if is_mutation(key):
                    break
                if key[0] in {"show", "status"}:
                    key = (key[0], None)
                if key in REMOVABLE_READS:
                    self.assertIn((name, key), KEPT_READS,
                                  f"{name}.md reads {key} before its first mutation")

    def test_removed_fences_are_gone(self):
        for name, needle in REMOVED_FENCES.items():
            for body in self.bodies(name):
                self.assertNotIn(needle, body, f"{name}.md still calls {needle!r}")

    def test_ship_evidence_status_uses_no_json_flag(self):
        for name in CALL_DOCS:
            text = (CMDS / f"{name}.md").read_text(encoding="utf-8")
            self.assertNotRegex(text, r"evidence (TASK-NNN )?status --json", name)


class PayloadFieldReplacementTests(unittest.TestCase):
    """TASK-194 Step 8 (R6): every removed read has its replacement field in a
    real `preflight --include` payload."""

    @classmethod
    def setUpClass(cls):
        import json
        import subprocess
        import sys
        import tempfile
        tests_dir = pathlib.Path(__file__).parent
        sys.path.insert(0, str(tests_dir))
        sys.path.insert(0, str(tests_dir.parent / "scripts"))
        from task_state_test_helpers import (install_fake_github_identity,
                                             make_temp_repos, run_cli)
        cls.temp = tempfile.TemporaryDirectory()
        repo, = make_temp_repos(cls.temp.name, 1)
        env = install_fake_github_identity(repo)
        tid = run_cli(repo, "create", "--title", "t", "--type", "feature",
                      "--preset", "full", env=env).strip()
        proc = subprocess.run(
            [sys.executable, str(CMDS.parent / "scripts" / "task_state.py"),
             "--repo", str(repo), "preflight", tid, "--include",
             ",".join(sorted(INCLUDE_VALUES))],
            capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr
        cls.payload = json.loads(proc.stdout)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_every_replacement_field_exists(self):
        for (doc, read), fields in FIELD_REPLACES.items():
            for dotted in fields:
                node = self.payload
                for part in dotted.split("."):
                    self.assertIsInstance(node, dict, f"{doc}: {read} -> {dotted}")
                    self.assertIn(part, node, f"{doc}: {read} -> {dotted}")
                    node = node[part]


class EvidenceReuseRuleTests(unittest.TestCase):
    """TASK-194 Step 8 (R7, R8, R9): reuse rules are written where agents read them."""

    def read(self, name):
        return (CMDS / f"{name}.md").read_text(encoding="utf-8")

    def test_review_and_orchestrate_reuse_fresh_review(self):
        for name in ("review", "orchestrate"):
            text = self.read(name)
            self.assertIn("evidence.review.fresh=true", text, name)
            self.assertIn("do not dispatch a second reviewer", text.lower(), name)
            self.assertIn("still blocks `review → ship`", text, name)

    def test_verify_reuses_fresh_verify_and_runs_affected_on_base_drift(self):
        text = self.read("verify")
        self.assertIn("evidence.verify", text)
        self.assertIn("bindingHash", text)
        self.assertIn("**do not** rerun the suite", text)
        # Depth rules of the base prose stay exactly (coordinator decision, R8 corrected).
        self.assertIn("Base went stale since the last verify (default branch moved, rebuild done)"
                      " → run `all`.", " ".join(text.split()))
        self.assertIn("prior PASS still fresh on this base) → `affected --changed <fix files...>`",
                      " ".join(text.split()))
        self.assertNotIn("base drift only", text)

    def test_research_reuse_requires_the_ledger_document(self):
        text = self.read("plan")
        self.assertIn("Reuse needs the document, not the row.", text)
        self.assertIn("exists", text)
        self.assertIn("log-only", text)
        self.assertIn("is a **miss**", text)

    def test_work_and_ship_refresh_codebase_map(self):
        work, ship = self.read("work"), self.read("ship")
        self.assertIn("codebase-map check --range HEAD~1..HEAD --json", work)
        self.assertIn("codebase-map check --task TASK-NNN --json", ship)
        for doc in (work, ship):
            self.assertIn("codebase-mapper", doc)
            self.assertIn("never changes", doc)  # advisory: outcome already recorded
            self.assertIn("sync --manual", doc)  # checkpoint rejects undeclared .planning residue

    def test_project_map_uses_mapper_focus_names(self):
        doc = self.read("project")
        self.assertIn("--focus tech|arch|quality|concerns", doc)
        self.assertNotIn("architecture`, `quality`", doc)


if __name__ == "__main__":
    unittest.main()
