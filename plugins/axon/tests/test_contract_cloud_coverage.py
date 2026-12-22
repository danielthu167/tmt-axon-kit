"""Static checks that every command touching source reads the cloud setting through one gate."""

import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from axon_state.platforms import CLOUD_POLICY, COMMANDS  # noqa: E402

# Byte size of skills/cloud-dispatch/SKILL.md at the parent commit (whole file).
PARENT_SKILL_BYTES = 5035

GATE_COMMANDS = ("debug", "discuss", "do", "explore", "plan", "quick", "work", "clarify", "execute", "orchestrate")

LOCAL_GATE = {"ship"}
OWN_GATE = {"execute", "orchestrate", "review", "verify"}
REQUIRED_EXEMPT = {"diff"}


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def flat(text: str) -> str:
    return " ".join(text.split())


# --- Slice B: the Gate body, the description and the using-axon row -------------------------
class CloudCoverageContract(unittest.TestCase):
    def test_cloud_dispatch_description_requires_the_gate(self):
        head = read("skills/cloud-dispatch/SKILL.md").split("---")[1]
        desc = flat(head.split("description:", 1)[1].split("user-invocable:", 1)[0])
        self.assertTrue(desc.startswith('"') and desc.endswith('"'), desc)
        self.assertIn("Gate first", desc)
        self.assertIn("cloud get --host <id> --gate", desc)
        self.assertIn("only when the result is `cloud`", desc)
        self.assertNotIn("when the cloud mode is on", desc)

    def test_gate_body_calls_cloud_get_gate(self):
        body = flat(read("skills/cloud-dispatch/SKILL.md"))
        gate = body.split("## Gate", 1)[1].split("## Kinds", 1)[0]
        for needle in ("cloud get --host", "--gate", "route --host",
                       "never run the task locally in its place"):
            self.assertIn(needle, gate, needle)

    def test_skill_did_not_grow(self):
        # Scope: the whole file, not only the Gate; seven commands pay for it on every load.
        size = len((ROOT / "skills/cloud-dispatch/SKILL.md").read_bytes())
        self.assertLessEqual(size, PARENT_SKILL_BYTES)
        body = read("skills/cloud-dispatch/SKILL.md")
        for needle in ("extract-patch", "verify-applied", "git apply --check", "scope_violations"):
            self.assertIn(needle, body, needle)

    def test_dispatch_targets_the_repo_the_work_lands_in(self):
        # 2026-12-02: a session opened in a hub repo answered a `cloud` gate with silent local work on sibling repos
        # (no API credit used, nobody told). The gate and the dispatch commands must name the target repo.
        body = flat(read("skills/cloud-dispatch/SKILL.md"))
        self.assertIn("Work in another repo than `.`: use `--repo <target>` on every call", body)
        self.assertIn("a `cloud` gate never means silent local work", body)
        self.assertIn("axon-state.cmd --repo <target> cloud brief", body)
        self.assertIn("cloud_api.py run --repo <target>", body)

    def test_using_axon_names_every_reader(self):
        body = read("skills/using-axon/SKILL.md")
        row = next(line for line in body.splitlines() if line.startswith("| `/axon:cloud "))
        self.assertIn("cloud get --host <id> --gate", row)
        for name in GATE_COMMANDS[:-2] + ("project map",):
            self.assertIn(f"`{name}`", row, name)
        for name in ("execute", "orchestrate"):
            self.assertIn(f"`{name}`", row, name)


