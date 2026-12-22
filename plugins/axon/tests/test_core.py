import contextlib
import inspect
import io
import pathlib
import sys
import unittest

SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from axon_state import core  # noqa: E402


class CoreTest(unittest.TestCase):
    def test_normalize_external_ref(self):
        self.assertIsNone(core.normalize_external_ref(None))
        self.assertEqual(core.normalize_external_ref("  IOT-12 "), ("IOT-12", "iot-12"))

    def test_normalize_external_ref_rejects_unsafe_values(self):
        for value in (" ", "TASK-7", "a\nb", "x" * 65):
            with self.subTest(value=value), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    core.normalize_external_ref(value)

    def test_check_task_id(self):
        self.assertEqual(core.check_task_id("TASK-7"), "TASK-7")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            core.check_task_id("../../TASK-7")

    def test_slugify_is_bounded_and_stable(self):
        self.assertEqual(core.slugify("  Hello, AXON!  "), "hello-axon")
        self.assertLessEqual(len(core.slugify("x " * 100)), 32)

    def test_slugify_handles_vietnamese(self):
        self.assertEqual(
            core.slugify("Tối ưu hóa quy tắc đặt tên branch"),
            "toi-uu-hoa-quy-tac-dat-ten"
        )
        self.assertEqual(
            core.slugify("Đường đi khó, không khó vì ngăn sông cách núi"),
            "duong-di-kho-khong-kho-vi-ngan"
        )

    def test_hosts_canonical_set(self):
        self.assertEqual(
            core.HOSTS,
            ("claude", "codex", "cursor", "antigravity", "gemini", "copilot"),
        )

    def test_host_ask_tool_map(self):
        self.assertEqual(core.HOST_ASK_TOOL["claude"], "AskUserQuestion")
        self.assertEqual(core.HOST_ASK_TOOL["gemini"], "ask_user")
        self.assertIsNone(core.HOST_ASK_TOOL["copilot"])
        # Every host has an entry.
        self.assertEqual(set(core.HOST_ASK_TOOL), set(core.HOSTS))
        self.assertEqual(set(core.HOST_LABELS), set(core.HOSTS))

    def test_native_ask_is_detected_from_runtime_capabilities(self):
        self.assertIn(
            "callable_tools", inspect.signature(core.host_has_native_ask).parameters,
            "host ask detection must consume runtime capabilities")
        self.assertFalse(core.host_has_native_ask("gemini", callable_tools=set()))
        self.assertFalse(core.host_has_native_ask("claude", callable_tools=set()))
        self.assertTrue(
            core.host_has_native_ask("copilot", callable_tools={"ask_user"}))
        self.assertTrue(
            core.host_has_native_ask(
                "gemini", callable_tools={"request_user_input"}))

    def test_native_multi_select_is_detected_from_callable_tool(self):
        self.assertTrue(
            hasattr(core, "resolve_native_ask_tool"),
            "core must resolve native choice from the callable tool set")
        self.assertEqual(
            core.resolve_native_ask_tool(
                {"request_user_input", "ask_user"}, require_multi_select=True),
            "ask_user")
        self.assertIsNone(
            core.resolve_native_ask_tool(
                {"request_user_input"}, require_multi_select=True))
        self.assertEqual(
            core.resolve_native_ask_tool(
                {"request_user_input"}, require_multi_select=False),
            "request_user_input")


def test_slugify_cuts_on_word_boundary():
    from axon_state.core import slugify
    assert slugify("rename make doc to make product doc across commands") == \
        "rename-make-doc-to-make-product"


def test_slugify_never_ends_with_hyphen():
    from axon_state.core import slugify
    slug = slugify("optimize git conventions inline first execution scope")
    assert not slug.endswith("-")
    assert slug == "optimize-git-conventions-inline"


def test_slugify_keeps_short_value_intact():
    from axon_state.core import slugify
    assert slugify("Thêm cân kết nối") == "them-can-ket-noi"


def test_slugify_hard_cuts_single_long_word():
    from axon_state.core import slugify
    assert slugify("a" * 40) == "a" * 32


