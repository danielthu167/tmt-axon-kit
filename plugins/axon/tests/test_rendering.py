import pathlib
import sys
import unittest

SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from axon_state.rendering import (  # noqa: E402
    display_width,
    fit_cell,
    key_value_block,
    legend,
    section,
    terminal_table,
)


class RenderingTest(unittest.TestCase):
    def test_unicode_columns_align(self):
        lines = terminal_table(
            ["OWNER", "LEASE", "TITLE"],
            [
                ["TMT Electronic", "short", "One"],
                ["负责人 Người phụ trách rất dài", "codex-20260622-doc-align", "Two"],
            ],
            [16, 18, 0],
        )
        title_widths = [
            display_width(line[: line.index(title)])
            for line, title in zip(lines, ["TITLE", "One", "Two"])
        ]
        self.assertEqual(title_widths, [36, 36, 36])
        self.assertTrue(lines[2].endswith(" codex-20260622-do… Two"))

    def test_fit_cell_uses_exact_display_width(self):
        self.assertEqual(display_width(fit_cell("负责人", 5)), 5)

    def test_terminal_table_rejects_mismatched_shapes(self):
        with self.assertRaises(ValueError):
            terminal_table(["A"], [], [1, 2])
        with self.assertRaises(ValueError):
            terminal_table(["A"], [["a", "b"]], [1])

    def test_terminal_table_supports_alignment_and_header_rule(self):
        lines = terminal_table(
            ["NAME", "COUNT"],
            [["Một", 7]],
            [6, 5],
            aligns=["left", "right"],
            header_rule=True,
        )
        self.assertEqual(lines[1], "────── ─────")
        self.assertTrue(lines[2].endswith("    7"))

    def test_section_key_value_and_legend_render_compact_blocks(self):
        self.assertEqual(key_value_block([("Owner", "TMT"), ("Step", "ready")]), [
            "Owner : TMT",
            "Step  : ready",
        ])
        self.assertEqual(section("TASK-1 · Demo", [("Status", "active")]), [
            "TASK-1 · Demo",
            "─────────────",
            "Status : active",
        ])
        self.assertEqual(legend([("*", "active"), ("←", "suggested")]),
                         "* = active  ← = suggested")


if __name__ == "__main__":
    unittest.main()