# --- Slice C: registry and per-kind command text ---------------------------------------------
class CloudPolicyRegistry(unittest.TestCase):
    def test_one_row_per_command_file_and_equals_commands(self):
        files = {p.stem for p in (ROOT / "commands").glob("*.md")}
        self.assertEqual(set(CLOUD_POLICY), files)
        self.assertEqual(set(CLOUD_POLICY), set(COMMANDS))

    def test_every_row_has_a_known_shape(self):
        for name, row in CLOUD_POLICY.items():
            body = read(f"commands/{name}.md")
            if row.startswith("gate:") and row != "gate:local-only":
                kind = row.split(":", 1)[1]
                self.assertIn(kind, ("explore", "write"), name)
                self.assertIn("axon:cloud-dispatch", body, name)
                self.assertIn("§ Gate", body, name)
                self.assertIn(f"kind `{kind}`", body, name)
            elif row == "gate:local-only":
                self.assertEqual(name, "clarify")
                self.assertIn("cloud get --host", body)
                self.assertIn("--gate", body)
                self.assertNotIn("axon:cloud-dispatch", body)
            elif row == "own-gate":
                self.assertIn(name, OWN_GATE)
                if name in ("review", "verify"):
                    self.assertIn("axon:cloud-dispatch", body, name)
            elif row == "local-gate":
                self.assertIn(name, LOCAL_GATE)
                self.assertNotIn("axon:cloud-dispatch", body, name)
            elif row.startswith("exempt:"):
                reason = row.split(":", 1)[1]
                self.assertTrue(10 <= len(reason) <= 120, (name, len(reason)))
                self.assertNotIn("axon:cloud-dispatch", body, name)
            else:
                self.fail(f"{name}: unknown row {row!r}")

    def test_fixed_sets(self):
        self.assertEqual({n for n, r in CLOUD_POLICY.items() if r == "local-gate"}, LOCAL_GATE)
        self.assertEqual({n for n, r in CLOUD_POLICY.items() if r == "own-gate"}, OWN_GATE)
        for name in REQUIRED_EXEMPT:
            self.assertTrue(CLOUD_POLICY[name].startswith("exempt:"), name)

    def test_own_gate_text_is_execute_cloud_mode(self):
        body = read("commands/execute.md")
        self.assertIn("**Cloud mode (opt-in, one task).**", body)
        self.assertIn("cloud get --host", body)
        self.assertIn("route", body)
        orchestrate = read("commands/orchestrate.md")
        self.assertIn("commands/execute.md` § Cloud mode", orchestrate)
        self.assertIn("cloud get --host", orchestrate)

    def test_registry_covers_the_execution_contract_kinds(self):
        kinds = {"explore": "explore", "discuss": "explore", "plan": "explore",
                 "work": "write", "do": "write", "quick": "write", "debug": "write"}
        for name, kind in kinds.items():
            self.assertEqual(CLOUD_POLICY[name], f"gate:{kind}", name)


class ClarifyAndProjectMap(unittest.TestCase):
    def test_clarify_runs_the_gate_and_loads_no_skill(self):
        body = read("commands/clarify.md")
        self.assertIn("cloud get --host <id> --gate", body)
        self.assertIn("Neo code", body)
        self.assertIn("Boundaries", body)
        self.assertIn("`only`", body)
        self.assertIn("`stop`", body)
        self.assertNotIn("axon:cloud-dispatch", body)

    def test_project_map_names_the_gate_with_kind_explore(self):
        body = read("commands/project.md")
        m = re.search(r"\*\*Cloud\.\*\*[^\n]*", body)
        self.assertTrue(m)
        self.assertIn("axon:cloud-dispatch", m.group(0))
        self.assertIn("kind `explore`", m.group(0))
        self.assertLess(body.index("## `map`"), m.start())

    def test_cloud_command_documents_gate_and_sidecar(self):
        body = read("commands/cloud.md")
        self.assertNotIn("axon:cloud-dispatch", body)
        for marker in ("--gate", "projectLayer", "uninitialized", "unresolved", "axon-cloud.json"):
            self.assertIn(marker, body)
        self.assertIn("passed as `--model <name>`", read("skills/lean-core/references/policy-scopes.md"))


# --- TASK-369: the gated commands run the gate call themselves ---------------------------------
GATE_KIND = {"explore": "explore", "discuss": "explore", "plan": "explore", "project": "explore",
             "do": "write", "quick": "write", "work": "write", "debug": "write"}


def cloud_paragraph(name: str) -> str:
    m = re.search(r"\*\*Cloud\.\*\*[^\n]*", read(f"commands/{name}.md"))
    assert m, name
    return m.group(0)


