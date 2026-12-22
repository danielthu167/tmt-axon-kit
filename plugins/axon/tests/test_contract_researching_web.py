"""Contract test: `researching-the-web` is the one place the outside-lookup rules live.

TASK-164. Every rule pinned below was previously either trapped inside the price-research
section of `making-solution-docs` (so only material pricing could use it) or missing
entirely (the ledger). The failure this guards against is a later "tidy-up" quietly
dropping one of them — most of all the three-state R3 gate and the un-lockable note, both
of which look redundant until the day they are not.
"""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).parents[1]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def flat(text: str) -> str:
    """Collapse runs of whitespace.

    These files are hand-wrapped prose, so a rule can sit either side of a line
    break depending on how long the sentence in front of it happens to be. Matching
    the raw text makes the test fail on re-wrapping, which teaches everyone to write
    unwrapped lines to keep a test happy — the tail wagging the dog.
    """
    return re.sub(r"\s+", " ", text)


class ContractAssertions(unittest.TestCase):
    def states(self, body: str, needle: str) -> None:
        # Not `assertIn`: its failure message pastes the entire file, which buries
        # the one thing the reader needs — which rule went missing.
        self.assertTrue(flat(needle) in flat(body),
                        f"missing: {needle!r}")

    def absent(self, body: str, needle: str) -> None:
        self.assertFalse(flat(needle) in flat(body),
                         f"should be gone: {needle!r}")


