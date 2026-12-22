"""Low-coupling constants and identifier helpers for the state engine."""

from __future__ import annotations

import contextlib
import datetime as dt
import re
import sys
from typing import Iterator, NoReturn

from .platforms import HOST_CAPABILITIES


OPEN_STATUSES = {"active", "blocked", "paused", "failed"}
TERMINAL_STATUSES = {"completed", "cancelled"}
STATUSES = OPEN_STATUSES | TERMINAL_STATUSES
STEPS = ["draft", "discuss", "plan", "ready", "executing", "review", "ship", "done"]
TYPES = {"feature", "bugfix", "refactor", "maintenance", "research", "work"}
PRESETS = {"full", "fast-track", "debug"}
PRIORITIES = {"low": 1, "normal": 2, "high": 3}
SEVERITIES = {"low", "medium", "high", "critical"}
APPROVAL_MODES = {"manual", "checkpoints", "autonomous"}
EXECUTION_MODES = {"inline", "sequential", "parallel"}
TEST_STRATEGIES = {"ask", "auto", "manual"}
EXTERNAL_REF_MAX_LEN = 64

# A focus-context id routes a chat/agent session to its own focused task. It is an
# opaque key, not a label: bounded so the focus file cannot grow unbounded, and
# restricted to printable routing characters so it can never carry chat text, a
# newline, or a credential into a file on disk or into CLI output.
FOCUS_CONTEXT_ID_MAX_LEN = 128
FOCUS_CONTEXT_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/-]*")

# Canonical multi-AI host registry — single source of truth for the host list.
# Order is stable and used to derive installer/refresh/effect host lists so the set
# never drifts across files. Gemini CLI and Antigravity are DISTINCT hosts.
HOSTS = tuple(HOST_CAPABILITIES)

# Native structured-choice ("ask") tool per host. None means the host exposes no
# native ask capability, so the interaction-contract text fallback is the correct
# (not a violated) transport there — currently only Copilot.
HOST_ASK_TOOL = {host: capability.choice_tool for host, capability in HOST_CAPABILITIES.items()}
NATIVE_ASK_TOOL_PREFERENCE = (
    "AskUserQuestion", "request_user_input", "AskQuestion",
    "ask_question", "ask_user",
)
NATIVE_MULTI_SELECT_TOOLS = {
    capability.choice_tool
    for capability in HOST_CAPABILITIES.values()
    if capability.choice_tool and capability.supports_multi_select
}

# Human-facing display labels (used by docs and the multi-AI support effect).
HOST_LABELS = {host: capability.label for host, capability in HOST_CAPABILITIES.items()}


def resolve_native_ask_tool(
    callable_tools: set[str] | tuple[str, ...] | list[str],
    *, require_multi_select: bool = False,
) -> str | None:
    """Resolve a structured-choice tool from what this runtime actually exposes."""
    available = set(callable_tools)
    for tool in NATIVE_ASK_TOOL_PREFERENCE:
        if tool not in available:
            continue
        if require_multi_select and tool not in NATIVE_MULTI_SELECT_TOOLS:
            continue
        return tool
    return None


def host_has_native_ask(
    host: str,
    *, callable_tools: set[str] | tuple[str, ...] | list[str] | None = None,
) -> bool:
    """Return runtime capability, never infer callability from a host label."""
    del host
    return resolve_native_ask_tool(callable_tools or ()) is not None


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


class AxonRefusal(SystemExit):
    """The exit raised by fail(). It carries its own message and reason, so no module
    global can go stale between a swallowed refusal and a later exit."""

    def __init__(self, code: int = 2, message: str = "", reason: str | None = None):
        super().__init__(code)
        self.message = message
        self.reason = reason

    def __reduce__(self):
        return (type(self), (self.code, self.message, self.reason))


# Caller-actionable refusal kinds: the message tells the caller what to fix, so the
# improve capture in task_state.main() skips them. A new kind is one entry here plus
# `reason=` at the fail() site (a source-scan test keeps the two in sync). An internal
# engine caller that reuses a caller guard must run it under `as_engine_fault()`.
USAGE_REASONS: frozenset[str] = frozenset({
    "usage.lookup", "usage.argument", "lease.terminal", "lease.foreign", "lease.none", "lease.baseline",
    "approval.terminal", "approval.step", "approval.evidence",
    "transition.order", "transition.status", "transition.artifact", "gate.missing",
    "transition.blocked", "transition.invalid", "work.adopt",
    # ship.state: the task's step, scope or trees do not admit this ship verb.
    "ship.state",
    # ship.gate: a recorded ship authorization or proof prerequisite is missing or stale.
    "ship.gate",
    # checkpoint.state: resolve without a pending decision.
    "checkpoint.state",
    # provider.timeout: glab/gh query timed out on every attempt; environmental, retry-safe.
    "provider.timeout",
    # state.corrupt: a project state file needs repair by hand; nothing was overwritten.
    "state.corrupt",
    # lock.busy: a live (or other-host) session holds state.lock; nothing mutated, retry-safe.
    "lock.busy"})