class CloudGateParagraph(unittest.TestCase):
    def test_gated_set_matches_the_registry(self):
        gated = {n for n, r in CLOUD_POLICY.items() if r.startswith("gate:") and r != "gate:local-only"}
        self.assertEqual(gated, set(GATE_KIND))

    def test_gate_paragraph_runs_the_gate_call_itself(self):
        for name in GATE_KIND:
            self.assertIn("cloud get --host <id> --gate --json", cloud_paragraph(name), name)

    def test_gate_paragraph_branches_come_before_the_skill_name(self):
        for name in GATE_KIND:
            p = cloud_paragraph(name)
            self.assertEqual(p.count("axon:cloud-dispatch"), 1, name)
            self.assertLess(p.index("`local`"), p.index("`stop`"), name)
            self.assertLess(p.index("`stop`"), p.index("axon:cloud-dispatch"), name)
            self.assertNotIn("run `axon:cloud-dispatch` § Gate", p, name)

    def test_gate_paragraph_local_and_stop_do_not_load_the_skill(self):
        for name in GATE_KIND:
            p = cloud_paragraph(name)
            needle = "Do not load any skill for `local` or `stop`"
            self.assertIn(needle, p, name)
            self.assertLess(p.index(needle), p.index("axon:cloud-dispatch"), name)

    def test_gate_paragraph_keeps_kind_gate_reference_and_failure_rule(self):
        for name, kind in GATE_KIND.items():
            p = cloud_paragraph(name)
            self.assertIn(f"kind `{kind}`", p, name)
            self.assertIn("§ Gate", p, name)
            self.assertIn("the `warning`", p, name)
            self.assertIn("never work locally in its place", p, name)
            self.assertIn("never reads", p, name)
            self.assertGreater(p.index(f"kind `{kind}`"), p.index("axon:cloud-dispatch"), name)

    def test_gate_paragraph_extras_survive(self):
        for name in ("explore", "discuss", "plan"):
            self.assertIn("untrusted until their cited lines are spot-checked", cloud_paragraph(name), name)
        self.assertIn("one line (cloud, provider, model, effort, session) with the findings",
                      cloud_paragraph("explore"))
        p = cloud_paragraph("debug")
        self.assertIn("Dispatch heartbeat", p)
        self.assertGreater(p.index("Dispatch heartbeat"), p.index("`cloud` →"))
        self.assertGreater(p.index("`cloud` →"), p.index("`stop`"))
        p = cloud_paragraph("project")
        self.assertIn("Before dispatching mappers", p)
        self.assertIn("never reads workspace source", p)

    def test_gate_paragraph_cloud_branch_follows_the_stop_branch(self):
        for name in GATE_KIND:
            p = cloud_paragraph(name)
            self.assertLess(p.index("`stop`"), p.index("`cloud` →"), name)
            self.assertLess(p.index("`cloud` →"), p.index("axon:cloud-dispatch"), name)


class BriefCallsNameHost(unittest.TestCase):
    def test_every_documented_brief_call_passes_host(self):
        # TASK-457: the backend is per host, so a brief without --host is always capped as session.
        calls = []
        for path in sorted((ROOT / "commands").glob("*.md")) + sorted((ROOT / "skills").rglob("*.md")):
            for line in path.read_text(encoding="utf-8").splitlines():
                calls += [(path.name, m) for m in re.findall(r"cloud brief TASK-NNN[^`]*", line)]
        self.assertGreaterEqual(len(calls), 5)
        for name, call in calls:
            self.assertIn("--host <id>", call, name)