class ResearchingTheWebContract(ContractAssertions):
    def skill(self) -> str:
        return read("skills/researching-the-web/SKILL.md")

    def ladder(self) -> str:
        """Section 1 only — where a host name would actually do damage."""
        body = self.skill()
        start = body.index("## 1. The ladder")
        return body[start:body.index("## 2.")]

    # --- visibility -----------------------------------------------------

    def test_is_hidden_from_the_slash_menu(self):
        self.assertIn("user-invocable: false", self.skill())

    # --- the ladder -----------------------------------------------------

    def test_ladder_has_five_rungs(self):
        body = self.skill()
        for rung in ("R0", "R1", "R2", "R3", "R4"):
            self.states(body, f"**{rung}**")

    def test_r0_asks_the_ledger_before_spending_a_lookup(self):
        self.states(self.skill(), "recall")
        self.assertRegex(self.skill(), r"R0.*recall")

    def test_last_rung_asks_the_user_and_forbids_guessing(self):
        body = self.skill()
        self.states(body, "Never guess")
        self.assertRegex(body, r"R4.*ask the user")

    def test_rungs_are_declared_by_capability_not_by_host_name(self):
        """The overclaim this skill exists to stop: a rule keyed to a host name is
        wrong the moment that host gains or loses a tool."""
        body = self.skill()
        self.states(body, "host capability, never by host name")
        self.states(body, "honest degrade")

    def test_no_rung_is_pinned_to_a_named_host(self):
        """Scoped to the ladder itself.

        Elsewhere a host name is legitimate — §4 cites Claude in Chrome as the reason
        per-site permission exists, and §1 quotes "on Claude, use the browser" as the
        wording to avoid. A whole-file ban would forbid explaining the rule while
        stating it.
        """
        rows = [line for line in self.ladder().splitlines()
                if line.startswith("| **R")]
        self.assertEqual(len(rows), 5, "the ladder table lost or gained a rung")
        offenders = [row for row in rows if re.search(
            r"Claude|Codex|Cursor|Gemini|Copilot|Antigravity", row)]
        self.assertEqual(offenders, [],
                         f"a rung is defined by host name: {offenders}")
        # And the wording to avoid is quoted as such, so the rule is teachable.
        self.states(self.ladder(), '"on Claude, use the')

    # --- escalation -----------------------------------------------------

    def test_escalation_signals_are_all_present(self):
        body = self.skill()
        for signal in ("4xx/5xx", "JS shell", "does not carry the number",
                       "only after the page renders", "two sources disagree"):
            self.states(body, signal)

    def test_escalation_is_automatic_not_a_question(self):
        self.states(self.skill(), "climb immediately, do not ask")

    def test_deciding_claims_need_two_independent_sources(self):
        body = self.skill()
        self.states(body, "≥2 independent")
        self.states(body, "do **not** pick")

    # --- the boundary ---------------------------------------------------

    def test_boundary_rules_are_all_present(self):
        body = self.skill()
        for rule in ("public pages only", "no logging in", "no adding to a cart",
                     "no payment steps", "separate tab", "off limits",
                     "stop and ask"):
            self.states(body, rule)

    def test_login_walled_data_lowers_the_tier(self):
        self.states(self.skill(), "**lowers** the confidence")

    def test_the_users_own_tab_is_never_touched(self):
        body = self.skill()
        self.states(body, "do not reuse it")
        self.states(body, "do not close it for them")

    # --- tiers ----------------------------------------------------------

    def test_four_tiers_are_defined(self):
        body = self.skill()
        for tier in ("VERIFIED", "CITED", "INFERRED", "UNKNOWN"):
            self.states(body, f"`{tier}`")

    def test_money_aliases_map_one_to_one(self):
        """Quotations already show A/B/C/D to customers; renaming costs the reader
        and buys nothing, so the mapping table must survive."""
        body = self.skill()
        for alias in ("`A`", "`B`", "`C`", "`D`"):
            self.states(body, alias)
        self.states(body, "money-domain alias")

    def test_inferred_and_unknown_never_reach_a_customer_surface(self):
        self.states(self.skill(),
                    "`INFERRED` and `UNKNOWN` never reach a customer-facing")

    def test_cited_carries_a_url_and_the_date_read(self):
        body = self.skill()
        self.states(body, "**URL**")
        self.states(body, "**date read**")

    # --- the R3 gate ----------------------------------------------------

    def test_gate_has_three_states_not_two(self):
        body = self.skill()
        self.states(body, "Three states, not two")
        for state in ("Connected", "**Not connected**", "no such capability"):
            self.states(body, state)

    def test_middle_state_covers_site_permission_not_only_installation(self):
        """An installed extension can still be blocked per site — the case that made
        a two-state gate wrong in practice."""
        self.states(self.skill(), "not been granted permission")

    def test_no_capability_means_no_ask(self):
        body = self.skill()
        self.states(body, "**do not ask**")
        self.states(body, "asking for something the host cannot do is overclaim")

    def test_the_ask_names_the_cost_as_a_number(self):
        body = self.skill()
        self.states(body, "name the cost as a number")
        self.states(body, "never in general terms")

    def test_refusal_is_a_downgrade_with_three_obligations(self):
        body = self.skill()
        self.states(body, "A refusal is a downgrade, not a failure")
        self.states(body, "still-to-verify")
        self.states(body, "R3 unavailable")
        self.states(body, "no guessing to cover it")

    def test_a_refusal_is_never_written_down_anywhere(self):
        """The bug this prevents: a "don't ask again" that silently disables the gate
        for every future run."""
        body = self.skill()
        self.states(body, "lives for one run")
        self.states(body, "Never write it to `config.json`")
        self.states(body, "never turn it into a rule")

    def test_the_ask_happens_once_per_run(self):
        self.states(self.skill(), "ask **once**")

    def test_the_gate_is_documented_as_deliberately_not_lockable(self):
        """Without the stated reason, the next optimization pass "tidies" it away."""
        body = self.skill()
        self.states(body, "deliberately not lockable")
        self.states(body, "would die silently")

    # --- the ledger -----------------------------------------------------

    def test_no_code_no_write(self):
        body = self.skill()
        self.states(body, "no `RSCH-…`, no write")
        self.states(body, "RSCH-YYYYMMDD-NNNN")

    def test_the_rule_is_kept_by_a_mechanism_not_a_reminder(self):
        self.states(self.skill(),
                    "a rule living only in a SKILL.md never reaches the agent")

    def test_machine_ledger_is_always_written_and_never_committed(self):
        body = self.skill()
        self.states(body, "history.jsonl")
        self.states(body, "AXON_KIT_HOME")
        self.states(body, "never committed")

    def test_project_mirror_reuses_the_existing_index(self):
        body = self.skill()
        self.states(body, "RESEARCH-INDEX.json")
        self.states(body, "**No second index is built.**")

    def test_no_project_is_not_an_error(self):
        self.states(self.skill(), "**that is not an error**")

    def test_committed_ledger_is_treated_as_untrusted_on_the_read_path(self):
        self.states(self.skill(), "untrusted input on the read path")

    def test_privacy_is_stated_as_an_exclusion_list(self):
        body = self.skill()
        self.states(body, "**no page content**")
        self.states(body, "**no cookies**")

    # --- callers --------------------------------------------------------

    def test_agent_browser_is_named_as_the_r3_layer(self):
        """It was an orphan skill nothing called; this is what un-orphans it."""
        self.states(self.skill(), "the execution layer for **R3**")

    def test_every_caller_named_here_points_back(self):
        body = self.skill()
        for caller in ("agent-researcher", "agent-browser",
                       "/axon:plan"):
            self.states(body, caller)

    def test_routing_callers_gain_no_mandatory_step(self):
        self.states(self.skill(), "gains a mandatory step")


