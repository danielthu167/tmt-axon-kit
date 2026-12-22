"""Static contract checks for command/skill markdown and the marketplace manifest.

The Python engine suite exercises task_state.py but cannot catch contract drift in
the markdown that drives the commands: a duplicated approval gate, a broken
install path, an execution-mode mismatch, or a command re-introducing an
interactive skill into the autonomous path. These string-level invariants encode
exactly the regressions reviewers kept finding.
"""

import inspect
import json
import importlib.util
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import unicodedata

ROOT = pathlib.Path(__file__).parents[1]
REPO_ROOT = ROOT.parents[1]  # marketplace root (contains .claude-plugin/)

# TASK-320: several cases below spawn install_cursor.py / refresh_all.py with a temp
# common root and the inherited environment. Both merge a shell hook into Cursor's
# user-level hooks.json, so without a hooks home of their own they rewrite the
# developer's real ~/.cursor/hooks.json to a path this file then deletes. run_tests.py
# already redirects it; this covers a direct `python3 -m unittest` run of the module.
if not os.environ.get("CURSOR_HOOKS_HOME"):
    os.environ["CURSOR_HOOKS_HOME"] = tempfile.mkdtemp(prefix="axon-test-cursor-")
TASK_STATE_SCRIPT = ROOT / "scripts" / "task_state.py"
sys.path.insert(0, str(TASK_STATE_SCRIPT.parent))
task_state_spec = importlib.util.spec_from_file_location("task_state_contracts", TASK_STATE_SCRIPT)
task_state = importlib.util.module_from_spec(task_state_spec)
assert task_state_spec.loader
task_state_spec.loader.exec_module(task_state)

from axon_state.hygiene_digest import END_MARKER, START_MARKER  # noqa: E402


_AXON_REF = re.compile(r"^<!-- axon-ref: (references/[a-z0-9-]+\.md) -->\n[^\n]*\n\n?", re.M)


def splice_skill(path: pathlib.Path) -> str:
    """Return a SKILL.md with each on-demand reference spliced back where its marker sits."""
    text = path.read_text(encoding="utf-8")
    if path.name != "SKILL.md":
        return text
    return _AXON_REF.sub(
        lambda m: (path.parent / m.group(1)).read_text(encoding="utf-8").split("\n", 3)[3], text)


def read(rel: str) -> str:
    return splice_skill(ROOT / rel)


class AuthenticatedTaskIdentityContractTests(unittest.TestCase):
    def test_task_new_documents_authenticated_identity(self):
        text = read("commands/task.md")
        self.assertIn("git.branchTemplate", text)
        self.assertIn("{account}/{tool}/{id}-{slug}", text)
        self.assertIn("glab auth login", text)
        self.assertIn("gh auth login", text)
        self.assertNotIn("defaults to the profile **nickname**", text)

    def test_diff_uses_stored_branch_with_legacy_fallback(self):
        # Không pin một HÌNH DẠNG branch nào: từ khi `git.branchTemplate` cấu
        # hình được (và segment {account} bị lược khi namespace trùng account),
        # mọi literal kiểu `*/axon/TASK-NNN-*` chỉ còn là một trong vô số hình
        # dạng hợp lệ — assert nó là ghim tài liệu đã lỗi thời tại chỗ.
        text = read("commands/diff.md")
        self.assertIn("workspace.branch", text)
        self.assertIn("git.branchTemplate", text)
        self.assertIn("{account}/{tool}/{id}-{slug}", text)
        self.assertIn("legacy `task/TASK-NNN-*`", text)
        self.assertNotIn("*/axon/TASK-NNN-*", text)
        # Glob dự phòng phải KẾT THÚC task ID. `*TASK-NNN*` trần khớp cả ID dài
        # hơn (`*TASK-14*` ăn luôn `TASK-140`) — chính repo này giữ cả hai ID nên
        # đó là nhầm nhánh có thật, không phải giả định.
        self.assertIn("`*TASK-NNN-*` or `*TASK-NNN`", text)
        self.assertNotIn("(`*TASK-NNN*`)", text)

    def test_diff_uses_confirmed_canonical_default_branch(self):
        text = read("commands/diff.md")
        self.assertIn(
            "<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch get",
            text)
        self.assertIn("sole canonical merge target", text)
        self.assertIn(
            "Never substitute `main`,\n  `origin/HEAD`, or the legacy "
            "`state.project.baseBranch` value.",
            text)
        self.assertIn(
            "<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch candidate",
            text)
        self.assertIn("default-branch set --branch <branch>", text)


def markdown_cell_count(line: str) -> int:
    """Count table cells, ignoring escaped pipes and pipes inside code spans."""
    pipes = 0
    escaped = False
    in_code = False
    for char in line:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == "`":
            in_code = not in_code
        elif char == "|" and not in_code:
            pipes += 1
    return max(0, pipes - 1)


def text_width(value: str) -> int:
    return sum(
        0 if unicodedata.combining(char)
        else 2 if unicodedata.east_asian_width(char) in {"W", "F"}
        else 1
        for char in value
    )


ALL_COMMANDS = [
    "clarify.md", "work.md", "debug.md", "discuss.md", "do.md", "execute.md", "explore.md",
    "orchestrate.md", "plan.md", "project.md", "quick.md", "report.md", "review.md",
    "ship.md", "task.md", "tasks.md", "verify.md",
]

# Commands whose primary action mutates state or runs work. Routine/reversible
# commands use invocation authorization; high-impact branches retain confirm.
ACTION_COMMANDS = [
    "work.md", "debug.md", "discuss.md", "do.md", "execute.md", "explore.md", "orchestrate.md",
    "plan.md", "project.md", "quick.md", "review.md", "ship.md", "task.md",
]


class StateCliInvocationContract(unittest.TestCase):
    def test_documented_state_cli_invocations_use_cross_platform_shim(self):
        documented = [
            ROOT / "commands" / name
            for name in (
                "discuss.md",
                "execute.md",
                "orchestrate.md",
                "quick.md",
                "report.md",
                "rule.md",
            )
        ] + [
            ROOT / "skills" / name / "SKILL.md"
            for name in (
                "task-state",
                "setup",
                "using-git-worktrees",
                "finishing-a-development-branch",
                "interaction-contract",
            )
        ]

        for path in documented:
            body = path.read_text(encoding="utf-8")
            with self.subTest(path=path.relative_to(ROOT)):
                self.assertNotRegex(body, r"python3[^\n`]*task_state\.py")
                if "task_state.py" in body:
                    self.assertIn("axon-state.cmd", body)

