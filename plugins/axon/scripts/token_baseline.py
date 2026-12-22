#!/usr/bin/env python3
"""Reproducible static token-cost baseline for AXON prose (TASK-383).

Reports bytes and ``approxTokens = ceil(bytes / 4)``. The token figure is an
approximation, not a host-counted token total. The script is read-only apart
from the file named by ``--out``: every run happens in a throwaway temp git repo
with an isolated ``AXON_KIT_HOME``/``HOME``. Nothing in the numbers comes from a
clock, a path or a random id, so the same tree gives the same bytes.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import prose_budget  # noqa: E402

BYTES_PER_TOKEN = 4
METHOD = "approxTokens = ceil(bytes / 4); an approximation, not a host-counted token total"
DIGEST_RE = re.compile(r"<AXON-COMMAND-HYGIENE>.*?</AXON-COMMAND-HYGIENE>\n\n", re.S)
FULL_RE = re.compile(r"\n\n<AXON-COMMAND-HYGIENE-FULL>.*?</AXON-COMMAND-HYGIENE-FULL>", re.S)
FRAMING_END = "tool:**\n\n"
BODY_END_MARKERS = ("\n\nAXON profile", "\n\n<AXON-STATE>", "\n\nAXON state CLI",
                    "\n\nAXON session focus context")


def approx_tokens(n: int) -> int:
    return -(-n // BYTES_PER_TOKEN)


def _u8(s: str) -> int:
    return len(s.encode("utf-8"))


def _frontmatter_fields(text: str) -> dict:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out, key = {}, None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m and not line.startswith((" ", "\t")):
            key, val = m.group(1), m.group(2).strip()
            if val in (">", "|", ">-", "|-"):
                val = ""
            out[key] = val
        elif key and line.strip():
            out[key] = (out[key] + " " + line.strip()).strip()
    return {k: v.strip().strip("'\"") for k, v in out.items()}


def skill_catalog() -> dict:
    skills = {}
    for path in sorted((ROOT / "skills").glob("*/SKILL.md")):
        fm = _frontmatter_fields(path.read_text(encoding="utf-8"))
        skills[path.parent.name] = _u8(fm.get("name", "") + fm.get("description", ""))
    return {"skills": skills, "total": sum(skills.values())}


def _injected_body(plugin_root: pathlib.Path = ROOT) -> str:
    skill_dir = plugin_root / "skills" / "using-axon"
    boot = skill_dir / "session-bootstrap.md"
    src = boot if boot.is_file() and boot.stat().st_size > 0 else skill_dir / "SKILL.md"
    return src.read_text(encoding="utf-8").rstrip("\n")


def section_sizes(ctx: str, injected: str) -> dict:
    total = _u8(ctx)
    m = DIGEST_RE.search(ctx)
    digest = _u8(m.group(0)) if m else 0
    m = FULL_RE.search(ctx)
    full = _u8(m.group(0)) if m else 0
    if injected and injected in ctx:
        using = _u8(injected)
    else:
        start = ctx.find(FRAMING_END)
        using = 0
        if start >= 0:
            start += len(FRAMING_END)
            ends = [i for i in (ctx.find(x, start) for x in BODY_END_MARKERS) if i >= 0]
            using = _u8(ctx[start:min(ends) if ends else len(ctx)])
    return {"total": total, "usingAxon": using, "digest": digest,
            "hygieneFull": full, "other": total - using - digest - full}


def _extract_context(payload: dict) -> str:
    if "hookSpecificOutput" in payload:
        return payload["hookSpecificOutput"]["additionalContext"]
    if "additional_context" in payload:
        return payload["additional_context"]
    return payload["additionalContext"]


def measure_session_start(cwd=None, env=None, plugin_root: pathlib.Path = ROOT) -> dict:
    plugin_root = pathlib.Path(plugin_root)
    if cwd is not None and env is not None:
        return _measure(pathlib.Path(cwd), env, plugin_root)
    with tempfile.TemporaryDirectory() as tmp:
        repo = pathlib.Path(tmp) / "repo"
        home = pathlib.Path(tmp) / "home"
        repo.mkdir()
        home.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        e = dict(os.environ) if env is None else dict(env)
        for k in ("CURSOR_PLUGIN_ROOT", "COPILOT_CLI", "AXON_SESSION_CONTEXT_MAX_BYTES"):
            e.pop(k, None)
        e.update({"CLAUDE_PLUGIN_ROOT": str(plugin_root),
                  "AXON_KIT_HOME": str(home), "HOME": str(home)})
        return _measure(repo if cwd is None else pathlib.Path(cwd), e, plugin_root)


def _measure(cwd: pathlib.Path, env: dict, plugin_root: pathlib.Path) -> dict:
    proc = subprocess.run([str(plugin_root / "hooks" / "session-start")], cwd=str(cwd),
                          env=env, input="", capture_output=True, text=True, timeout=60)
    ctx = _extract_context(json.loads(proc.stdout))
    sizes = section_sizes(ctx, _injected_body(plugin_root))
    sizes["approxTokens"] = approx_tokens(sizes["total"])
    return sizes


def _run(argv, cwd, env):
    p = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=120)
    return p.returncode, p.stdout, p.stderr


def _reason(rc: int, stderr: str, tmp: str) -> str:
    lines = stderr.strip().splitlines()
    first = lines[0] if lines else ""
    try:
        err = json.loads(first)
        first = str(err.get("error", "")) + (f" ({err['reason']})" if err.get("reason") else "")
    except (ValueError, AttributeError):
        pass
    return f"exit {rc}: {first[:120]}".replace(tmp, "<tmp>").strip()


def state_outputs(run=_run) -> dict:
    keys = ("preflight", "policyPropose", "shipCreateMr")
    script = str(ROOT / "scripts" / "task_state.py")
    with tempfile.TemporaryDirectory() as tmp:
        repo = pathlib.Path(tmp) / "repo"
        home = pathlib.Path(tmp) / "home"
        repo.mkdir()
        home.mkdir()
        env = dict(os.environ)
        env.update({"AXON_KIT_HOME": str(home), "HOME": str(home)})
        env.pop("AXON_SESSION_CONTEXT_MAX_BYTES", None)
        for who in ("AUTHOR", "COMMITTER"):
            env[f"GIT_{who}_NAME"] = "baseline"
            env[f"GIT_{who}_EMAIL"] = "baseline@example.invalid"

        def call(*args):
            return run([sys.executable, script, "--repo", str(repo), *args], repo, env)

        try:
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "remote", "add", "origin",
                            "https://github.com/acme/project.git"], cwd=repo, check=True)
            import task_state  # noqa: E402 - same hermetic identity as the test helpers
            task_state.save_git_config(repo, {
                "provider": "github", "host": "github.com", "cli": "gh",
                "remoteName": "origin", "account": "axon-test"})
            for k, v in (("user.email", "baseline@example.invalid"), ("user.name", "baseline")):
                subprocess.run(["git", "config", k, v], cwd=repo, check=True)
            for args in (("init",), ("create", "--title", "Baseline", "--type", "feature",
                                     "--preset", "full")):
                rc, _, err = call(*args)
                if rc != 0:
                    reason = "setup " + _reason(rc, err, tmp)
                    return {k: {"unavailable": reason} for k in keys}
        except Exception as exc:  # noqa: BLE001 - never fail the run
            return {k: {"unavailable": f"setup {type(exc).__name__}"} for k in keys}

        verbs = {
            "preflight": ("preflight", "--json"),
            "policyPropose": ("policy", "propose", "--when", "ship.step.before:create-mr",
                              "--task-id", "TASK-1", "--ship-choice", "create-mr",
                              "--ship-level", "L3", "--json"),
            "shipCreateMr": ("ship", "create-mr", "TASK-1", "--dry-run", "--json"),
        }
        result = {}
        for key, args in verbs.items():
            try:
                rc, out, err = call(*args)
                if rc != 0:
                    result[key] = {"unavailable": _reason(rc, err, tmp)}
                    continue
                json.loads(out)
                n = _u8(out)
                result[key] = {"bytes": n, "approxTokens": approx_tokens(n)}
            except ValueError:
                result[key] = {"unavailable": "stdout is not JSON"}
            except Exception as exc:  # noqa: BLE001
                result[key] = {"unavailable": type(exc).__name__}
        return result


def snapshot(include_state: bool = True) -> dict:
    rep = prose_budget.report()
    ss = measure_session_start()
    cat = skill_catalog()
    return {
        "method": METHOD,
        "commandLoad": rep["commandLoad"],
        "taskLoad": rep["taskLoad"],
        "sessionStart": ss,
        "skillCatalog": cat,
        "stateOutputs": state_outputs() if include_state else {"skipped": True},
        "approxTokens": {"sessionStart": approx_tokens(ss["total"]),
                         "skillCatalog": approx_tokens(cat["total"]),
                         "taskLoad": approx_tokens(rep["taskLoad"])},
    }


def write_snapshot(path, label: str, snap: dict) -> dict:
    path = pathlib.Path(path)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data[label] = snap
    if "before" in data and "after" in data:
        b = data["before"]["sessionStart"]["total"]
        a = data["after"]["sessionStart"]["total"]
        data["delta"] = {"sessionStart": {"total": {
            "bytes": a - b, "percent": round(100 * (a - b) / b, 2)}}}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out")
    ap.add_argument("--label", choices=("before", "after"), default="after")
    args = ap.parse_args(argv)
    snap = snapshot()
    if args.out:
        write_snapshot(args.out, args.label, snap)
    else:
        print(json.dumps(snap, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