def is_usage_refusal(reason: str | None) -> bool:
    """Single decision point: is this refusal a caller/usage error (not an engine bug)?"""
    return reason in USAGE_REASONS


def fail(message: str, code: int = 2, *, usage: bool = False,
         reason: str | None = None) -> NoReturn:
    print(f"ERROR: {message}", file=sys.stderr)
    raise AxonRefusal(code, message,
                      "usage.lookup" if usage and reason is None else reason)


@contextlib.contextmanager
def as_engine_fault() -> Iterator[None]:
    """Internal reuse of a caller guard: a refusal raised here is an engine fault, so
    it is re-raised without its caller reason."""
    try:
        yield
    except AxonRefusal as exc:
        if exc.reason is None:
            raise
        raise AxonRefusal(exc.code, exc.message, None) from exc


def normalize_external_ref(raw: str | None) -> tuple[str, str] | None:
    """Validate an external task alias and return display/normalized forms."""
    if raw is None:
        return None
    display = raw.strip()
    if not display:
        fail("externalRef cannot be empty")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in display):
        fail("externalRef cannot contain control characters")
    if len(display) > EXTERNAL_REF_MAX_LEN:
        fail(f"externalRef too long (max {EXTERNAL_REF_MAX_LEN})")
    if re.fullmatch(r"TASK-\d+", display, re.IGNORECASE):
        fail("externalRef cannot look like a canonical task id (TASK-NNN)")
    return display, display.casefold()


def check_task_id(task_id: str) -> str:
    """Reject identifiers that could escape task/archive path sinks."""
    if not isinstance(task_id, str) or not re.fullmatch(r"TASK-\d+", task_id):
        fail(f"invalid task id: {task_id!r}")
    return task_id


def remove_vietnamese_accents(value: str) -> str:
    accent_map = {
        'à': 'a', 'á': 'a', 'ả': 'a', 'ã': 'a', 'ạ': 'a',
        'ă': 'a', 'ằ': 'a', 'ắ': 'a', 'ẳ': 'a', 'ẵ': 'a', 'ặ': 'a',
        'â': 'a', 'ầ': 'a', 'ấ': 'a', 'ẩ': 'a', 'ẫ': 'a', 'ậ': 'a',
        'è': 'e', 'é': 'e', 'ẻ': 'e', 'ẽ': 'e', 'ẹ': 'e',
        'ê': 'e', 'ề': 'e', 'ế': 'e', 'ể': 'e', 'ễ': 'e', 'ệ': 'e',
        'ì': 'i', 'í': 'i', 'ỉ': 'i', 'ĩ': 'i', 'ị': 'i',
        'ò': 'o', 'ó': 'o', 'ỏ': 'o', 'õ': 'o', 'ọ': 'o',
        'ô': 'o', 'ồ': 'o', 'ố': 'o', 'ổ': 'o', 'ỗ': 'o', 'ộ': 'o',
        'ơ': 'o', 'ờ': 'o', 'ớ': 'o', 'ở': 'o', 'ỡ': 'o', 'ợ': 'o',
        'ù': 'u', 'ú': 'u', 'ủ': 'u', 'ũ': 'u', 'ụ': 'u',
        'ư': 'u', 'ừ': 'u', 'ứ': 'u', 'ử': 'u', 'ữ': 'u', 'ự': 'u',
        'ỳ': 'y', 'ý': 'y', 'ỷ': 'y', 'ỹ': 'y', 'ỵ': 'y',
        'đ': 'd'
    }
    return "".join(accent_map.get(ch, ch) for ch in value)


SLUG_MAX_LEN = 32


def _kebab(value: str) -> str:
    """Dạng kebab CHƯA cắt. Tách riêng để `slugify`, `title_slug_is_lossy` và
    `normalize_explicit_slug` không bao giờ lệch định nghĩa: cả ba phải trả lời
    cùng một câu hỏi "chuỗi này biến thành slug ra sao" trước khi ai đó quyết
    định cắt hay từ chối."""
    value = value.lower().strip()
    value = remove_vietnamese_accents(value)
    return re.sub(r"[^a-z0-9]+", "-", value).strip("-")


def slugify(value: str) -> str:
    """Branch-safe slug, cắt ở ranh giới từ.

    Cắt cứng theo số ký tự đẻ ra hai lỗi: từ cụt (`across-commands` ->
    `across-comma`) và đuôi treo dấu `-` (vì strip chạy trước lát cắt). Ở đây
    strip chạy SAU khi cắt, và lát cắt lùi về dấu `-` cuối cùng trong ngưỡng.
    Một từ đơn dài hơn ngưỡng vẫn bị cắt cứng — không có ranh giới nào để lùi về."""
    value = _kebab(value)
    if len(value) > SLUG_MAX_LEN:
        cut = value[:SLUG_MAX_LEN]
        boundary = cut.rfind("-")
        value = cut[:boundary] if boundary > 0 else cut
    return value.strip("-") or "task"


