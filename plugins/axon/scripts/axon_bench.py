#!/usr/bin/env python3
"""axon_bench.py -- state-CLI call-count benchmark harness (TASK-194 R1, R13).

Measures how many `task_state.py` invocations one command doc's happy path
costs, by extracting the marked `<!-- axon-call -->` fences from that doc
(Step 2b convention) and replaying them against a hermetic temp repo, reading
the call count back from the `AXON_CALL_LOG` line-protocol (Step 1).

`--commands-dir` defaults to the plugin's real `commands/`; the happy-path
calls there are marked per Step 2b (see tests/bench/doc-normalization.md).
Fixture failures of a replayed call are counted in `failedCalls`, never
patched around with setup.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shlex
import statistics
import subprocess
import sys
import tempfile
import time

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPTS_DIR.parent
TASK_STATE_SCRIPT = SCRIPTS_DIR / "task_state.py"

try:
    sys.path.insert(0, str(PLUGIN_ROOT / "tests"))
    import task_state_test_helpers as helpers  # noqa: E402
except ImportError as exc:  # pragma: no cover - environment problem, not logic
    print(f"axon_bench: cannot import test helpers ({exc}); tests/ must sit "
          f"next to scripts/", file=sys.stderr)
    raise SystemExit(2)

CALL_PREFIX = "<literal-axon-root>/scripts/axon-state.cmd"
MARKER_RE = re.compile(r"^([ \t]*)<!-- axon-call -->\s*$")
FENCE_OPEN_RE = re.compile(r"^([ \t]*)```([A-Za-z0-9_-]*)\s*$")
UNKNOWN_PLACEHOLDER_RE = re.compile(r"<[^>]+>")
TASK_NNN_RE = re.compile(r"\bTASK-NNN\b")
TASK_ID_TOKEN_RE = re.compile(r"TASK-(?:NNN|\d+)")

# Sub-commands whose namespace is a top-level verb + one more token; used only
# for docReads read/mutation classification below.
READ_VERBS = {"preflight", "show", "status"}
READ_SUBVERBS = {("evidence", "status"), ("plan-review", "status"),
                  ("policy", "check")}
SUBVERB_NAMESPACES = {"evidence", "plan-review", "policy", "lease"}

SCENARIO_DOCS = {
    "quick": [],
    "fast-track": ["do", "skill:executing-tasks", "verify", "review", "ship"],
    "full": ["discuss", "plan", "execute", "skill:executing-tasks", "review",
             "verify", "ship"],
    "two-repo": ["discuss", "plan", "execute", "skill:executing-tasks",
                 "review", "verify", "ship"],
    "missing-peer": ["discuss", "plan", "execute", "skill:executing-tasks",
                     "review", "verify", "ship"],
}


class BenchContext:
    """Fixture values substituted into `<...>` placeholders in a template."""

    def __init__(self, axon_root, task_id, session, peer_root, repo=None):
        self.axon_root = axon_root
        self.task_id = task_id
        self.session = session
        self.peer_root = peer_root
        self.repo = repo


def bench_session_id(session_dir: pathlib.Path) -> str:
    """A focus-context id for one rep. `<session>` fills `--context`/`--holder`,
    which the engine validates as a routing key (no leading `/`), so it cannot
    be the session directory path itself."""
    return f"bench:{session_dir.name}"


def _repo_head(ctx: "BenchContext") -> str:
    if ctx.repo is None:
        return "0" * 40
    proc = subprocess.run(["git", "-C", str(ctx.repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else "0" * 40


# Extensible: entries map a literal `<token>` to a `(ctx) -> str` resolver.
# `<literal-axon-root>`, `<session>`, `<peer-root>` are the standard tokens
# from the plan's Step 2b convention; the rest are fixture values for the
# free-text / choice arguments real doc fences carry (Step 2b). More may be
# registered by callers (tests do this to exercise the extension path).
PLACEHOLDERS = {
    "<literal-axon-root>": lambda ctx: ctx.axon_root,
    "<session>": lambda ctx: ctx.session,
    "<peer-root>": lambda ctx: ctx.peer_root,
    "<scope>": lambda ctx: "bench scope",
    "<description>": lambda ctx: "bench task",
    "<preview>": lambda ctx: "until=review",
    "<task-file-scope>": lambda ctx: "base.txt",
    "<spec-path>": lambda ctx: f".planning/tasks/{ctx.task_id}/spec.md",
    "<plan-path>": lambda ctx: f".planning/tasks/{ctx.task_id}/plan.md",
    "<topic-slug>": lambda ctx: "bench-topic",
    "<placement>": lambda ctx: "worktree",
    "<ship-level>": lambda ctx: "L3",
    "<authorized-base-sha>": _repo_head,
    "<remote>": lambda ctx: "origin",
    "<target-branch>": lambda ctx: "main",
    "<effect-decisions>": lambda ctx: "{}",
    "<proposal-fingerprint>": lambda ctx: "0" * 64,
    "<pr-ref>": lambda ctx: "1",
    "<approval-actor>": lambda ctx: "execute",
    "<subtask-id>": lambda ctx: "1",
    "<reason>": lambda ctx: "until reached",
    "<evidenceChecks>": lambda ctx: "cloud-claimed;session=bench;commands=1;tests=1",
    "<targetRepo>": lambda ctx: ".",
    "<host-id>": lambda ctx: "claude",
}


def fail(message: str) -> None:
    print(f"axon_bench: {message}", file=sys.stderr)
    raise SystemExit(2)


def substitute_placeholders(text: str, ctx: BenchContext) -> str:
    """Resolve every known `<...>` token and the literal `TASK-NNN` token.

    Any placeholder-shaped token left over after substitution is unknown --
    exit 2 naming it, never guess.
    """
    for token, resolver in PLACEHOLDERS.items():
        if token in text:
            text = text.replace(token, resolver(ctx))
    if TASK_NNN_RE.search(text):
        text = TASK_NNN_RE.sub(ctx.task_id, text)
    leftover = UNKNOWN_PLACEHOLDER_RE.search(text)
    if leftover:
        fail(f"unknown placeholder: {leftover.group(0)}")
    if TASK_NNN_RE.search(text):
        fail("unknown placeholder: TASK-NNN")
    return text


def extract_doc_sequence(doc_text: str) -> list[str]:
    """Pull every `<!-- axon-call -->`-marked `text` fence's single command
    line out of `doc_text`, in document order.

    An unmarked fence is a conditional branch and is skipped. A marker not
    immediately followed (same leading whitespace) by a fence open is an
    authoring error -- exit 2, never skip silently.
    """
    lines = doc_text.splitlines()
    result: list[str] = []
    i = 0
    while i < len(lines):
        m = MARKER_RE.match(lines[i])
        if not m:
            i += 1
            continue
        indent = m.group(1)
        nxt = lines[i + 1] if i + 1 < len(lines) else None
        fm = FENCE_OPEN_RE.match(nxt) if nxt is not None else None
        if fm is None or fm.group(1) != indent:
            fail(f"marker at line {i + 1} has no fence opening immediately "
                 f"after it")
        lang = fm.group(2)
        j = i + 2
        body: list[str] = []
        close_re = re.compile(rf"^{re.escape(indent)}```\s*$")
        while j < len(lines) and not close_re.match(lines[j]):
            body.append(lines[j])
            j += 1
        if j >= len(lines):
            fail(f"marker at line {i + 1} has an unterminated fence")
        if lang != "text":
            fail(f"marker at line {i + 1}: fence language must be 'text', "
                 f"got {lang!r}")
        commands = [b.strip() for b in body if b.strip()]
        if len(commands) != 1:
            fail(f"marker at line {i + 1}: fence must contain exactly one "
                 f"command line, got {len(commands)}")
        result.append(commands[0])
        i = j + 1
    return result


def verb_of(template: str) -> str:
    """The verb (or `verb subverb` for the namespaced commands) of one
    state-CLI call template, used for docReads classification and calls
    aggregation display."""
    verb, sub = verb_tokens(template)
    if verb in SUBVERB_NAMESPACES and sub:
        return f"{verb} {sub}"
    return verb or ""


def verb_tokens(template: str) -> tuple:
    """(verb, subverb) of one call template. Skips a leading `--repo <x>`
    (every real doc fence carries `--repo .`) and, for `<ns> TASK-NNN <sub>`
    forms (`evidence`, `plan-review`, `lease`), the task id before the
    sub-verb."""
    tokens = strip_prefix(template).split()
    while len(tokens) >= 2 and tokens[0] == "--repo":
        tokens = tokens[2:]
    if not tokens:
        return None, None
    verb = tokens[0]
    rest = tokens[1:]
    if rest and TASK_ID_TOKEN_RE.fullmatch(rest[0]):
        rest = rest[1:]
    sub = rest[0] if rest and not rest[0].startswith("-") else None
    return verb, sub


def strip_prefix(template: str) -> str:
    stripped = template.strip()
    if not stripped.startswith(CALL_PREFIX):
        fail(f"call template does not start with {CALL_PREFIX!r}: "
             f"{stripped!r}")
    return stripped[len(CALL_PREFIX):].strip()


def to_argv(template: str, ctx: BenchContext) -> list[str]:
    rest = strip_prefix(template)
    rest = substitute_placeholders(rest, ctx)
    return shlex.split(rest)


def doc_reads_count(templates: list[str]) -> int:
    """Count read-only calls at the front of a template sequence, up to (not
    including) the first mutation."""
    count = 0
    for template in templates:
        verb, sub = verb_tokens(template)
        is_read = verb in READ_VERBS or (verb, sub) in READ_SUBVERBS
        if not is_read:
            break
        count += 1
    return count


def prompts_count(doc_text: str) -> int:
    return sum(1 for line in doc_text.splitlines() if "AskUserQuestion" in line)


def doc_path(commands_dir: pathlib.Path, name: str) -> pathlib.Path:
    """`name` is a command doc (`do` -> commands/do.md) or a skill
    (`skill:executing-tasks` -> skills/executing-tasks/SKILL.md, resolved as
    a sibling of `commands_dir`)."""
    if name.startswith("skill:"):
        return commands_dir.parent / "skills" / name[len("skill:"):] / "SKILL.md"
    return commands_dir / f"{name}.md"


def load_doc(commands_dir: pathlib.Path, name: str) -> str | None:
    path = doc_path(commands_dir, name)
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8")


def build_scenario_calls(commands_dir: pathlib.Path,
                         scenario: str) -> list[tuple]:
    """(doc name, template) for every marked call of the scenario, in order."""
    calls: list[tuple] = []
    for name in SCENARIO_DOCS.get(scenario, []):
        text = load_doc(commands_dir, name)
        if text is None:
            print(f"axon_bench: no doc for {name!r} in {commands_dir}, "
                  f"treating as 0 calls", file=sys.stderr)
            continue
        calls.extend((name, t) for t in extract_doc_sequence(text))
    return calls


def build_scenario_templates(commands_dir: pathlib.Path,
                              scenario: str) -> list[str]:
    return [t for _name, t in build_scenario_calls(commands_dir, scenario)]


# Uncounted artifact setup: the file a skill writes while this doc runs
# (discuss -> brainstorming writes spec.md, plan -> writing-plans writes
# plan.md). Written into the task dir right before the doc's first call. The
# engine only checks existence, so the content is a stub.
ARTIFACTS_BEFORE = {"discuss": "spec.md", "plan": "plan.md"}


def write_artifact(repo: pathlib.Path, task_id: str, filename: str) -> None:
    path = repo / ".planning" / "tasks" / task_id / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {filename} (bench fixture stub)\n", encoding="utf-8")


def _path_variants(path: str) -> list[str]:
    """A path as it may appear in engine output: as given, realpath'd, and
    with/without macOS's `/private` prefix. Longest first."""
    variants = {path, os.path.realpath(path)}
    for v in list(variants):
        if v.startswith("/private/"):
            variants.add(v[len("/private"):])
        else:
            variants.add("/private" + v)
    return sorted(variants, key=len, reverse=True)


