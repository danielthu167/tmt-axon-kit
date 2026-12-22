"""Dependency-free terminal rendering helpers."""

from __future__ import annotations

import datetime as dt
import unicodedata
from typing import Any


def format_local_time(value: Any) -> str:
    """Render a stored ISO-8601 UTC stamp in the machine's zone for humans.

    Output is ``YYYY-MM-DD HH:MM:SS +07`` (``+0530`` for non-whole-hour zones)
    so the offset stays visible. Storage and ``--json`` keep UTC; call this only
    on human text paths. Honors ``TZ``. Unparseable input comes back unchanged.
    """
    if value is None:
        return ""
    raw = str(value)
    text = raw.strip()
    if not text:
        return raw
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return raw
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    local = parsed.astimezone()
    offset = local.strftime("%z")
    if offset.endswith("00"):
        offset = offset[:-2]
    return f"{local.strftime('%Y-%m-%d %H:%M:%S')} {offset}"


def display_width(value: Any) -> int:
    width = 0
    for char in str(value):
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
    return width


def fit_cell(value: Any, width: int, align: str = "left") -> str:
    text = str(value)
    if display_width(text) > width:
        target = max(0, width - 1)
        result = ""
        used = 0
        for char in text:
            char_width = display_width(char)
            if used + char_width > target:
                break
            result += char
            used += char_width
        text = result + "…"
    padding = " " * max(0, width - display_width(text))
    if align == "right":
        return padding + text
    return text + padding


def terminal_table(
    headers: list[str],
    rows: list[list[Any]],
    widths: list[int],
    aligns: list[str] | None = None,
    header_rule: bool = False,
) -> list[str]:
    """Render bounded columns; a zero-width final column remains unbounded."""
    if len(headers) != len(widths):
        raise ValueError("headers and widths must have the same length")
    if aligns is None:
        aligns = ["left"] * len(widths)
    if len(aligns) != len(widths):
        raise ValueError("aligns and widths must have the same length")

    def render(row: list[Any]) -> str:
        if len(row) != len(widths):
            raise ValueError("row and widths must have the same length")
        return " ".join(
            fit_cell(value, width, align) if width else str(value)
            for value, width, align in zip(row, widths, aligns)
        ).rstrip()

    lines = [render(headers)]
    if header_rule:
        lines.append(render(["─" * (width or display_width(header))
                             for header, width in zip(headers, widths)]))
    lines.extend(render(row) for row in rows)
    return lines


def key_value_block(pairs: list[tuple[str, Any]]) -> list[str]:
    label_width = max((display_width(label) for label, _ in pairs), default=0)
    lines: list[str] = []
    for label, value in pairs:
        rendered = "—" if value in (None, "", []) else str(value)
        prefix = fit_cell(label, label_width)
        value_lines = rendered.splitlines() or ["—"]
        lines.append(f"{prefix} : {value_lines[0]}")
        for continuation in value_lines[1:]:
            lines.append(f"{' ' * label_width} : {continuation}")
    return lines


def section(title: str, rows: list[tuple[str, Any]]) -> list[str]:
    return [title, "─" * display_width(title), *key_value_block(rows)]


def legend(markers: list[tuple[str, str]]) -> str:
    return "  ".join(f"{marker} = {description}" for marker, description in markers)
