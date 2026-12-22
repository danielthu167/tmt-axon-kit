"""Biên giới path duy nhất giữa lớp shell và lớp Python.

Lỗi gốc mà module này diệt: tầng bash của hook tính path bằng `cd -P && pwd`, và
trên Git Bash kết quả là `/c/Users/...`. Một Python native Windows đọc chuỗi đó
thành `C:\\c\\Users\\...`. Hai lớp cùng nói về một thư mục bằng hai hệ toạ độ và
không lớp nào biết. Mọi so sánh path trong hook phải đi qua đây.

`flavour` là tham số chứ không phải `os.name` đọc thẳng, để test chạy được cả hai
nhánh trên bất kỳ máy nào.
"""

from __future__ import annotations

import ntpath
import os
import posixpath
import re
import shlex

_MSYS_DRIVE = re.compile(r"^/([A-Za-z])(/.*)?$")
_EXTENDED_PREFIX = "\\\\?\\"
POSIX_SHELLS = {"bash", "sh", "zsh", "dash"}


def _flavour(explicit: str | None) -> str:
    if explicit in {"nt", "posix"}:
        return explicit
    return "nt" if os.name == "nt" else "posix"


def normalize_path(raw: str, *, flavour: str | None = None) -> str:
    """Một cách viết duy nhất cho một thư mục, theo flavour đang xét."""
    kind = _flavour(flavour)
    value = os.path.expanduser(raw)
    if not value:
        # `normpath("")` trả `"."`. Rỗng nghĩa là "không có path", không phải cwd.
        return value
    if kind == "posix":
        return posixpath.normpath(value)
    if value.startswith(_EXTENDED_PREFIX):
        value = value[len(_EXTENDED_PREFIX):]
    if value.startswith("\\\\"):
        # UNC: normpath giữ nguyên hai backslash đầu, đừng đụng thêm.
        return ntpath.normpath(value)
    match = _MSYS_DRIVE.match(value)
    if match:
        drive, rest = match.group(1), match.group(2) or "\\"
        value = f"{drive.upper()}:{rest}"
    return ntpath.normpath(value.replace("/", "\\"))


def is_absolute(raw: str, *, flavour: str | None = None) -> bool:
    kind = _flavour(flavour)
    if kind == "posix":
        return posixpath.isabs(raw)
    return ntpath.isabs(normalize_path(raw, flavour="nt"))


def under(child: str, root: str, *, flavour: str | None = None) -> bool:
    """True khi `child` nằm trong `root`. So sánh theo thành phần, không theo chuỗi.

    So bằng `startswith` là sai: `/home/x/repo-other` bắt đầu bằng `/home/x/repo`.

    Chuỗi rỗng bị từ chối trước mọi thứ khác. So theo thành phần thì danh sách
    rỗng là tiền tố của MỌI danh sách, nên một gốc rỗng lọt vào sẽ nói True cho
    mọi path — và người gọi chính của hàm này là hook, nơi câu hỏi là "path có
    nằm trong repo không". Gốc rỗng nghĩa là không biết repo ở đâu, và câu trả
    lời đúng cho "không biết" là không, chứ không phải mọi nơi. `/` vẫn là một
    gốc thật và vẫn chứa mọi thứ.
    """
    if not child or not root:
        return False
    kind = _flavour(flavour)
    module = ntpath if kind == "nt" else posixpath
    left = normalize_path(child, flavour=kind)
    right = normalize_path(root, flavour=kind)
    if kind == "nt":
        left, right = left.casefold(), right.casefold()
    left_parts = [part for part in left.split(module.sep) if part]
    right_parts = [part for part in right.split(module.sep) if part]
    return left_parts[:len(right_parts)] == right_parts


def split_command(cmd: str, *, shell: str = "bash") -> list[str]:
    """Tách token theo shell THẬT sẽ chạy lệnh, không theo platform.

    `shlex.split` mặc định là POSIX mode: nó coi backslash là ký tự escape, nên
    `C:\\Users\\x` ra `C:Usersx`. Đúng với bash, sai với cmd/PowerShell.
    """
    return shlex.split(cmd, posix=shell in POSIX_SHELLS)
