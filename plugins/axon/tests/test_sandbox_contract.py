"""Cross-host static contracts for reusable, narrow sandbox approvals."""

import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).parents[1]
REPO_ROOT = ROOT.parents[1]
PUBLIC_DOCS_ROOT = REPO_ROOT / "docs"


_AXON_REF = re.compile(r"^<!-- axon-ref: (references/[a-z0-9-]+\.md) -->\n[^\n]*\n\n?", re.M)


def splice_skill(path: pathlib.Path) -> str:
    """Return a SKILL.md with each on-demand reference spliced back where its marker sits."""
    text = path.read_text(encoding="utf-8")
    if path.name != "SKILL.md":
        return text
    return _AXON_REF.sub(
        lambda m: (path.parent / m.group(1)).read_text(encoding="utf-8").split("\n", 3)[3], text)


def read(relative: str) -> str:
    return splice_skill(ROOT / relative)


def shell_fences(body: str) -> list[str]:
    return re.findall(
        r"(?ms)^[ \t]*```(?:bash|sh|shell|zsh)[ \t]*\n(.*?)^[ \t]*```[ \t]*$",
        body,
    )


def all_fences(body: str) -> list[tuple[str, str]]:
    return re.findall(
        r"(?ms)^[ \t]*```([^\n]*)\n(.*?)^[ \t]*```[ \t]*$",
        body,
    )


def operational_sources() -> list[pathlib.Path]:
    paths = []
    # `agents` carries prompt files dispatched to subagents, so it needs the same
    # fence hygiene as commands/skills — it was the origin of the worst shell-command
    # cases in TASK-144 and had no coverage at all.
    for directory in ("commands", "skills", "platforms", "agents"):
        root = ROOT / directory
        paths.extend(root.rglob("*.md"))
        paths.extend(root.rglob("*.mdc"))
    return sorted(set(paths))


def public_operational_sources() -> list[pathlib.Path]:
    paths = [REPO_ROOT / "README.md"]
    paths.extend(PUBLIC_DOCS_ROOT.rglob("*.md"))
    return sorted(path for path in paths if path.is_file())


def runnable_operational_sources() -> list[pathlib.Path]:
    return operational_sources()


COMMAND_LINE_RE = re.compile(
    r"""^(?:\$\s+)?(?:
        python(?:2|3)?|py(?:\s+-3)?|git|gh|glab|npm|npx|pnpm|yarn|
        pip(?:3)?|pytest|rm|mv|cp|mkdir|chmod|bash|sh|codex|claude|
        copilot|gemini|rg|grep|find|wc|ls|cat|head|tail|
        scripts/|\./|/[^ ]+/scripts/|<literal-[^>]+>/scripts/
    )(?:\s|$)""",
    re.VERBOSE,
)