def local_account_slug(value: str) -> str:
    """Đoạn `{account}` của tên branch cho một repo KHÔNG có forge.

    Ở đó không có ai để hỏi "tôi là ai", nên danh tính duy nhất là git identity
    của chính máy. Nhưng `user.name` thường có dấu cách ("TMT Electronic") và
    dấu tiếng Việt, mà `normalize_account_segment` từ chối mọi khoảng trắng —
    đưa thẳng vào là `create` chết đúng chỗ nhánh `local` vừa mở ra.

    Khác `slugify`: KHÔNG có giá trị thay thế mặc định. Chuỗi rỗng là câu trả
    lời thật cho "nguồn danh tính này không cho được gì", để người gọi thử nguồn
    tiếp theo thay vì đặt tên branch theo một chữ bịa ra."""
    return slugify(value) if _kebab(value) else ""


def title_slug_is_lossy(title: str) -> bool:
    """True khi `slugify(title)` sẽ phải cắt, tức tên branch mất chữ mang nghĩa."""
    return len(_kebab(title)) > SLUG_MAX_LEN


def normalize_explicit_slug(value: str) -> str:
    """Chuẩn hoá slug người dùng đưa vào — KHÔNG cắt.

    Cắt hộ ở đây là tái phạm đúng cái lỗi task này gỡ; khác với title, chỗ này
    luôn có người để hỏi lại nên từ chối là lựa chọn đúng."""
    slug = _kebab(value)
    if not slug:
        fail(f"--slug {value!r} normalizes to nothing; use 2-4 English words, kebab-case")
    if len(slug) > SLUG_MAX_LEN:
        fail(f"--slug {slug!r} is {len(slug)} chars, max {SLUG_MAX_LEN}; use a shorter one")
    return slug


def detect_hook_host(env: dict[str, str]) -> str | None:
    """Which host is running the session-start hook, from the env it hands it.

    This precedence is not free to change: `hooks/session-start` picks its output
    JSON shape with the same three tests in the same order, and the session focus
    token is prefixed with the answer. If the two disagree, a session gets a token
    namespaced to one host inside a payload shaped for another, and two hosts on
    one repo can collide on a single context id. `tests/test_session_start_hook.py`
    pins them together.

    Deliberately NOT the same function as `permission_seed.detect_host`: that one
    answers "who is running the state CLI from the agent's shell", where
    `CLAUDE_PLUGIN_ROOT` is absent and `CLAUDECODE` is the reliable signal. Here we
    are inside the hook, where `CLAUDE_PLUGIN_ROOT` is exactly what is set. Same
    word, different question — merging them would break one of the two.

    Returns None for an unrecognised environment, which the caller must read as
    "emit no token" rather than as a default host.
    """
    if env.get("CURSOR_PLUGIN_ROOT"):
        return "cursor"
    if env.get("COPILOT_CLI"):
        return "copilot"
    if env.get("CLAUDE_PLUGIN_ROOT"):
        return "claude"
    return None


def focus_context_id_is_valid(value: object) -> bool:
    """True for an opaque routing key that is safe to store and echo.

    Focus-context ids are persisted to disk and echoed back in CLI output an agent
    routinely pastes into a chat, so they are treated like a commit message: a
    bounded, printable routing key, never a place for free text, chat content, or a
    credential. Deliberately narrow — the sanctioned producer is a host session
    token (`<host>:<hash>`), and anything wider would only widen what can ride in.
    """
    return (
        isinstance(value, str)
        and len(value) <= FOCUS_CONTEXT_ID_MAX_LEN
        and FOCUS_CONTEXT_ID_PATTERN.fullmatch(value) is not None
    )


def normalize_focus_context_id(context_id: str | None) -> str | None:
    """Validate a caller-supplied focus context; None means the legacy no-context path."""
    if context_id is None:
        return None
    value = context_id.strip()
    if not value:
        return None
    if not focus_context_id_is_valid(value):
        # Echo a bounded, printable-only prefix — never the whole value. What lands
        # here is exactly the chat text this check exists to keep out, and the message
        # goes to a terminal an agent routinely pastes back into a conversation, so an
        # ANSI escape would be acted on, not shown. Enough to recognise which id was
        # rejected, not enough to carry a payload.
        shown = "".join(ch if ch.isprintable() else " " for ch in value[:16])
        suffix = "…" if len(value) > 16 else ""
        fail(
            f"invalid context id: '{shown}{suffix}' ({len(value)} chars); use at most "
            f"{FOCUS_CONTEXT_ID_MAX_LEN} characters from A-Z a-z 0-9 and . _ : @ / -\n"
            "--context takes this session's focus id as printed in the session context "
            "(<AXON-SESSION-CONTEXT>), not a note — put free text in "
            'note TASK-NNN "<text>"',
            reason="usage.argument",
        )
    return value