class CallersPointBackContract(ContractAssertions):
    """The wiring half: a shared skill nothing routes to is the orphan problem again."""

    def test_agent_browser_points_back_and_drops_the_external_cli(self):
        body = read("skills/agent-browser/SKILL.md")
        self.states(body, "axon:researching-the-web")
        self.absent(body, "external `agent-browser` CLI")

    def test_agent_browser_carries_the_three_state_gate(self):
        self.states(read("skills/agent-browser/SKILL.md").lower(), "not connected")

    def test_researcher_uses_the_common_provenance_vocabulary(self):
        body = read("agents/agent-researcher.md")
        for tier in ("VERIFIED", "CITED", "INFERRED", "UNKNOWN"):
            self.states(body, tier)

    def test_researcher_drops_the_old_assumed_tag(self):
        """Two provenance vocabularies with no mapping was the original complaint.

        The word may still appear once, saying what the old tag became — that is the
        mapping, not a survival. What must be gone is `[ASSUMED]` as a *listed tag*.
        """
        body = read("agents/agent-researcher.md")
        listed = [line for line in body.splitlines()
                  if line.lstrip().startswith("- `[ASSUMED]`")]
        self.assertEqual(listed, [], f"still an active tag: {listed}")
        self.states(body, "- `[INFERRED]`")

    def test_researcher_cites_the_ledger_code(self):
        self.states(read("agents/agent-researcher.md"), "RSCH-")

    def test_plan_command_shares_r0_with_the_ledger(self):
        self.states(read("commands/plan.md"), "research recall")

    def test_plan_command_names_the_second_writer_of_the_index(self):
        """Two writers on one index is exactly the kind of thing that has to be
        written down where the reader of either one will see it."""
        self.states(read("commands/plan.md"), "research log")

    def test_plan_command_never_dereferences_a_missing_research_document(self):
        """A `research-log` row has no document behind it. Reading `file` blindly is
        the bug the real dry-run surfaced."""
        body = read("commands/plan.md")
        self.states(body, "never dereference `file` without checking it")
        self.states(body, "`research-log`")
        self.states(body, "Do not read `file`")

    def test_the_light_touch_commands_only_point(self):
        for command in ("debug", "work", "explore", "verify"):
            with self.subTest(command=command):
                self.states(read(f"commands/{command}.md"),
                            "axon:researching-the-web")


if __name__ == "__main__":
    unittest.main()