def command_lines(language: str, block: str) -> list[str]:
    lines = [
        line.strip()
        for line in block.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if language.strip() in {"bash", "sh", "shell", "zsh"}:
        return lines
    if language.strip() not in {"", "text", "console"}:
        return []
    return [
        line
        for line in lines
        if COMMAND_LINE_RE.match(line) or "task_state.py " in line
    ]


class SandboxContractTests(unittest.TestCase):
    def test_core_operational_examples_are_statically_matchable(self):
        for relative in (
            "skills/using-git-worktrees/SKILL.md",
            "skills/requesting-code-review/SKILL.md",
            "skills/finishing-a-development-branch/SKILL.md",
            "commands/discuss.md",
        ):
            for block in shell_fences(read(relative)):
                commands = [
                    line.strip()
                    for line in block.splitlines()
                    if line.strip() and not line.lstrip().startswith("#")
                ]
                self.assertEqual(
                    len(commands),
                    1,
                    f"{relative} shell fences must contain one bare command: {block!r}",
                )
                self.assertNotRegex(block, r"\$\(|`")
                self.assertNotRegex(block, r"&&|\|\||(?<!\|)\|(?!\|)")
                self.assertNotRegex(block, r"(?:^|\s)\d?>\S*")
                self.assertNotRegex(block, r"(?m)^[A-Za-z_][A-Za-z0-9_]*=")
                self.assertNotIn("\\\n", block)

    def test_all_operational_state_invocations_are_single_literal_templates(self):
        violations = []
        for path in operational_sources():
            for language, block in all_fences(path.read_text(encoding="utf-8")):
                if "axon-state.cmd" not in block:
                    continue
                commands = [
                    line.strip()
                    for line in block.splitlines()
                    if line.strip() and not line.lstrip().startswith("#")
                ]
                reason = None
                if language.strip() != "text":
                    reason = f"language={language!r}"
                elif len(commands) != 1:
                    reason = f"command-lines={len(commands)}"
                elif "<literal-axon-root>/scripts/axon-state.cmd" not in commands[0]:
                    reason = "missing stable literal-root placeholder"
                elif re.search(r"\$\{|\$[A-Za-z_(]|`", block):
                    reason = "shell variable or substitution"
                elif "\\\n" in block:
                    reason = "line continuation"
                elif re.search(r"&&|\|\||(?<!\|)\|(?!\|)", block):
                    reason = "chain or pipe"
                elif re.search(r"(?:^|\s)\d?>{1,2}(?:\S|\s)", block):
                    reason = "redirect"
                if reason:
                    violations.append(
                        f"{path.relative_to(ROOT)}: {reason}: {block!r}"
                    )
        self.assertEqual(violations, [], "\n".join(violations))

    def test_runnable_operational_fences_are_one_bare_tool_call(self):
        violations = []
        for path in runnable_operational_sources():
            for block in shell_fences(path.read_text(encoding="utf-8")):
                commands = [
                    line.strip()
                    for line in block.splitlines()
                    if line.strip() and not line.lstrip().startswith("#")
                ]
                reason = None
                if len(commands) != 1:
                    reason = f"command-lines={len(commands)}"
                elif re.search(r"\$\{|\$[A-Za-z_(]|`", block):
                    reason = "shell variable or substitution"
                elif re.search(
                    r"(?m)^[ \t]*(?:export[ \t]+)?[A-Za-z_][A-Za-z0-9_]*=",
                    block,
                ):
                    reason = "shell variable assignment"
                elif "\\\n" in block:
                    reason = "line continuation"
                elif re.search(r"&&|\|\||;|(?<!\|)\|(?!\|)", block):
                    reason = "chain or pipe"
                elif re.search(r"(?:^|\s)\d?>{1,2}(?:\S|\s)", block):
                    reason = "output redirect"
                elif re.search(r"(?:^|\s)<[^>]+>", block):
                    reason = "placeholder/input redirect"
                if reason:
                    violations.append(
                        f"{path.relative_to(ROOT)}: {reason}: {block!r}"
                    )
        self.assertEqual(violations, [], "\n".join(violations))

    def test_normative_fences_cannot_evade_literal_single_call_contract(self):
        violations = []
        sources = operational_sources() + public_operational_sources()
        for path in sorted(set(sources)):
            body = path.read_text(encoding="utf-8")
            for language, block in all_fences(body):
                commands = command_lines(language, block)
                if not commands:
                    continue
                display = path.relative_to(REPO_ROOT)
                reason = None
                if len(commands) != 1:
                    reason = f"command-lines={len(commands)}"
                else:
                    command = commands[0]
                    without_placeholders = re.sub(r"<[^>\n]+>", "", command)
                    if "task_state.py " in command:
                        reason = "bare task_state.py invocation"
                    elif re.search(r"\$\{|\$[A-Za-z_(]|`", command):
                        reason = "shell variable or substitution"
                    elif command.endswith("\\"):
                        reason = "line continuation"
                    elif re.search(
                        r"&&|\|\||;|(?<![&])&(?![&])|(?<!\|)\|(?!\|)",
                        command,
                    ):
                        reason = "chain, background, or pipe"
                    elif re.search(r"(?:^|\s)\d?>{1,2}(?:\S|\s)", without_placeholders):
                        reason = "output redirect"
                    elif re.search(r"(?:^|\s)<(?:\S|\s)", without_placeholders):
                        reason = "input redirect"
                if reason:
                    violations.append(
                        f"{display}: {reason}: language={language!r} block={block!r}"
                    )
        self.assertEqual(violations, [], "\n".join(violations))

    def test_normative_inline_state_invocations_use_canonical_shim(self):
        violations = []
        for path in operational_sources() + public_operational_sources():
            body = path.read_text(encoding="utf-8")
            for span in re.findall(r"`([^`\n]+)`", body):
                if "task_state.py " not in span:
                    continue
                violations.append(
                    f"{path.relative_to(REPO_ROOT)}: {span}"
                )
        self.assertEqual(violations, [], "\n".join(violations))

    def test_installed_bundle_docs_do_not_promise_runnable_self_tests(self):
        paths = [
            ROOT / "platforms" / "copilot" / "sandbox-behavior.md",
            REPO_ROOT / "README.md",
            PUBLIC_DOCS_ROOT / "vi" / "10-platform-support.md",
            PUBLIC_DOCS_ROOT / "vi" / "11-evidence-and-default-branch.md",
        ]
        for path in paths:
            body = path.read_text(encoding="utf-8")
            self.assertNotRegex(
                body,
                r"(?is)(?:stable|ổn định).{0,160}(?:run_tests\.py|test runner)"
                r"|(?:run_tests\.py|test runner).{0,160}(?:stable|ổn định)",
                str(path.relative_to(REPO_ROOT)),
            )
        public = (PUBLIC_DOCS_ROOT / "vi" / "10-platform-support.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("source checkout", public)
        self.assertIn("python3 plugins/axon/scripts/run_tests.py", public)

    def test_claude_guidance_documents_fail_closed_hook_boundaries(self):
        body = read("platforms/claude-code/sandbox-behavior.md")
        for required in (
            "effect-capable",
            "doctor --network",
            "RIPGREP_CONFIG_PATH",
            "background",
            "input redirection",
            "unquoted glob",
            "Git config",
        ):
            self.assertIn(required, body)

    def test_claude_guidance_keeps_global_profile_writes_host_gated(self):
        body = read("platforms/claude-code/sandbox-behavior.md")
        for required in ("profile set", "profile write", "global audit identity"):
            self.assertIn(required, body)

    def test_public_docs_name_all_six_hosts(self):
        paths = [
            REPO_ROOT / "README.md",
            PUBLIC_DOCS_ROOT / "vi" / "README.md",
            PUBLIC_DOCS_ROOT / "vi" / "01-overview.md",
            ROOT / "skills" / "interaction-contract" / "SKILL.md",
        ]
        stale = (
            "four assistants",
            "all four hosts",
            "bốn nền tảng",
            "Claude Code, Codex, Antigravity, Cursor",
            "Claude Code, OpenAI Codex, Google Antigravity, and Cursor",
        )
        for path in paths:
            body = path.read_text(encoding="utf-8")
            for phrase in stale:
                self.assertNotIn(phrase, body, str(path.relative_to(REPO_ROOT)))
            for host in (
                "Claude",
                "Codex",
                "Copilot",
                "Antigravity",
                "Cursor",
                "Gemini",
            ):
                self.assertIn(host, body, str(path.relative_to(REPO_ROOT)))

    def test_worktree_skill_uses_separate_literal_calls(self):
        body = read("skills/using-git-worktrees/SKILL.md")
        required = (
            "<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch get",
            "git remote get-url origin",
            "git fetch --quiet origin <literal-confirmed-default-branch>",
            "git rev-parse --verify --quiet "
            "refs/remotes/origin/<literal-confirmed-default-branch>^{commit}",
            "git worktree add <literal-task-worktree-path> -b <literal-task-branch> "
            "<literal-base-sha>",
        )
        for command in required:
            self.assertIn(command, body)
        for unsafe in ("trust `git`", "trust `python`", "trust `gh`", "trust `glab`"):
            self.assertNotIn(unsafe, body)

    def test_worktree_remote_and_local_base_paths_are_mutually_exclusive(self):
        body = read("skills/using-git-worktrees/SKILL.md")
        lower = body.lower()
        self.assertIn("These branches are mutually exclusive", body)
        self.assertIn("do not run the local-ref probe", lower)
        self.assertIn("do not fetch or probe the remote ref", lower)
        self.assertNotIn("best-effort local-ref fast-forward", body)

    def test_task_state_names_six_hosts_and_narrow_prefixes(self):
        body = read("skills/task-state/SKILL.md")
        self.assertIn("all six supported hosts", body)
        self.assertIn("AXON confirmation", body)
        self.assertIn("platform approval", body)
        self.assertIn("narrow reusable prefix", body)
        self.assertIn("stable common-bundle", body)
        self.assertNotIn("all four hosts", body)

    def test_saved_state_approval_guidance_requires_verb_scoped_prefixes(self):
        guidance = (
            "skills/task-state/SKILL.md",
            "platforms/claude-code/sandbox-behavior.md",
            "platforms/codex/sandbox-behavior.md",
            "platforms/copilot/sandbox-behavior.md",
            "platforms/cursor/sandbox-behavior.md",
            "platforms/cursor/rule.mdc",
            "platforms/antigravity/GEMINI.md",
            "platforms/gemini/GEMINI.md",
        )
        broad_prefix_warning = (
            "Never persist a saved prefix that ends at "
            "`axon-state.cmd --repo .`"
        )
        for relative in guidance:
            body = read(relative)
            self.assertIn(broad_prefix_warning, body, relative)
            self.assertIn("verb-scoped", body, relative)

    def test_codex_guidance_rejects_bare_trust_and_documents_stable_path(self):
        body = read("platforms/codex/sandbox-behavior.md")
        self.assertIn("~/.axon/codex/axon/scripts/axon-state.cmd", body)
        self.assertIn("versioned plugin-cache", body)
        self.assertIn("git fetch", body)
        self.assertIn("git worktree add", body)
        self.assertIn("python3 plugins/axon/scripts/run_tests.py", body)
        self.assertIn("source checkout", body)
        self.assertNotIn(
            "/Users/alice/.axon/codex/axon/scripts/run_tests.py",
            body,
        )
        for bare in ("| `git` |", "| `gh` |", "| `glab` |"):
            self.assertNotIn(bare, body)
        self.assertIn("Never trust a bare", body)

    def test_state_shim_exit_126_has_a_fallback(self):
        # TASK-315: a sandbox-denied state shim has a written way out on every host.
        body = read("skills/task-state/references/sandbox-errors.md")
        start = body.index("- **`axon-state.cmd` blocked")
        end = body.index("\n\n", start)
        bullet = " ".join(body[start:end].split())
        for needle in ("126", "Do not request broader permissions first",
                       "stable bundle path", "~/.axon/<host>/axon/scripts/axon-state.cmd",
                       "bash <literal-shim>", "On Cursor skip rung 1",
                       "report the exact error and stop"):
            self.assertIn(needle, bullet)
        # The ladder order is the rule: stable bundle first, bash wrap second.
        self.assertLess(bullet.index("stable bundle path"),
                        bullet.index("bash <literal-shim>"))
        codex = " ".join(read("platforms/codex/sandbox-behavior.md").split())
        self.assertIn("sandbox exec block, not a file-mode problem", codex)
        self.assertIn("SessionStart hook", codex)
        doc = " ".join((REPO_ROOT / "docs/vi/10-platform-support.md")
                       .read_text(encoding="utf-8").split())
        self.assertIn("TASK-315", doc)
        self.assertIn("Gặp exit 126 ở state shim", doc)
        self.assertIn("không xin quyền rộng hơn trước", doc)

    def test_public_platform_doc_covers_all_six_hosts(self):
        body = (REPO_ROOT / "docs/vi/10-platform-support.md").read_text(encoding="utf-8")
        for host in (
            "Claude Code",
            "OpenAI Codex",
            "GitHub Copilot",
            "Google Antigravity",
            "Cursor",
            "Gemini CLI",
        ):
            self.assertIn(host, body)
        self.assertIn("sáu nền tảng", body)


if __name__ == "__main__":
    unittest.main()
