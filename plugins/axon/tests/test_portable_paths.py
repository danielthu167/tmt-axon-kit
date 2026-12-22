"""Một biên giới path duy nhất, chạy đúng trên mọi platform.

`flavour` là tham số chứ không phải `os.name` đọc thẳng, nên nhánh Windows được
test thật trên máy này. Không có nó thì nhánh đó không bao giờ được chạy tới cho
tới khi một người dùng Windows gặp lỗi.
"""

import pathlib
import sys
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "plugins" / "axon" / "scripts"))

from axon_state import portable


class NormalizeTest(unittest.TestCase):
    def test_msys_drive_form_becomes_windows_path(self):
        self.assertEqual(
            portable.normalize_path("/c/Users/x/repo", flavour="nt"),
            r"C:\Users\x\repo")

    def test_windows_backslash_form_is_kept(self):
        self.assertEqual(
            portable.normalize_path(r"C:\Users\x\repo", flavour="nt"),
            r"C:\Users\x\repo")

    def test_windows_forward_slash_form_is_normalized(self):
        self.assertEqual(
            portable.normalize_path("C:/Users/x/repo", flavour="nt"),
            r"C:\Users\x\repo")

    def test_extended_length_prefix_is_stripped(self):
        self.assertEqual(
            portable.normalize_path("\\\\?\\C:\\Users\\x", flavour="nt"),
            r"C:\Users\x")

    def test_unc_path_is_preserved(self):
        self.assertEqual(
            portable.normalize_path(r"\\server\share\dir", flavour="nt"),
            r"\\server\share\dir")

    def test_posix_path_is_untouched_on_posix(self):
        self.assertEqual(
            portable.normalize_path("/home/x/repo", flavour="posix"),
            "/home/x/repo")

    def test_msys_form_is_left_alone_on_posix(self):
        # Trên POSIX thật, `/c/...` là một thư mục tên `c`, không phải ổ đĩa.
        self.assertEqual(
            portable.normalize_path("/c/Users/x", flavour="posix"),
            "/c/Users/x")

    def test_empty_stays_empty(self):
        self.assertEqual(portable.normalize_path("", flavour="posix"), "")
        self.assertEqual(portable.normalize_path("", flavour="nt"), "")


class IsAbsoluteTest(unittest.TestCase):
    def test_drive_letter_is_absolute_on_nt(self):
        self.assertTrue(portable.is_absolute(r"C:\x", flavour="nt"))

    def test_msys_drive_form_is_absolute_on_nt(self):
        self.assertTrue(portable.is_absolute("/c/x", flavour="nt"))

    def test_relative_is_not_absolute(self):
        self.assertFalse(portable.is_absolute("x/y", flavour="nt"))
        self.assertFalse(portable.is_absolute("x/y", flavour="posix"))


class UnderTest(unittest.TestCase):
    def test_case_insensitive_on_nt(self):
        self.assertTrue(
            portable.under(r"c:\users\x\repo\a", r"C:\Users\x\repo", flavour="nt"))

    def test_case_sensitive_on_posix(self):
        self.assertFalse(
            portable.under("/home/X/repo/a", "/home/x/repo", flavour="posix"))

    def test_mixed_spelling_still_matches_on_nt(self):
        self.assertTrue(
            portable.under("/c/Users/x/repo/a", r"C:\Users\x\repo", flavour="nt"))

    def test_sibling_prefix_is_not_under(self):
        # `startswith` sẽ nói True ở đây. Đó là lỗi mà hàm này tồn tại để chặn.
        self.assertFalse(
            portable.under("/home/x/repo-other", "/home/x/repo", flavour="posix"))

    def test_same_directory_is_under_itself(self):
        self.assertTrue(
            portable.under("/home/x/repo", "/home/x/repo", flavour="posix"))

    def test_empty_root_contains_nothing(self):
        """Gốc rỗng KHÔNG phải "mọi nơi".

        So theo thành phần thì danh sách rỗng là tiền tố của mọi danh sách, nên
        một gốc rỗng lọt vào đây sẽ nói True cho mọi path. Hook dùng chính hàm
        này để hỏi "path có nằm trong repo không", và nó có nhánh trả về root
        rỗng khi không xác định được cwd — ở đó một `True` là mở toang cổng.
        """
        for flavour in ("posix", "nt"):
            with self.subTest(flavour=flavour):
                self.assertFalse(
                    portable.under("/home/x/repo", "", flavour=flavour))
                self.assertFalse(portable.under("", "", flavour=flavour))

    def test_empty_child_is_under_nothing(self):
        self.assertFalse(portable.under("", "/home/x", flavour="posix"))

    def test_filesystem_root_still_contains_everything(self):
        self.assertTrue(portable.under("/home/x", "/", flavour="posix"))


class SplitCommandTest(unittest.TestCase):
    def test_bash_uses_posix_lexing(self):
        self.assertEqual(
            portable.split_command('grep -n "a b" file', shell="bash"),
            ["grep", "-n", "a b", "file"])

    def test_cmd_keeps_backslashes(self):
        self.assertEqual(
            portable.split_command(r"git -C C:\Users\x status", shell="cmd"),
            ["git", "-C", r"C:\Users\x", "status"])

    def test_bash_lexing_would_eat_backslashes(self):
        # Ghim đúng hành vi đang gây lỗi, để không ai "sửa" nhầm nó về sau.
        self.assertEqual(
            portable.split_command(r"git -C C:\Users\x status", shell="bash"),
            ["git", "-C", "C:Usersx", "status"])


if __name__ == "__main__":
    unittest.main()