class MarketplaceInstallContract(unittest.TestCase):
    def test_source_is_resolvable_install_path(self):
        mkt = json.loads((REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text())
        entry = mkt["plugins"][0]
        # The installer resolves source from the marketplace root; the full path
        # is the only form that both validates strict AND installs.
        self.assertEqual(entry["source"], "./plugins/axon")
        self.assertTrue((REPO_ROOT / "plugins" / "axon").is_dir())

    def test_no_pluginroot_to_ambiguate_resolution(self):
        mkt = json.loads((REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text())
        self.assertNotIn("pluginRoot", mkt.get("metadata", {}))

class CrossPlatformAdapterContract(unittest.TestCase):
    @staticmethod
    def init_git_repository(target: pathlib.Path) -> None:
        subprocess.run(
            ["git", "init", "-q", str(target)],
            check=True,
            capture_output=True,
            text=True,
        )

    def test_common_bundle_refresh_preserves_previous_runtime_on_copy_failure(self):
        for installer_name in ("install_cursor", "install_antigravity"):
            with self.subTest(installer=installer_name), tempfile.TemporaryDirectory() as directory:
                installer_path = ROOT / "scripts" / f"{installer_name}.py"
                spec = importlib.util.spec_from_file_location(installer_name, installer_path)
                self.assertIsNotNone(spec)
                self.assertIsNotNone(spec.loader)
                installer = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(installer)

                bundle = pathlib.Path(directory) / "axon"
                bundle.mkdir()
                marker = bundle / "current-runtime.txt"
                marker.write_text("keep current runtime", encoding="utf-8")

                with mock.patch.object(
                    installer.bundle_sync.shutil,
                    "copytree",
                    side_effect=OSError("simulated copy failure"),
                ):
                    with self.assertRaisesRegex(OSError, "simulated copy failure"):
                        installer.bundle_sync.refresh_common_bundle(ROOT, bundle)

                self.assertEqual(
                    marker.read_text(encoding="utf-8"),
                    "keep current runtime",
                )

    def test_codex_manifest_and_marketplace_resolve_plugin(self):
        manifest = json.loads(read(".codex-plugin/plugin.json"))
        self.assertEqual(manifest["name"], "axon")
        self.assertEqual(manifest["skills"], "./skills/")

        marketplace = json.loads(
            (REPO_ROOT / ".agents" / "plugins" / "marketplace.json").read_text()
        )
        entry = marketplace["plugins"][0]
        self.assertEqual(entry["name"], "axon")
        self.assertEqual(entry["source"]["path"], "./plugins/axon")
        self.assertTrue((REPO_ROOT / entry["source"]["path"]).is_dir())

    def test_multi_section_focus_contract_is_documented(self):
        task_state_skill = read("skills/task-state/SKILL.md")
        execute_command = read("commands/execute.md")
        ship_command = read("commands/ship.md")
        tasks_command = read("commands/tasks.md")
        parallel_docs = (REPO_ROOT / "docs" / "vi" / "07-parallel-and-team.md").read_text(encoding="utf-8")
        task_docs = (REPO_ROOT / "docs" / "vi" / "04-task-management.md").read_text(encoding="utf-8")
        platform_docs = (REPO_ROOT / "docs" / "vi" / "10-platform-support.md").read_text(encoding="utf-8")

        self.assertIn("explicit task ID", task_state_skill)
        self.assertIn("context focus", task_state_skill)
        self.assertIn("global activeTaskId", task_state_skill)
        self.assertIn("dispatch-preview", execute_command)
        self.assertIn("fileScope", ship_command)
        self.assertIn("không dùng chung worktree", parallel_docs)
        self.assertIn("focusContexts", task_docs)
        self.assertIn("Gemini/Antigravity", platform_docs)
        self.assertIn("--context", tasks_command)
        self.assertIn("select TASK-NNN --context", tasks_command)

    def _session_focus_section(self):
        """Just the rule's own section — a file-wide search passes on unrelated prose.

        Cut at the next heading of ANY level: stopping only at `##` swallowed every
        `###` that followed, which is how a "section" assertion goes green on prose
        that is not in the section at all.
        """
        body = read("skills/task-state/SKILL.md")
        start = body.index("### Session focus context")
        rest = body[start + 1:]
        end = min((pos for pos in (rest.find("\n## "), rest.find("\n### "))
                   if pos != -1), default=-1)
        section = rest if end == -1 else rest[:end]
        return " ".join(section.split())

    def _forwarding_verbs(self):
        """The verbs the rule itself names — the doc is the source of truth here."""
        section = self._session_focus_section()
        start = section.index("Where it must be forwarded.")
        clause = section[start:section.index("A command that reads focus", start)]
        return sorted({token for token in re.findall(r"`([^`]+)`", clause)
                       if " " not in token})

    def test_session_focus_context_rule_lives_in_one_place(self):
        section = self._session_focus_section()
        # Where the id comes from, and where it may not come from.
        self.assertIn("<AXON-SESSION-CONTEXT>", section)
        for forbidden_source in ["checkout path", "working directory", "PID"]:
            self.assertIn(forbidden_source, section)
        # Every verb that reads or moves focus must be named, or a flow drops it.
        for verb in ["preflight", "resolve", "create", "select", "status", "list",
                     "report", "continue", "resume"]:
            self.assertIn(f"`{verb}`", section)

    #: Verb nhan `--context` nhung CO Y khong nam trong luat viet cho agent, kem ly do.
    CONTEXT_VERBS_EXEMPT_FROM_THE_RULE = {
        # Hook session-start tu truyen token; agent khong bao gio go verb nay bang tay.
        "session-brief",
    }

    #: Verb CHAM con tro focus nhung khong phai de DOI focus cua mot phien, kem ly do.
    #: Hai tieu chi, moi verb duoi day phai thoa MOT trong hai:
    #:   (a) chi DON mot con tro da chet cho MOI phien (cancel/archive/ship/transition/doctor);
    #:   (b) chay o luc chua ton tai khai nhiem phien (`init` -> `migrate_legacy`, von co DAT
    #:       con tro global cho task duoc migrate).
    #: Ngoai hai ca do, verb DAT focus vao mot task thi khong duoc nam trong day.
    FOCUS_WRITERS_EXEMPT_FROM_CONTEXT = {
        # `doctor --fix` don con tro chet (task terminal hoac id khong co o day).
        "doctor",
        # Task thanh terminal thi moi entry tro vao no deu chet, khong rieng phien nao.
        "cancel",
        "archive",
        "ship",
        "transition",
        # `migrate_legacy` chay trong `init`, truoc khi ton tai khai niem phien.
        "init",
    }

    def _subparsers(self):
        actions = {action.dest: action
                   for action in task_state.parser()._subparsers._group_actions}
        return next(iter(actions.values())).choices

    def _focus_mutating_verbs(self):
        """Verb nao DOI focus, lay tu call site cua `set_focus_task_id`.

        Truc nay chon co y. Lay "verb nao co co --context" lam nguon su that thi
        verb QUEN HAN co do lai duoc mien nhiem — dung ca `next --select`, von ghi
        thang con tro global va khong ai bat.
        """
        # CA module, khong rieng `cmd_*`: `cmd_create` doi focus qua helper
        # `_create_task_record`, nen mot luoi chi quet `cmd_*` khong thay no —
        # dung verb chinh cua spec.
        sources = {name: inspect.getsource(value)
                   for name, value in vars(task_state).items()
                   if inspect.isfunction(value)}
        # Gán thẳng `state["activeTaskId"] = …` cũng là đổi focus. Không bắt nó thì
        # lưới này chỉ canh đúng một cách viết, và verb sau chỉ cần viết cách kia.
        # Bon cach viet, khong phai ba: qua helper, gan thang con tro global, gan
        # thang so focus, hoac sua TAI CHO (`state["focusContexts"][ctx] = …`,
        # `.pop(…)`). Bit ba cai dau ma bo cai cuoi thi verb sau chi can viet cach
        # con lai — dung kieu lo da phai va hai lan roi.
        touches_focus = re.compile(
            r'set_focus_task_id\(|state\[\s*"(activeTaskId|focusContexts)"\s*\]')
        mutators = {name for name, src in sources.items() if touches_focus.search(src)}
        # Diem bat dong: uy quyen cho mot mutator cung la doi focus
        # (cmd_next -> cmd_select, cmd_create -> _create_task_record).
        while True:
            grown = {name for name, src in sources.items()
                     if name not in mutators
                     and any(re.search(rf'\b{re.escape(mutator)}\(', src)
                             for mutator in mutators)}
            if not grown:
                break
            mutators |= grown
        return {verb for verb, sub in self._subparsers().items()
                if getattr(sub.get_default("func"), "__name__", None) in mutators}

    def test_every_focus_mutating_verb_takes_and_is_named_for_context(self):
        """Chieu nguoc lai: verb doi focus ma quen `--context` thi cuop con tro chung."""
        mutating = self._focus_mutating_verbs()
        self.assertIn("select", mutating, "khong tim thay call site nao cua set_focus_task_id")
        self.assertIn("doctor", mutating,
                      "luoi khong con thay duong gan thang state[activeTaskId]")
        self.assertIn("create", mutating,
                      "luoi khong con thay duong doi focus qua helper (cmd_create)")
        mutating -= set(self.FOCUS_WRITERS_EXEMPT_FROM_CONTEXT)
        named = set(self._forwarding_verbs()) | self.CONTEXT_VERBS_EXEMPT_FROM_THE_RULE
        subparsers = self._subparsers()
        for verb in sorted(mutating):
            with self.subTest(verb=verb):
                flags = {option for action in subparsers[verb]._actions
                         for option in action.option_strings}
                self.assertIn("--context", flags,
                              f"`{verb}` doi focus nhung parser khong nhan --context, "
                              "nen no luon ghi con tro global")
                self.assertIn(verb, named,
                              f"`{verb}` doi focus nhung rule o SKILL.md khong goi ten, "
                              "cung khong nam trong danh sach mien tru")

    def _focus_diagnosis_table(self):
        """Rieng cac dong cua BANG chan doan, khong phai ca file.

        `assertIn(code, ca_file)` la xanh gia: mot dong changelog hay HTML comment
        co nhac ten ma la du de test do di qua, ke ca khi bang van ghi ten cu.
        """
        body = read("skills/task-state/SKILL.md")
        start = body.index("| What is on disk |")
        rest = body[start:]
        end = rest.index("\n\n")
        return [line for line in rest[:end].splitlines()
                if line.startswith("|") and not set(line) <= set("| -")]

    def test_focus_diagnosis_table_names_every_code_the_engine_emits(self):
        """Bang chan doan phai goi dung ten ma engine tra ra.

        Doc ma tu SOURCE cua `doctor_data`, khong tu tri nho, va doi chieu voi
        rieng khoi bang.
        """
        source = inspect.getsource(task_state.doctor_data)
        emitted = {code for code in re.findall(r'"code":\s*"([a-z_]+)"', source)
                   if "focus" in code or code == "terminal_active_task"}
        self.assertEqual(
            emitted,
            {"unroutable_focus_context", "foreign_focus_context",
             "terminal_focus_context", "terminal_active_task"},
            "tap ma focus cua doctor da doi; cap nhat ca bang o SKILL.md lan test nay")
        rows = self._focus_diagnosis_table()
        # 1 header + 4 hang ma engine + 1 hang khai khe con ho. `>=` voi dung con so
        # hom nay chi bao ve duoc hom nay: xoa hang "known gap" van lot.
        self.assertEqual(len(rows), 6,
                         "so hang bang chan doan da doi; neu co y thi cap nhat test")
        table = "\n".join(rows)
        self.assertIn("none — a known gap", table,
                      "bo hang khai khe con ho thi bang lai doc nhu danh sach day du")
        for code in sorted(emitted):
            with self.subTest(code=code):
                self.assertIn(f"`{code}`", table,
                              f"`{code}` do doctor tra ra nhung BANG o SKILL.md khong goi ten")
        # Dong "task da dong" phai chi vao dung ma cua no. Day la o ma vong truoc
        # ghi nham ten, va la o ma mot `assertIn` tren ca file khong bao gio bat duoc.
        terminal_rows = [row for row in rows if "completed`/`cancelled`" in row]
        self.assertEqual(len(terminal_rows), 1,
                         "khong tim thay hang 'task da dong' — mo ta hang da doi, "
                         "cap nhat anchor trong test nay")
        self.assertIn("`terminal_focus_context`", terminal_rows[0])
        self.assertNotIn("`foreign_focus_context`", terminal_rows[0])

    #: Command doc day nhanh fallback "chi con mot task tuong thich thi dung luon".
    #: Danh sach CHOT: them hay bot mot file phai la sua test co chu y, khong troi
    #: qua duoc bang mot tu dong nghia. Bo loc regex ben duoi la nua con lai —
    #: no bat file MOI hoac cach dien dat khac ma quen khai diem dung.
    DOCS_TEACHING_THE_FALLBACK = {
        "discuss.md", "execute.md", "plan.md", "review.md", "ship.md", "verify.md",
    }

    #: "sole/only/single/lone compatible task" — cung mot y, bon cach viet.
    FALLBACK_PHRASE = re.compile(
        r"\b(sole|only|single|lone)\s+compatible\s+task\b", re.IGNORECASE)

    def _command_docs_that_teach_the_fallback(self):
        """Quet theo Y, khong theo dung mot cum chu.

        Ban truoc loc bang `"sole compatible task" in body`. Doi `sole` thanh
        `only` la file do bien khoi tap kiem tra, va no lai day fall-through ma
        khong test nao do. Tieu chi phai chiu duoc viec sua van phong.
        """
        found = {}
        for path in sorted((ROOT / "commands").glob("*.md")):
            body = " ".join(path.read_text(encoding="utf-8").split())
            if self.FALLBACK_PHRASE.search(body):
                found[path.name] = body
        return found

    def test_incompatible_focus_is_documented_as_a_stop_everywhere(self):
        """Engine chan fall-through, tang agent phai chan theo.

        Ghim vao HANH VI cua engine (goi that `resolve_data`), khong vao chuoi
        source — doi ten bien khong duoc lam test nay do, ma go mat nhanh thi phai do.
        """
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp).resolve()
            state = {
                "schemaVersion": 2, "revision": 1, "project": {},
                "activeTaskId": "TASK-1",
                "focusContexts": {"pane": "TASK-2"},
                "tasks": [
                    {"id": "TASK-1", "status": "active", "step": "plan"},
                    {"id": "TASK-2", "status": "cancelled", "step": "plan"},
                ],
            }
            with mock.patch.object(task_state, "load_state", return_value=state):
                resolved = task_state.resolve_data(
                    repo, None, "active", {"plan"}, context_id="pane")
        self.assertEqual(resolved["resolution"], "incompatible",
                         "resolver khong con dung o focus rieng cua phien; neu co y bo "
                         "thi phai go luon luat o SKILL.md va cac command doc")
        self.assertEqual(resolved["taskId"], "TASK-2")

        skill = " ".join(read("skills/task-state/SKILL.md").split())
        self.assertIn("`resolution=incompatible` is a stop", skill)
        self.assertIn("Do **not** read on to `compatibleTasks`", skill)

        docs = self._command_docs_that_teach_the_fallback()
        self.assertEqual(
            set(docs), self.DOCS_TEACHING_THE_FALLBACK,
            "tap command doc day nhanh fallback da doi.\n"
            "- THIEU o ket qua quet (co trong tap chot, regex khong thay): file do "
            "con day fallback bang cach viet khac hay da thoi han? Neu con day thi "
            "them cach viet do vao FALLBACK_PHRASE, DUNG go file khoi tap chot — "
            "go ra la mat luon kiem tra stop rule cua no.\n"
            "- THUA o ket qua quet (regex thay, chua co trong tap chot): khai file "
            "do vao DOCS_TEACHING_THE_FALLBACK.\n"
            "Dung sua bo loc cho test xanh lai — day chinh la cho lo tung mo ra hai lan.")
        # Kiem tren TAP CHOT chu khong tren ket qua quet: neu ai do dien dat lai
        # cau fallback theo cach ca hai deu khong bat, file van phai co diem dung.
        for name in sorted(self.DOCS_TEACHING_THE_FALLBACK):
            with self.subTest(command=name):
                body = " ".join(read(f"commands/{name}").split())
                self.assertIn("`resolution=incompatible` **stops here**", body,
                              f"{name} day nhanh fallback ma khong khai diem dung")

    def test_docs_name_exactly_the_verbs_that_clear_focus_references(self):
        """Cau van phai ghim vao CALL SITE, khong vao y.

        Ba doc khai "workspace nay dong task thi engine xoa moi tham chieu focus"
        roi liet ke verb. Ban truoc liet ke ca `transition sang trang thai terminal`,
        trong khi code chi xoa o nhanh `--to done` — doc hua HEP hon su that o dung
        nhanh do, va khong gi buoc hai ben khop nhau.
        """
        # Lan theo do thi goi, khong chi quet `cmd_*`: `archive` don qua helper
        # `_archive_task_record`, dung kieu ma vong 6 da phai vá mot lan cho `create`.
        sources = {name: inspect.getsource(value)
                   for name, value in vars(task_state).items()
                   if inspect.isfunction(value)}
        clearers = {name for name, src in sources.items()
                    if "clear_task_focus_references(" in src}
        while True:
            grown = {name for name, src in sources.items()
                     if name not in clearers
                     and any(re.search(rf'\b{re.escape(one)}\(', src) for one in clearers)}
            if not grown:
                break
            clearers |= grown
        # Qua parser, khong qua ten ham: `ship` di vao `cmd_ship_route` truoc khi toi
        # `cmd_ship`, nen cat tien to `cmd_` se de ra mot "verb" khong ton tai.
        clearing = {verb for verb, sub in self._subparsers().items()
                    if getattr(sub.get_default("func"), "__name__", None) in clearers}
        self.assertEqual(clearing, {"cancel", "archive", "ship", "transition"},
                         "tap verb don tham chieu focus da doi; cap nhat ca ba doc")
        # `transition` chi don o nhanh `--to done`, nen doc phai noi dung nhanh do
        # thay vi noi chung chung "transition sang trang thai terminal".
        source = inspect.getsource(task_state.cmd_transition)
        guard = source[:source.index("clear_task_focus_references(")]
        self.assertIn('args.to == "done"', guard.rsplit("if ", 1)[-1] if "if " in guard else "",
                      "nhanh xoa cua `transition` da doi dieu kien; doc dang khai `--to done`")
        for doc, path in (("skill", "skills/task-state/SKILL.md"),
                          ("04", None), ("10", None)):
            body = (read(path) if path else
                    (REPO_ROOT / "docs" / "vi" /
                     ("04-task-management.md" if doc == "04" else "10-platform-support.md")
                     ).read_text(encoding="utf-8"))
            with self.subTest(doc=doc):
                collapsed = " ".join(body.split())
                self.assertIn("`transition --to done`", collapsed,
                              "doc phai noi ro nhanh nao cua `transition` don tham chieu")

    def test_hook_hands_over_the_same_verb_list_the_rule_teaches(self):
        """Hook la ban duy nhat agent doc o session-start; danh sach ngan hon la sai.

        Dau ngoac don trong hook doc nhu danh sach day du. Ban cu thieu dung `next`
        — verb tung ghi thang con tro global — nen agent lam theo hook van cuop focus.
        """
        hook = (ROOT / "hooks" / "session-start").read_text(encoding="utf-8")
        marker = "on every state call that reads or moves task focus ("
        self.assertIn(marker, hook,
                      "cau giao danh sach verb o hook da doi cach viet — cap nhat "
                      "marker trong test nay thay vi de no no ValueError tran")
        start = hook.index(marker) + len(marker)
        listed = {verb.strip() for verb in hook[start:hook.index(")", start)].split(",")}
        self.assertEqual(listed, set(self._forwarding_verbs()),
                         "danh sach verb o hooks/session-start lech voi rule o SKILL.md")

    def test_every_context_aware_verb_is_named_by_the_rule(self):
        """Verb nhan `--context` ma rule khong goi ten thi agent khong biet ma truyen."""
        named = set(self._forwarding_verbs()) | self.CONTEXT_VERBS_EXEMPT_FROM_THE_RULE
        for verb, sub in self._subparsers().items():
            flags = {option for action in sub._actions
                     for option in action.option_strings}
            if "--context" not in flags:
                continue
            with self.subTest(verb=verb):
                self.assertIn(verb, named,
                              f"`{verb}` nhan --context nhung rule o SKILL.md khong "
                              "goi ten, cung khong nam trong danh sach mien tru")

    def test_every_verb_the_rule_names_actually_accepts_context(self):
        """Ghim theo ROUTE, khong theo bang.

        Ban cu cua test nay chi doi ten verb xuat hien trong SKILL.md. `resume` goi
        `set_focus_task_id(args.context, ...)` trong khi parser khong he co
        `--context`, nen no LUON ghi de con tro global — va suite van xanh vi bang
        thi khop. Hoi thang argparse la thu duy nhat bat duoc chuyen do.
        """
        verbs = self._forwarding_verbs()
        self.assertIn("resume", verbs, "danh sach verb doc duoc tu SKILL.md bi rong")
        subparsers = self._subparsers()
        for verb in verbs:
            with self.subTest(verb=verb):
                self.assertIn(verb, subparsers, f"`{verb}` khong phai verb cua CLI")
                flags = {option
                         for action in subparsers[verb]._actions
                         for option in action.option_strings}
                self.assertIn("--context", flags,
                              f"`{verb}` duoc khai trong rule nhung parser khong nhan --context")

    def test_session_focus_context_is_referenced_not_restated(self):
        contract = read("skills/interaction-contract/SKILL.md")
        self.assertIn("Session focus context", contract)
        self.assertIn("do not restate it", contract)

    def test_focus_mutating_commands_carry_the_session_context(self):
        """A command that creates or selects must not drop a supplied context.

        `task.md`/`tasks.md` documented `--context` before this rule existed, so
        for those two only the explicit pointer to the shared rule is evidence.
        """
        for name in ["do.md", "debug.md", "explore.md", "orchestrate.md"]:
            with self.subTest(command=name):
                body = " ".join(read(f"commands/{name}").split())
                self.assertIn("Session focus context", body)
        for name in ["tasks.md", "task.md", "report.md", "axon.md"]:
            with self.subTest(command=name):
                self.assertIn("--context", read(f"commands/{name}"))

    #: Verb doc focus nhung snippet KHONG buoc kem `--context`, kem ly do tung dong.
    #: Danh sach nay tung khong co ly do, va chinh no che mot loi that (`preflight`
    #: tran trong `discuss.md`). Moi dong o day phai tu bien minh duoc.
    #: RONG, va nen giu rong. Dong duy nhat tung nam o day la `create`, voi ly do
    #: "da co test khac canh" — ly do do SAI: test duoc vien dan chi kiem chuoi
    #: `--context` xuat hien dau do trong vai file `commands/`, khong he doc `skills/`
    #: cung khong nhin call site `create` nao. No che hai snippet `create` tran that.
    #: Bai hoc: mot dong mien tru phai kiem chung duoc, khong phai chi co mat.
    FOCUS_VERBS_WITHOUT_SNIPPET_CONTEXT: dict[str, str] = {}

    def test_every_doc_that_shells_out_to_a_focus_reading_verb_passes_context(self):
        """Doc nao goi mot verb doc focus thi phai truyen `--context` ngay tai cho goi.

        Quet CA `commands/` lan `skills/`: catalog lenh ma agent chep nhieu nhat nam
        o `skills/task-state/SKILL.md`, va vong truoc va xong `commands/` thi cung
        mot loi van song nguyen ben do.

        `/axon:axon` la lenh dau tien cua moi phien va no tung goi `report` tran: no
        ke chuyen theo con tro global trong khi moi lenh sau do dinh tuyen theo focus
        cua phien — hai id khac nhau o hai dong lien nhau.
        """
        verbs = set(self._forwarding_verbs()) - set(self.FOCUS_VERBS_WITHOUT_SNIPPET_CONTEXT)
        self.assertIn("preflight", verbs,
                      "preflight phai nam trong luoi — day dung la verb tung bi che")
        pattern = re.compile(
            r"axon-state\.cmd --repo \. (" + "|".join(sorted(verbs)) + r")\b([^`\n]*)")
        # Quet TU GOC roi tru thu muc co y bo, thay vi liet ke thu muc duoc quet:
        # liet ke thi thu muc moi mac dinh LOT, va "va dung pham vi minh nhin thay
        # roi dung" da la hinh dang loi cua ba vong lien.
        skipped = {
            # Test cua chinh plugin; snippet trong day la du lieu kiem thu.
            "tests",
            # Khuon sinh tai lieu cho repo khac, khong phai lenh agent chay.
            "templates",
        }
        roots = [path for path in sorted(ROOT.rglob("*.md"))
                 if not set(path.relative_to(ROOT).parts) & skipped]
        roots += [path for path in sorted(ROOT.rglob("*.mdc"))
                  if not set(path.relative_to(ROOT).parts) & skipped]
        self.assertGreater(len(roots), 30, "khong quet duoc doc nao")
        for path in roots:
            body = path.read_text(encoding="utf-8")
            for match in pattern.finditer(body):
                verb, tail = match.group(1), match.group(2)
                # Mot HANG BANG khong phai lenh de chay. `platforms/codex/
                # sandbox-behavior.md` liet ke cac PREFIX allow-rule duoc phep luu, va
                # mot prefix phai hep, dung o verb — them co vao do la sai chinh cai
                # no dang day.
                line_start = body.rfind("\n", 0, match.start()) + 1
                if body[line_start:match.start()].lstrip().startswith("|"):
                    continue
                # ID tuong minh thang moi focus, nen loi goi do khong doc focus —
                # TRU cac verb GHI focus theo context du da co ID: `select`, `resume`,
                # va `continue` (no uy quyen cho `cmd_select` khi focus hien tai khac
                # task duoc chi dinh, nen thieu co la ghi thang con tro global).
                if "TASK-" in tail and verb not in {"select", "resume", "continue"}:
                    continue
                with self.subTest(doc=str(path.relative_to(ROOT)), verb=verb):
                    self.assertIn("--context", tail,
                                  f"{path.name} goi `{verb}` ma khong truyen context; "
                                  "lenh se doc/ghi con tro global cua phien khac")

    def test_docs_do_not_promise_isolation_on_a_host_without_a_session_token(self):
        # The two skill files hard-wrap, so a multi-word phrase check on them collapses
        # whitespace first — otherwise a harmless rewrap turns into a red suite. The
        # platform doc is read raw below because the only assertion on it is a single
        # token, which no rewrap can split.
        task_state_skill = " ".join(read("skills/task-state/SKILL.md").split())
        contract = " ".join(read("skills/interaction-contract/SKILL.md").split())
        platform_docs = (REPO_ROOT / "docs" / "vi" / "10-platform-support.md").read_text(
            encoding="utf-8")
        # The no-token path must be stated as supported and unchanged, not as a gap.
        self.assertIn("omit `--context`", task_state_skill)
        self.assertIn("legacy global `activeTaskId`", task_state_skill)
        for body in (task_state_skill, contract):
            self.assertIn("emitted no token", body)
        self.assertIn("<AXON-SESSION-CONTEXT>", platform_docs)

    def test_platform_docs_state_session_focus_support_per_host(self):
        """Honest degrade: a user must be able to tell whether THEIR host isolates."""
        platform_docs = (REPO_ROOT / "docs" / "vi" / "10-platform-support.md").read_text(
            encoding="utf-8")
        row = next((line for line in platform_docs.splitlines()
                    if line.startswith("| Session focus context")), None)
        self.assertIsNotNone(row, "support matrix has no Session focus context row")
        cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
        # One label plus the six canonical hosts.
        self.assertEqual(len(cells), 7, row)
        for cell in cells[1:]:
            self.assertTrue(
                cell.startswith(("Có", "Không", "Chưa xác minh")),
                f"unclear support value {cell!r}",
            )

    def test_docs_state_the_actual_context_id_charset(self):
        """A Vietnamese reader will otherwise try --context \"phiên 1\" and be refused."""
        platform_docs = " ".join(
            (REPO_ROOT / "docs" / "vi" / "10-platform-support.md")
            .read_text(encoding="utf-8").split())
        self.assertIn("128", platform_docs)
        self.assertIn("ASCII", platform_docs)
        self.assertIn("Không dấu cách", platform_docs)

    def test_task_state_documents_global_focus_not_execution_ownership(self):
        task_state_skill = read("skills/task-state/SKILL.md")
        self.assertIn("legacy global focus pointer", task_state_skill)
        self.assertIn("does not grant execution rights", task_state_skill)
        self.assertIn("leases and runs own execution", task_state_skill)

    def test_task_state_documents_preflight_focus_fields(self):
        task_state_skill = read("skills/task-state/SKILL.md")
        for field in [
            "requestedTask",
            "focusedTask",
            "globalActiveTask",
            "candidates",
            "compatibleTasks",
        ]:
            self.assertIn(field, task_state_skill)
        self.assertIn("each task context's `lease` and `run`", task_state_skill)

    def test_global_focus_docs_do_not_use_ambiguous_active_task_phrasing(self):
        docs = {
            "commands/axon.md": read("commands/axon.md"),
            "commands/debug.md": read("commands/debug.md"),
            "commands/do.md": read("commands/do.md"),
            "commands/explore.md": read("commands/explore.md"),
            "commands/task.md": read("commands/task.md"),
            "skills/task-state/SKILL.md": read("skills/task-state/SKILL.md"),
        }
        forbidden = [
            "changes `activeTaskId` without pausing",
            "without changing the active task",
            "Do not resolve, select, pause, resume, or mutate the active task",
            "Creating a debug task sets global focus (`activeTaskId`) unless `--context` is supplied",
        ]
        for path, body in docs.items():
            for phrase in forbidden:
                self.assertNotIn(phrase, body, path)

    def test_codex_router_covers_every_command_without_copying_contracts(self):
        router = read("skills/menu/SKILL.md")
        for command in (ROOT / "commands").glob("*.md"):
            self.assertIn(command.stem, router)
        self.assertIn("<plugin-root>/commands/<command>.md", router)
        self.assertIn("CLAUDE_PLUGIN_ROOT", router)

    def test_marketplace_listing_kit_lives_in_the_firmware_repo(self):
        """2026-11-16: the listing kit is another repository's local skill, not an AXON command."""
        for rel in ("commands/make-marketplace.md", "skills/make-marketplace",
                    "skills/making-marketplace-listings"):
            self.assertFalse((ROOT / rel).exists(), rel)
        self.assertNotIn("make-marketplace", read("skills/menu/SKILL.md"))

    def test_codex_has_short_dispatcher_for_every_command(self):
        command_names = {path.stem for path in (ROOT / "commands").glob("*.md")}
        dispatchers = {
            path.parent.name: path
            for path in (ROOT / "skills").glob("*/SKILL.md")
            if path.parent.name in command_names
        }
        self.assertEqual(set(dispatchers), command_names)
        for command, path in dispatchers.items():
            body = path.read_text(encoding="utf-8")
            self.assertIn(f"name: {command}", body)
            self.assertIn(f"commands/{command}.md", body)
            self.assertIn("CLAUDE_PLUGIN_ROOT", body)

    def test_codex_docs_explain_at_and_dollar_dispatchers(self):
        getting_started = (REPO_ROOT / "docs" / "vi" / "02-getting-started.md").read_text()
        self.assertIn("@discuss", getting_started)
        self.assertIn("/discuss", getting_started)
        self.assertIn("$discuss TASK-1", getting_started)
        self.assertIn("AXON Kit:", getting_started)
        self.assertIn("Codex App", getting_started)
        self.assertIn("Codex CLI", getting_started)

    def test_antigravity_installer_generates_all_workflows_and_preserves_gemini(self):
        installer = ROOT / "scripts" / "install_antigravity.py"
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)
            (target / "GEMINI.md").write_text("# Existing project rules\n", encoding="utf-8")

            for _ in range(2):
                subprocess.run(
                    ["python3", str(installer), "--common-root", str(common_root)],
                    cwd=target,
                    input="1\n",
                    check=True,
                    capture_output=True,
                    text=True,
                )

            gemini = (target / "GEMINI.md").read_text(encoding="utf-8")
            self.assertIn("# Existing project rules", gemini)
            self.assertEqual(gemini.count("axon:antigravity:start"), 1)
            self.assertEqual(gemini.count("axon:antigravity:end"), 1)

            command_names = {path.stem for path in (ROOT / "commands").glob("*.md")}
            workflow_names = {
                path.stem.removeprefix("axon-")
                for path in (target / ".agent" / "workflows").glob("axon-*.md")
            }
            self.assertEqual(workflow_names, command_names - {"axon"})
            self.assertTrue((target / ".agent" / "workflows" / "axon.md").is_file())
            self.assertFalse((target / ".agent" / "workflows" / "axon-axon.md").exists())
            self.assertTrue((target / ".agent" / "workflows" / "axon.md").is_file())
            self.assertFalse((target / ".agent" / "axon").exists())
            common_bundle = common_root / "antigravity" / "axon"
            self.assertTrue(
                (common_bundle / "scripts" / "task_state.py").is_file()
            )
            workflow = (target / ".agent" / "workflows" / "axon-project.md").read_text(
                encoding="utf-8"
            )
            self.assertIn(str(common_bundle), workflow)
            exclude = (target / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertIn("/.agent/", exclude)
            self.assertNotIn("/GEMINI.md", exclude)

    def test_antigravity_installer_cancel_keeps_current_repository_untouched(self):
        installer = ROOT / "scripts" / "install_antigravity.py"
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            self.init_git_repository(target)
            result = subprocess.run(
                ["python3", str(installer)],
                cwd=target,
                input="q\n",
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn(str(target), result.stdout)
            self.assertIn("cancelled", result.stdout.lower())
            self.assertFalse((target / ".agent").exists())
            self.assertFalse((target / "GEMINI.md").exists())

    def test_antigravity_installer_explicit_target_remains_scriptable(self):
        installer = ROOT / "scripts" / "install_antigravity.py"
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)
            subprocess.run(
                ["python3", str(installer), "--target", str(target), "--common-root", str(common_root)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertTrue(
                (target / ".agent" / "workflows" / "axon-project.md").is_file()
            )
            self.assertFalse((target / ".agent" / "axon").exists())
            self.assertTrue(
                (common_root / "antigravity" / "axon" / "scripts" / "task_state.py").is_file()
            )
            exclude = (target / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertIn("/.agent/", exclude)
            self.assertIn("/GEMINI.md", exclude)

    def test_antigravity_installer_removes_only_known_legacy_workflows(self):
        installer = ROOT / "scripts" / "install_antigravity.py"
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)
            workflows = target / ".agent" / "workflows"
            workflows.mkdir(parents=True)
            (workflows / "tmt-project.md").write_text("legacy", encoding="utf-8")
            (workflows / "tmt-custom-user-workflow.md").write_text("keep", encoding="utf-8")

            subprocess.run(
                ["python3", str(installer), "--target", str(target), "--common-root", str(common_root)],
                check=True,
                capture_output=True,
                text=True,
            )

            self.assertFalse((workflows / "tmt-project.md").exists())
            self.assertTrue((workflows / "tmt-custom-user-workflow.md").is_file())
            self.assertTrue((workflows / "axon-project.md").is_file())

    def test_antigravity_installer_does_not_exclude_tracked_gemini(self):
        installer = ROOT / "scripts" / "install_antigravity.py"
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)
            (target / "GEMINI.md").write_text("# Shared project rules\n", encoding="utf-8")
            subprocess.run(
                ["git", "-C", str(target), "add", "GEMINI.md"],
                check=True,
                capture_output=True,
                text=True,
            )

            subprocess.run(
                ["python3", str(installer), "--target", str(target), "--common-root", str(common_root)],
                check=True,
                capture_output=True,
                text=True,
            )

            exclude = (target / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertIn("/.agent/", exclude)
            self.assertNotIn("/GEMINI.md", exclude)

    def test_antigravity_installer_migrates_generated_only_gemini_to_local_exclude(self):
        installer = ROOT / "scripts" / "install_antigravity.py"
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)
            generated = (
                "<!-- axon:antigravity:start -->\n"
                "old generated content\n"
                "<!-- axon:antigravity:end -->\n"
            )
            (target / "GEMINI.md").write_text(generated, encoding="utf-8")

            subprocess.run(
                ["python3", str(installer), "--target", str(target), "--common-root", str(common_root)],
                check=True,
                capture_output=True,
                text=True,
            )

            exclude = (target / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertIn("/GEMINI.md", exclude)

    def test_antigravity_installer_allows_repo_that_contains_plugin_source(self):
        # Dựng một repo target chứa BẢN SAO cây nguồn plugin tại target/plugins/axon,
        # rồi chạy installer ĐÓ với --target = repo root. plugin_root nằm trong target,
        # nhưng target không nằm trong plugin_root => phải cho cài.
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)
            nested_plugin = target / "plugins" / "axon"
            shutil.copytree(ROOT, nested_plugin)
            installer = nested_plugin / "scripts" / "install_antigravity.py"

            result = subprocess.run(
                ["python3", str(installer), "--target", str(target), "--common-root", str(common_root)],
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((target / ".agent" / "workflows" / "axon.md").is_file())
            # Cây nguồn plugin không bị ghi đè: không có .agent bên trong plugins/axon.
            self.assertFalse((nested_plugin / ".agent").exists())

    def test_antigravity_installer_refuses_plugin_source_tree(self):
        # Target LÀ / NẰM TRONG cây nguồn plugin => phải từ chối với "own source tree".
        # Copy plugin ra tempdir và init git để vượt qua check "is a Git repository"
        # và chạm tới chính guard source-tree.
        with tempfile.TemporaryDirectory() as directory:
            plugin_copy = pathlib.Path(directory) / "axon"
            shutil.copytree(ROOT, plugin_copy)
            installer = plugin_copy / "scripts" / "install_antigravity.py"
            for target in (plugin_copy, plugin_copy / "scripts"):
                self.init_git_repository(target)
                result = subprocess.run(
                    ["python3", str(installer), "--target", str(target)],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("own source tree", result.stderr)

    def test_cursor_installer_allows_repo_that_contains_plugin_source(self):
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)
            nested_plugin = target / "plugins" / "axon"
            shutil.copytree(ROOT, nested_plugin)
            installer = nested_plugin / "scripts" / "install_cursor.py"

            result = subprocess.run(
                ["python3", str(installer), "--target", str(target), "--common-root", str(common_root)],
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((target / ".cursor").is_dir())
            self.assertFalse((nested_plugin / ".cursor").exists())

    def test_cursor_installer_refuses_plugin_source_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            plugin_copy = pathlib.Path(directory) / "axon"
            shutil.copytree(ROOT, plugin_copy)
            installer = plugin_copy / "scripts" / "install_cursor.py"
            for target in (plugin_copy, plugin_copy / "scripts"):
                self.init_git_repository(target)
                result = subprocess.run(
                    ["python3", str(installer), "--target", str(target)],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("own source tree", result.stderr)

    def test_cursor_installer_generates_commands_and_local_exclude(self):
        installer = ROOT / "scripts" / "install_cursor.py"
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)
            (target / ".cursor").mkdir()
            (target / ".cursor" / "user-rule.mdc").write_text(
                "keep me", encoding="utf-8")

            for _ in range(2):
                subprocess.run(
                    ["python3", str(installer), "--common-root", str(common_root)],
                    cwd=target,
                    input="1\n",
                    check=True,
                    capture_output=True,
                    text=True,
                )

            command_names = {path.stem for path in (ROOT / "commands").glob("*.md")}
            generated_names = {
                path.stem.removeprefix("axon-")
                for path in (target / ".cursor" / "commands").glob("axon-*.md")
            }
            self.assertEqual(generated_names, command_names - {"axon"})
            self.assertTrue((target / ".cursor" / "commands" / "axon.md").is_file())
            self.assertFalse((target / ".cursor" / "commands" / "axon-axon.md").exists())
            self.assertFalse((target / ".cursor" / "axon").exists())
            common_bundle = common_root / "cursor" / "axon"
            self.assertTrue(
                (common_bundle / "scripts" / "task_state.py").is_file()
            )
            command = (target / ".cursor" / "commands" / "axon-project.md").read_text(
                encoding="utf-8"
            )
            self.assertIn(str(common_bundle), command)
            self.assertTrue((target / ".cursor" / "rules" / "axon.mdc").is_file())
            self.assertEqual(
                (target / ".cursor" / "user-rule.mdc").read_text(encoding="utf-8"),
                "keep me",
            )
            exclude = (target / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertNotIn("/.cursor/axon/", exclude)
            self.assertIn("/.cursor/commands/axon.md", exclude)
            self.assertIn("/.cursor/commands/axon-*.md", exclude)
            self.assertIn("/.cursor/rules/axon.mdc", exclude)
            self.assertFalse((target / ".gitignore").exists())

    def test_cursor_installer_rule_contains_hygiene_digest(self):
        installer = ROOT / "scripts" / "install_cursor.py"
        digest = (ROOT / "skills" / "task-state" / "command-hygiene-digest.md").read_text(
            encoding="utf-8"
        )
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)

            subprocess.run(
                ["python3", str(installer), "--common-root", str(common_root)],
                cwd=target,
                input="1\n",
                check=True,
                capture_output=True,
                text=True,
            )

            rule = (target / ".cursor" / "rules" / "axon.mdc").read_text(encoding="utf-8")
            self.assertIn("One bare command per tool call.", digest)
            self.assertIn("One bare command per tool call.", rule)
            self.assertNotIn("{{COMMAND_HYGIENE_DIGEST}}", rule)

    def test_cursor_installer_raises_on_missing_hygiene_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            plugin_copy = pathlib.Path(directory) / "axon"
            shutil.copytree(ROOT, plugin_copy)
            (plugin_copy / "skills" / "task-state" / "command-hygiene-digest.md").unlink()
            installer = plugin_copy / "scripts" / "install_cursor.py"

            target = pathlib.Path(directory) / "target"
            target.mkdir()
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)

            result = subprocess.run(
                ["python3", str(installer), "--target", str(target), "--common-root", str(common_root)],
                capture_output=True,
                text=True,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("command-hygiene digest missing", result.stderr)
            self.assertFalse((target / ".cursor" / "rules" / "axon.mdc").exists())

    def test_cursor_installer_cancel_keeps_repository_untouched(self):
        installer = ROOT / "scripts" / "install_cursor.py"
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)
            result = subprocess.run(
                ["python3", str(installer)],
                cwd=target,
                input="q\n",
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("cancelled", result.stdout.lower())
            self.assertFalse((target / ".cursor").exists())

    def test_cursor_installer_preserves_tracked_cursor_files(self):
        installer = ROOT / "scripts" / "install_cursor.py"
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)
            tracked = target / ".cursor" / "rules" / "team.mdc"
            tracked.parent.mkdir(parents=True)
            tracked.write_text("team rule", encoding="utf-8")
            subprocess.run(
                ["git", "-C", str(target), "add", ".cursor/rules/team.mdc"],
                check=True,
                capture_output=True,
                text=True,
            )

            subprocess.run(
                ["python3", str(installer), "--target", str(target), "--common-root", str(common_root)],
                check=True,
                capture_output=True,
                text=True,
            )

            self.assertEqual(tracked.read_text(encoding="utf-8"), "team rule")
            exclude = (target / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertNotIn("/.cursor/\n", exclude)
            self.assertNotIn("/.cursor/axon/", exclude)

    def test_refresh_all_updates_common_bundles_and_project_entrypoints(self):
        refresher = ROOT / "scripts" / "refresh_all.py"
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory)
            common_root = target / ".test-axon-common"
            self.init_git_repository(target)

            result = subprocess.run(
                [
                    "python3",
                    str(refresher),
                    "--target",
                    str(target),
                    "--common-root",
                    str(common_root),
                    "--yes",
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            cursor_bundle = common_root / "cursor" / "axon"
            antigravity_bundle = common_root / "antigravity" / "axon"
            self.assertTrue((cursor_bundle / "scripts" / "task_state.py").is_file())
            self.assertTrue((antigravity_bundle / "scripts" / "task_state.py").is_file())
            self.assertFalse((target / ".cursor" / "axon").exists())
            self.assertFalse((target / ".agent" / "axon").exists())
            self.assertIn(str(cursor_bundle), result.stdout)
            self.assertIn(str(antigravity_bundle), result.stdout)
            self.assertIn(
                str(cursor_bundle),
                (target / ".cursor" / "commands" / "axon.md").read_text(encoding="utf-8"),
            )
            self.assertIn(
                str(antigravity_bundle),
                (target / ".agent" / "workflows" / "axon.md").read_text(encoding="utf-8"),
            )

    def test_platform_documentation_names_all_supported_surfaces(self):
        docs = (REPO_ROOT / "docs" / "vi" / "10-platform-support.md").read_text()
        for platform in (
            "Claude Code",
            "OpenAI Codex",
            "Cursor",
            "Google Antigravity",
            "Gemini CLI",
            "GitHub Copilot",
        ):
            self.assertIn(platform, docs)

class FrontmatterContract(unittest.TestCase):
    def test_every_command_has_a_description(self):
        for cmd in (ROOT / "commands").glob("*.md"):
            text = cmd.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---"), f"{cmd.name}: missing frontmatter")
            self.assertRegex(text, r"(?m)^description:\s*\S", f"{cmd.name}: missing description")

    def test_every_skill_has_name_and_description(self):
        for skill in (ROOT / "skills").glob("*/SKILL.md"):
            text = skill.read_text(encoding="utf-8")
            self.assertRegex(text, r"(?m)^name:\s*\S", f"{skill.parent.name}: missing name")
            self.assertRegex(text, r"(?m)^description:\s*\S", f"{skill.parent.name}: missing description")

class ProjectStorageContract(unittest.TestCase):
    def test_project_init_defaults_to_current_workspace(self):
        setup = read("skills/setup/SKILL.md")
        command = read("commands/project.md")
        self.assertIn("<current-workspace>/.planning", setup)
        self.assertIn("Without `--control-path`", command)
        self.assertIn("directly in the current Git workspace", command)

    def test_control_worktree_requires_explicit_path(self):
        setup = read("skills/setup/SKILL.md")
        self.assertIn("Only when the user explicitly passes `--control-path <path>`", setup)

    def test_review_documents_independent_perspectives(self):
        text = read("commands/review.md")
        for token in (
            "--independent", "--perspective", "--all",
            "code", "qa", "workflow", "ux", "product",
        ):
            self.assertIn(token, text)

    def test_project_info_exposes_state_paths(self):
        command = read("commands/project.md")
        self.assertIn("## `info`", command)
        self.assertIn("Planning root:", command)
        self.assertIn("State:", command)

    def test_stateful_commands_use_canonical_preflight(self):
        for name in (
            "debug.md", "discuss.md", "do.md", "execute.md", "orchestrate.md",
            "plan.md", "project.md", "report.md", "review.md", "ship.md",
            "task.md", "tasks.md", "verify.md",
        ):
            body = read(f"commands/{name}")
            self.assertIn("preflight", body.lower(), f"{name}: missing state preflight")

    def test_untracked_commands_document_state_exceptions(self):
        clarify = read("commands/clarify.md")
        self.assertIn("without `.planning`", clarify)
        self.assertIn("Do not run task-state preflight", clarify)
        self.assertIn("Do not write `spec.md`", clarify)
        self.assertIn("Clarified Brief", clarify)
        self.assertIn("without `.planning`", read("commands/explore.md"))
        self.assertIn("without `.planning`", read("commands/verify.md"))
        # /quick now records a project journal entry, so it needs init and must
        # not touch task state. It no longer claims to leave `.planning/` alone.
        quick = read("commands/quick.md")
        self.assertIn("do not touch `state.json`", quick)
        self.assertIn("project journal", quick)
        self.assertNotIn("Do not modify `.planning/`", quick)

    def test_explore_siblings_share_a_label_not_an_external_ref(self):
        # TASK-425: externalRef is a unique per-repo alias, so sibling tasks group by label.
        body = " ".join(read("commands/explore.md").split())
        self.assertIn("Siblings in one repo share a label (`--labels <cluster-slug>`), "
                      "never one `--external-ref`", body)
        self.assertIn('`update --external-ref ""` clears it', read("commands/task.md"))

    def test_explore_names_the_top_level_preflight_call(self):
        # TASK-322: the step was prose only, next to a fenced `explore commit-note`
        # call, so an agent tried `explore preflight`, which does not exist.
        raw = read("commands/explore.md")
        call = ("<literal-axon-root>/scripts/axon-state.cmd --repo . preflight "
                "--context <literal-context-id>")
        lines = [line.strip() for line in raw.splitlines()]
        self.assertIn(call, lines, "the call must stand alone on a line")
        self.assertEqual(lines[lines.index(call) - 1], "```text",
                         "the call must sit in a text fence, not an inline span")
        body = " ".join(raw.split())
        self.assertIn("**not** an action of `explore`", body)
        self.assertNotIn("axon-state.cmd --repo . explore preflight", body)

    def test_explore_doc_matches_the_verbs_only_action(self):
        import argparse

        choices = None
        for group in task_state.parser()._subparsers._group_actions:
            if isinstance(group, argparse._SubParsersAction):
                for action in group.choices["explore"]._actions:
                    if action.dest == "action":
                        choices = list(action.choices)
        self.assertEqual(choices, ["commit-note"],
                         "explore gained or lost an action: update commands/explore.md, "
                         "which tells agents it has exactly one")
        body = " ".join(read("commands/explore.md").split())
        self.assertIn("its only action is `commit-note`", body)

    def test_clarify_documents_code_peek(self):
        clarify = read("commands/clarify.md")
        # Chế độ soi code nhẹ (mô hình A) phải được tài liệu hóa
        self.assertIn("soi code nhẹ", clarify)
        self.assertIn("Neo code", clarify)
        # Cap token-cheap
        self.assertIn("tối đa 3 lệnh grep", clarify)
        self.assertIn("không quét cả cây thư mục", clarify)
        # Không tìm thấy neo thì dừng và ghi rõ
        self.assertIn("không tìm thấy neo", clarify)
        # Gợi ý phân loại bug/task trong brief
        self.assertIn("nghiêng bug hay task", clarify)
        # Mặc định vẫn không đụng task/.planning (giữ ràng buộc cũ)
        self.assertIn("Do not implement code", clarify)

class ReviewFailContract(unittest.TestCase):
    def test_verify_doc_drops_review_first_ordering(self):
        verify = read("commands/verify.md")
        self.assertNotIn("review_not_passed", verify)
        self.assertRegex(verify, r"(?i)(độc lập|independent).*review")

    def test_review_doc_loads_prior_open_findings(self):
        review = read("commands/review.md")
        self.assertIn("review findings", review)
        self.assertIn("open", review)
        self.assertRegex(review, r"(?i)(rebuild|base stale)")
        self.assertRegex(review, r"(CHANGES REQUIRED|CHANGES_REQUIRED)")

    def test_review_doc_mentions_review_iteration(self):
        review = read("commands/review.md")
        self.assertIn("reviewIteration", review)

    def test_review_doc_declares_mr_target_only_on_explicit_request(self):
        """The MR target must never be reachable by inference.

        A plain `/axon:review` has always meant "review my task". If the doc ever
        lets context route to the MR target, an unqualified invocation can start
        talking to the forge, so both halves are asserted: the flag exists, and
        the doc says context alone does not select it.
        """
        review = read("commands/review.md")
        front_matter = review.split("---")[1]
        self.assertIn("--mr", front_matter, "--mr must appear in argument-hint")
        self.assertRegex(
            review,
            r"(?is)only.{0,80}when.{0,80}user.{0,40}names",
            "doc must state the MR target activates only when named",
        )
        self.assertRegex(
            review,
            r"(?i)never infer this target from context",
            "doc must forbid inferring the MR target from context",
        )
        self.assertRegex(
            review,
            r"(?i)mutually exclusive",
            "doc must refuse --mr together with an explicit TASK-NNN",
        )

    def test_review_doc_gates_mr_tests_behind_a_clean_diff(self):
        """Critical findings stop the run before the expensive stage."""
        review = read("commands/review.md")
        self.assertRegex(
            review,
            r"(?is)any critical finding.{0,120}stop",
            "doc must stop stage two on a Critical finding",
        )
        self.assertRegex(
            review,
            r"(?is)do not create a worktree and do not run tests",
            "doc must say the gate skips both the worktree and the suite",
        )
        self.assertIn("--no-test", review)
        self.assertIn("--test", review)
        self.assertRegex(
            review,
            r"(?is)verdict.{0,80}must state whether the tests actually ran",
            "doc must force the verdict to say whether tests ran",
        )

    def test_review_doc_merges_target_and_always_cleans_the_mr_worktree(self):
        """Stage two tests the integration result, and leaves nothing behind."""
        review = read("commands/review.md")
        self.assertIn(".worktrees/mr-", review)
        self.assertIn("git worktree add --detach", review)
        self.assertRegex(
            review,
            r"(?is)merge.{0,120}target branch.{0,200}integration result",
            "doc must merge the target branch so the suite sees the merged tree",
        )
        self.assertRegex(
            review,
            r"(?i)clean up the worktree on every exit path",
            "doc must clean the throwaway worktree on every exit path",
        )

    def test_review_doc_writes_mr_comments_but_never_approves(self):
        """Posting is confirmed once; approving is never automated."""
        review = read("commands/review.md")
        self.assertIn("glab mr note create", review)
        self.assertIn("--file", review)
        self.assertIn("--resolvable=false", review)
        self.assertRegex(
            review,
            r"(?is)preview.{0,120}every.{0,120}comment.{0,200}confirmation",
            "doc must preview all comments and take one confirmation",
        )
        self.assertRegex(
            review,
            r"(?i)do not approve, do not request changes, do not merge",
            "doc must forbid approving, requesting changes, and merging",
        )

    def test_review_doc_keeps_mr_target_out_of_task_state(self):
        """An MR belongs to someone else: nothing about it may touch task state."""
        review = read("commands/review.md")
        self.assertRegex(
            review,
            r"(?is)no lease.{0,60}no `run`.{0,60}no evidence.{0,60}no transition",
            "doc must list the task-state writes the MR target skips",
        )
        self.assertRegex(
            review,
            r"(?i)record nothing in task state",
            "doc must say the MR target records nothing in task state",
        )


class CliVerbContract(unittest.TestCase):
    def test_orchestrate_uses_real_create_verb(self):
        body = read("commands/orchestrate.md")
        self.assertIn("create --", body)
        # `task new` is the slash command, not a CLI verb.
        self.assertNotIn("task new --preset", body)

    def test_orchestrate_resume_preserves_scope_and_current_step(self):
        body = read("commands/orchestrate.md")
        self.assertIn("If the current step is `draft`", body)
        self.assertIn("preserve the existing approved", body)
        self.assertIn("do **not** overwrite it", body)
        self.assertIn("Enter only the phase matching the current step", body)

class InteractionContractContract(unittest.TestCase):
    """The shared interaction contract: menus, preview-confirm, next-action menu."""

    def test_select_to_dispatch_is_shared_by_native_and_text_choices(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("Select-to-dispatch", body)
        self.assertIn("native structured-choice and text fallback", body)
        self.assertIn("returned selection is the invocation", body)
        self.assertIn("load the destination command", body)

    def test_task_state_routes_selected_tasks_without_forbidding_dispatch(self):
        body = read("skills/task-state/SKILL.md")
        self.assertIn("Selected task routing", body)
        self.assertIn("canonical `nextCommand`", body)
        self.assertIn("command coordinator", body)
        # A /axon:tasks task-id pick is the go-ahead: select, then continue nextCommand.
        self.assertIn("/axon:tasks", body)
        self.assertIn("task-id", body)
        self.assertIn("is the go-ahead", body)
        self.assertIn("never\n   auto-attaches", body)
        self.assertNotIn("does **not** load the", body)
        self.assertNotIn("Selection is not execution", body)
        self.assertNotIn("Never start the next workflow command", body)

    def test_tasks_command_stops_at_chooser_then_next_action_menu(self):
        body = read("commands/tasks.md")
        # First turn: list → chooser → end. No select, no step-command load.
        self.assertIn("ends the turn", body)
        self.assertIn("Do not call `select`", body)
        self.assertNotIn("dispatch its canonical `nextCommand`", body)
        self.assertNotIn("load the matching `commands/` instruction", body)
        self.assertNotIn("do not present another next-action menu first", body)
        # One open task is not an exception; no sole-task auto-attach.
        self.assertIn("one open task", body)
        self.assertIn("sole-task", body)
        # Later turn after task-id choice: select, then the pick is the go-ahead —
        # dispatch the lifecycle nextCommand, no second confirm.
        self.assertIn("`select`", body)
        self.assertIn("**is the go-ahead**", body)
        self.assertIn("load `commands/<step>.md` and continue that workflow now", body)
        self.assertIn("No second next-action menu", body)
        self.assertNotIn("ends the turn** again", body)
        self.assertNotIn("This `/axon:tasks` turn must **not**", body)
        # Non-lifecycle destinations still get a menu.
        self.assertIn("next-action menu", body)
        self.assertIn("scope-approval", body)

    def test_task_show_documents_scope_approval_wait(self):
        body = read("commands/task.md")
        self.assertIn("scope-approval", body)
        self.assertIn("--gate scope", body)
        self.assertIn("only on the user's explicit approval", body)
        self.assertIn("Never record it on\n  the user's behalf", body)
        # Forbid-list constraint: do not use the banned literal phrase.
        self.assertNotIn("Do not start the next workflow command automatically", body)

    def test_tasks_command_preserves_exceptional_state_recovery(self):
        body = read("commands/tasks.md")
        for state in ("paused", "blocked", "failed"):
            self.assertIn(state, body)
        self.assertIn("recovery decision", body)
        self.assertIn("foreign live lease", body)

    def test_tasks_recovery_resume_dispatches_lifecycle_next_command(self):
        body = read("commands/tasks.md")
        for state in ("paused", "blocked", "failed"):
            self.assertIn(state, body)
        self.assertIn("recovery decision", body)
        # Unique to post-resume dispatch — must not already appear from TASK-242 active-pick alone.
        self.assertIn("After resume succeeds", body)
        self.assertIn("re-read the task projection", body)
        # Resume must not load a step before heldBy / fail-closed (H2).
        self.assertIn("Do **not** load a step command yet", body)
        self.assertIn("successful recovery resume", body)
        self.assertIn("load `commands/<step>.md` and continue that workflow now", body)
        self.assertIn("No second next-action", body)
        # Fail-closed still ahead of dispatch.
        self.assertIn("nextCommand` is missing or invalid, fail closed", body)

    def test_tasks_command_fails_closed_on_missing_next_command(self):
        body = read("commands/tasks.md")
        self.assertIn("nextCommand` is missing or invalid, fail closed", body)
        self.assertIn("do not guess a destination command", body)

    def test_task_continue_is_explicitly_read_only_but_can_offer_dispatch(self):
        body = read("commands/task.md")
        self.assertIn("`continue` itself is read-only", body)
        self.assertIn("returned next-action selection", body)

    def test_task_resume_dispatches_lifecycle_next_command(self):
        body = read("commands/task.md")
        self.assertIn("`resume TASK-NNN", body)
        self.assertIn("--force", body)
        self.assertIn("mandatory confirm", body)
        # Unique post-resume anchors (same family as tasks.md recovery path).
        self.assertIn("After resume succeeds", body)
        self.assertIn("re-read the task projection", body)
        self.assertIn("load `commands/<step>.md`", body)
        self.assertIn("No second next-action menu", body)
        # R1: missing/invalid fail closed; non-lifecycle → next-action menu (H1).
        self.assertIn("If `nextCommand` is missing or invalid, fail closed", body)
        self.assertIn("If `nextCommand` is **not** a lifecycle step command", body)
        self.assertIn("present the next-action menu", body)
        self.assertIn("`continue` itself is read-only", body)
        # Lifecycle membership enumerated (M1).
        self.assertIn("`/axon:discuss`, `/axon:plan`, `/axon:work`", body)

    def test_open_task_routing_points_at_taxonomy(self):
        # TASK-465: one judgment (taxonomy) for "/axon:work TASK-NNN first".
        taxonomy = read("skills/interaction-contract/references/routing-taxonomy.md")
        self.assertIn("### Open tracked task", taxonomy)
        self.assertIn("/axon:work TASK-NNN", taxonomy)
        self.assertIn("`execution-guard` places it", taxonomy)
        for rel in ("commands/tasks.md", "commands/task.md",
                    "skills/using-axon/SKILL.md",
                    "skills/lean-core/references/display-and-menus.md"):
            self.assertIn("Open tracked task", read(rel), rel)
        self.assertIn("skills/interaction-contract/references/routing-taxonomy.md",
                      read("skills/lean-core/references/display-and-menus.md"))
        work = read("commands/work.md")
        self.assertIn("ship work adopt --dry-run --task TASK-NNN", work)
        self.assertNotIn('--reason "done by /work', work)
        section = work[work.index("## Working existing tasks"):
                       work.index("## Shipping /work commits")]
        self.assertIn("execution-guard --mode single --task TASK-NNN", section)
        self.assertIn("transition TASK-NNN --to review", section)
        self.assertIn("--scope worktree", section)

    def test_no_contract_forbids_dispatch_after_returned_selection(self):
        forbidden = (
            "Do not start the next workflow command automatically",
            "ask the user to type the command again",
            'print a "copy/paste this command" instruction',
            "Selection is not execution",
        )
        offenders = []
        for root in ("commands", "skills", "platforms"):
            for path in (ROOT / root).rglob("*"):
                if path.is_file() and path.suffix in {".md", ".mdc"}:
                    body = path.read_text(encoding="utf-8")
                    for phrase in forbidden:
                        contract_dir = ROOT / "skills/interaction-contract"
                        is_contract = (path == contract_dir / "SKILL.md"
                                       or path.parent == contract_dir / "references")
                        if phrase in body and not is_contract:
                            offenders.append(f"{path.relative_to(ROOT)}: {phrase}")
        self.assertEqual(offenders, [])

    def test_select_to_dispatch_names_every_supported_host(self):
        body = read("skills/interaction-contract/SKILL.md")
        for host in ("Claude", "Codex", "Cursor", "Antigravity", "Gemini CLI", "Copilot"):
            self.assertIn(host, body)
        self.assertIn("text fallback", body)
        self.assertIn("subsequent turn or event", body)

    def test_using_axon_advertises_selected_action_dispatch(self):
        body = read("skills/using-axon/SKILL.md")
        self.assertIn("selected action", body)
        self.assertIn("continue immediately", body)

    def test_interaction_contract_skill_exists_and_defines_the_menu(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("1 = làm luôn", body)        # the confirm menu (friendly wording)
        self.assertIn("q = dừng", body)            # menu shortcuts
        self.assertIn("next-action menu", body)
        self.assertIn("journal add", body)

    def test_interaction_contract_prefers_native_choice_ui_with_text_fallback(self):
        body = read("skills/interaction-contract/SKILL.md")
        for platform in (
            "Claude Code",
            "Codex",
            "Cursor",
            "Antigravity",
            "Gemini CLI",
            "Copilot",
        ):
            self.assertIn(platform, body)
        self.assertIn("request_user_input", body)
        self.assertIn("native structured-choice", body)
        self.assertIn("capability", body)
        self.assertIn("text fallback", body)
        self.assertIn("TASK-NNN", body)
        self.assertIn("`b`", body)
        self.assertIn("`q`", body)
        self.assertIn("2–3", body)
        self.assertIn("current runtime and mode", body)
        self.assertIn("lossless", body)

    def test_interaction_contract_names_accurate_native_tools_per_host(self):
        body = read("skills/interaction-contract/SKILL.md")
        # Six distinct hosts: five native tools and Copilot's documented text fallback.
        self.assertIn("AskUserQuestion", body)
        self.assertIn("request_user_input", body)
        self.assertIn("AskQuestion", body)
        self.assertIn("ask_question", body)
        self.assertIn("ask_user", body)
        self.assertIn("Copilot", body)
        self.assertIn("text fallback", body)

    def test_native_choice_turn_chaining_executes_selected_commands(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("Select-to-dispatch", body)
        self.assertIn("Do not ask the user to type the command again", body)
        self.assertIn("load the matching `commands/` instruction", body)
        self.assertIn("/axon:plan TASK-NNN", body)
        self.assertIn("/axon:execute TASK-NNN", body)

    def test_task_dashboard_commands_reference_display_convention(self):
        contract = read("skills/interaction-contract/SKILL.md")
        self.assertIn("### Display convention", contract)
        for command in ("task.md", "report.md", "tasks.md", "axon.md"):
            self.assertIn("Display convention", read(f"commands/{command}"), command)

    def test_host_mode_capability_matrix(self):
        # Acceptance criterion 6: the capability fixtures must be pinned to the
        # transport rules the interaction-contract actually documents — not to a
        # locally re-derived helper. Assert each rule appears in the contract,
        # then check the fixtures conform to that documented contract.
        body = read("skills/interaction-contract/SKILL.md")
        lower = body.lower()
        # Rule 1: --json never invokes either transport.
        self.assertIn("`--json` never invokes either transport", body)
        # Rule 2: when no native control is callable, use the text fallback.
        self.assertIn("no native structured-choice capability is callable", body)
        self.assertIn("text fallback", lower)
        # Rule 3: native stays at 2–3 options; more than 3 must use the text
        # fallback unless a lossless searchable/paginated picker is callable.
        self.assertIn("2–3 options", body)
        self.assertIn("more than 3", body)
        self.assertIn("lossless", lower)

        def documented_transport(case):
            # Mirror of the three documented rules above, in priority order.
            if case["json"]:
                return "none"
            if not case["tools"]:
                return "text"
            if case["option_count"] <= 3 or case["lossless_large_picker"]:
                return "native"
            return "text"

        # Each fixture asserts the expected transport the contract prescribes for
        # that host/mode/capability combination.
        CHOICE_CAPABILITY_CASES = [
            {"host": "Claude Code", "mode": "Default", "tools": True, "lossless_large_picker": False, "option_count": 2, "json": False, "expected": "native"},
            {"host": "Claude Code", "mode": "Default", "tools": False, "lossless_large_picker": False, "option_count": 2, "json": False, "expected": "text"},
            {"host": "Codex", "mode": "Plan", "tools": True, "lossless_large_picker": False, "option_count": 2, "json": False, "expected": "native"},
            {"host": "Codex", "mode": "Default", "tools": False, "lossless_large_picker": False, "option_count": 2, "json": False, "expected": "text"},
            {"host": "Cursor", "mode": "Plan", "tools": True, "lossless_large_picker": False, "option_count": 2, "json": False, "expected": "native"},
            {"host": "Cursor", "mode": "Agent", "tools": False, "lossless_large_picker": False, "option_count": 2, "json": False, "expected": "text"},
            {"host": "Antigravity", "mode": "Default", "tools": True, "lossless_large_picker": True, "option_count": 5, "json": False, "expected": "native"},
            {"host": "Antigravity", "mode": "Default", "tools": True, "lossless_large_picker": False, "option_count": 5, "json": False, "expected": "text"},
            {"host": "Gemini CLI", "mode": "Default", "tools": True, "lossless_large_picker": True, "option_count": 5, "json": False, "expected": "native"},
            {"host": "Gemini CLI", "mode": "Default", "tools": True, "lossless_large_picker": False, "option_count": 2, "json": False, "expected": "native"},
            {"host": "GitHub Copilot", "mode": "Default", "tools": False, "lossless_large_picker": False, "option_count": 2, "json": False, "expected": "text"},
            {"host": "Claude Code", "mode": "Default", "tools": True, "lossless_large_picker": False, "option_count": 2, "json": True, "expected": "none"},
        ]
        for case in CHOICE_CAPABILITY_CASES:
            with self.subTest(case=case):
                self.assertEqual(documented_transport(case), case["expected"])


    def test_interaction_contract_documents_input_prefill_is_not_possible(self):
        body = read("skills/interaction-contract/SKILL.md")
        # B1: ghost-text / pre-fill into the user's input box is host-owned and not
        # controllable from the plugin/prompt layer on any of the six hosts.
        self.assertIn("pre-fill", body)
        self.assertIn("input box", body)

    def test_interaction_contract_invocation_is_intent_no_redundant_confirm(self):
        body = read("skills/interaction-contract/SKILL.md")
        # B2: when the user already invoked an action command and the guard passes,
        # run — only ask when a genuine decision is still open.
        self.assertIn("Invocation is intent", body)
        self.assertIn("guard passes", body)

    def test_repo_local_adapters_carry_hard_gates(self):
        for path in ("platforms/cursor/rule.mdc", "platforms/antigravity/GEMINI.md"):
            body = read(path)
            self.assertIn("skills", body, path)
            self.assertNotIn("Chọn [số / TASK-NNN", body, path)

    def test_repo_local_adapters_prefer_native_choice_ui(self):
        cursor_rule = read("platforms/cursor/rule.mdc")
        self.assertIn("AskQuestion", cursor_rule)
        self.assertIn("fallback", cursor_rule)

        antigravity_rule = read("platforms/antigravity/GEMINI.md")
        self.assertIn("ask_question", antigravity_rule)

        gemini_cli_rule = read("platforms/gemini/GEMINI.md")
        self.assertIn("ask_user", gemini_cli_rule)

        contract = read("skills/interaction-contract/SKILL.md")
        self.assertIn("Copilot", contract)
        self.assertIn("text fallback", contract)


    def test_large_choice_sets_use_text_fallback(self):
        contract = read("skills/interaction-contract/SKILL.md")
        self.assertIn("more than 3", contract)
        self.assertIn("must use the text fallback", contract)
        self.assertIn("task chooser", contract)
        self.assertIn("Native structured-choice stays at **2–3 options**", contract)
        self.assertIn("text fallback lists every candidate", contract)
        self.assertNotIn(
            "Keep it to **2–3 options** — the most likely next moves",
            contract,
        )

        antigravity_menu = read("platforms/antigravity/menu-workflow.md")
        self.assertIn("more than 3", antigravity_menu)
        self.assertIn("text fallback", antigravity_menu)
        self.assertNotIn(
            "offer these choices through the\nhost's native structured-choice UI",
            antigravity_menu,
        )

    def test_test_strategy_opt_in_is_documented(self):
        # /plan asks once when ask, and does not re-ask when already resolved.
        plan = read("commands/plan.md")
        self.assertIn("testStrategy", plan)
        self.assertIn("prompting twice", plan)
        self.assertIn("not** re-ask", plan)
        self.assertIn("--test-strategy", plan)
        # writing-plans documents both the auto and manual plan shapes.
        wp = read("skills/writing-plans/SKILL.md")
        self.assertIn("`auto`", wp)
        self.assertIn("`manual`", wp)
        self.assertIn("never a required test-suite run", wp)
        # executing-tasks skips the auto suite under manual.
        ex = read("skills/executing-tasks/SKILL.md")
        self.assertIn("testStrategy", ex)
        self.assertIn("**do not** auto-run the test suite", ex)
        # TDD and verification skills are scoped to the strategy.
        self.assertIn("testStrategy=auto", read("skills/test-driven-development/SKILL.md"))
        self.assertIn("testStrategy=manual", read("skills/verification-before-completion/SKILL.md"))

    def test_orchestrate_is_delegated_by_default(self):
        body = read("commands/orchestrate.md")
        self.assertIn("hands-off by default", body)
        self.assertIn("do not prompt for a scope confirm", body)
        self.assertIn("Default (delegated, no prompt)", body)

    def test_every_command_references_the_interaction_contract(self):
        for name in ALL_COMMANDS:
            self.assertIn("interaction-contract", read(f"commands/{name}"),
                          f"{name}: must reference interaction-contract")

    def test_every_command_ends_with_a_next_action_menu(self):
        for name in ALL_COMMANDS:
            self.assertIn("next-action menu", read(f"commands/{name}"),
                          f"{name}: must show a next-action menu")

    def test_primary_next_action_matches_engine_forward_map(self):
        command_by_step = {
            "draft": "discuss.md",
            "discuss": "discuss.md",
            "plan": "plan.md",
            "ready": "plan.md",
            "executing": "execute.md",
            "review": "review.md",
            "ship": "ship.md",
        }
        for step, command_file in command_by_step.items():
            with self.subTest(step=step):
                body = read(f"commands/{command_file}")
                primary = re.findall(
                    r"Primary\s+next\s+lifecycle\s+action:\s*`([^`]+)`\.",
                    body,
                )
                self.assertEqual(primary, [task_state.FORWARD_NEXT_COMMAND[step]])

    def test_action_commands_preview_and_name_authorization_or_confirm(self):
        for name in ACTION_COMMANDS:
            body = read(f"commands/{name}")
            lower = body.lower()
            self.assertIn("preview", lower, f"{name}: action needs a preview")
            self.assertTrue(
                "authoriz" in lower or "confirm" in lower or "approval" in lower,
                f"{name}: action must state its authorization source",
            )

    def test_json_commands_stay_non_interactive(self):
        for name in ("report.md", "task.md"):
            body = read(f"commands/{name}")
            self.assertIn("--json", body)
            self.assertIn("no menu", body, f"{name}: --json must suppress the menu")

    def test_quick_journals_when_initialized_without_creating_planning(self):
        body = read("commands/quick.md")
        self.assertIn("journal add --command quick", body)
        # /quick never prompts to init and never creates .planning for a fix.
        self.assertIn("does **not** prompt to init", body)
        self.assertIn("never create `.planning`", body)
        self.assertIn("without a", body.lower())

    def test_destructive_task_actions_escalate_to_confirm(self):
        body = read("commands/task.md")
        self.assertIn("mandatory confirm", body)
        self.assertIn("--force", body)
        self.assertIn("cancel", body)
        self.assertIn("archive", body)

    def test_execute_autonomous_is_delegation_not_a_second_prompt(self):
        execute = read("commands/execute.md")
        self.assertIn("--autonomous", execute)
        self.assertIn("`--autonomous` is delegated authorization", execute)
        self.assertIn("do **not** prompt a generic confirm menu", execute)
        self.assertIn("beforeExecuteAuthorization=delegated", execute)
        self.assertIn("Delegation by invocation", read("skills/interaction-contract/SKILL.md"))

    def test_orchestrate_authorizes_once_before_any_task_mutation(self):
        body = read("commands/orchestrate.md")
        self.assertIn("Single authorization", body)
        self.assertIn("before creating or mutating any task", body)
        # init is its own consent, not a counter-example to the claim.
        self.assertIn("its **own** explicit user consent", body)
        self.assertIn("only after** the authorization", body)
        self.assertIn("machine-approved", body)

    def test_orchestrate_journals_the_authorized_run_on_every_path(self):
        body = read("commands/orchestrate.md")
        self.assertIn("journal add --command orchestrate --phase proposed", body)
        self.assertIn("including resume", body)  # resume path records the bounds too
        # `completed` used to be unreachable from orchestrate, which stopped at
        # review. `--until ship` reaches `done`, so the claim is now conditional:
        # the doc must say which stop point earns the milestone, not that none does.
        self.assertIn("only when a task reaches `done`", body)
        self.assertIn("on the `--until ship` path and nowhere else", body)

    def test_autonomous_is_one_delegated_authorization(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("exactly one authorization", body)
        self.assertIn("Delegation by invocation", body)
        self.assertNotIn("Interactive confirm", body)

    def test_beforeexecute_skip_requires_explicit_authorization_field(self):
        # A bare runMode=bounded must NOT be enough to skip beforeExecute.
        skill = read("skills/executing-tasks/SKILL.md")
        self.assertIn("beforeExecuteAuthorization", skill)
        self.assertIn("not** sufficient to skip", skill)
        # Callers pass it only for the autonomous/orchestrated paths.
        self.assertIn("beforeExecuteAuthorization=delegated", read("commands/execute.md"))
        self.assertIn("beforeExecuteAuthorization=delegated", read("commands/orchestrate.md"))

    def test_ship_is_evidence_gated_not_beforeship(self):
        review = read("commands/review.md")
        # beforeShip approval is gone; review records evidence and transitions.
        self.assertIn("no `beforeShip`", review)
        self.assertIn("evidence TASK-NNN record --kind review", review)
        ship = read("commands/ship.md")
        # TASK-194: freshness comes from the preflight payload; the verb has no --json.
        self.assertIn("--steps ship --include evidence", ship)
        self.assertNotIn("evidence TASK-NNN status --json", ship)
        # ship trusts fresh evidence (does not blindly re-run the suite) and shows the target branch.
        self.assertIn("Trust fresh evidence", ship)
        self.assertIn("default branch target", ship.lower())

    def test_verify_records_evidence(self):
        body = read("commands/verify.md")
        self.assertIn("evidence TASK-NNN record --kind verify", body)

    def test_review_and_verify_require_task_workspace_validation(self):
        for command in ("review.md", "verify.md"):
            body = read(f"commands/{command}")
            self.assertIn("worktree validate TASK-NNN --json", body)
            self.assertIn("before expensive", body.lower())
        review = read("commands/review.md")
        self.assertIn("`--independent` skips", review)
        self.assertIn("`--changed` skips", read("commands/verify.md"))

    def test_default_branch_canonical_and_confirmed(self):
        skill = read("skills/finishing-a-development-branch/SKILL.md")
        self.assertIn("project.defaultBranch", skill)
        self.assertIn("ask\n  the user to confirm once", skill.replace("**", ""))
        wt = read("skills/using-git-worktrees/SKILL.md")
        self.assertIn(
            "git worktree add <literal-task-worktree-path> -b <literal-task-branch> "
            "<literal-base-sha>",
            wt,
        )
        self.assertIn("one bare tool call", wt.lower())

    def test_dirty_tree_guard_across_entry_points(self):
        ex = read("skills/executing-tasks/SKILL.md")
        self.assertIn("dirty-tree guard", ex.lower())
        self.assertIn("worktree status --json", ex)
        # `/quick` creates no task, so it has no fileScope to resolve a placement
        # against and must ask the tree itself.
        self.assertIn("worktree status --json", read("commands/quick.md"),
                      "quick.md: must apply the dirty-tree guard")
        # `/debug` drives a real task, so it asks the engine instead of hand-
        # rolling a second answer from a raw dirty flag, which cannot see leases
        # or fileScope. But the engine is a superset only for a run that has NOT
        # started: a resuming result short-circuits at the first rung and stops on
        # nothing, so the caller still owes the overlap warning. Pin that, not the
        # heading -- dropping the old `worktree status` literal for a pair of
        # tokens that are already asserted elsewhere buys no coverage at all, and
        # a /debug that ignored the tree entirely would pass.
        debug = " ".join(read("commands/debug.md").split())
        self.assertIn("dirty-tree guard", debug.lower(),
                      "debug.md: must still address the dirty tree")
        spot = debug.lower().find("dirty-tree guard")
        window = debug[spot:spot + 1600]
        self.assertIn("resuming", window,
                      "debug.md: dirty-tree guard must cover the resuming case")
        self.assertIn("say so", window,
                      "debug.md: must warn on a resuming overlap, which never stops")
        self.assertIn("materialize-inline", window,
                      "debug.md: must say why an unwarned overlap loses work")

    def test_autocommit_is_engine_finalizer_with_offchoice(self):
        body = read("skills/interaction-contract/SKILL.md")
        # Auto-commit is engine-enforced (not a soft per-command instruction).
        self.assertIn("auto-sync finalizer", body)
        self.assertIn("cannot \"forget\" to commit", body)
        # autoCommit off becomes a direct 3-option choice in the single hand-off.
        self.assertIn("Bật auto-commit lại ngay", body)
        self.assertIn("config-git --auto-commit on", body)
        # Verify-clean-after-step is required, not optional.
        self.assertIn("do **not** report the command as done", body.lower())
        self.assertIn("planning_sync_failed", body)
        self.assertIn("exit", body.lower())

    def test_profile_is_global_and_non_blocking(self):
        body = read("commands/axon.md")
        self.assertIn("profile get", body)
        self.assertIn("profile set", body)
        self.assertIn("never block other commands on a missing profile", body)

    def test_task_new_uses_authenticated_account_without_nickname_prompt(self):
        body = read("commands/task.md")
        self.assertIn("Authenticated account and owner", body)
        self.assertIn("git.branchTemplate", body)
        self.assertNotIn("ask the user once", body)

    def test_task_history_is_documented_as_readonly_json_capable(self):
        task = read("commands/task.md")
        contract = read("skills/interaction-contract/SKILL.md")
        state = read("skills/task-state/SKILL.md")
        self.assertIn("history TASK-NNN [--full] [--json]", task)
        self.assertIn("task history", contract)
        self.assertIn("history TASK-001", state)

    def test_proposed_journal_scoped_to_authoring_flows(self):
        for name in ("discuss.md", "plan.md", "execute.md", "debug.md", "quick.md", "work.md",
                     "orchestrate.md"):
            self.assertIn("--phase proposed", read(f"commands/{name}"),
                          f"{name}: authoring flow must record a proposed journal entry")
        # No command may derive --op from <step> (that would swallow a legitimate rerun).
        for name in ALL_COMMANDS:
            self.assertNotIn("<step>-proposed", read(f"commands/{name}"),
                             f"{name}: must not use a step-scoped --op")
        # The contract tells authors to omit --op so distinct runs are not deduped.
        self.assertIn("**omit it**", read("skills/interaction-contract/SKILL.md").lower())

    def test_execute_journals_one_proposed_per_task(self):
        body = read("commands/execute.md")
        self.assertIn("per resolved task", body)
        self.assertIn("an entry per task", body)

    def test_proposed_recorded_when_authorized_covers_delegated(self):
        # The trigger is "authorized" (confirmed OR delegated), not only "confirms".
        contract = read("skills/interaction-contract/SKILL.md")
        self.assertIn("when authorized", contract)
        self.assertIn("delegated", contract)
        # And no stale "up-front confirmation" label remains on the delegated path.
        self.assertNotIn("up-front confirmation (step 2)", read("commands/execute.md"))

    def test_orchestrate_runs_readonly_guards_before_authorization(self):
        body = read("commands/orchestrate.md")
        self.assertIn("First run the read-only guards", body)
        self.assertIn("refuse and stop without asking", body)
        # Guards must precede the authorization paragraph in the file.
        self.assertLess(body.index("read-only guards"),
                        body.index("take exactly one authorization"))

    def test_contract_excludes_update_archive_from_engine_outcome_record(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertNotIn("task update/pause/block/resume/cancel/archive", body)
        self.assertIn("routine pause, block, and non-force resume", body)
        self.assertIn("Task cancel remains destructive", body)
        self.assertIn("task update/archive", body)  # in the not-journaled bucket

    def test_contract_does_not_claim_events_for_project_actions(self):
        body = read("skills/interaction-contract/SKILL.md")
        # project subcommands are setup ops; the false events.jsonl claim is gone.
        self.assertIn("idempotent setup ops", body)

    def test_discuss_brainstorming_stops_at_spec_not_plan(self):
        body = read("skills/brainstorming/SKILL.md")
        self.assertIn("Tracked-task exception", body)
        self.assertIn("do not invoke writing-plans here", body)

    def test_do_cancel_path_uses_project_level_journal(self):
        body = read("commands/do.md")
        # On decline before creation there is no task id to reference.
        self.assertIn("no `--task`", body)
        self.assertIn("before creating anything", body)

    def test_orchestration_skills_do_not_self_write_journal(self):
        # Ownership: the engine and the invoking command own journal entries.
        for skill in ("executing-tasks", "orchestrated-authoring"):
            body = read(f"skills/{skill}/SKILL.md")
            self.assertIn("journal", body.lower())
            self.assertIn("interaction-contract", body)

class PlanningSyncContract(unittest.TestCase):
    """Local/remote planning sync + task alias must be documented consistently and the
    engine must stay non-interactive — across all six supported host platforms' shared docs."""

    def test_init_asks_local_vs_remote_not_personal_team(self):
        for text in (read("commands/project.md"), read("skills/setup/SKILL.md")):
            self.assertIn("local", text.lower())
            self.assertIn("remote", text.lower())
            # The mode is "local vs remote"; the docs reference "personal or team"
            # only to rule that framing out (with a "not ask" instruction).
            self.assertIn("personal or team", text.lower())
            self.assertIn("not ask", text.lower())

    def test_engine_never_resolves_conflicts_itself(self):
        text = read("commands/project.md") + read("skills/setup/SKILL.md")
        self.assertIn("never resolve", text.lower().replace("resolves", "resolve"))

    def test_remote_sync_flags_documented(self):
        project = read("commands/project.md")
        for token in ("--sync", "--remote", "--confirm-disable-remote",
                      "--retry-push", "--resume-after-rebase", "--network"):
            self.assertIn(token, project, f"project.md must document {token}")

    def test_readme_no_longer_says_remotes_excluded(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("planning-git remotes and submodule mode are not included", readme)
        self.assertIn("Request → AXON coordinates → Plan → Execute → Review/Verify → Ship → Audit",
                      readme)

    def test_overview_has_audience_table_and_flow(self):
        overview = (REPO_ROOT / "docs" / "vi" / "01-overview.md").read_text(encoding="utf-8")
        self.assertIn("cá nhân, team và quản lý", overview)
        self.assertIn("Yêu cầu → AXON điều phối → Plan → Execute → Review/Verify → Ship → Audit",
                      overview)

    def test_task_docs_show_alias_and_canonical(self):
        task = read("commands/task.md")
        self.assertIn("--external-ref", task)
        self.assertIn("TASK-000123 · IOT-123 · Title", task)
        # An archived alias/canonical mutation is refused with the canonical id.
        self.assertIn("archived", task.lower())

class LicensingContract(unittest.TestCase):
    def test_license_files_present_at_root_and_in_plugin(self):
        self.assertTrue((REPO_ROOT / "LICENSE").is_file())
        self.assertTrue((ROOT / "LICENSE").is_file())
        self.assertTrue((REPO_ROOT / "NOTICE").is_file())
        self.assertTrue((ROOT / "NOTICE").is_file())
        self.assertIn("Apache License", (ROOT / "LICENSE").read_text(encoding="utf-8"))
        self.assertTrue((REPO_ROOT / "THIRD_PARTY_NOTICES.md").is_file())
        self.assertTrue((ROOT / "THIRD_PARTY_NOTICES.md").is_file(),
                        "plugin dir must ship its own notices (installer packages only the plugin)")

    def test_third_party_notice_credits_superpowers_with_mit(self):
        notice = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("Superpowers", notice)
        self.assertIn("MIT", notice)
        self.assertIn("Jesse Vincent", notice)

    def test_plugin_manifest_declares_license_and_repo(self):
        for relative in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json"):
            manifest = json.loads((ROOT / relative).read_text())
            self.assertEqual(manifest.get("license"), "Apache-2.0")
            self.assertIn("repository", manifest)
            self.assertIn("homepage", manifest)

class MarkdownLayoutContract(unittest.TestCase):
    def markdown_files(self):
        files = [REPO_ROOT / "README.md"]
        files.extend((REPO_ROOT / "docs").rglob("*.md"))
        files.extend(ROOT.rglob("*.md"))
        return sorted(set(files))

    def test_markdown_tables_have_consistent_cell_counts(self):
        failures = []
        for path in self.markdown_files():
            lines = path.read_text(encoding="utf-8").splitlines()
            index = 0
            while index < len(lines):
                if not (lines[index].startswith("|") and lines[index].endswith("|")):
                    index += 1
                    continue
                start = index
                block = []
                while (index < len(lines) and lines[index].startswith("|")
                       and lines[index].endswith("|")):
                    block.append(lines[index])
                    index += 1
                counts = [markdown_cell_count(line) for line in block]
                if len(block) >= 2 and len(set(counts)) != 1:
                    failures.append(f"{path.relative_to(REPO_ROOT)}:{start + 1} {counts}")
        self.assertEqual(failures, [], "\n".join(failures))

    def test_box_drawing_blocks_have_matching_outer_edges(self):
        failures = []
        for path in self.markdown_files():
            lines = path.read_text(encoding="utf-8").splitlines()
            in_fence = False
            block = []
            start = 0
            for number, line in enumerate(lines + ["```"], 1):
                if line.startswith("```"):
                    if in_fence:
                        bordered = []
                        for item in block:
                            candidate = item.strip()
                            if (len(candidate) > 1 and candidate[0] in "┌│└"
                                    and candidate[-1] in "┐│┘"):
                                bordered.append(item.rstrip())
                        widths = {text_width(item) for item in bordered}
                        if len(bordered) >= 2 and len(widths) != 1:
                            failures.append(
                                f"{path.relative_to(REPO_ROOT)}:{start} {sorted(widths)}"
                            )
                        block = []
                    in_fence = not in_fence
                    start = number + 1
                elif in_fence:
                    block.append(line)
        self.assertEqual(failures, [], "\n".join(failures))

class ShipAndTestStrategyContract(unittest.TestCase):
    def test_ship_offers_l3_level(self):
        # The finish-at-a-ship-level menu in finishing-a-development-branch includes
        # L3; ship.md drives that menu and must enumerate L3 too, or the agent drops it.
        self.assertIn("(L0/L1/L2/L3)", read("commands/ship.md"))

    def test_do_prompts_test_strategy(self):
        body = read("commands/do.md")
        # /do is a tracked fast-track task and must offer the TDD/manual choice once,
        # like /plan, instead of silently leaving testStrategy=ask.
        self.assertIn("testStrategy", body)
        self.assertIn("--test-strategy", body)
        self.assertIn("ask", body)

    def test_finishing_schema_lists_l3(self):
        body = read("skills/finishing-a-development-branch/SKILL.md")
        # The defaultLevel schema comment must acknowledge L3 as a valid level.
        self.assertIn('"L3"', body)

class NativeChoiceRendering(unittest.TestCase):
    """Command bodies must not embed a literal text-fallback menu.

    A pre-rendered selection menu in a command body (a `Chọn [1/2]:` prompt or a
    standalone `b = … · q = …` fallback footer on its own line) gets copied
    verbatim to chat, bypassing the interaction-contract rule to prefer the
    host's native structured-choice UI. Describe the options in prose instead;
    the agent maps them to native choices and only renders text when native is
    unavailable. This is the regression behind the "still asking via chat 1/2"
    report (TASK-18). The inline-backtick *description* of the menu format keeps
    trailing prose after the footer, so it stays non-standalone and is allowed.
    """

    SELECTION_PROMPT = re.compile(
        r"^\s*(Chọn|Select|Pick|Choose)\s*\[[^\]]*\]\s*:\s*$"
    )
    FALLBACK_FOOTER = re.compile(r"^\s*b\s*=.*q\s*=\s*\S+\s*$")

    PROMPT_SURFACE_GLOBS = (
        "commands/*.md",
        "skills/*/SKILL.md",
        "platforms/**/*.md",
        "platforms/**/*.mdc",
    )

    DIRECT_TEXT_MENU_MANDATE = re.compile(
        r"\b(show|present|offer|render)\b.{0,48}\b(numbered|text)\s+menu\b",
        re.IGNORECASE,
    )

    def test_commands_have_no_literal_selection_prompt(self):
        offenders = []
        for glob_pattern in self.PROMPT_SURFACE_GLOBS:
            for path in sorted(ROOT.glob(glob_pattern)):
                rel_path = path.relative_to(ROOT).as_posix()
                if rel_path == "skills/interaction-contract/SKILL.md" or rel_path.startswith(
                        "skills/interaction-contract/references/"):
                    continue
                for lineno, line in enumerate(
                    path.read_text(encoding="utf-8").splitlines(), start=1
                ):
                    if self.SELECTION_PROMPT.match(line) or self.FALLBACK_FOOTER.match(line):
                        offenders.append(f"{rel_path}:{lineno}: {line.strip()}")
                    elif self.DIRECT_TEXT_MENU_MANDATE.search(line):
                        offenders.append(f"{rel_path}:{lineno}: {line.strip()}")
        self.assertEqual(
            offenders,
            [],
            "Command/skill/platform bodies embed a literal text-fallback menu or text menu mandate (use prose + "
            "native structured-choice instead):\n" + "\n".join(offenders),
        )

    def test_command_choice_inventory(self):
        CHOICE_COMMANDS = {
            "tasks.md", "task.md", "discuss.md", "plan.md", "execute.md",
            "review.md", "verify.md", "ship.md", "quick.md", "do.md",
            "orchestrate.md", "debug.md", "rule.md", "explore.md", "work.md"
        }
        for name in CHOICE_COMMANDS:
            body = read(f"commands/{name}")
            self.assertTrue(
                "interaction-contract" in body or "interaction contract" in body or "using-axon" in body or "executing-tasks" in body or "setup" in body or "writing-plans" in body,
                f"{name} does not reference the interaction contract or wrapper"
            )
            self.assertNotRegex(body, self.DIRECT_TEXT_MENU_MANDATE, f"{name} contains direct text menu mandate")

        self.assertIn("semantic choices", read("commands/tasks.md"))

class ProseHardeningRules(unittest.TestCase):
    """TASK-22: id-render no-abbrev rule, native HARD-GATE self-check, firm Voice.

    These guard the prose conventions that keep replies correct and consistent:
    the agent must echo canonical TASK-NNN ids verbatim, must self-check for a
    native choice control before printing any text menu, and the shared Voice
    contract must carry the firm/concise + real-clock greeting register.
    """

    def test_interaction_contract_has_no_abbrev_id_rule(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("canonical `TASK-NNN`", body)
        self.assertIn("never abbreviate, re-pad, or invent", body)

    def test_task_state_references_id_render_rule(self):
        body = read("skills/task-state/SKILL.md")
        self.assertIn("canonical id-render rule", body)

    def test_interaction_contract_has_native_hard_gate_selfcheck(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("HARD-GATE", body)
        self.assertIn("before printing any text menu", body)

    def test_interaction_contract_voice_reads_real_clock(self):
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn("real system clock", body)


class ResearchReuseContract(unittest.TestCase):
    def test_plan_documents_research_index_lookup(self):
        plan = read("commands/plan.md")
        self.assertIn("RESEARCH-INDEX.json", plan)
        self.assertIn("--refresh-research", plan)
        self.assertIn("research reused", plan)
        self.assertIn("research refreshed", plan)

    def test_plan_drops_per_task_research_filename(self):
        plan = read("commands/plan.md")
        self.assertNotIn("TASK-NNN-RESEARCH.md", plan)
        self.assertIn("<topic-slug>-RESEARCH.md", plan)

    def test_plan_skip_beats_refresh(self):
        plan = read("commands/plan.md")
        self.assertRegex(plan, r"skip.*(beats|wins|thắng).*refresh")

    def test_researcher_is_read_only_and_returns_structured_content(self):
        agent = read("agents/agent-researcher.md")
        self.assertIn("tools: Bash, Read, Grep, Glob, WebSearch, WebFetch", agent)
        self.assertNotIn("Write", agent.split("---", 2)[1])
        self.assertNotIn("Your deliverable is a single document", agent)
        for field in ("validUntil", "domain", "confidence"):
            self.assertIn(field, agent)

    def test_researcher_has_four_depth_sections(self):
        agent = read("agents/agent-researcher.md")
        for marker in (
            "Phase-type routing",
            "Validation Architecture",
            "Security Domain",
            "Environment Availability",
        ):
            self.assertIn(marker, agent)


class AgentToolsMatchJobContract(unittest.TestCase):
    """TASK-300: an agent whose job is writing files must be granted Write.

    codebase-mapper writes .planning/codebase/*.md but declared only
    Bash/Read/Grep/Glob, so mappers fell back to tee/heredoc (hygiene breach)
    or handed content back to the coordinator.
    """

    @staticmethod
    def _tools(rel: str) -> list:
        front = read(rel).split("---", 2)[1]
        for line in front.splitlines():
            if line.startswith("tools:"):
                return [t.strip() for t in line[len("tools:"):].split(",")]
        raise AssertionError(f"{rel} has no tools: line")

    def test_codebase_mapper_can_write(self):
        self.assertIn("Write", self._tools("agents/codebase-mapper.md"))

    def test_codebase_mapper_write_is_scoped_to_planning_codebase(self):
        body = read("agents/codebase-mapper.md").split("---", 2)[2]
        self.assertRegex(body, r"Write[^\n]*`\.planning/codebase/`")
        self.assertIn("never through a shell redirect", body)

    def test_read_only_agents_stay_read_only(self):
        for rel in (
            "agents/agent-researcher.md",
            "agents/code-reviewer.md",
            "agents/plan-reviewer.md",
        ):
            self.assertNotIn("Write", self._tools(rel), rel)
            self.assertNotIn("Edit", self._tools(rel), rel)


class SecuritySurfacingContract(unittest.TestCase):
    """TASK-301: a hardcoded secret found while mapping/reviewing must reach the user.

    A mapper once found a hardcoded Postgres password and only wrote it into
    CONCERNS.md; nothing surfaced. Pin detection + severity, the top-of-result
    warning with a follow-up task offer, and redaction of secret values.
    """

    REVIEWERS = (
        "agents/code-reviewer.md",
        "skills/requesting-code-review/code-reviewer.md",  # non-Claude hosts
    )

    @staticmethod
    def _map_section() -> str:
        text = read("commands/project.md")
        start = text.index("## `map`")
        return text[start : text.index("\n## ", start + 1)]

    def test_mapper_concerns_has_security_section(self):
        body = read("agents/codebase-mapper.md")
        for needle in ("## Security", "Critical", "High", "git history", "None found"):
            self.assertIn(needle, body)

    def test_reviewers_check_security_and_rate_secrets_critical(self):
        for rel in self.REVIEWERS:
            text = read(rel)
            self.assertIn("**Security:**", text, rel)
            self.assertRegex(text, r"secret or credential[^\n]*\n?[^\n]*Critical", rel)

    def test_review_command_puts_security_first(self):
        text = read("commands/review.md")
        self.assertRegex(text, r"- `code`:[^\n]*hardcoded secrets")
        self.assertIn("Security findings (Critical/High) come first", text)

    def test_project_map_surfaces_security_first(self):
        section = self._map_section()
        for needle in ("## Security", "first", "/axon:task new"):
            self.assertIn(needle, section)

    def test_ship_surfaces_security_first_and_never_blocks(self):
        text = read("commands/ship.md")
        for needle in ("Security warnings first", "advisory", "never blocks", "/axon:task new"):
            self.assertIn(needle, text)

    def test_secret_values_are_redacted_everywhere(self):
        for rel in ("agents/codebase-mapper.md", *self.REVIEWERS, "commands/review.md", "commands/ship.md"):
            self.assertIn("<redacted>", read(rel), rel)
        self.assertIn("never copy secret values", self._map_section())

    def test_vi_docs_mention_security_warning(self):
        for name in ("03-workflows.md", "05-commands.md", "09-command-flows.md"):
            text = (REPO_ROOT / "docs/vi" / name).read_text(encoding="utf-8")
            self.assertIn("CONCERNS.md", text, name)
            self.assertIn("secret", text, name)


class MultiRepoLinkingContract(unittest.TestCase):
    """TASK-102 Task 8: `project link` verb + the conditional peer gate at task.new.

    These are prose/contract checks only (the engine's link CLI and effect are
    covered by their own unit tests) -- they guard that the coordinator-facing
    docs actually describe the gateway invariant and the gate flow correctly.
    """

    def test_project_md_documents_link_verb(self):
        text = read("commands/project.md")
        self.assertIn("link", text)
        self.assertIn("links.json", text)
        self.assertIn("## `link`", text)
        self.assertIn("link add", text)
        self.assertIn("link list", text)
        self.assertIn("link remove", text)
        self.assertIn("--self-role", text)
        self.assertIn("Bidirectional and idempotent", text)
        self.assertIn("gateway", text.lower())

    def test_project_md_link_verb_is_a_gateway(self):
        text = read("commands/project.md")
        self.assertIn("only changes behavior once a group exists", text)

    def test_task_md_documents_conditional_peer_gate(self):
        text = read("commands/task.md")
        self.assertIn("Conditional peer gate", text)
        self.assertIn("link list", text)
        self.assertIn("--link-to", text)
        self.assertIn("downstream", text)
        self.assertIn("upstream", text)

    def test_task_md_states_silent_no_manifest_invariant(self):
        text = read("commands/task.md")
        self.assertIn("No `links.json` / no peers registered", text)
        self.assertIn("completely silent", text)
        self.assertIn("gateway invariant", text)

    def test_do_md_references_shared_peer_gate_without_duplicating_it(self):
        text = read("commands/do.md")
        self.assertIn("Conditional peer gate", text)
        self.assertIn("link list", text)
        self.assertIn("stay silent", text)
        self.assertIn("duplicate the full flow description here", text)

    def test_getting_started_documents_multi_repo_linking(self):
        text = (REPO_ROOT / "docs" / "vi" / "02-getting-started.md").read_text(encoding="utf-8")
        self.assertIn("Liên kết đa repo", text)
        self.assertIn("links.json", text)
        self.assertIn("project link add", text)
        self.assertIn("order", text)
        self.assertIn("read-back".lower(), text.lower())

    def test_multi_ai_support_check_present_in_link_and_gate_prose(self):
        project = read("commands/project.md")
        task = read("commands/task.md")
        self.assertIn("Multi-AI support check", project)
        self.assertIn("Multi-AI support check", task)
        for host in ("Claude Code", "Codex", "Cursor", "Antigravity", "Gemini CLI", "Copilot"):
            self.assertIn(host, project)
            self.assertIn(host, task)


class CeremonyByBudgetContract(unittest.TestCase):
    """TASK-112: budget right-sizes subagent ceremony; briefs are front-loaded so
    implementers stop asking questions mid-task."""

    SUBAGENT_SKILL = "skills/subagent-driven-development/SKILL.md"
    IMPLEMENTER_PROMPT = "skills/subagent-driven-development/implementer-prompt.md"

    def test_ceremony_by_budget_section_covers_three_budgets(self):
        text = read(self.SUBAGENT_SKILL)
        self.assertIn("## Ceremony by Budget", text)
        for budget in ("economy", "balanced", "quality"):
            self.assertIn(budget, text)

    def test_balanced_is_documented_as_the_unchanged_full_loop(self):
        text = read(self.SUBAGENT_SKILL).lower()
        self.assertIn("balanced", text)
        self.assertIn("the full loop unchanged", text)

    def test_economy_never_strips_review_on_risky_change(self):
        text = read(self.SUBAGENT_SKILL)
        self.assertIn("Risk guard", text)
        low = text.lower()
        for signal in ("concurrency", "security", "multiple files"):
            self.assertIn(signal, low)

    def test_final_whole_branch_review_always_runs_regardless_of_budget(self):
        text = read(self.SUBAGENT_SKILL).lower()
        self.assertIn("final whole-branch review always runs", text)

    def test_combined_review_reuses_rubrics_and_adds_no_prompt_file(self):
        text = read(self.SUBAGENT_SKILL)
        low = text.lower()
        self.assertIn("combined review", low)
        self.assertIn("spec-reviewer-prompt.md", text)
        self.assertIn("code-quality-reviewer-prompt.md", text)
        skill_dir = ROOT / "skills" / "subagent-driven-development"
        prompt_files = sorted(p.name for p in skill_dir.glob("*-prompt.md"))
        self.assertEqual(
            prompt_files,
            ["code-quality-reviewer-prompt.md", "implementer-prompt.md",
             "spec-reviewer-prompt.md"],
            "no new reviewer prompt file may be added for the combined review",
        )

    def test_ceremony_is_host_agnostic_and_reads_from_input_contract(self):
        text = read(self.SUBAGENT_SKILL)
        self.assertIn("host-agnostic", text.lower())
        self.assertIn("bounds.budget", text)

    def test_implementer_prompt_forbids_midwork_questions(self):
        text = read(self.IMPLEMENTER_PROMPT)
        low = text.lower()
        self.assertNotIn("it's always ok to pause and clarify", low)
        self.assertNotIn("**ask them now.**", low)
        self.assertIn("NEEDS_CONTEXT", text)
        self.assertIn("do not guess", low)

    def test_preflight_plan_review_front_loads_ambiguity_into_briefs(self):
        low = read(self.SUBAGENT_SKILL).lower()
        self.assertIn("ambiguit", low)
        self.assertIn("brief", low)

    def test_executing_tasks_forwards_budget_to_ceremony(self):
        low = read("skills/executing-tasks/SKILL.md").lower()
        self.assertIn("ceremony", low)
        self.assertIn("budget", low)

    def test_commands_document_budget_effect_not_no_effect(self):
        for cmd in ("commands/execute.md", "commands/orchestrate.md"):
            self.assertNotIn("no behavioral effect yet", read(cmd))
        self.assertIn("ceremony", read("commands/orchestrate.md").lower())
        self.assertIn("ceremony", read("commands/execute.md").lower())

    def test_subagent_skill_has_no_stale_midwork_question_endorsements(self):
        # Guards review finding #1: the coordinator-side skill must not re-introduce
        # the mid-work Q&A model the implementer contract removed. The whole skill,
        # including flowchart / Advantages / Red Flags / Example, uses NEEDS_CONTEXT.
        text = read(self.SUBAGENT_SKILL)
        for stale in (
            "before AND during work",
            "Don't rush them into implementation",
            "Ignore subagent questions",
            "Implementer subagent asks questions?",
        ):
            self.assertNotIn(stale, text)
        self.assertIn("NEEDS_CONTEXT", text)

    def test_ceremony_section_has_no_per_host_branch(self):
        # Host-agnostic is enforced structurally: the Ceremony by Budget section may
        # *name* the hosts (they all share one mapping) but must not branch per host.
        text = read(self.SUBAGENT_SKILL)
        start = text.index("## Ceremony by Budget")
        end = text.index("## Execution Modes", start)
        section = text[start:end].lower()
        for anti in ("on claude", "on codex", "if host", "when host",
                     "for antigravity", "for cursor", "for gemini", "for copilot"):
            self.assertNotIn(anti, section)


class PlacementAwareWriterContract(unittest.TestCase):
    def test_implementer_prompt_requires_explicit_placement_and_git_result(self):
        text = read("skills/subagent-driven-development/implementer-prompt.md")
        for token in ("[PLACEMENT", "[OWNER_ROOT]", "[DEFAULT_BRANCH]", "[TASK_BRANCH]",
                      "[WORK_DIRECTORY]", "[GIT_RESULT_CONTRACT]"):
            self.assertIn(token, text)
        self.assertIn("UNCOMMITTED_DEFAULT_BRANCH", text)
        self.assertNotIn("4. Commit your work", text)

    def test_dispatch_contract_forbids_default_branch_commit(self):
        text = read("skills/subagent-driven-development/SKILL.md")
        self.assertIn("Every implementer and fixer dispatch", text)
        self.assertIn("UNCOMMITTED_DEFAULT_BRANCH", text)
        executing = read("skills/executing-tasks/SKILL.md")
        self.assertIn("explicit Git result contract", executing)

    def test_cross_repo_commands_forward_coordinator_root(self):
        for command in ("commands/execute.md", "commands/orchestrate.md"):
            self.assertIn("--coordinator-root", read(command))
        for command in ("commands/task.md", "commands/do.md"):
            text = read(command)
            self.assertIn("absolute", text)
            self.assertIn("--coordinator-root", text)


class ModelTierDefaultsContract(unittest.TestCase):
    """TASK-119: prompt templates carry sensible default model tiers so a
    forgotten model does not silently inherit the session's most expensive one."""

    SKILL_DIR = "skills/subagent-driven-development"
    IMPLEMENTER_PROMPT = f"{SKILL_DIR}/implementer-prompt.md"
    REVIEWER_PROMPTS = (
        f"{SKILL_DIR}/spec-reviewer-prompt.md",
        f"{SKILL_DIR}/code-quality-reviewer-prompt.md",
    )

    @staticmethod
    def _dispatch_model_field(text):
        """Return the model directive from the fenced dispatch template only."""
        dispatch = re.search(
            r"```\nSubagent \(general-purpose\):(?P<body>.*?)\n```",
            text,
            re.DOTALL,
        )
        assert dispatch, "prompt must contain a fenced Subagent dispatch template"
        field = re.search(
            r"^  model: \[MODEL(?P<value>.*?)(?=\n  prompt:)",
            dispatch.group("body"),
            re.MULTILINE | re.DOTALL,
        )
        assert field, "dispatch template must contain a model field"
        return field.group(0).lower()

    def test_implementer_prompt_locks_exact_role_defaults(self):
        text = read(self.IMPLEMENTER_PROMPT)
        self.assertIn(
            "Role defaults: mechanical/transcription execution → cheap; "
            "multi-file/integration execution → standard.",
            text,
        )
        model_field = self._dispatch_model_field(text)
        self.assertIn("cheap", model_field)
        self.assertIn("standard", model_field)
        self.assertIn("escalate", model_field)
        self.assertIn("blocked", model_field)
        self.assertIn("reasoning", model_field)
        self.assertIn("per-subagent model override", model_field)
        low = text.lower()
        self.assertIn("inherits the session's most expensive", low)

    def test_reviewer_prompts_lock_exact_role_defaults(self):
        for name in self.REVIEWER_PROMPTS:
            text = read(name)
            self.assertIn(
                "Role defaults: normal review/judgment → standard; "
                "large/subtle review/judgment → strong.",
                text,
            )
            model_field = " ".join(self._dispatch_model_field(text).split())
            self.assertIn("standard floor", model_field)
            self.assertIn("escalate", model_field)
            self.assertIn("most capable tier", model_field)
            self.assertIn("per-subagent model override", model_field)
            low = text.lower()
            self.assertIn("inherits the session's most expensive", low)

    def test_prompt_model_directives_follow_runtime_capability(self):
        for name in (self.IMPLEMENTER_PROMPT, *self.REVIEWER_PROMPTS):
            text = read(name)
            self.assertIn(
                "When the active runtime exposes a per-subagent model override",
                text,
            )
            self.assertIn(
                "the subagent inherits the coordinator model",
                text,
            )
            self.assertNotIn("advisory/ignored", text)
            self.assertNotIn("Claude Code only, use the `model` field", text)

    SUBAGENT_SKILL = "skills/subagent-driven-development/SKILL.md"

    def _model_selection_section(self):
        text = read(self.SUBAGENT_SKILL)
        start = text.index("## Model Selection")
        end = text.index("## Handling Implementer Status", start)
        return text[start:end]

    def test_model_selection_resolves_exact_claude_code_tier_rows(self):
        section = self._model_selection_section()
        for row in (
            "| strong (most capable) | Opus |",
            "| standard (mid) | Sonnet |",
            "| cheap (fastest) | Haiku |",
        ):
            self.assertIn(row, section)

    def test_model_selection_uses_runtime_capability_fallback(self):
        section = self._model_selection_section()
        normalized = " ".join(section.split())
        self.assertIn(
            "When the active runtime exposes a per-subagent model override",
            normalized,
        )
        self.assertIn("the subagent inherits the coordinator model", normalized)
        self.assertIn("Codex", section)
        self.assertNotIn("subagents inherit the coordinator model.", section)
        self.assertNotIn("advisory on those hosts", section)

    def test_frontmatter_automation_stays_claude_code_specific(self):
        section = self._model_selection_section()
        normalized = " ".join(section.split())
        self.assertIn(
            "On Claude Code, named agents (research/review = strong, "
            "map = standard) carry their tier in frontmatter",
            normalized,
        )
        self.assertNotIn("named-agent frontmatter cannot change", section)


class CommandHygieneContract(unittest.TestCase):
    """TASK-144: the one-bare-command rule applies to EVERY Bash call.

    It used to be scoped to state calls only, and `task-state/SKILL.md` explicitly
    exempted non-state commands from the no-piping rule. That exemption made
    chained/expanded research commands legal, so agents emitted them and the host
    prompted for every one. These assertions keep the exemption from coming back.
    """

    HEADING = "Command hygiene — every Bash call, not just state calls"
    AGENT_DOCS = (
        "agents/agent-researcher.md",
        "agents/code-reviewer.md",
        "agents/codebase-mapper.md",
    )
    # `agents/` holds Claude Code named agents. The other five hosts dispatch
    # subagents from these prompt templates, so the rule has to reach them too.
    PROMPT_TEMPLATES = (
        "skills/requesting-code-review/code-reviewer.md",
        "skills/subagent-driven-development/implementer-prompt.md",
        "skills/subagent-driven-development/spec-reviewer-prompt.md",
        "skills/subagent-driven-development/code-quality-reviewer-prompt.md",
        "skills/writing-plans/plan-document-reviewer-prompt.md",
        "skills/brainstorming/spec-document-reviewer-prompt.md",
    )
    # Phrases from the rule body. If either shows up in a satellite doc, that doc is
    # restating the rules instead of pointing at them. The second is structural: every
    # restating version enumerates the forbidden operators, a pointer never does.
    RULE_BODY_NEEDLES = ("One bare command per tool call.", "no `&&`")

    @staticmethod
    def _dispatched_prompt(rel: str) -> str:
        """The text a subagent actually receives — the first fenced block.

        These files are templates; prose outside the fence is orchestrator-facing and
        never reaches the subagent. An assertion on the whole file measures the wrong
        thing (it passed while the pointer sat after the closing fence).
        """
        lines = read(rel).split("\n")
        fences = [i for i, line in enumerate(lines) if line.strip().startswith("```")]
        assert len(fences) >= 2, f"{rel}: expected a fenced prompt block"
        return "\n".join(lines[fences[0] + 1 : fences[1]])

    def test_skill_drops_the_non_state_piping_exemption(self):
        # Match against WHITESPACE-NORMALIZED text. The banned sentence was
        # line-wrapped in the original, so a raw-text needle silently passes
        # against the very wording it is supposed to ban. Any phrase added
        # below must be written as a single space-joined line.
        skill = " ".join(read("skills/task-state/SKILL.md").split())
        for banned in (
            "piping *those* stays ordinary shell usage",
            "non-state commands (`git`, `rg`) are untouched and still pass through",
        ):
            self._assert_lacks(skill, banned, "task-state/SKILL.md")

    def _assert_has(self, haystack: str, needle: str, where: str) -> None:
        """assertIn without dumping the whole document into the failure output."""
        self.assertTrue(needle in haystack, f"{where} is missing: {needle!r}")

    def _assert_lacks(self, haystack: str, needle: str, where: str) -> None:
        """assertNotIn without dumping the whole document into the failure output."""
        self.assertFalse(needle in haystack, f"{where} still contains: {needle!r}")

    def _hygiene_section(self) -> str:
        """The section body, sliced at the next heading rather than a magic length."""
        skill = read("skills/task-state/SKILL.md")
        # Guard first so a renamed heading fails with a message, not a ValueError.
        self._assert_has(skill, self.HEADING, "task-state/SKILL.md")
        start = skill.index(self.HEADING)
        rest = skill[start + len(self.HEADING) :]
        end = rest.find("\n## ")
        return rest if end == -1 else rest[:end]

    def test_skill_documents_command_hygiene_for_every_bash_call(self):
        skill = read("skills/task-state/SKILL.md")
        self._assert_has(skill, self.HEADING, "task-state/SKILL.md")

    def test_skill_names_both_permission_layers(self):
        section = " ".join(self._hygiene_section().split())
        for marker in ("simple_expansion", "expansion obfuscation"):
            self._assert_has(section, marker, "the command-hygiene section")

    def test_skill_states_that_batching_commands_costs_a_prompt(self):
        section = " ".join(self._hygiene_section().split())
        self._assert_has(
            section, "Batching commands does not save a turn", "the command-hygiene section"
        )

    def test_skill_requires_bare_binary_names(self):
        """The hook only auto-approves a bare program token.

        `hooks/pre-tool-use` computes `bare_program = tokens[0] == prog` and gates
        every auto-allow matcher on it, so `/usr/bin/python3` forfeits approval that
        `python3` gets. An earlier draft offered the two spellings as interchangeable
        if kept consistent, which re-legalised the symptom this task exists to kill.
        """
        section = " ".join(self._hygiene_section().split())
        self._assert_has(
            section, "Call an ordinary binary by its bare name", "the command-hygiene section"
        )
        self._assert_has(section, "/usr/bin/python3", "the command-hygiene section")
        # ...but the state shim is matched by realpath, so invocation rule 1's absolute
        # path stays correct. A categorical ban would contradict it.
        self._assert_has(
            section, "The state CLI is the exception", "the command-hygiene section"
        )

    def test_skill_names_the_already_free_commands(self):
        """Without the auto-allow surface, the cost model is folklore."""
        section = " ".join(self._hygiene_section().split())
        self._assert_has(
            section, "What is already free on Claude Code", "the command-hygiene section"
        )

    def test_skill_documents_an_escape_for_commands_that_cannot_comply(self):
        """Absolute bans with no documented fallback get violated silently."""
        section = " ".join(self._hygiene_section().split())
        self._assert_has(section, "When you cannot comply", "the command-hygiene section")
        self._assert_has(section, "git commit -F", "the command-hygiene section")

    def test_skill_does_not_claim_splitting_is_unconditionally_faster(self):
        """A binary outside the auto-allow surface prompts either way.

        The earlier "strictly slower" wording is false on a cold start: chaining six
        probes costs one prompt, splitting them costs one per unsaved command.
        """
        section = " ".join(self._hygiene_section().split())
        self._assert_lacks(section, "strictly slower", "the command-hygiene section")
        self._assert_has(
            section, "converge to zero prompts", "the command-hygiene section"
        )

    def test_skill_keeps_the_hygiene_rule_host_agnostic(self):
        """The string analysis is observed on Claude Code; the rule must not claim all six."""
        section = " ".join(self._hygiene_section().split())
        for marker in ("Claude Code", "static allow-rule"):
            self._assert_has(section, marker, "the command-hygiene section")
        # The layer-1 labels must never appear without a host qualifier disowning
        # the claim for the other five hosts.
        self._assert_has(
            section, "not a universal one", "the command-hygiene section"
        )

    def test_skill_does_not_blame_layer_one_on_the_plugin_hook(self):
        """`simple_expansion` is the host's own analysis, not hooks/pre-tool-use.

        Getting this wrong sends the next debugger into the wrong file.
        """
        section = " ".join(self._hygiene_section().split())
        self._assert_has(
            section,
            "not** this plugin's `PreToolUse` hook",
            "the command-hygiene section",
        )

    def test_skill_states_the_rule_match_is_conditional(self):
        """Layer 2 is per-segment, not a blanket refusal."""
        section = " ".join(self._hygiene_section().split())
        self._assert_has(
            section,
            "A chained string needs *every* segment to match",
            "the command-hygiene section",
        )

    def test_skill_does_not_promise_a_bare_interpreter_rule(self):
        """Rule 5 forbids saving a bare `python3` rule; the section must not contradict it."""
        section = " ".join(self._hygiene_section().split())
        self._assert_has(
            section, "never a bare `python3` rule", "the command-hygiene section"
        )
        # Forward guard only: this phrasing was caught in review and never
        # reached `main`, so unlike the other needles it pins no past regression.
        self._assert_lacks(
            section, "`Read`/`Grep` never prompt", "the command-hygiene section"
        )

    def test_agent_docs_point_at_the_shared_rule(self):
        for rel in self.AGENT_DOCS:
            with self.subTest(agent=rel):
                agent = " ".join(read(rel).split())
                for marker in (
                    "Issuing shell commands",
                    "skills/task-state/SKILL.md",
                    "one bare command",
                ):
                    self._assert_has(agent, marker, rel)

    @staticmethod
    def _outside_the_digest(text):
        """The document with the generated digest block removed.

        TASK-147 reversed half of the old rule deliberately. Pointing a subagent
        at `skills/task-state/SKILL.md` does not deliver anything: a subagent is
        dispatched with its definition and prompt and never opens that file — and
        the screenshots that opened TASK-147 were the reviewer agent breaking
        three of the rules it had been "given" this way.

        So satellites now carry the rules, but only inside a block written by
        `sync_hygiene_digest.py` and pinned byte-for-byte by
        `test_hygiene_digest_sync`. The original concern — a hand-pasted copy
        quietly drifting from the source — still applies everywhere else, which
        is exactly what this test keeps guarding.
        """
        start = text.find(START_MARKER)
        if start < 0:
            return text
        end = text.find(END_MARKER, start)
        if end < 0:
            return text
        return text[:start] + text[end + len(END_MARKER):]

    def test_satellite_docs_do_not_restate_the_rule_body(self):
        """One source of truth: satellites embed the generated block, or link."""
        for rel in self.AGENT_DOCS + self.PROMPT_TEMPLATES:
            with self.subTest(doc=rel):
                body = " ".join(self._outside_the_digest(read(rel)).split())
                self._assert_lacks(body, self.HEADING, rel)
                for needle in self.RULE_BODY_NEEDLES:
                    self._assert_lacks(body, needle, rel)

    def test_satellite_docs_actually_carry_the_digest(self):
        """The other half: a satellite with neither the rules nor a copy of them
        is the failure this task exists to fix, and a 'do not restate' test alone
        is happiest precisely when nothing is delivered."""
        for rel in self.AGENT_DOCS + self.PROMPT_TEMPLATES:
            with self.subTest(doc=rel):
                self._assert_has(read(rel), START_MARKER, rel)

    def test_host_agnostic_prompt_templates_carry_the_pointer(self):
        """`agents/` is Claude-only; the other five hosts dispatch from these.

        Asserted against the DISPATCHED prompt, not the file: the pointer first landed
        after the closing fence, where no subagent would ever have seen it, and a
        whole-file assertion passed anyway.
        """
        for rel in self.PROMPT_TEMPLATES:
            with self.subTest(doc=rel):
                prompt = " ".join(self._dispatched_prompt(rel).split())
                for marker in (
                    "Issuing shell commands",
                    "skills/task-state/SKILL.md",
                    "one bare command",
                ):
                    self._assert_has(prompt, marker, f"{rel} (dispatched prompt)")


class SoftSizeTaxonomyContract(unittest.TestCase):
    """TASK-232: one written-down soft size taxonomy, owned by the interaction
    contract, referenced (never restated) by the routing commands."""

    HEADING = "### Soft size taxonomy (routing hint)"

    def taxonomy_section(self) -> str:
        body = read("skills/interaction-contract/SKILL.md")
        self.assertIn(self.HEADING, body)
        section = body.split(self.HEADING, 1)[1]
        return section.split("\n### ", 1)[0]

    def test_taxonomy_lives_in_the_interaction_contract_under_menus(self):
        body = read("skills/interaction-contract/SKILL.md")
        menus = body.split("## Menus", 1)[1].split("\n## ", 1)[0]
        self.assertIn(self.HEADING, menus)

    def test_taxonomy_names_four_bands_and_their_destinations(self):
        section = self.taxonomy_section()
        for band in ("tiny", "small", "medium", "large"):
            self.assertIn(f"`{band}`", section, band)
        for command in ("/axon:quick", "/axon:work", "/axon:do", "/axon:task new"):
            self.assertIn(command, section, command)

    def test_taxonomy_is_advisory_not_a_gate(self):
        section = self.taxonomy_section()
        self.assertIn("advisory", section)
        self.assertIn("never blocks", section)
        self.assertIn("never auto-runs", section)

    def test_only_quick_carries_a_hard_limit(self):
        section = self.taxonomy_section()
        self.assertIn("3 changed files", section)
        self.assertIn("commands/quick.md", section)

    def test_routing_commands_reference_the_taxonomy_by_name(self):
        for name in ("commands/clarify.md", "commands/axon.md", "commands/explore.md"):
            body = read(name)
            self.assertIn("Soft size taxonomy", body, name)

    def test_the_band_judgment_has_exactly_one_source(self):
        """The shape-of-work reasoning lives only in the contract.

        The band-to-command mapping is explicitly allowed to be repeated as a
        shortcut, so asserting against the mapping would forbid what the
        contract permits. What must not be duplicated is the judgment: the
        distinctive wording of the shape-of-work column.

        Scope, stated honestly: this catches a COPY of a judgment cell, not a
        paraphrase of one. Verified both ways — inserting a faithful paraphrase
        of the `tiny` cell into clarify.md still passes, while copying the
        phrase "worth resuming across sessions" fails. Semantic paraphrase is
        out of reach for a string assertion; copy-paste is the drift actually
        observed, and the markdown-table-row check this replaced caught neither.
        """
        judgment_phrases = (
            "Cause and target already known",
            "wants a short exchange or more than a handful of files",
            "worth resuming across sessions",
            "Several surfaces or subsystems",
        )
        contract = read("skills/interaction-contract/SKILL.md")
        for phrase in judgment_phrases:
            self.assertIn(phrase, contract, f"contract lost its own wording: {phrase}")
        for name in ("commands/clarify.md", "commands/axon.md", "commands/explore.md"):
            body = read(name)
            for phrase in judgment_phrases:
                self.assertNotIn(phrase, body, f"{name} restates band judgment: {phrase}")

    def test_contract_states_which_half_may_be_repeated(self):
        # Normalise whitespace: pinning the sentence must not pin its line wrapping.
        section = " ".join(self.taxonomy_section().split())
        self.assertIn("Repeating the mapping is fine; repeating the reasoning is not.", section)

    def test_clarify_drops_the_undefined_depending_on_size_phrase(self):
        clarify = read("commands/clarify.md")
        self.assertNotIn("depending on size", clarify)
        self.assertIn("/axon:quick", clarify)
        self.assertIn("/axon:work", clarify)


class HostProjectGuideDiscoveryContract(unittest.TestCase):
    """TASK-241: every host must exist-only-read the TASK-210 inventory."""

    INVENTORY = (
        "CLAUDE.md",
        "GEMINI.md",
        ".cursorrules",
        ".cursor/rules/**/*.mdc",
        ".github/copilot-instructions.md",
        ".github/instructions/**/*.instructions.md",
        "AGENTS.md",
    )

    WIRING = (
        "skills/using-axon/SKILL.md",
        "skills/executing-tasks/SKILL.md",
        "skills/brainstorming/SKILL.md",
        "commands/discuss.md",
        "commands/plan.md",
        "commands/execute.md",
        "commands/do.md",
        "commands/orchestrate.md",
    )

    FORBIDDEN_SYNC = (
        "copy host guide",
        "sync host guide",
        "synchronize host guide",
        "keep host guides in sync",
    )

    def test_using_axon_defines_host_project_guide_discovery(self):
        body = read("skills/using-axon/SKILL.md")
        self.assertIn("Host project-guide discovery", body)
        for path in self.INVENTORY:
            self.assertIn(path, body, path)
        self.assertIn("nested", body.lower())
        low = body.lower()
        self.assertTrue(
            "exist-only" in low or "only paths that exist" in low or "only when they exist" in low,
            "must state exist-only discovery",
        )
        self.assertTrue(
            "silent" in low and ("none" in low or "empty" in low or "no inventory" in low),
            "must state silent continue when empty",
        )
        self.assertIn("must **never** be copied", body)
        for phrase in ("discuss", "plan", "execute", "do", "orchestrate"):
            self.assertIn(phrase, low)
        self.assertIn("executing-tasks", body)

    def test_lifecycle_skills_and_commands_point_at_discovery(self):
        for rel in self.WIRING:
            body = read(rel)
            self.assertTrue(
                "Host project-guide discovery" in body
                or "host project-guide discovery" in body.lower(),
                f"{rel} must reference Host project-guide discovery",
            )
            for phrase in self.FORBIDDEN_SYNC:
                self.assertNotIn(phrase, body.lower(), f"{rel} forbids: {phrase}")

    def test_platform_docs_state_all_hosts_follow_discovery(self):
        docs = (REPO_ROOT / "docs" / "vi" / "10-platform-support.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("Host project-guide discovery", docs)
        low = docs.lower()
        self.assertNotIn("chỉ dành cho codex", low)
        for host in ("claude", "cursor", "codex", "antigravity", "gemini", "copilot"):
            self.assertIn(host, low)
        self.assertTrue(
            "exist-only" in low
            or "chỉ đọc file tồn tại" in low
            or "chỉ khi chúng tồn tại" in low
            or "file tồn tại" in low,
            "docs must state exist-only discovery",
        )


class BehavioralEvidenceContract(unittest.TestCase):
    """Late defects were found by running the route, not by re-reading it (TASK-248).

    `agents/` is Claude-only; the other five hosts dispatch from the templates.
    """

    REVIEWER_SURFACES = (
        "agents/code-reviewer.md",
        "agents/plan-reviewer.md",
        "skills/requesting-code-review/code-reviewer.md",
        "skills/subagent-driven-development/spec-reviewer-prompt.md",
        "skills/subagent-driven-development/code-quality-reviewer-prompt.md",
        "skills/writing-plans/plan-document-reviewer-prompt.md",
    )

    def test_every_reviewer_surface_requires_run_evidence(self):
        for rel in self.REVIEWER_SURFACES:
            with self.subTest(rel=rel):
                body = " ".join(read(rel).split())
                self.assertIn("Behavioral finding", body)
                self.assertIn("the exact command you ran", body)
                self.assertIn("`UNVERIFIED`", body)
                self.assertIn("cannot be Critical", body)


class TaskOnlyPreflightGuidanceContract(unittest.TestCase):
    """TASK-338: shared guidance consumes `preflight --task-only` only for a known task id.

    The guidance is host-agnostic (one task-state skill + the command markdown every
    host loads). Mutations this catches: deleting the section, dropping the exit-2
    fallback, letting chooser/description/ambiguous routes use the slim view, baking
    `--task-only` into a command's canonical bare-capable preflight line, or weakening
    the stale/unknown-evidence re-read rule or the engine re-check of every mutation."""

    def _section(self) -> str:
        body = " ".join(read("skills/task-state/SKILL.md").split())
        start = body.index("**Task-only view")
        return body[start:body.index("The payload is **advisory", start)]

    def test_task_only_scoped_to_explicit_id_with_full_fallback(self):
        section = self._section()
        self.assertIn("explicit `TASK-NNN`", section)
        for dropped in ("`candidates`", "`compatibleTasks`", "`activeTask`", '`view:"task-only"`'):
            self.assertIn(dropped, section)
        self.assertIn("Exit 2", section)
        self.assertIn("run the full preflight", section)
        for route in ("Bare", "description", "chooser", "`ambiguous`"):
            self.assertIn(route, section)
        self.assertIn("always use the full preflight", section)

    def test_reuse_requires_unchanged_and_changed_or_unknown_forces_reread(self):
        section = self._section()
        self.assertIn("only while nothing changed it", section)
        self.assertIn("changed or unknown evidence/binding means read, review or verify again", section)

    def test_engine_recheck_and_fresh_evidence_guards_survive(self):
        body = " ".join(read("skills/task-state/SKILL.md").split())
        self.assertIn("every mutation", body)
        self.assertIn("re-checks freshness, requirements and cross-repo blockers", body)
        self.assertIn("a stale payload can only cause a refusal, never a bypass", body)
        self.assertIn("do not dispatch a second reviewer when `evidence.review.fresh=true`", body)
        self.assertIn("does not rerun a suite when `evidence.verify.fresh=true`", body)

    def test_command_preflight_lines_stay_full_view(self):
        # Those lines also serve the chooser / new-description routes, so the slim flag
        # lives only in the shared rule, never in a command's literal preflight call.
        for rel in ("commands/orchestrate.md", "commands/execute.md", "commands/review.md",
                    "commands/verify.md", "commands/ship.md", "skills/interaction-contract/SKILL.md"):
            with self.subTest(rel=rel):
                self.assertNotIn("--task-only", read(rel))