def normalize_reason(reason: str, tmp_root: pathlib.Path, peer_root: str,
                     task_id: str) -> str:
    """Strip per-run noise from a failure reason so baseline.json does not
    churn: the peer root -> `<peer-root>`, the fixture temp root -> `<tmp>`,
    a task id quoted with the peer root -> `<peer-task>`, the fixture task
    id -> `<task>`."""
    for variant in _path_variants(str(peer_root)):
        reason = reason.replace(variant, "<peer-root>")
    for variant in _path_variants(str(tmp_root)):
        reason = reason.replace(variant, "<tmp>")
    reason = re.sub(r"\bTASK-\d+(?= @ <peer-root>)", "<peer-task>", reason)
    return re.sub(rf"\b{re.escape(task_id)}\b", "<task>", reason)


def run_call_measured(repo: pathlib.Path, argv: list[str],
                      log_path: pathlib.Path) -> tuple:
    """Run one call; return (exit code, last non-empty output line, UTF-8
    bytes of stdout+stderr, wall ms). Bytes are a payload proxy, never tokens."""
    env = dict(os.environ)
    env["AXON_CALL_LOG"] = str(log_path)
    started = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(TASK_STATE_SCRIPT), "--repo", str(repo), *argv],
        cwd=str(repo), capture_output=True, text=True, env=env)
    wall_ms = (time.perf_counter() - started) * 1000.0
    lines = [ln for ln in (proc.stderr + "\n" + proc.stdout).splitlines()
             if ln.strip()]
    payload = len(proc.stdout.encode("utf-8")) + len(proc.stderr.encode("utf-8"))
    return proc.returncode, (lines[-1] if lines else ""), payload, wall_ms