class AuthoringStages(unittest.TestCase):
    REF = "skills/cloud-dispatch/references/authoring-stages.md"

    def test_claude_md_and_stage_list_agree(self):
        import cloud_brief
        text = (ROOT.parents[1] / "AGENTS.md").read_text(encoding="utf-8")
        sec = text[text.index("## Cloud mode only"):]
        for stage, _kind, _purpose in cloud_brief.CLOUD_STAGES:
            self.assertIn(f"`{stage}`", sec, stage)
        for token in ("TASK-361", "plan-review", "local is the manager", "TASK-375"):
            self.assertIn(token, sec, token)
        self.assertNotIn("stay manual", sec)

    def test_commands_dispatch_authoring_stages_and_keep_local_text(self):
        d, p, o = (flat(read(f"commands/{n}.md")) for n in ("discuss", "plan", "orchestrate"))
        a = flat(read("skills/orchestrated-authoring/SKILL.md"))
        for name, text in (("discuss", d), ("plan", p), ("orchestrate", o), ("authoring", a)):
            self.assertIn(self.REF, text, name)
            self.assertIn("locally", text, name)
        self.assertIn("spec-check", d)
        self.assertIn("spec-check", o)
        self.assertIn("plan-author", p)
        self.assertIn("plan-author", o)
        self.assertIn("--doc-out", p)
        self.assertIn("plan-review-findings.md", p)
        self.assertIn("Invoke `axon:brainstorming`", d)
        self.assertRegex(p, r"Invoke .*`axon:writing-plans`, but save the approved plan to")
        self.assertIn("Invoke `axon:orchestrated-authoring` to write `spec.md`", o)
        self.assertIn("to write `plan.md`", o)

    def test_reference_file(self):
        raw = (ROOT / self.REF).read_bytes()
        text = raw.decode("utf-8")
        for phrase in ("--purpose spec-check", "--purpose plan-author", "--doc-out", "route --host",
                       "--command spec-check", "--command plan-author", "plan-review-findings.md",
                       "fourth round", "Open questions", "QUESTIONS"):
            self.assertIn(phrase, text, phrase)
        self.assertNotIn("<!-- axon-call -->", text)
        self.assertLessEqual(len(raw), 3500)

    def test_skill_lists_all_purposes(self):
        text = read("skills/cloud-dispatch/SKILL.md")
        for purpose in ("spec-check", "plan-author", "plan-review", "review", "verify", "research"):
            self.assertIn(f"`{purpose}`", text.split("(`--purpose`)")[1].split("\n")[0], purpose)


if __name__ == "__main__":
    unittest.main()


# --- TASK-370: the cloud mode is shown up front, from the preflight payload -------------------

UPFRONT_COMMANDS = ("orchestrate", "execute", "do", "work", "plan", "discuss", "debug", "review", "verify", "ship")
LIGHT_COMMANDS = ("tasks", "report", "rule", "cloud", "stop")


class UpFrontModeContract(unittest.TestCase):
    def test_every_command_reads_cloud_from_preflight(self):
        for cmd in UPFRONT_COMMANDS:
            with self.subTest(cmd=cmd):
                text = flat(read(f"commands/{cmd}.md"))
                self.assertIn("`cloud`", text)
                self.assertIn("cloud <mode>", text.replace("`", ""))
                self.assertIn("preflight", text)
                self.assertIn("<source label>", text)
                self.assertIn("--host <host-id>", text)
                if cmd == "ship":
                    self.assertIn("all of ship runs local", text)
                else:
                    self.assertIn("mode-line.md", text)

    def test_ship_never_loads_cloud_dispatch(self):
        self.assertNotIn("axon:cloud-dispatch", read("commands/ship.md"))

    def test_mode_line_holds_the_phase_split(self):
        text = flat(read("skills/cloud-dispatch/references/mode-line.md"))
        self.assertIn("cloud used when its preconditions pass, else local with the reason", text)
        self.assertIn("spec-check, plan-author, plan-review, write, review and verify run in the cloud; "
                      "dialogue, menus, state, gates, lease, apply and ship run local", text)
        self.assertIn("`ship`: all local", text)

    def test_lean_core_names_the_intentional_skip(self):
        text = flat(read("skills/lean-core/SKILL.md"))
        self.assertIn("skip the cloud-mode check on purpose", text)
        for cmd in LIGHT_COMMANDS:
            self.assertIn(f"`{cmd}`", text)
