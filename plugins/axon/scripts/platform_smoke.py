#!/usr/bin/env python3
"""Run credential-free local smoke diagnostics for AXON AI-host adapters."""

from __future__ import annotations

import argparse
import shutil
import subprocess
from dataclasses import dataclass

from axon_state.platforms import HOST_CAPABILITIES


HOST_BINARIES = {
    "claude": "claude",
    "codex": "codex",
    "cursor": "cursor",
    "antigravity": None,
    "gemini": "gemini",
    "copilot": "copilot",
}


@dataclass(frozen=True)
class ProbeResult:
    host: str
    status: str
    detail: str


def probe_host(host: str) -> ProbeResult:
    """Probe only local CLI availability; never authenticate or call the network."""
    if host not in HOST_CAPABILITIES:
        raise ValueError(f"unsupported host: {host}")
    binary = HOST_BINARIES[host]
    if binary is None:
        return ProbeResult(host, "skip", "no standalone local CLI probe")
    resolved = shutil.which(binary)
    if resolved is None:
        return ProbeResult(host, "skip", f"{binary} not found on PATH")
    try:
        completed = subprocess.run(
            [resolved, "--version"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return ProbeResult(host, "fail", str(exc))
    if completed.returncode == 0:
        detail = (completed.stdout or completed.stderr).strip() or "version command passed"
        return ProbeResult(host, "pass", detail)
    detail = (completed.stderr or completed.stdout).strip() or f"exit {completed.returncode}"
    return ProbeResult(host, "fail", detail)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=tuple(HOST_CAPABILITIES), action="append")
    args = parser.parse_args()
    results = [probe_host(host) for host in args.host or HOST_CAPABILITIES]
    for result in results:
        print(f"{result.status.upper():4} {result.host:12} {result.detail}")
    return 1 if any(result.status == "fail" for result in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