def run_call_log(repo: pathlib.Path, argv: list[str],
                 log_path: pathlib.Path) -> tuple:
    """Run one call; return (exit code, last non-empty output line)."""
    code, reason, _payload, _wall = run_call_measured(repo, argv, log_path)
    return code, reason


def read_call_log(log_path: pathlib.Path) -> list[dict]:
    if not log_path.exists():
        return []
    records = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            records.append(json.loads(line))
    return records


def new_fixture_repo(base_dir: pathlib.Path, name: str) -> pathlib.Path:
    repo = helpers.init_temp_repo(base_dir, name)
    helpers.install_fake_github_identity(repo)
    # Stated precondition (orchestrate.md: confirm the default branch once).
    helpers.run_cli(repo, "default-branch", "set", "--branch", "main")
    return repo


def create_task_worktree(repo: pathlib.Path, task_id: str) -> None:
    """`git worktree add -b <branch> <worktree> main` with the names the
    engine persisted on the task, as axon:using-git-worktrees would."""
    task = json.loads(helpers.run_cli(repo, "show", task_id, "--json"))
    workspace = task.get("workspace") or {}
    worktree = pathlib.Path(workspace["worktree"])
    if not worktree.is_absolute():
        worktree = repo / worktree
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b",
                    workspace["branch"], str(worktree), "main"],
                   check=True, capture_output=True, text=True)


