"""Derive an opaque per-session focus-context token for the session-start hook.

Focus routing keys off a `--context` id so two chat sessions open on the same
checkout stop stealing each other's focused task. That only works if a session
can name itself, and only the host knows its own session identity: nothing
derivable from the checkout path, PID, TTY, or working directory tells two
windows on the same repo apart. So the token comes from the session id the host
hands its hook on stdin, and a host that hands over no id gets NO token — the
caller then falls back to the legacy global pointer rather than advertising an
isolation it cannot actually provide.

The raw id is hashed, never emitted. A host session id names a live session and
the token is written to disk (`.planning/runtime/focus.json`) and echoed back in
CLI output, so the hash is what keeps the stored key opaque; the host prefix is
what keeps two hosts from colliding on one repo.

Invoked by the session-start hook (not as inline interpreter code, matching the
`format_session_brief.py` split). Reads the hook's stdin JSON from the AXON_HOOK_INPUT
env var, prints the token on success, prints nothing on any failure — fail-open by
construction, because no token simply means legacy global focus.
"""
# The session-start hook runs whatever `python3` is first on PATH, which on a
# stock macOS is 3.9. Without this, PEP 604 annotations below raise at import
# time, the hook swallows the error, and the session silently starts with no
# token — the exact failure the token exists to prevent, reported as nothing.
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from axon_state.core import detect_hook_host, focus_context_id_is_valid  # noqa: E402

# Keys a host may use for the identity of one chat/agent session. Deliberately a
# closed list: a key not named here is not a *verified* session surface, and
# guessing one would hand back a token that silently fails to isolate.
SESSION_ID_KEYS = ("session_id", "sessionId", "conversation_id", "conversationId")

# Long enough that two live sessions on one repo will not collide, short enough
# that the routing key stays readable in `state.json` and in preflight output.
DIGEST_CHARS = 16


def extract_session_id(raw: str) -> str | None:
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    for key in SESSION_ID_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def session_context_id(raw: str, host: str | None) -> str | None:
    """`<host>:<hash>` for a host that named its session, otherwise None."""
    if not host:
        return None
    session_id = extract_session_id(raw)
    if not session_id:
        return None
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:DIGEST_CHARS]
    token = f"{host}:{digest}"
    # The engine is the authority on what it will store; a token it would reject
    # is a bug here, and emitting it anyway would only move the failure into a
    # later state call.
    return token if focus_context_id_is_valid(token) else None


def main() -> None:
    token = session_context_id(os.environ.get("AXON_HOOK_INPUT", ""),
                               detect_hook_host(os.environ))
    if token:
        print(token)


if __name__ == "__main__":
    main()
