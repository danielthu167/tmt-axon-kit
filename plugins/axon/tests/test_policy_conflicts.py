"""Pure unit tests for axon_state.policy_conflicts (TASK-277)."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from axon_state import policy_conflicts as pc  # noqa: E402


def gen(rid, touches=None, when="ship", accepted=None):
    rule = {"id": rid, "when": when, "effect": "x", "reason": "r"}
    if touches:
        rule["touches"] = touches
    if accepted:
        rule["acceptedConflicts"] = [{"with": w, "reason": "ok", "at": "t"}
                                     for w in accepted]
    return rule


def dec(rid, op, value, scope="ship.level", accepted=None):
    rule = {"id": rid, "scope": scope, "op": op, "value": value}
    if accepted:
        rule["acceptedConflicts"] = [{"with": w, "reason": "ok", "at": "t"}
                                     for w in accepted]
    return rule


def own_touches(rule):
    return rule.get("touches", [])


def t(resource, action):
    return {"resource": resource, "action": action}


class PolicyConflictsTest(unittest.TestCase):
    def test_header_parsed_within_first_20_lines(self):
        header = "# axon-touches: apps:prod stop, apps:dev start\n"
        early = ("x = 1\n" * 2 + header).encode()
        self.assertEqual(len(pc.header_touches(early)), 2)
        late = ("x = 1\n" * 20 + header).encode()
        self.assertEqual(pc.header_touches(late), [])

    def test_applies_paths_header_parsed(self):
        header = "# axon-applies-paths: _src/**, bpfmock/**\n"
        early = ("x = 1\n" * 2 + header + "print(1)\n").encode()
        self.assertEqual(
            pc.header_applies_paths(early), ["_src/**", "bpfmock/**"])
        late = ("x = 1\n" * 20 + header).encode()
        self.assertEqual(pc.header_applies_paths(late), [])
        self.assertEqual(pc.header_applies_paths(b"print(1)\n"), [])

    def test_malformed_applies_paths_raise(self):
        with self.assertRaises(pc.TouchesError):
            pc.parse_applies_paths_spec("")
        with self.assertRaises(pc.TouchesError):
            pc.parse_applies_paths_spec("  ,  ")
        with self.assertRaises(pc.TouchesError):
            pc.header_applies_paths(
                b"# axon-applies-paths: _src/**\n"
                b"# axon-applies-paths: other/**\n")
        # Syntax the path matcher treats as literal text would never match and
        # so would waive the confirmation forever; reject it up front.
        for spec in ("{_src,bpfmock}/**", "[_]src/**", "!docs/**", "_src/**, !a",
                     "_src/**  # only sources", "_src/** bpfmock/**",
                     "_src/**;bpfmock/**", "'_src/**'", '"_src/**"'):
            with self.subTest(spec=spec), self.assertRaises(pc.TouchesError):
                pc.parse_applies_paths_spec(spec)

    def test_malformed_touches_raise(self):
        for spec in ("apps:prod nuke", "prod stop", "apps:prod stop,", "apps:prod"):
            with self.subTest(spec=spec), self.assertRaises(pc.TouchesError):
                pc.parse_touches_spec(spec)
        two = b"# axon-touches: apps:a stop\n# axon-touches: apps:b start\n"
        with self.assertRaises(pc.TouchesError):
            pc.header_touches(two)
        with self.assertRaises(pc.TouchesError):
            pc.validate_touches([{"resource": "a:b", "action": "stop", "x": 1}])
        with self.assertRaises(pc.TouchesError):
            pc.header_touches(b"# axon-touches: apps:prod nuke\n")
        with self.assertRaises(pc.TouchesError):
            pc.validate_accepted_conflicts([{"with": "a", "reason": "r", "at": ""}])
        pc.validate_accepted_conflicts([{"with": "a", "reason": "r", "at": "t"}])

    def test_decision_conflicts(self):
        conflicting = [
            (dec("a", "lock", "L2"), dec("b", "lock", "L3")),
            (dec("a", "lock", "L0"), dec("b", "forbid", ["L0"])),
            (dec("a", "default", "L1"), dec("b", "forbid", ["L1"])),
        ]
        for a, b in conflicting:
            with self.subTest(a=a, b=b):
                found = pc.policy_conflicts([a, b])
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["kind"], "decision")
                self.assertEqual(found[0]["layer"], "project")
        clean = [
            (dec("a", "lock", "L3"), dec("b", "forbid", ["L0"])),
            (dec("a", "lock", "L3"), dec("b", "lock", "L3")),
            (dec("a", "lock", "L2"), dec("b", "lock", "L3", scope="other")),
            (dec("a", "lock", "L2"), dec("b", "default", "L3")),
        ]
        for a, b in clean:
            with self.subTest(a=a, b=b):
                self.assertEqual(pc.policy_conflicts([a, b]), [])

    def test_chain_state_loss_label(self):
        a = gen("a", [t("apps:prod", "stop")])
        b = gen("b", [t("apps:prod", "start-if-running")])
        found = pc.policy_conflicts([a, b], touches_of=own_touches)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["kind"], "chain")
        self.assertIn("state loss", found[0]["detail"])
        self.assertEqual(found[0]["resource"], "apps:prod")
        same = gen("b", [t("apps:prod", "stop")])
        self.assertEqual(pc.policy_conflicts([a, same], touches_of=own_touches), [])
        other = gen("a", [t("apps:dev", "stop")])
        start = gen("b", [t("apps:prod", "start")])
        self.assertEqual(pc.policy_conflicts([other, start], touches_of=own_touches), [])

    def test_candidate_mode(self):
        stored = [dec("a", "lock", "L2"), dec("b", "lock", "L3"),
                  dec("c", "forbid", ["L1"])]
        cand = dec("c", "forbid", ["L1"])
        # a/b conflict each other but neither pair includes the candidate.
        self.assertEqual(pc.policy_conflicts(stored, cand), [])
        # Same id as a stored rule: replaces it, never conflicts with its old self.
        cand_a = dec("a", "lock", "L3")
        self.assertEqual(pc.policy_conflicts(stored, cand_a), [])
        cand_new = dec("d", "lock", "L1")
        found = pc.policy_conflicts(stored, cand_new)
        self.assertEqual(sorted(tuple(f["rules"]) for f in found),
                         [("d", "a"), ("d", "b"), ("d", "c")])

    def test_accepted_either_side(self):
        for a, b in ((dec("a", "lock", "L2", accepted=["b"]), dec("b", "lock", "L3")),
                     (dec("a", "lock", "L2"), dec("b", "lock", "L3", accepted=["a"]))):
            with self.subTest(a=a, b=b):
                found = pc.policy_conflicts([a, b])
                self.assertEqual(len(found), 1)
                self.assertIs(found[0]["accepted"], True)
        found = pc.policy_conflicts([dec("a", "lock", "L2"), dec("b", "lock", "L3")])
        self.assertIs(found[0]["accepted"], False)

    def test_new_table_row_needs_no_engine_change(self):
        a = gen("a", [t("f:x", "write")])
        b = gen("b", [t("f:x", "delete")])
        self.assertEqual(pc.policy_conflicts([a, b], touches_of=own_touches), [])
        with mock.patch.dict(pc.CONFLICTING_ACTIONS,
                             {frozenset({"write", "delete"}): "x"}):
            found = pc.policy_conflicts([a, b], touches_of=own_touches)
        self.assertEqual(len(found), 1)


if __name__ == "__main__":
    unittest.main()