def scenario_preset(scenario: str) -> str:
    return "fast-track" if scenario == "fast-track" else "full"


def setup_scenario_task(repo: pathlib.Path, scenario: str,
                        session_dir: pathlib.Path, label: str) -> tuple:
    """Uncounted setup for one rep: the task (preset per scenario) and, for
    the peer scenarios, a downstream contract link. two-repo links a real
    peer repo's task; missing-peer links a repo path that does not exist.
    Returns (task_id, peer_root)."""
    task_id = helpers.run_cli(
        repo, "create", "--title", f"bench {label}",
        "--preset", scenario_preset(scenario)).strip()
    # Stated preconditions, not gate bypasses: discuss assumes a scope that is
    # already approved ("its scope was pre-approved"); `/do` records its own
    # scope approval in the replay, so fast-track gets none here. Placement is
    # `worktree`, which axon:using-git-worktrees creates with plain git.
    if scenario != "fast-track":
        helpers.run_cli(repo, "approval", task_id, "--gate", "scope",
                        "--decision", "approved", "--by", "user")
    create_task_worktree(repo, task_id)
    peer_root = session_dir / "peer-missing"
    if scenario == "two-repo":
        peer_root = new_fixture_repo(session_dir, "peer")
        peer_task = helpers.run_cli(
            peer_root, "create", "--title", f"bench peer {label}",
            "--preset", "full").strip()
        helpers.run_cli(repo, "update", task_id, "--link-to",
                        f"{peer_root}|{peer_task}|downstream|contract")
    elif scenario == "missing-peer":
        helpers.run_cli(repo, "update", task_id, "--link-to",
                        f"{peer_root}|TASK-001|downstream|contract")
    return task_id, str(peer_root)


