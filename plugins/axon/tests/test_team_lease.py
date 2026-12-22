import datetime as dt
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
from axon_state import team_lease as tl  # noqa: E402

T0 = dt.datetime(2026, 9, 27, 10, 0, 0, tzinfo=dt.timezone.utc)


class TeamLeaseHelpersTest(unittest.TestCase):
    def test_path(self):
        self.assertEqual(tl.team_lease_path(pathlib.Path("/p"), "TASK-7"),
                         pathlib.Path("/p/leases/TASK-7.json"))

    def test_read_missing_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "x.json"
            self.assertIsNone(tl.read_team_lease(p))
            p.write_text("{bad", encoding="utf-8")
            self.assertIsNone(tl.read_team_lease(p))

    def test_live_boundary(self):
        rec = tl.build_team_lease("TASK-1", "a", "h", 60, T0)
        self.assertTrue(tl.team_lease_live(rec, T0 + dt.timedelta(seconds=60)))
        self.assertFalse(tl.team_lease_live(rec, T0 + dt.timedelta(seconds=61)))
        self.assertFalse(tl.team_lease_live(None, T0))

    def test_takeover_and_refresh(self):
        old = tl.build_team_lease("TASK-1", "a", "h1", 60, T0, session="s1")
        new = tl.build_team_lease("TASK-1", "b", "h2", 60, T0 + dt.timedelta(hours=1), old)
        self.assertEqual(new["takenOverFrom"],
                         {"holder": "a", "host": "h1", "heartbeatAt": old["heartbeatAt"]})
        self.assertEqual(old["session"], "s1")
        same = tl.build_team_lease("TASK-1", "a", "h1", 60, T0 + dt.timedelta(minutes=1), old)
        self.assertEqual(same["acquiredAt"], old["acquiredAt"])
        self.assertNotIn("takenOverFrom", same)

    def test_backoff(self):
        gen = tl.backoff_delays(rand=lambda: 0.5)
        self.assertEqual([next(gen) for _ in range(6)], [5.0, 10.0, 20.0, 40.0, 60.0, 60.0])
        self.assertEqual(next(tl.backoff_delays(rand=lambda: 0.0)), 4.0)


if __name__ == "__main__":
    unittest.main()
