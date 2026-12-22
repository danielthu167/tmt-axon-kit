"""TASK-164: the `research` ledger — `log` / `list` / `recall`.

The ledger is what turns "always look it up before writing a web fact" from a
sentence in a SKILL.md into something a command can check: no `RSCH-…` id, no
write. So these tests care less about formatting than about the four properties
that make the id trustworthy — it is always written somewhere, it is written
append-only, a corrupt ledger cannot take a run down, and `recall` judges
freshness the same way `/axon:plan` does.
"""
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import init_temp_repo, run_cli, task_state

SCRIPT = pathlib.Path(__file__).parents[1] / "scripts" / "task_state.py"


def today() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")


def day_stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")


def plus_days(count: int) -> str:
    return (dt.datetime.now(dt.timezone.utc)
            + dt.timedelta(days=count)).strftime("%Y-%m-%d")


class ResearchLedgerTest(unittest.TestCase):
    """Drives the real argv path so argparse choices are exercised too."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.temp.name)
        self.home = self.base / "axon-home"
        self.repo = init_temp_repo(self.base, "repo")

    def tearDown(self):
        self.temp.cleanup()

    def env(self, **extra):
        env = dict(os.environ)
        env["AXON_KIT_HOME"] = str(self.home)
        env.update(extra)
        return env

    def cli(self, *args, repo=None, env=None):
        return run_cli(repo or self.repo, *args, env=env or self.env())

    def cli_raw(self, *args, repo=None, env=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(repo or self.repo), *args],
            capture_output=True, text=True, env=env or self.env(),
        )

    def history(self) -> pathlib.Path:
        return self.home / "research" / "history.jsonl"

    def project_log(self) -> pathlib.Path:
        return self.repo / ".planning" / "research" / "SEARCH-LOG.jsonl"

    def index(self) -> pathlib.Path:
        return self.repo / ".planning" / "research" / "RESEARCH-INDEX.json"

    def log_one(self, *, query="gia cam bien ap suat", topic=None, tool="search",
                tier="CITED", finding="120000 VND", urls=(), valid_until=None,
                task=None, reason=None, repo=None, env=None):
        args = ["research", "log", "--query", query, "--tool", tool,
                "--tier", tier, "--finding", finding]
        for url in urls:
            args += ["--url", url]
        if topic:
            args += ["--topic", topic]
        if valid_until:
            args += ["--valid-until", valid_until]
        if task:
            args += ["--task", task]
        if reason:
            args += ["--reason", reason]
        return self.cli(*args, repo=repo, env=env).strip()

    # --- the id ---------------------------------------------------------

    def test_log_prints_a_dated_id(self):
        printed = self.log_one()
        self.assertRegex(printed, rf"RSCH-{day_stamp()}-\d{{4}}")

    def test_ids_increment_within_the_same_day(self):
        first = self.log_one()
        second = self.log_one(query="gia van dien tu")
        self.assertNotEqual(first, second)
        self.assertEqual(int(second.rsplit("-", 1)[1]),
                         int(first.rsplit("-", 1)[1]) + 1)

    # --- the two destinations -------------------------------------------

    def test_log_writes_both_ledgers_when_a_control_root_resolves(self):
        entry_id = self.log_one(topic="sensors", valid_until=plus_days(30))
        self.assertIn(entry_id, self.history().read_text(encoding="utf-8"))
        self.assertIn(entry_id, self.project_log().read_text(encoding="utf-8"))

    def test_log_outside_a_project_still_writes_the_machine_ledger(self):
        """A documents repo has no `.planning`; the lookup must still be recorded.

        This is the path `/axon:explore`, `/axon:work` and `/axon:quick` take
        when they run in another repo — the common case, not an edge case.
        """
        bare = self.base / "no-planning"
        bare.mkdir()
        entry_id = self.log_one(repo=bare)
        self.assertIn(entry_id, self.history().read_text(encoding="utf-8"))
        self.assertFalse((bare / ".planning").exists())

    def test_log_outside_a_project_is_not_an_error(self):
        bare = self.base / "no-planning-2"
        bare.mkdir()
        proc = self.cli_raw("research", "log", "--query", "q", "--tool", "search",
                            "--tier", "UNKNOWN", "--finding", "-", repo=bare)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_machine_ledger_follows_axon_kit_home(self):
        other = self.base / "elsewhere"
        entry_id = self.log_one(env=self.env(AXON_KIT_HOME=str(other)))
        self.assertIn(entry_id,
                      (other / "research" / "history.jsonl").read_text(encoding="utf-8"))
        self.assertFalse(self.history().exists())

    # --- append-only ----------------------------------------------------

    def test_ledger_is_append_only(self):
        self.log_one(query="one")
        first_bytes = self.history().read_bytes()
        self.log_one(query="two")
        self.log_one(query="three")
        text = self.history().read_text(encoding="utf-8")
        self.assertEqual(len(text.strip().splitlines()), 3)
        self.assertTrue(self.history().read_bytes().startswith(first_bytes),
                        "an earlier entry was rewritten")

    # --- untrusted input on the read path -------------------------------

    def test_a_corrupt_line_does_not_take_down_list(self):
        """`SEARCH-LOG.jsonl` is committed and pushed, so it is untrusted input.

        One bad line must cost that line, not the run.
        """
        self.log_one(query="good one")
        with self.history().open("a", encoding="utf-8") as handle:
            handle.write("{not json at all\n")
        self.log_one(query="good two")
        out = self.cli("research", "list", "--json")
        payload = json.loads(out)
        self.assertEqual(len(payload["entries"]), 2)
        self.assertTrue(payload["invalid"])

    def test_a_corrupt_line_does_not_take_down_recall(self):
        self.log_one(topic="sensors", valid_until=plus_days(10))
        with self.history().open("a", encoding="utf-8") as handle:
            handle.write("[]\n")
        payload = json.loads(self.cli("research", "recall", "--topic", "sensors",
                                      "--json"))
        self.assertTrue(payload["hit"])

    # --- shape ----------------------------------------------------------

    def test_url_repeats_into_a_list(self):
        self.log_one(urls=("https://a.example/x", "https://b.example/y"))
        entry = json.loads(self.history().read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(entry["urls"],
                         ["https://a.example/x", "https://b.example/y"])

    def test_entry_carries_no_field_outside_the_allow_list(self):
        """Privacy is enforced by the writer, not by asking the caller nicely."""
        self.log_one(topic="sensors", valid_until=plus_days(5),
                     urls=("https://a.example/x",), task="TASK-164")
        entry = json.loads(self.history().read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(set(entry) - set(task_state.RESEARCH_ENTRY_FIELDS), set())

    def test_tier_is_restricted_to_the_four_names(self):
        proc = self.cli_raw("research", "log", "--query", "q", "--tool", "search",
                            "--tier", "PROBABLY", "--finding", "x")
        self.assertEqual(proc.returncode, 2)
        # Assert on the *flag*, not merely on exit 2: a missing `research` verb also
        # exits 2, which would make this test pass on a revision that has no ledger
        # at all — a green that proves nothing.
        self.assertIn("--tier", proc.stderr)

    def test_tool_is_restricted_to_the_five_names(self):
        proc = self.cli_raw("research", "log", "--query", "q", "--tool", "telepathy",
                            "--tier", "CITED", "--finding", "x")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--tool", proc.stderr)

    # --- recall ---------------------------------------------------------

    def test_recall_reports_a_fresh_hit(self):
        self.log_one(topic="sensors", valid_until=plus_days(30))
        payload = json.loads(self.cli("research", "recall", "--topic", "sensors",
                                      "--json"))
        self.assertTrue(payload["hit"])
        self.assertTrue(payload["fresh"])

    def test_recall_reports_an_expired_hit_as_a_hit(self):
        """Expired is a hit, not a miss: the caller decides reuse vs refresh, the
        same choice `/axon:plan` offers."""
        self.log_one(topic="sensors", valid_until=plus_days(-1))
        payload = json.loads(self.cli("research", "recall", "--topic", "sensors",
                                      "--json"))
        self.assertTrue(payload["hit"])
        self.assertFalse(payload["fresh"])

    def test_recall_reports_a_miss(self):
        payload = json.loads(self.cli("research", "recall", "--topic", "nothing",
                                      "--json"))
        self.assertFalse(payload["hit"])

    def test_recall_freshness_boundary_matches_the_plan_command(self):
        """`today < validUntil` — a topic expiring today is *not* fresh."""
        self.log_one(topic="sensors", valid_until=today())
        payload = json.loads(self.cli("research", "recall", "--topic", "sensors",
                                      "--json"))
        self.assertFalse(payload["fresh"])

    # --- the shared index -----------------------------------------------

    def test_dated_topic_upserts_the_existing_research_index(self):
        self.log_one(topic="sensors", valid_until=plus_days(30), task="TASK-164")
        index = json.loads(self.index().read_text(encoding="utf-8"))
        row = index["sensors"]
        self.assertEqual(
            set(row),
            {"file", "domain", "researchedAt", "validUntil", "confidence", "tasks",
             "source"})
        self.assertEqual(row["tasks"], ["TASK-164"])

    def test_a_log_row_never_claims_a_document_that_was_not_written(self):
        """Found by running the price round for real against a documents repo.

        The row used to default `file` to `<topic>-RESEARCH.md`, a file this verb
        never writes. `/axon:plan` would then see a fresh hit and go read a document
        that does not exist. `source` is what lets it tell the two row kinds apart.
        """
        self.log_one(topic="sensors", valid_until=plus_days(30))
        row = json.loads(self.index().read_text(encoding="utf-8"))["sensors"]
        self.assertIsNone(row["file"])
        self.assertEqual(row["source"], "research-log")

    def test_a_real_document_keeps_its_path_and_is_marked_as_plan_written(self):
        doc = self.repo / ".planning" / "research" / "sensors-RESEARCH.md"
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text("# research", encoding="utf-8")
        self.index().write_text(json.dumps({"sensors": {
            "file": ".planning/research/sensors-RESEARCH.md",
            "domain": "industrial sensors",
            "researchedAt": "2026-01-01",
            "validUntil": "2026-02-01",
            "confidence": "HIGH",
            "tasks": [],
        }}), encoding="utf-8")
        self.log_one(topic="sensors", valid_until=plus_days(30))
        row = json.loads(self.index().read_text(encoding="utf-8"))["sensors"]
        self.assertEqual(row["file"], ".planning/research/sensors-RESEARCH.md")
        self.assertEqual(row["source"], "plan")

    def test_a_row_whose_document_was_deleted_stops_claiming_it(self):
        """Stale-pointer case: the index outlives the file it names."""
        self.index().parent.mkdir(parents=True, exist_ok=True)
        self.index().write_text(json.dumps({"sensors": {
            "file": ".planning/research/sensors-RESEARCH.md",
            "domain": "industrial sensors",
            "researchedAt": "2026-01-01",
            "validUntil": "2026-02-01",
            "confidence": "HIGH",
            "tasks": [],
        }}), encoding="utf-8")
        self.log_one(topic="sensors", valid_until=plus_days(30))
        row = json.loads(self.index().read_text(encoding="utf-8"))["sensors"]
        self.assertIsNone(row["file"])
        self.assertEqual(row["source"], "research-log")

    def test_upsert_keeps_tasks_already_recorded_by_the_plan_command(self):
        self.index().parent.mkdir(parents=True, exist_ok=True)
        self.index().write_text(json.dumps({"sensors": {
            "file": ".planning/research/sensors-RESEARCH.md",
            "domain": "industrial sensors",
            "researchedAt": "2026-01-01",
            "validUntil": "2026-02-01",
            "confidence": "HIGH",
            "tasks": ["TASK-100"],
        }}), encoding="utf-8")
        self.log_one(topic="sensors", valid_until=plus_days(30), task="TASK-164")
        row = json.loads(self.index().read_text(encoding="utf-8"))["sensors"]
        self.assertEqual(row["tasks"], ["TASK-100", "TASK-164"])
        self.assertEqual(row["domain"], "industrial sensors")
        # The doc `/axon:plan` recorded is gone from disk in this fixture, so the row
        # must stop pointing at it rather than keep a path nobody can open.
        self.assertIsNone(row["file"])

    def test_undated_topic_does_not_touch_the_index(self):
        """No `validUntil` means nothing for `recall` to judge; a dateless row
        would make an expired topic read as current."""
        self.log_one(topic="sensors")
        self.assertFalse(self.index().exists())

    # --- the miss that argues for installing the browser ----------------

    def test_a_browser_miss_is_recorded_with_its_reason(self):
        """`--tool ask` + a reason is how the ledger can later answer 'how many
        lookups were lost because the browser was never connected'."""
        self.log_one(tool="ask", tier="UNKNOWN", finding="-",
                     reason="browser-unreachable:extension-not-installed")
        payload = json.loads(self.cli("research", "list", "--json"))
        entry = payload["entries"][0]
        self.assertEqual(entry["tool"], "ask")
        self.assertEqual(entry["reason"],
                         "browser-unreachable:extension-not-installed")

    # --- the project ledger is not a mirror, it is a second source -------

    def test_recall_sees_a_lookup_that_arrived_through_git(self):
        """The committed ledger is the point of committing it.

        Machine B pulls `.planning/research/SEARCH-LOG.jsonl` but its own `~/.axon`
        has never seen the topic. Reading only the machine ledger reports a miss for
        something the project already answered.
        """
        entry = {"id": "RSCH-20260101-0001", "at": "2026-01-01T00:00:00Z",
                 "query": "peer lookup", "topic": "sensors", "tool": "search",
                 "tier": "CITED", "finding": "42", "validUntil": plus_days(30)}
        log = self.project_log()
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        self.assertFalse(self.history().exists())
        payload = json.loads(self.cli("research", "recall", "--topic", "sensors",
                                      "--json"))
        self.assertTrue(payload["hit"])
        self.assertTrue(payload["fresh"])

    def test_list_merges_both_ledgers_without_double_counting(self):
        entry_id = self.log_one(query="local and mirrored", topic="sensors")
        payload = json.loads(self.cli("research", "list", "--json"))
        ids = [e["id"] for e in payload["entries"]]
        self.assertEqual(ids.count(entry_id), 1,
                         "the mirrored copy was counted a second time")

    # --- a lookup must not refresh someone else's document ---------------

    def test_a_lookup_never_extends_a_plan_written_documents_validity(self):
        """A price check on a topic must not silently re-date the RESEARCH document
        `/axon:plan` wrote — that would make the planner reuse research nobody
        re-checked."""
        doc = self.repo / ".planning" / "research" / "sensors-RESEARCH.md"
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text("# research", encoding="utf-8")
        self.index().write_text(json.dumps({"sensors": {
            "file": ".planning/research/sensors-RESEARCH.md",
            "domain": "industrial sensors",
            "researchedAt": "2026-01-01",
            "validUntil": "2026-02-01",
            "confidence": "MEDIUM",
            "tasks": [],
        }}), encoding="utf-8")
        self.log_one(topic="sensors", valid_until=plus_days(365), tier="VERIFIED")
        row = json.loads(self.index().read_text(encoding="utf-8"))["sensors"]
        self.assertEqual(row["validUntil"], "2026-02-01")
        self.assertEqual(row["researchedAt"], "2026-01-01")
        self.assertEqual(row["confidence"], "MEDIUM")
        self.assertEqual(row["lastLookupAt"], today())

    # --- flags that must refuse rather than guess ------------------------

    def test_recall_without_a_topic_is_refused(self):
        """`topic=None` would match every entry that carries no topic, turning a
        bare recall into a confident hit on something unrelated."""
        self.log_one(query="untopiced", valid_until=plus_days(30))
        proc = self.cli_raw("research", "recall")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--topic", proc.stderr + proc.stdout)

    def test_negative_limit_is_refused(self):
        proc = self.cli_raw("research", "list", "--limit", "-2")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--limit", proc.stderr + proc.stdout)

    # --- list -----------------------------------------------------------

    def test_list_filters_by_topic(self):
        self.log_one(topic="sensors")
        self.log_one(topic="valves")
        payload = json.loads(self.cli("research", "list", "--topic", "valves",
                                      "--json"))
        self.assertEqual([e["topic"] for e in payload["entries"]], ["valves"])

    def test_list_limit_avoids_the_need_to_pipe(self):
        for index in range(4):
            self.log_one(query=f"q{index}")
        payload = json.loads(self.cli("research", "list", "--limit", "2", "--json"))
        self.assertEqual(len(payload["entries"]), 2)

    def test_list_since_filters_by_date(self):
        self.log_one(query="today")
        payload = json.loads(self.cli("research", "list", "--since", plus_days(1),
                                      "--json"))
        self.assertEqual(payload["entries"], [])


if __name__ == "__main__":
    unittest.main()