def run_one_rep(commands_dir: pathlib.Path, scenario: str, repo: pathlib.Path,
                 task_id: str, session_dir: pathlib.Path,
                 peer_root: str) -> dict:
    ctx = BenchContext(axon_root=str(PLUGIN_ROOT), task_id=task_id,
                       session=bench_session_id(session_dir),
                       peer_root=peer_root, repo=repo)
    calls = build_scenario_calls(commands_dir, scenario)
    log_path = session_dir / "call-log.jsonl"
    if log_path.exists():
        log_path.unlink()
    failures: list[dict] = []
    seen_docs: set = set()
    phases: dict[str, dict] = {}
    for name, template in calls:
        if name not in seen_docs:
            seen_docs.add(name)
            if name in ARTIFACTS_BEFORE:
                write_artifact(repo, task_id, ARTIFACTS_BEFORE[name])
        argv = to_argv(template, ctx)
        seen_before = len(read_call_log(log_path))
        code, reason, payload, wall_ms = run_call_measured(repo, argv, log_path)
        phase = phases.setdefault(name, {
            "calls": 0, "failedCalls": 0, "engineMs": 0.0, "wallMs": 0.0,
            "payloadBytes": 0})
        new_records = read_call_log(log_path)[seen_before:]
        phase["calls"] += len(new_records)
        phase["engineMs"] += sum(r.get("elapsedMs", 0.0) for r in new_records)
        phase["wallMs"] += wall_ms
        phase["payloadBytes"] += payload
        if code != 0:
            phase["failedCalls"] += 1
            reason = normalize_reason(reason, session_dir.parent, peer_root,
                                      task_id)
            failures.append({"doc": name, "verb": verb_of(template),
                             "exitCode": code, "reason": reason[:300]})
    failed = len(failures)
    records = read_call_log(log_path)
    by_verb: dict[str, int] = {}
    for rec in records:
        verb = rec.get("verb") or "?"
        by_verb[verb] = by_verb.get(verb, 0) + 1
    total_ms = sum(rec.get("elapsedMs", 0.0) for rec in records)
    return {
        "total": len(records),
        "byVerb": by_verb,
        "failedCalls": failed,
        "failures": failures,
        "elapsedMs": total_ms,
        "payloadBytes": sum(p["payloadBytes"] for p in phases.values()),
        "phases": phases,
    }


def aggregate_reps(rep_results: list[dict]) -> dict:
    """Counts/bytes come from the last rep (they are deterministic per rep);
    times are the median across reps. `phases` is keyed by command doc."""
    totals_ms = [r["elapsedMs"] for r in rep_results]
    last = rep_results[-1]
    phases: dict[str, dict] = {}
    for name, phase in last.get("phases", {}).items():
        series = [r["phases"][name] for r in rep_results
                  if name in r.get("phases", {})]
        phases[name] = {
            **phase,
            "engineMs": statistics.median(p["engineMs"] for p in series),
            "wallMs": statistics.median(p["wallMs"] for p in series),
        }
    return {
        "calls": {"total": last["total"], "byVerb": last["byVerb"]},
        "failedCalls": last["failedCalls"],
        "failures": last["failures"],
        "medianMs": statistics.median(totals_ms) if totals_ms else 0.0,
        "worstMs": max(totals_ms) if totals_ms else 0.0,
        "payloadBytes": last.get("payloadBytes", 0),
        "phases": phases,
    }


def run_scenario_mode(commands_dir: pathlib.Path, scenario: str, mode: str,
                       reps: int) -> dict:
    reps_out = []
    if mode == "warm":
        with tempfile.TemporaryDirectory(prefix="axon-bench-warm-") as base:
            base_dir = pathlib.Path(base)
            repo = new_fixture_repo(base_dir, "repo")
            for rep_i in range(reps):
                session_dir = base_dir / f"session-{rep_i}"
                session_dir.mkdir()
                task_id, peer_root = setup_scenario_task(
                    repo, scenario, session_dir, f"warm {rep_i}")
                reps_out.append(
                    run_one_rep(commands_dir, scenario, repo, task_id,
                               session_dir, peer_root))
    else:
        with tempfile.TemporaryDirectory(prefix="axon-bench-cold-") as base:
            base_dir = pathlib.Path(base)
            for rep_i in range(reps):
                session_dir = base_dir / f"session-{rep_i}"
                session_dir.mkdir()
                repo = new_fixture_repo(session_dir, "repo")
                task_id, peer_root = setup_scenario_task(
                    repo, scenario, session_dir, str(rep_i))
                reps_out.append(
                    run_one_rep(commands_dir, scenario, repo, task_id,
                               session_dir, peer_root))
    return aggregate_reps(reps_out)


