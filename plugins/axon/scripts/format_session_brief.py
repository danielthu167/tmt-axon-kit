"""Format `task_state.py session-brief --json` output into a `<AXON-STATE>` text block.

Invoked by the session-start hook (not a heredoc, to avoid the bash 5.3+ heredoc hang
that hook already works around). Reads JSON from the BRIEF env var, prints the text
block on success, prints nothing on any failure — fail-open by construction.
"""
import json
import os


def _docs_debt_line(data: dict) -> str:
    debt = data.get("docsDebt") or {}
    if not isinstance(debt, dict) or not debt.get("open"):
        return ""
    docs = ", ".join(str(d) for d in (debt.get("docs") or []))
    return (f"Doc debt: {debt['open']} deferred, oldest {debt.get('oldestDays', 0)}d"
            + (f" — {docs}" if docs else "")
            + " (docs-debt list)")


def format_brief(data: dict) -> str:
    if not isinstance(data, dict):
        return ""
    active = data.get("activeTask")
    debt_line = _docs_debt_line(data)
    # Deferred doc updates outlive the task that deferred them, so the reminder must
    # still print in a session with no active task.
    if not active:
        return "\n".join(["<AXON-STATE>", debt_line, "</AXON-STATE>"]) if debt_line else ""
    lines = ["<AXON-STATE>"]
    lines.append(
        f"Active: {active['id']} · {active.get('step', '')} · "
        f"{active.get('status', '')} — next: {active.get('nextCommand', '')}"
    )
    summary = " ".join((active.get("summary") or "").split())[:300]
    progress = active.get("progress") or {}
    progress_bits = ", ".join(
        f"{k}={v}" for k, v in progress.items()
        if isinstance(v, (str, int, float, bool))
    )[:200]
    if summary or progress_bits:
        lines.append(f"{summary} / {progress_bits}")
    warnings = active.get("artifactWarnings") or []
    if warnings:
        lines.append(
            "Canonical state above is authoritative; artifact warnings: "
            + "; ".join(warnings)
        )
    opens = data.get("openTasks") or []
    if opens:
        lines.append(
            "Open tasks: " + ", ".join(f"{t['id']} ({t.get('step', '')})" for t in opens)
        )
    if debt_line:
        lines.append(debt_line)
    lines.append("</AXON-STATE>")
    return "\n".join(lines)


def main() -> None:
    try:
        data = json.loads(os.environ.get("BRIEF", ""))
        block = format_brief(data)
        if block:
            print(block)
    except Exception:
        pass


if __name__ == "__main__":
    main()