def test_slugify_empty_falls_back():
    from axon_state.core import slugify
    assert slugify("!!!") == "task"


def test_focus_context_id_accepts_a_host_session_token():
    from axon_state.core import focus_context_id_is_valid, normalize_focus_context_id
    assert focus_context_id_is_valid("claude:9f6410b3c441")
    assert normalize_focus_context_id("  claude:9f6410b3c441  ") == "claude:9f6410b3c441"


def test_focus_context_id_treats_blank_as_no_context():
    from axon_state.core import normalize_focus_context_id
    assert normalize_focus_context_id(None) is None
    assert normalize_focus_context_id("   ") is None


def test_focus_context_id_rejects_text_that_would_land_on_disk_or_in_output():
    from axon_state.core import focus_context_id_is_valid
    assert not focus_context_id_is_valid("two words")
    assert not focus_context_id_is_valid("line\nbreak")
    assert not focus_context_id_is_valid("tab\there")
    assert not focus_context_id_is_valid("-leading-punctuation")
    assert not focus_context_id_is_valid("a" * 129)
    assert not focus_context_id_is_valid("")
    assert not focus_context_id_is_valid(None)
    assert not focus_context_id_is_valid(123)


def test_normalize_focus_context_id_rejects_malformed_value():
    import contextlib
    import io
    from axon_state.core import normalize_focus_context_id
    case = unittest.TestCase()
    # `fail()` prints; without this the suite output carries a scary ERROR line
    # for a test that is asserting exactly that error.
    with contextlib.redirect_stderr(io.StringIO()) as captured:
        with case.assertRaises(SystemExit):
            normalize_focus_context_id("chat text with spaces")
    case.assertIn("invalid context id", captured.getvalue())


def test_normalize_focus_context_id_refusal_is_usage_and_points_to_note():
    from axon_state.core import AxonRefusal, is_usage_refusal, normalize_focus_context_id
    case = unittest.TestCase()
    with contextlib.redirect_stderr(io.StringIO()), case.assertRaises(AxonRefusal) as cm:
        normalize_focus_context_id("chat text with spaces")
    for text in ("invalid context id", "session", "note", "--context"):
        case.assertIn(text, cm.exception.message)
    case.assertTrue(is_usage_refusal(cm.exception.reason))


def test_rejection_message_neither_replays_the_payload_nor_the_escape():
    """Thong bao nay di ra terminal ma agent hay dan lai vao chat.

    Nen no khong duoc cheo nguyen van thu ma chinh ham nay sinh ra de chan, va
    khong duoc mang ANSI escape — terminal se THI HANH escape chu khong hien no.
    """
    import contextlib
    import io
    from axon_state.core import normalize_focus_context_id
    case = unittest.TestCase()
    payload = "\x1b[2Jbi mat cua nguoi dung " + "x" * 200
    with contextlib.redirect_stderr(io.StringIO()) as captured:
        with case.assertRaises(SystemExit):
            normalize_focus_context_id(payload)
    message = captured.getvalue()
    case.assertNotIn("\x1b", message)
    case.assertNotIn("bi mat cua nguoi dung", message)
    case.assertIn(f"({len(payload)} chars)", message)
    case.assertLess(len(message.splitlines()[0]), 160)


def test_detect_hook_host_precedence_is_cursor_then_copilot_then_claude():
    from axon_state.core import detect_hook_host
    case = unittest.TestCase()
    case.assertEqual(detect_hook_host({"CURSOR_PLUGIN_ROOT": "/x",
                                       "CLAUDE_PLUGIN_ROOT": "/x"}), "cursor")
    case.assertEqual(detect_hook_host({"COPILOT_CLI": "1",
                                       "CLAUDE_PLUGIN_ROOT": "/x"}), "copilot")
    case.assertEqual(detect_hook_host({"CLAUDE_PLUGIN_ROOT": "/x"}), "claude")
    # None, not a default host: the caller must emit no token rather than guess.
    case.assertIsNone(detect_hook_host({}))


if __name__ == "__main__":
    unittest.main()