def git_head(repo_root: pathlib.Path) -> str | None:
    proc = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "HEAD"],
                          capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else None


def compare(baseline: dict, after: dict) -> tuple[bool, list[str]]:
    """Compare two harness output dicts on `calls.total` (cold mode) per
    scenario. `full` must strictly decrease. No scenario (including
    `fast-track` or any other named one) may increase; staying equal is
    fine for every scenario except `full`."""
    reasons: list[str] = []
    b_scen = baseline.get("scenarios", {})
    a_scen = after.get("scenarios", {})
    for name in sorted(set(b_scen) | set(a_scen)):
        b_total = (b_scen.get(name, {}).get("cold", {}).get("calls", {})
                  .get("total"))
        a_total = (a_scen.get(name, {}).get("cold", {}).get("calls", {})
                  .get("total"))
        if b_total is None or a_total is None:
            continue
        if a_total > b_total:
            reasons.append(f"{name}: calls.total grew {b_total} -> {a_total}")
        elif name == "full" and a_total == b_total:
            reasons.append(f"{name}: calls.total did not shrink "
                           f"({b_total} -> {a_total})")
    if reasons:
        return False, reasons
    return True, []


def build_output(commands_dir: pathlib.Path, scenarios: list[str],
                  modes: list[str], reps: int) -> dict:
    out_scenarios: dict = {}
    doc_reads: dict = {}
    prompts: dict = {}
    for name in ("discuss", "plan", "execute", "do", "verify", "review", "ship"):
        text = load_doc(commands_dir, name)
        if text is None:
            doc_reads[name] = None
            prompts[name] = None
            print(f"axon_bench: doc {name!r} not found in {commands_dir}",
                  file=sys.stderr)
            continue
        doc_reads[name] = doc_reads_count(extract_doc_sequence(text))
        prompts[name] = prompts_count(text)
    for scenario in scenarios:
        out_scenarios[scenario] = {}
        for mode in modes:
            out_scenarios[scenario][mode] = run_scenario_mode(
                commands_dir, scenario, mode, reps)
    return {
        "scenarios": out_scenarios,
        "docReads": doc_reads,
        "prompts": prompts,
        "meta": {
            "gitHead": git_head(PLUGIN_ROOT),
            "python": sys.version.split()[0],
            "reps": reps,
            "modes": modes,
        },
    }


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="axon_bench.py",
        description="Benchmark state-CLI call counts for command docs.")
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--scenario", choices=sorted(SCENARIO_DOCS),
                        default=None,
                        help="run one scenario only (default: all)")
    parser.add_argument("--mode", choices=["cold", "warm", "both"],
                        default="both")
    parser.add_argument("--output")
    parser.add_argument("--commands-dir",
                        default=str(PLUGIN_ROOT / "commands"))
    parser.add_argument("--compare", nargs=2, metavar=("BASELINE", "AFTER"))
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    if args.compare:
        baseline = json.loads(pathlib.Path(args.compare[0]).read_text())
        after = json.loads(pathlib.Path(args.compare[1]).read_text())
        ok, reasons = compare(baseline, after)
        for reason in reasons:
            print(reason)
        raise SystemExit(0 if ok else 1)

    commands_dir = pathlib.Path(args.commands_dir)
    if not commands_dir.is_dir():
        fail(f"--commands-dir not found: {commands_dir}")
    scenarios = [args.scenario] if args.scenario else sorted(SCENARIO_DOCS)
    modes = ["cold", "warm"] if args.mode == "both" else [args.mode]
    output = build_output(commands_dir, scenarios, modes, args.reps)
    text = json.dumps(output, indent=2, sort_keys=True)
    if args.output:
        pathlib.Path(args.output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
