"""Pure-logic tests for scripts/cloud_launch.py (the cloud execute helper).

Nothing here starts `claude` or opens a terminal: every function under test is
pure or takes its side-effect probes as arguments, so the suite is hermetic.
"""
import contextlib
import importlib.util
import io
import json
import pathlib

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "cloud_launch.py"
_MOD = None


def mod():
    global _MOD
    if _MOD is None:
        spec = importlib.util.spec_from_file_location("cloud_launch_under_test", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader
        spec.loader.exec_module(module)
        _MOD = module
    return _MOD


# The three banner lines `claude --cloud` printed in the Phase 0 spike.
REAL_BANNER = (
    "Created cloud session: Cloud-spike file change\n"
    "View: https://claude.ai/code/session_017X93rc1FsQ9nsjUWvHsLs1?from=cli&m=0\n"
    "Resume with: claude --teleport session_017X93rc1FsQ9nsjUWvHsLs1\n"
)


def raises_banner_error(text, **kw):
    try:
        mod().parse_banner(text, **kw)
    except mod().BannerError:
        return True
    return False


def test_parse_banner_reads_the_real_banner():
    got = mod().parse_banner("tmt@host ~ % zsh launch.sh\nnoise line\n" + REAL_BANNER + "tmt@host ~ %\n")
    assert got["session_id"] == "session_017X93rc1FsQ9nsjUWvHsLs1"
    assert got["url"].startswith("https://claude.ai/code/session_017X93rc1FsQ9nsjUWvHsLs1")
    assert got["title"] == "Cloud-spike file change"


def test_parse_banner_tolerates_extra_whitespace():
    padded = REAL_BANNER.replace("View: ", "View:   ").replace("\n", "  \n")
    assert mod().parse_banner(padded)["session_id"] == "session_017X93rc1FsQ9nsjUWvHsLs1"


def test_parse_banner_rejects_truncated_banner():
    # Only the first line arrived: never guess the rest, fail closed.
    assert raises_banner_error("Created cloud session: Cloud-spike file change\n")
    assert raises_banner_error("")


def test_parse_banner_rejects_foreign_host():
    evil = REAL_BANNER.replace("https://claude.ai/code/", "https://evil.example/code/")
    assert raises_banner_error(evil)


def test_parse_banner_rejects_mismatched_session_ids():
    other = REAL_BANNER.replace("--teleport session_017X93rc1FsQ9nsjUWvHsLs1",
                                "--teleport session_0AAAAAAAAAAAAAAAAAAAAAAAA")
    assert raises_banner_error(other)


OLD_BANNER = (
    "Created cloud session: Old run\n"
    "View: https://claude.ai/code/session_OLDOLDOLD1?from=cli&m=0\n"
    "Resume with: claude --teleport session_OLDOLDOLD1\n"
)
NEW_BANNER = (
    "Created cloud session: New run\n"
    "View: https://claude.ai/code/session_NEWNEWNEW2?from=cli&m=0\n"
    "Resume with: claude --teleport session_NEWNEWNEW2\n"
)


def test_parse_banner_takes_the_latest_complete_banner():
    # A reused terminal tab keeps earlier runs in its scrollback (review F1).
    history = OLD_BANNER + "tmt@host ~ % zsh launch.sh\n" + NEW_BANNER + "tmt@host ~ %\n"
    assert mod().parse_banner(history)["session_id"] == "session_NEWNEWNEW2"


def test_parse_banner_never_mixes_lines_of_different_runs():
    # The new run's banner is still truncated: its Created line must not be
    # completed with the old run's View/Resume lines.
    truncated = OLD_BANNER + "prompt\nCreated cloud session: New run\n"
    assert raises_banner_error(truncated)


def test_parse_banner_ignores_session_ids_seen_before_the_launch():
    assert raises_banner_error(OLD_BANNER, ignore_ids={"session_OLDOLDOLD1"})
    got = mod().parse_banner(OLD_BANNER + NEW_BANNER, ignore_ids={"session_OLDOLDOLD1"})
    assert got["session_id"] == "session_NEWNEWNEW2"


def test_proof_of_cloud_compares_hostnames_by_first_label():
    f = mod().proof_of_cloud
    assert f("mac", "/home/user/repo", "mac.local", "/Users/x/repo") is False
    assert f("MAC.example.com", "/home/user/repo", "mac.local", "/Users/x/repo") is False
    assert f("vm", "/home/user/repo", "mac.local", "/Users/x/repo") is True


def test_proof_of_cloud_requires_a_known_local_cwd():
    # Without a local cwd the path check would be skipped and "prove" anything.
    assert mod().proof_of_cloud("vm", "/home/user/repo", "mac", "") is False
    assert mod().proof_of_cloud("vm", "/home/user/repo", "mac", None) is False


def test_new_window_id_comes_from_the_tab_not_from_the_front_window():
    script = mod().build_applescript("echo ok", window_id=None)
    assert "window 1" not in script
    assert "whose tabs contains t" in script


def test_build_command_passes_the_brief_as_a_file_not_as_typed_text():
    f = mod().build_command
    cmd = f("/tmp/brief dir/b.md", "/tmp/my repo", "git@gitlab.com:a/b.git")
    assert cmd.startswith("cd '/tmp/my repo' && ")
    assert "CCR_FORCE_BUNDLE=1" in cmd
    assert "claude --cloud \"$(cat '/tmp/brief dir/b.md')\"" in cmd
    assert "CCR_FORCE_BUNDLE" not in f("/b.md", "/r", "git@github.com:a/b.git")


def test_build_command_quotes_hostile_paths():
    import shlex
    repo = "/tmp/x$(touch /tmp/pwn)'`id`"
    cmd = mod().build_command("/b.md", repo, "")
    assert cmd.startswith("cd " + shlex.quote(repo) + " && ")


def test_build_command_passes_model_and_effort_as_flags():
    # --cloud takes an optional value, so the flags must come before it.
    f = mod().build_command
    gh = "git@github.com:a/b.git"
    assert 'claude --model opus --effort low --cloud "$(cat /b.md)"' in f("/b.md", "/r", gh, model="opus", effort="low")
    assert 'claude --model sonnet --cloud "$(cat /b.md)"' in f("/b.md", "/r", gh, model="sonnet")
    assert 'claude --effort max --cloud "$(cat /b.md)"' in f("/b.md", "/r", gh, effort="max")
    plain = f("/b.md", "/r", gh, model=None, effort=None)
    assert "--model" not in plain and "--effort" not in plain
    assert 'claude --cloud "$(cat /b.md)"' in plain


def test_build_command_rejects_unsafe_model():
    try:
        mod().build_command("/b.md", "/r", "", model="x; rm")
    except ValueError:
        return
    raise AssertionError("an unsafe model name was accepted")


def test_build_command_rejects_unsafe_effort():
    try:
        mod().build_command("/b.md", "/r", "", effort="ultra")
    except ValueError:
        return
    raise AssertionError("an unknown effort was accepted")


class FakeTerminal:
    """Stands in for osascript: records scripts, serves history, appends a banner on do script."""

    def __init__(self, history="", appended=NEW_BANNER, window_id="777", busy="false"):
        self.history, self.appended, self.window_id, self.busy = history, appended, window_id, busy
        self.scripts = []

    def __call__(self, script):
        self.scripts.append(script)
        if "get busy of tab" in script:
            return self.busy
        if "get history of tab" in script:
            return self.history
        if "do script" in script:
            self.history += self.appended
            return self.window_id
        raise AssertionError(f"unexpected script: {script}")


def launch_in(tmp_path, term, **kw):
    state = tmp_path / "state.json"
    if kw.pop("saved", None) is not None:
        state.write_text('{"windowId": 777}', encoding="utf-8")
    kwargs = dict(timeout=0.0, osascript=term, sleep=lambda s: None, state_file=str(state))
    kwargs.update(kw)
    return mod().launch("/tmp/b.md", "/tmp/repo", "git@gitlab.com:a/b.git", **kwargs), state


def test_launch_reuses_an_idle_window_and_returns_the_new_banner(tmp_path):
    term = FakeTerminal(history=OLD_BANNER)
    got, state = launch_in(tmp_path, term, saved=True)
    assert got["session_id"] == "session_NEWNEWNEW2"
    do_script = [s for s in term.scripts if "do script" in s][0]
    assert "in tab 1 of window id 777" in do_script
    assert "$(cat /tmp/b.md)" in do_script and "CCR_FORCE_BUNDLE=1" in do_script
    assert "\\\"$(cat" in do_script  # the double quotes around $(cat ...) are escaped for AppleScript


def test_launch_does_not_return_a_stale_banner_when_the_new_one_never_arrives(tmp_path):
    term = FakeTerminal(history=OLD_BANNER, appended="")
    try:
        launch_in(tmp_path, term, saved=True)
    except mod().BannerError:
        return
    raise AssertionError("returned the previous run's banner")


def test_launch_opens_a_new_window_when_the_saved_one_is_busy(tmp_path):
    term = FakeTerminal(history="", busy="true", window_id="888")
    got, state = launch_in(tmp_path, term, saved=True)
    do_script = [s for s in term.scripts if "do script" in s][0]
    assert "window id 777" not in do_script
    import json
    assert json.loads(state.read_text(encoding="utf-8"))["windowId"] == 888
    assert got["session_id"] == "session_NEWNEWNEW2"


def test_launch_types_the_flags_and_queues_no_follow_up(tmp_path):
    import inspect
    term = FakeTerminal()
    got, _ = launch_in(tmp_path, term, model="opus", effort="low")
    assert got["session_id"] == "session_NEWNEWNEW2"
    do_script = [s for s in term.scripts if "do script" in s][0]
    assert "--model opus --effort low" in do_script
    params = inspect.signature(mod().launch).parameters
    assert "follow_ups" not in params and "run" not in params
    assert not hasattr(mod(), "follow_up_commands")


def test_scope_violations_normalises_harmless_spellings_and_checks_both_rename_ends():
    # Review G9: ./ and // are the same file; a rename touches both paths.
    f = mod().scope_violations
    scope = ["src/*.py", "docs/**"]
    assert f(["./src/a.py", "src//b.py"], scope) == []
    assert f(["src/a.py => src/b.py"], scope) == []
    assert f(["src/a.py => lib/b.py"], scope) == ["src/a.py => lib/b.py"]
    assert f(["docs/{old => new}/x.md"], scope) == []
    assert f(["docs/{old => ../out}/x.md"], scope) == ["docs/{old => ../out}/x.md"]
    assert f(["./../x.py"], ["**"]) == ["./../x.py"]


def test_launch_turns_a_bad_window_id_into_a_clean_error(tmp_path):
    # Review G4: osascript answering "missing value" must not escape as ValueError.
    term = FakeTerminal(window_id="missing value")
    try:
        launch_in(tmp_path, term)
    except RuntimeError as err:
        assert "window id" in str(err)
        return
    raise AssertionError("a non-integer window id was accepted")


def test_launch_survives_an_unwritable_state_file_and_creates_its_directory(tmp_path):
    # Review G7: the state file is a convenience; failing to write it after the
    # terminal command started must not orphan the session.
    state = tmp_path / "nested" / "dir" / "state.json"
    got = mod().launch("/tmp/b.md", "/tmp/repo", "git@gitlab.com:a/b.git", timeout=0.0,
                       osascript=FakeTerminal(), sleep=lambda s: None, state_file=str(state))
    assert got["session_id"] == "session_NEWNEWNEW2"
    assert state.exists()
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    got = mod().launch("/tmp/b.md", "/tmp/repo", "git@gitlab.com:a/b.git", timeout=0.0,
                       osascript=FakeTerminal(), sleep=lambda s: None,
                       state_file=str(blocker / "state.json"))
    assert got["session_id"] == "session_NEWNEWNEW2"


class FlakyHistory(FakeTerminal):
    """History reads fail `fails` times (osascript hiccup), then behave."""

    def __init__(self, fails, **kw):
        super().__init__(**kw)
        self.fails = fails

    def __call__(self, script):
        if "get history of tab" in script and self.fails:
            self.fails -= 1
            self.scripts.append(script)
            raise RuntimeError("execution error: Terminal got an error (-1712)")
        return super().__call__(script)


def test_launch_rides_out_a_transient_history_failure(tmp_path):
    # TASK-439: one failed history poll after start used to exit 2 with a session running.
    term = FlakyHistory(fails=1)
    got, _ = launch_in(tmp_path, term, timeout=5.0)
    assert got["session_id"] == "session_NEWNEWNEW2"
    assert len([s for s in term.scripts if "do script" in s]) == 1


def test_launch_opens_a_new_window_when_the_saved_tab_is_unreadable(tmp_path):
    term = FlakyHistory(fails=1, history=OLD_BANNER)
    got, _ = launch_in(tmp_path, term, saved=True, timeout=5.0)
    do_script = [s for s in term.scripts if "do script" in s][0]
    assert "window id 777" not in do_script
    assert got["session_id"] == "session_NEWNEWNEW2"


def test_launch_failure_names_its_stage(tmp_path):
    # `start` means no session can exist yet; a failed `do script` call may already have run it.
    try:
        mod().launch(str(tmp_path / "brief.md"), "/tmp/repo", "git@gitlab.com:a/b.git",
                     timeout=0.0, osascript=FakeTerminal(), sleep=lambda s: None,
                     state_file=str(tmp_path / "s.json"), model="bad model")
    except ValueError as err:
        assert err.stage == "start"
    else:
        raise AssertionError("expected a start failure")

    def timed_out(script):
        if "do script" in script:
            raise _subprocess.TimeoutExpired("osascript", 30)
        return ""
    try:
        launch_in(tmp_path, timed_out)
    except _subprocess.TimeoutExpired as err:
        assert err.stage == "banner"
    else:
        raise AssertionError("expected a banner failure")
    try:
        launch_in(tmp_path, FakeTerminal(appended=""))
    except mod().BannerError as err:
        assert err.stage == "banner"
    else:
        raise AssertionError("expected a banner failure")


def test_launch_removes_the_brief_file_after_the_banner(tmp_path):
    # Review G8: the brief is read by the shell at launch; it must not linger in /tmp.
    brief = tmp_path / "brief.md"
    brief.write_text("secret-free brief", encoding="utf-8")
    mod().launch(str(brief), "/tmp/repo", "git@gitlab.com:a/b.git", timeout=0.0,
                 osascript=FakeTerminal(), sleep=lambda s: None, state_file=str(tmp_path / "s.json"),
                 delete_brief=True)
    assert not brief.exists()
    brief.write_text("kept", encoding="utf-8")
    mod().launch(str(brief), "/tmp/repo", "git@gitlab.com:a/b.git", timeout=0.0,
                 osascript=FakeTerminal(), sleep=lambda s: None, state_file=str(tmp_path / "s.json"))
    assert brief.exists()


def test_launch_removes_the_brief_even_when_the_banner_never_comes(tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_text("x", encoding="utf-8")
    try:
        mod().launch(str(brief), "/tmp/repo", "git@gitlab.com:a/b.git", timeout=0.0,
                     osascript=FakeTerminal(appended=""), sleep=lambda s: None,
                     state_file=str(tmp_path / "s.json"), delete_brief=True)
    except mod().BannerError:
        pass
    assert not brief.exists()


def test_proof_of_cloud_truth_table():
    f = mod().proof_of_cloud
    local_host, local_cwd = "Dev-MacBook.local", "/Users/dev/repo"
    assert f("vm", "/home/user/repo", local_host, local_cwd) is True
    assert f("Dev-MacBook.local", "/home/user/repo", local_host, local_cwd) is False
    assert f("vm", "/Users/dev/repo/.claude/worktrees/x", local_host, local_cwd) is False
    assert f("", "/home/user/repo", local_host, local_cwd) is False
    assert f("vm", "", local_host, local_cwd) is False
    assert f(None, None, local_host, local_cwd) is False


def test_proof_of_cloud_hostname_compare_ignores_case():
    assert mod().proof_of_cloud("dev-macbook.LOCAL", "/home/user/repo",
                                "Dev-MacBook.local", "/Users/x/repo") is False


def test_cloud_mode_only_a_lock_counts_and_unknown_values_are_off():
    f = mod().cloud_mode
    assert f({"decision": "lock", "value": "prefer"}) == "prefer"
    assert f({"decision": "lock", "value": "only"}) == "only"
    assert f({"decision": "lock", "value": "off"}) == "off"
    # Legacy values from TASK-352: `enabled` was already mandatory cloud.
    assert f({"decision": "lock", "value": "enabled"}) == "only"
    assert f({"decision": "lock", "value": "disabled"}) == "off"
    # A non-lock decision never enables cloud, whatever its value says.
    assert f({"decision": "default", "value": "only"}) == "off"
    assert f({"decision": "filter", "value": ["only"]}) == "off"
    assert f({"decision": "none", "source": "none"}) == "off"
    # The value comes from a file anyone can edit: unknown shapes fail closed.
    assert f({"decision": "lock", "value": "bogus"}) == "off"
    assert f({"decision": "lock", "value": ["only"]}) == "off"
    assert f({"decision": "lock"}) == "off"
    assert f({}) == "off"
    assert f(None) == "off"
    assert f("only") == "off"


def _route(**kw):
    args = dict(mode="prefer", cloud_flag=False, inline_flag=False, tasks=1, capability_reason=None)
    args.update(kw)
    return mod().route(**args)


def test_route_inline_flag_skips_cloud_except_under_only():
    for mode in ("off", "prefer"):
        got = _route(mode=mode, inline_flag=True, cloud_flag=True, tasks=3, capability_reason="no claude")
        assert got == {"action": "local", "reason": "cloud skipped on request"}
    got = _route(mode="only", inline_flag=True, tasks=1)
    assert got["action"] == "stop"
    assert "/axon:cloud set prefer" in got["reason"]


def test_route_off_never_runs_cloud_and_a_flag_stops_with_the_enabling_command():
    assert _route(mode="off") == {"action": "local", "reason": None}
    got = _route(mode="off", cloud_flag=True)
    assert got["action"] == "stop"
    assert "/axon:cloud set prefer" in got["reason"]
    assert "consent" in got["reason"]


def test_route_several_tasks_stop_under_only_or_flag_and_degrade_under_prefer():
    assert _route(mode="only", tasks=2) == {"action": "stop", "reason": "cloud runs one task at a time"}
    assert _route(mode="prefer", cloud_flag=True, tasks=2)["action"] == "stop"
    assert _route(mode="prefer", tasks=2) == {"action": "local", "reason": "cloud runs one task at a time"}


def test_route_missing_capability_stops_only_and_flag_but_degrades_prefer_with_a_reason():
    only = _route(mode="only", capability_reason="claude CLI not found on PATH")
    assert only["action"] == "stop"
    assert only["reason"] == "cloud mode is not available on this host: claude CLI not found on PATH"
    flagged = _route(mode="prefer", cloud_flag=True, capability_reason="claude CLI not found on PATH")
    assert flagged["action"] == "stop"
    soft = _route(mode="prefer", capability_reason="claude CLI not found on PATH")
    assert soft == {"action": "local", "reason": "cloud unavailable: claude CLI not found on PATH"}


def test_route_runs_cloud_when_enabled_and_capable():
    assert _route(mode="prefer") == {"action": "cloud", "reason": None}
    assert _route(mode="only") == {"action": "cloud", "reason": None}
    assert _route(mode="prefer", cloud_flag=True) == {"action": "cloud", "reason": None}


@contextlib.contextmanager
def patched(obj, name, value):
    """Swap one attribute for the duration of a test (the bridge has no monkeypatch)."""
    original = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, original)


_NO_SETTINGS_REPO = None


def _run_main(argv):
    # TASK-551: `route` defaults --repo to the current directory, so these tests used to
    # read the cloud settings of whatever repository pytest was started from.
    global _NO_SETTINGS_REPO
    if argv and argv[0] == "route" and "--repo" not in argv:
        if _NO_SETTINGS_REPO is None:
            import subprocess
            import tempfile
            _NO_SETTINGS_REPO = tempfile.mkdtemp(prefix="axon-route-no-settings-")
            subprocess.run(["git", "init", "-q", _NO_SETTINGS_REPO], check=True)
        argv = [*argv, "--repo", _NO_SETTINGS_REPO]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = mod().main(argv)
    return code, out.getvalue()


def test_host_capability_without_a_launcher_never_runs_the_machine_check():
    m = mod()

    def boom(*a, **k):
        raise AssertionError("machine check must not run for a host without a launcher")

    with patched(m, "capability", boom):
        assert m._host_capability("codex") == "no cloud launcher for host codex"


def test_host_capability_for_claude_uses_the_guarded_sign_in_probe():
    m = mod()

    def unguarded():
        raise AssertionError("_signed_in must not run when `claude` is not on PATH")

    with patched(m.shutil, "which", lambda name: None), patched(m, "_signed_in", unguarded), \
            patched(m.sys, "platform", "darwin"):
        assert "claude CLI not found" in m._host_capability("claude")


def test_launcher_registry_is_exactly_the_implemented_hosts():
    # A host is added here only together with its launcher code.
    assert mod().CLOUD_LAUNCHERS == {"claude"}


def test_api_capability_all_hosts_never_probes_subscription():
    import cloud_api
    m = mod()
    def boom():
        raise AssertionError("subscription probe")
    with patched(m, "_machine_capability", boom), \
            patched(m.shutil, "which", lambda name: "/fake/claude"), \
            patched(cloud_api, "key_status", lambda source: {"status": "present", "reason": None}):
        for host in m._known_hosts():
            assert m._host_capability(host, backend="api") is None


def test_route_cli_resolves_api_backend_for_calling_host():
    import task_state
    import cloud_api
    m = mod()
    def extra(repo, field, warnings, host=None):
        assert host == "codex"
        return "api" if field == "backend" else "env:TEST_API_KEY"
    with patched(task_state, "_cloud_extra", extra), \
            patched(m.shutil, "which", lambda name: "/fake/claude"), \
            patched(cloud_api, "key_status", lambda source: {"status": "present", "reason": None}):
        for command in m.ROUTE_COMMANDS:
            code, out = _run_main(["route", "--host", "codex", "--mode", "only", "--command", command])
            assert code == 0 and json.loads(out)["action"] == "cloud"


def test_route_cli_codex_only_stops_even_when_the_machine_check_passes():
    m = mod()
    # Machine looks perfectly capable; the calling host is what has no launcher.
    with patched(m, "capability", lambda *a, **k: None), patched(m, "_signed_in", lambda: True), \
            patched(m.shutil, "which", lambda name: "/usr/bin/" + name):
        code, out = _run_main(["route", "--host", "codex", "--mode", "only", "--tasks", "1"])
    got = json.loads(out)
    assert code == 2
    assert got["action"] == "stop"
    assert "no cloud launcher for host codex" in got["reason"]


def test_route_cli_codex_prefer_degrades_and_claude_runs_cloud():
    m = mod()
    with patched(m, "capability", lambda *a, **k: None), patched(m, "_signed_in", lambda: True), \
            patched(m.shutil, "which", lambda name: "/usr/bin/" + name):
        code, out = _run_main(["route", "--host", "codex", "--mode", "prefer", "--tasks", "1"])
        soft = json.loads(out)
        assert code == 0
        assert soft["action"] == "local" and "no cloud launcher for host codex" in soft["reason"]
        code, out = _run_main(["route", "--host", "claude", "--mode", "prefer", "--tasks", "1"])
        assert code == 0
        assert json.loads(out)["action"] == "cloud"


def test_route_cli_rejects_a_task_count_below_one():
    # Review M4: `--tasks 0` used to come back as `cloud`.
    for bad in ("0", "-1"):
        try:
            _run_main(["route", "--host", "claude", "--mode", "only", "--tasks", bad])
        except SystemExit as err:
            assert err.code not in (0, None)
        else:
            raise AssertionError(f"--tasks {bad} must be refused")


# --- extract_patch: patch text read back from a teleported session screen ------
# The samples below are the real Terminal text of the TASK-355 cloud run (VERIFIED).
# The report is rendered with a two-space indent, a blank context line shows as an
# empty line, and a narrow window wraps long lines.

_REPORT_HEAD = (
    "  Full patch from git format-patch -1 --stdout:\n"
    "  From 7a7bc4568828c0a41a6b11c432249039bcba470b Mon Sep 17 00:00:00 2001\n"
    "  Subject: [PATCH] docs(vi): add no-argument example to /axon:cloud\n"
    "\n"
    "  ---\n"
    "   docs/vi/05-commands.md | 1 +\n"
    "   1 file changed, 1 insertion(+)\n"
    "\n"
)
_REPORT_PATCH_HEAD = (
    "  diff --git a/docs/vi/05-commands.md b/docs/vi/05-commands.md\n"
    "  index 3a3ebe2e..0a240cf8 100644\n"
    "  --- a/docs/vi/05-commands.md\n"
    "  +++ b/docs/vi/05-commands.md\n"
    "  @@ -254,6 +254,7 @@ summary/journal và auto-commit `.planning` chạy\n"
    "   - **Init:** tầng project cần `.planning` đã init; tầng global chạy được ở thư mục bất kỳ.\n"
)
_ENGINE_LINE = (
    "   - **Engine CLI:** `cloud get [--host H] [--json]`, `cloud set --field mode|model|effort "
    "--value <v> [--host H] [--global]`, `cloud unset --field <f> [--host H] [--global]`.\n"
)
_REPORT_PATCH_TAIL = (
    "   - **Example:** `/axon:cloud set prefer --host claude`\n"
    "  +- **Example (xem trạng thái):** `/axon:cloud` — không tham số, tương đương `get`.\n"
    "\n"
    "   ### `/axon:ollama`\n"
    "   - **Purpose:** cửa chính cho **offload đọc-hiểu xuống Ollama local** — bật/tắt, chọn model, xem\n"
    "  --\n"
    "  2.43.0\n"
    "\n"
    "  CLOUD-PROOF\n"
    "  hostname=vm\n"
    "  pwd=/home/user/repo\n"
)
_WIDE_SCREEN = _REPORT_HEAD + _REPORT_PATCH_HEAD + _ENGINE_LINE + _REPORT_PATCH_TAIL
_GOLDEN_PATCH = (
    "diff --git a/docs/vi/05-commands.md b/docs/vi/05-commands.md\n"
    "index 3a3ebe2e..0a240cf8 100644\n"
    "--- a/docs/vi/05-commands.md\n"
    "+++ b/docs/vi/05-commands.md\n"
    "@@ -254,6 +254,7 @@ summary/journal và auto-commit `.planning` chạy\n"
    " - **Init:** tầng project cần `.planning` đã init; tầng global chạy được ở thư mục bất kỳ.\n"
    " - **Engine CLI:** `cloud get [--host H] [--json]`, `cloud set --field mode|model|effort "
    "--value <v> [--host H] [--global]`, `cloud unset --field <f> [--host H] [--global]`.\n"
    " - **Example:** `/axon:cloud set prefer --host claude`\n"
    "+- **Example (xem trạng thái):** `/axon:cloud` — không tham số, tương đương `get`.\n"
    " \n"
    " ### `/axon:ollama`\n"
    " - **Purpose:** cửa chính cho **offload đọc-hiểu xuống Ollama local** — bật/tắt, chọn model, xem\n"
)
# The same report in a 160-column window: the long Engine CLI line wrapped in two.
_WRAPPED_SCREEN = (
    _REPORT_HEAD + _REPORT_PATCH_HEAD
    + "   - **Engine CLI:** `cloud get [--host H] [--json]`, `cloud set --field mode|model|effort "
      "--value <v> [--host H] [--global]`, `cloud unset --field <f> [--host \n"
      "  H] [--global]`.\n"
    + _REPORT_PATCH_TAIL
)


def test_extract_patch_rebuilds_the_exact_patch_from_a_wide_screen():
    # Kills: wrong indent strip, a blank context line left empty (git apply needs the
    # single space), the trailer `--` / CLOUD-PROOF leaking into the patch.
    assert mod().extract_patch(_WIDE_SCREEN) == _GOLDEN_PATCH


def test_extract_patch_refuses_a_wrapped_screen_instead_of_returning_a_corrupt_patch():
    # The real defect (D1): a narrow window wrapped a context line. Counting hunk lines
    # against the `@@ -a,b +c,d @@` header catches it. Kills: an extractor that just
    # strips the indent and returns whatever is there.
    try:
        mod().extract_patch(_WRAPPED_SCREEN)
    except mod().PatchError as err:
        assert "wrapped or truncated" in str(err)
        assert "headless" in str(err) and "by hand" in str(err)
    else:
        raise AssertionError("a wrapped patch must be refused")


def test_extract_patch_refuses_a_truncated_hunk():
    cut = _REPORT_HEAD + _REPORT_PATCH_HEAD + _ENGINE_LINE
    try:
        mod().extract_patch(cut)
    except mod().PatchError as err:
        assert "wrapped or truncated" in str(err)
    else:
        raise AssertionError("a hunk cut short must be refused")


def test_extract_patch_needs_a_diff_in_the_text():
    for text in ("", "  nothing here\n  CLOUD-PROOF\n", _REPORT_HEAD):
        try:
            mod().extract_patch(text)
        except mod().PatchError as err:
            assert "no diff" in str(err)
        else:
            raise AssertionError("text without a diff must be refused")


def test_extract_patch_takes_the_indent_from_the_diff_line_not_a_constant():
    indented = "".join("  " + line if line.strip() else line for line in _WIDE_SCREEN.splitlines(True))
    assert mod().extract_patch(indented) == _GOLDEN_PATCH


def test_extract_patch_refuses_a_wrapped_last_line_of_a_hunk():
    # The counts are already satisfied by the first half of the wrapped last line, so the
    # continuation lands outside the hunk as plain text. Ignoring it would return a patch
    # with a truncated last line. Kills: skipping unknown text right after a hunk.
    text = (
        "  diff --git a/a.txt b/a.txt\n"
        "  --- a/a.txt\n"
        "  +++ b/a.txt\n"
        "  @@ -1,2 +1,2 @@\n"
        "   keep\n"
        "  -old\n"
        "  +new text that was long enough to wrap in a narrow \n"
        "  window\n"
        "  --\n"
        "  2.43.0\n"
    )
    try:
        mod().extract_patch(text)
    except mod().PatchError as err:
        assert "wrapped or truncated" in str(err)
    else:
        raise AssertionError("text glued to the end of a hunk must be refused")


def test_extract_patch_ignores_the_padding_the_terminal_adds_to_every_line():
    # `contents of tab` pads each row with spaces to the window width (seen at 400
    # columns). Kills: returning padded lines, which git apply would reject.
    padded = "".join(line.rstrip("\n").ljust(160) + "\n" for line in _WIDE_SCREEN.splitlines(True))
    assert mod().extract_patch(padded) == _GOLDEN_PATCH


def test_extract_patch_refuses_leftover_patch_lines_after_the_counted_hunk():
    # A wrapped continuation that happens to start with a diff marker would satisfy the
    # counts early and leave a real line outside the hunk; that must not pass silently.
    text = (
        "  diff --git a/a.txt b/a.txt\n"
        "  --- a/a.txt\n"
        "  +++ b/a.txt\n"
        "  @@ -1,2 +1,2 @@\n"
        "   keep\n"
        "  -old\n"
        "  +new\n"
        "  +leftover\n"
    )
    try:
        mod().extract_patch(text)
    except mod().PatchError as err:
        assert "wrapped or truncated" in str(err)
    else:
        raise AssertionError("lines left after the counted hunk must be refused")


def _expect_patch_error(text, needle, kind=None):
    try:
        mod().extract_patch(text)
    except mod().PatchError as err:
        assert needle in str(err), str(err)
        if kind is not None:
            assert isinstance(err, kind), type(err)
        return
    raise AssertionError(f"expected a PatchError mentioning {needle!r}")


def test_extract_patch_refuses_a_report_cut_off_above_the_first_diff_header():
    # Review H1: `contents of tab` returns only the visible rows, so the top of a long
    # patch can be missing. Kills: starting silently at the first header found.
    text = (
        "  +orphan added line from a file whose header scrolled away\n"
        "  @@ -1,2 +1,3 @@\n"
        "   ctx\n"
        "  diff --git a/b.txt b/b.txt\n"
        "  --- a/b.txt\n"
        "  +++ b/b.txt\n"
        "  @@ -1 +1 @@\n"
        "  -x\n"
        "  +y\n"
        "  --\n"
        "  2.43.0\n"
    )
    _expect_patch_error(text, "mid-patch", mod().PatchIncomplete)


def test_extract_patch_refuses_a_blank_line_that_hides_a_later_file():
    # Review H1: a blank line after a hunk ended the scan and dropped every later file.
    text = (
        "   2 files changed, 2 insertions(+)\n"
        "\n"
        "  diff --git a/a.txt b/a.txt\n"
        "  --- a/a.txt\n"
        "  +++ b/a.txt\n"
        "  @@ -1 +1,2 @@\n"
        "   a\n"
        "  +A\n"
        "\n"
        "  diff --git a/b.txt b/b.txt\n"
        "  --- a/b.txt\n"
        "  +++ b/b.txt\n"
        "  @@ -1 +1,2 @@\n"
        "   b\n"
        "  +B\n"
        "  --\n"
        "  2.43.0\n"
    )
    _expect_patch_error(text, "more diff text", mod().PatchIncomplete)


def test_extract_patch_checks_the_file_count_against_the_diffstat():
    one_of_two = _WIDE_SCREEN.replace("1 file changed", "2 files changed")
    _expect_patch_error(one_of_two, "diffstat", mod().PatchIncomplete)
    no_stat = _WIDE_SCREEN.replace("   1 file changed, 1 insertion(+)\n", "")
    _expect_patch_error(no_stat, "diffstat", mod().PatchIncomplete)


def test_extract_patch_only_accepts_the_trailer_when_a_git_version_follows():
    # Review L4: a wrapped continuation that is exactly `--` must not cut the patch.
    cut = _WIDE_SCREEN.replace("  --\n  2.43.0\n", "  --\n  and then more text\n")
    _expect_patch_error(cut, "wrapped or truncated", mod().PatchIncomplete)


def test_extract_patch_separates_not_a_patch_from_incomplete_text():
    # Review M2: the caller retries only the second kind.
    _expect_patch_error("  nothing\n", "no diff", None)
    try:
        mod().extract_patch("  nothing\n")
    except mod().PatchIncomplete:
        raise AssertionError("no diff at all is not retryable by widening the tab")
    except mod().PatchError:
        pass
    binary = (
        "   1 file changed\n"
        "  diff --git a/i.png b/i.png\n"
        "  Binary files a/i.png and b/i.png differ\n"
    )
    _expect_patch_error(binary, "binary", None)


def test_extract_patch_handles_tab_indent_and_keeps_odd_separators_in_content():
    tabbed = "".join("\t" + line.lstrip(" ") if line.strip() else line for line in _WIDE_SCREEN.splitlines(True))
    # A tab-indented screen: hunk context lines keep their own single leading space.
    tabbed = tabbed.replace("\t- **Init", "\t - **Init").replace("\t- **Engine", "\t - **Engine")
    tabbed = tabbed.replace("\t- **Example:**", "\t - **Example:**").replace("\t- **Purpose", "\t - **Purpose")
    tabbed = tabbed.replace("\t### `/axon:ollama`", "\t ### `/axon:ollama`")
    assert mod().extract_patch(tabbed) == _GOLDEN_PATCH
    odd = _WIDE_SCREEN.replace("`/axon:ollama`", "`/axon:ollama`\x0c")
    assert "ollama`\x0c\n" in mod().extract_patch(odd)


def test_extract_patch_cli_exit_codes_tell_retryable_from_not_a_patch(tmp_path):
    wrapped, nothing, binary = tmp_path / "w.txt", tmp_path / "n.txt", tmp_path / "b.bin"
    wrapped.write_text(_WRAPPED_SCREEN, encoding="utf-8")
    nothing.write_text("  nothing\n", encoding="utf-8")
    binary.write_bytes(b"\xff\xfe\x00 not utf-8")
    assert _run_main(["extract-patch", "--file", str(wrapped)])[0] == 2   # widen and read again
    assert _run_main(["extract-patch", "--file", str(nothing)])[0] == 4   # not a patch, do not retry
    assert _run_main(["extract-patch", "--file", str(binary)])[0] == 4    # unreadable text (Review L1)


def _git(repo, *args, stdin=None):
    import subprocess
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, input=stdin)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _repo_with(tmp_path, base, post):
    """A temp repo holding `base`, the patch that turns it into `post`, and its index ids."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "f.md").write_text(base, encoding="utf-8")
    old = _git(repo, "hash-object", "f.md")
    (repo / "f.md").write_text(post, encoding="utf-8")
    new = _git(repo, "hash-object", "f.md")
    (repo / "f.md").write_text(base, encoding="utf-8")
    return repo, old, new


def _patch_text(old, new, removed, added):
    return (
        "diff --git a/f.md b/f.md\n"
        f"index {old[:8]}..{new[:8]} 100644\n"
        "--- a/f.md\n"
        "+++ b/f.md\n"
        "@@ -1,2 +1,2 @@\n"
        " keep\n"
        f"-{removed}\n"
        f"+{added}\n"
    )


def test_verify_applied_catches_trailing_whitespace_lost_on_the_screen(tmp_path):
    # Review H2: `git apply --check` cannot see that an added line lost its trailing
    # spaces; the post-image blob id on the `index` line can.
    repo, old, new = _repo_with(tmp_path, "keep\nold\n", "keep\nhard break  \n")
    exact = _patch_text(old, new, "old", "hard break  ")
    stripped = _patch_text(old, new, "old", "hard break")
    patch_file = tmp_path / "p.patch"
    patch_file.write_text(stripped, encoding="utf-8")
    _git(repo, "apply", str(patch_file))
    assert (repo / "f.md").read_text(encoding="utf-8") == "keep\nhard break\n"
    bad = mod().verify_applied(exact, str(repo))
    assert [m["path"] for m in bad] == ["f.md"]
    assert bad[0]["expected"] == new[:8]


def test_verify_applied_passes_for_a_faithful_apply_and_flags_a_missing_file(tmp_path):
    repo, old, new = _repo_with(tmp_path, "keep\nold\n", "keep\nnew\n")
    patch = _patch_text(old, new, "old", "new")
    patch_file = tmp_path / "p.patch"
    patch_file.write_text(patch, encoding="utf-8")
    _git(repo, "apply", str(patch_file))
    assert mod().verify_applied(patch, str(repo)) == []
    (repo / "f.md").unlink()
    assert mod().verify_applied(patch, str(repo))[0]["actual"] is None


def test_verify_applied_cli_exit_codes(tmp_path):
    repo, old, new = _repo_with(tmp_path, "keep\nold\n", "keep\nnew\n")
    patch = tmp_path / "p.patch"
    patch.write_text(_patch_text(old, new, "old", "new"), encoding="utf-8")
    code, _ = _run_main(["verify-applied", "--patch", str(patch), "--repo", str(repo)])
    assert code == 2  # base content, patch not applied yet: mismatch
    _git(repo, "apply", str(patch))
    code, out = _run_main(["verify-applied", "--patch", str(patch), "--repo", str(repo)])
    assert code == 0 and json.loads(out) == []


def _rebased_repo(tmp_path):
    """A repo whose patch edits line 2 of `src/a.txt` on base; a later commit edits line 9."""
    repo = _write_repo(tmp_path, {"src/a.txt": "".join(f"l{i}\n" for i in range(1, 11))})
    patch = _format_patch(repo, lambda r: (r / "src/a.txt").write_text(
        (r / "src/a.txt").read_text(encoding="utf-8").replace("l2\n", "L2\n"), encoding="utf-8"))
    (repo / "src/a.txt").write_text((repo / "src/a.txt").read_text(encoding="utf-8").replace("l9\n", "L9\n"),
                                    encoding="utf-8")
    _git(repo, "commit", "-qam", "rebase")
    return repo, patch


def test_verify_applied_passes_after_a_rebase(tmp_path):
    repo, patch = _rebased_repo(tmp_path)
    _git(repo, "apply", "--unidiff-zero", stdin=patch)
    assert mod().verify_applied(patch, str(repo)) == []
    assert _git(repo, "status", "--porcelain") == "M src/a.txt"


def test_accept_write_keeps_an_apply_after_a_rebase(tmp_path):
    repo, patch = _rebased_repo(tmp_path)
    code, verdict = _accept_write(_report_with_patch(patch), repo)
    assert code == 0, verdict
    text = (repo / "src/a.txt").read_text(encoding="utf-8")
    assert "L2\n" in text and "L9\n" in text


def test_verify_applied_refuses_an_unapplied_patch_on_a_rebased_file(tmp_path):
    repo, patch = _rebased_repo(tmp_path)
    bad = mod().verify_applied(patch, str(repo))
    assert [m["path"] for m in bad] == ["src/a.txt"] and bad[0]["reason"]


def test_verify_applied_refuses_a_deleted_file_still_present(tmp_path):
    repo, old, _ = _repo_with(tmp_path, "keep\n", "keep\n")
    patch = ("diff --git a/f.md b/f.md\ndeleted file mode 100644\n"
             f"index {old[:8]}..0000000\n--- a/f.md\n+++ /dev/null\n@@ -1 +0,0 @@\n-keep\n")
    assert mod().verify_applied(patch, str(repo)) == [{"path": "f.md", "expected": "absent", "actual": "present"}]


def test_extract_patch_keeps_a_no_newline_marker_and_several_files():
    text = (
        "   2 files changed, 2 insertions(+), 1 deletion(-)\n"
        "  diff --git a/a.txt b/a.txt\n"
        "  --- a/a.txt\n"
        "  +++ b/a.txt\n"
        "  @@ -1 +1 @@\n"
        "  -old\n"
        "  \\ No newline at end of file\n"
        "  +new\n"
        "  \\ No newline at end of file\n"
        "  diff --git a/b.txt b/b.txt\n"
        "  --- a/b.txt\n"
        "  +++ b/b.txt\n"
        "  @@ -2,0 +3 @@\n"
        "  +added\n"
        "  --\n"
        "  2.43.0\n"
    )
    got = mod().extract_patch(text)
    assert got.count("diff --git") == 2
    assert "\\ No newline at end of file\n" in got
    assert got.endswith("+added\n")


def test_extract_patch_cli_prints_the_patch_and_exits_2_on_a_corrupt_one(tmp_path):
    good, bad = tmp_path / "good.txt", tmp_path / "bad.txt"
    good.write_text(_WIDE_SCREEN, encoding="utf-8")
    bad.write_text(_WRAPPED_SCREEN, encoding="utf-8")
    code, out = _run_main(["extract-patch", "--file", str(good)])
    assert code == 0 and out == _GOLDEN_PATCH
    code, out = _run_main(["extract-patch", "--file", str(bad)])
    assert code == 2 and out == ""


def test_route_usage_errors_exit_3_so_exit_2_only_ever_means_a_decided_stop():
    # Review N2: an agent reads the exit code; a usage error must not look like `stop`.
    for argv in (["route", "--host", "claude", "--mode", "only", "--tasks", "0"],
                 ["route", "--host", "nope", "--mode", "only"],
                 ["route", "--mode", "only"]):
        try:
            _run_main(argv)
        except SystemExit as err:
            assert err.code == 3, (argv, err.code)
        else:
            raise AssertionError(f"{argv} must be refused")


def test_route_cli_rejects_an_unknown_host():
    try:
        _run_main(["route", "--host", "nope", "--mode", "only", "--tasks", "1"])
    except SystemExit as err:
        assert err.code not in (0, None)
    else:
        raise AssertionError("an unknown host must be refused")


def test_capability_reports_each_missing_piece():
    f = mod().capability
    have_all = lambda name: True
    assert f("darwin", have_all, True) is None
    assert "darwin" in f("linux", have_all, True)
    assert "claude" in f("darwin", lambda n: n != "claude", True)
    assert "osascript" in f("darwin", lambda n: n != "osascript", True)
    assert "signed in" in f("darwin", have_all, False)


def test_is_github_remote():
    f = mod().is_github_remote
    assert f("git@github.com:owner/repo.git") is True
    assert f("https://github.com/owner/repo") is True
    assert f("git@gitlab.com:acme/axon-kit.git") is False
    assert f("https://gitlab.com/x/y.git") is False
    assert f("https://github.com.evil.example/x/y") is False
    assert f("") is False
    assert f(None) is False


def test_force_bundle_env_only_for_non_github():
    f = mod().launch_env
    assert f("git@gitlab.com:a/b.git").get("CCR_FORCE_BUNDLE") == "1"
    assert f("").get("CCR_FORCE_BUNDLE") == "1"
    assert "CCR_FORCE_BUNDLE" not in f("git@github.com:a/b.git")


def test_scope_violations_table():
    f = mod().scope_violations
    scope = ["plugins/axon/scripts/**", "plugins/axon/commands/execute.md", "docs/vi/*.md"]
    assert f(["plugins/axon/scripts/cloud_launch.py"], scope) == []
    assert f(["plugins/axon/scripts/axon_state/core.py"], scope) == []
    assert f(["plugins/axon/commands/execute.md"], scope) == []
    assert f(["docs/vi/05-commands.md"], scope) == []
    assert f(["plugins/axon/commands/work.md"], scope) == ["plugins/axon/commands/work.md"]
    assert f(["docs/vi/sub/x.md"], scope) == ["docs/vi/sub/x.md"]  # single * stops at "/"
    assert f(["README.md", "plugins/axon/scripts/a.py"], scope) == ["README.md"]
    assert f([], scope) == []


def test_scope_violations_plain_entry_covers_the_folder_below_it():
    # TASK-571: briefs name folders ("src/components/product-docs"); a run that created files inside it was thrown
    # away at the end as out of scope. A plain entry (no glob) covers itself and everything below it.
    f = mod().scope_violations
    scope = ["src/components/product-docs", "skills/x/", "AGENTS.md"]
    assert f(["src/components/product-docs/List.tsx", "src/components/product-docs/sub/a.ts"], scope) == []
    assert f(["skills/x/scripts/a.py"], scope) == []
    assert f(["AGENTS.md"], scope) == []
    assert f(["src/components/product-docs-other/a.ts"], scope) == ["src/components/product-docs-other/a.ts"]
    assert f(["AGENTS.md.bak"], scope) == ["AGENTS.md.bak"]
    assert f(["src/components/other.ts"], scope) == ["src/components/other.ts"]


def test_scope_violations_empty_scope_flags_everything():
    # An empty fileScope must never read as "anything goes".
    assert mod().scope_violations(["a.py"], []) == ["a.py"]


def test_scope_violations_blocks_planning_and_parent_escape():
    f = mod().scope_violations
    assert f([".planning/state.json"], ["**"]) == [".planning/state.json"]
    assert f(["../outside.py"], ["**"]) == ["../outside.py"]
    assert f(["/etc/passwd"], ["**"]) == ["/etc/passwd"]


def test_applescript_reuses_a_live_window_and_escapes_the_command():
    f = mod().build_applescript
    reuse = f('echo "hi" \\ there', window_id=38775)
    assert "in tab 1 of window id 38775" in reuse
    assert '\\"hi\\"' in reuse and "\\\\ there" in reuse
    fresh = f("echo ok", window_id=None)
    assert "window id" not in fresh and "do script" in fresh


def test_choose_terminal_reuse_rules():
    f = mod().choose_terminal
    assert f(38775, window_exists=True, tab_busy=False) == ("reuse", 38775)
    assert f(38775, window_exists=True, tab_busy=True) == ("new", None)
    assert f(38775, window_exists=False, tab_busy=False) == ("new", None)
    assert f(None, window_exists=False, tab_busy=False) == ("new", None)


def _launch_cli(argv):
    """Run `main` for `launch` with the machine probe off and `launch` recorded, not run."""
    m = mod()
    calls = []

    def stub(*args, **kw):
        calls.append(kw)
        return {"session_id": "session_X1"}

    err = io.StringIO()
    with patched(m, "_machine_capability", lambda: None), patched(m, "launch", stub), \
            contextlib.redirect_stderr(err):
        try:
            code, _ = _run_main(argv)
        except SystemExit as exc:
            code = exc.code
    return code, err.getvalue(), calls


def test_launch_cli_forwards_model_and_effort(tmp_path):
    brief = str(tmp_path / "b.md")
    code, _, calls = _launch_cli(["launch", "--brief", brief, "--model", "opus", "--effort", "low"])
    assert code == 0
    assert calls and calls[0]["model"] == "opus" and calls[0]["effort"] == "low"
    code, _, calls = _launch_cli(["launch", "--brief", brief, "--follow-up", "x"])
    assert code == 3 and not calls


def _git_repo(path):
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        _subprocess.run(["git", "-C", str(path), *args], check=True)
    (path / "tracked.py").write_text("x = 1\n", encoding="utf-8")
    _subprocess.run(["git", "-C", str(path), "add", "tracked.py"], check=True)
    _subprocess.run(["git", "-C", str(path), "commit", "-qm", "base"], check=True)


def test_stage_untracked_adds_new_source_but_not_ignored_artifact_or_sensitive_files(tmp_path):
    # TASK-537: a round launched over an accepted, uncommitted patch lost its new files.
    _git_repo(tmp_path)
    (tmp_path / ".gitignore").write_text("ignored.log\n", encoding="utf-8")
    (tmp_path / "ignored.log").write_text("x", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "new [1].py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / "gen").mkdir()
    (tmp_path / "gen" / "out.txt").write_text("z", encoding="utf-8")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "a.o").write_text("z", encoding="utf-8")
    (tmp_path / ".env").write_text("TOKEN=1", encoding="utf-8")
    staged = mod().stage_untracked(str(tmp_path), "gen/")
    assert sorted(staged) == [".gitignore", "src/new [1].py"]
    cached = _subprocess.run(["git", "-C", str(tmp_path), "diff", "--cached", "--name-only"],
                             capture_output=True, text=True, check=True).stdout.split("\n")
    assert sorted(n for n in cached if n) == [".gitignore", "src/new [1].py"]
    assert mod().stage_untracked(str(tmp_path), "gen/") == []
    assert mod().stage_untracked(str(tmp_path)) == ["gen/out.txt"]


def test_stage_untracked_failure_is_a_clean_error(tmp_path):
    try:
        mod().stage_untracked(str(tmp_path / "missing"))
    except RuntimeError as err:
        assert "untracked" in str(err)
    else:
        raise AssertionError("expected a RuntimeError")


def test_launch_stages_files_before_the_terminal_and_reports_them(tmp_path):
    order = []
    term = FakeTerminal()

    def recording(script):
        if "do script" in script:
            order.append("terminal")
        return term(script)
    got, _ = launch_in(tmp_path, recording, stage_files=lambda: order.append("stage") or ["a.py"])
    assert order[:2] == ["stage", "terminal"] and got["staged"] == ["a.py"]

    def broken():
        raise RuntimeError("cannot stage the untracked files for the bundle")
    term = FakeTerminal()
    try:
        launch_in(tmp_path, term, stage_files=broken)
    except RuntimeError as err:
        assert err.stage == "start"
        assert not [s for s in term.scripts if "do script" in s]
    else:
        raise AssertionError("expected a start failure")


def test_launch_cli_stages_with_the_artifacts_value(tmp_path):
    m = mod()
    seen = []
    with patched(m, "stage_untracked", lambda repo, artifacts: seen.append((repo, artifacts)) or []):
        code, _, calls = _launch_cli(["launch", "--brief", str(tmp_path / "b.md"),
                                      "--repo", str(tmp_path), "--artifacts", "gen/"])
        assert code == 0
        calls[0]["stage_files"]()
    assert seen == [(str(tmp_path), "gen/")]


def test_launch_cli_rejects_bad_model_and_effort(tmp_path):
    brief = str(tmp_path / "b.md")
    code, err, calls = _launch_cli(["launch", "--brief", brief, "--model", "x; rm"])
    assert code == 3 and not calls
    assert "--model" in err and "unrecognized arguments" not in err
    assert "Traceback" not in err
    code, err, calls = _launch_cli(["launch", "--brief", brief, "--effort", "ultra"])
    assert code == 3 and not calls
    assert "invalid choice" in err and "Traceback" not in err


# ---- accept: one engine call that decides whether a returned cloud report is accepted ----

import re as _re
import subprocess as _subprocess
import sys as _sys

_SESSION = "session_01AbC"
_NONCE = "n0nce42"
_CMD_A = "python3 plugins/axon/scripts/run_tests.py a.py"
_CMD_PIPE = "python3 x.py | tail -3"


def _proof(host="cloud-box", cwd="/workspace/repo"):
    return f"CLOUD-PROOF\n```\nhostname={host}\npwd={cwd}\n```\n"


def _result(cmd, exit_=0, tests="5", word="pass"):
    return f"RESULT: {cmd} | exit={exit_} | tests={tests} | {word}\n"


def _good_report(cmds=(_CMD_A, _CMD_PIPE), tests=("5", "n/a")):
    text = f"Findings here\nROUND: {_NONCE}\n"
    for cmd, t in zip(cmds, tests):
        text += _result(cmd, tests=t)
    return text + _proof()


def _accept(report, kind="explore", cmds=(_CMD_A, _CMD_PIPE), nonce=_NONCE, host="mac", cwd="/Users/me/repo",
            **kw):
    return mod().accept_report(kind, report, _SESSION, host, cwd, list(cmds), nonce, **kw)


def _failed(report, **kw):
    code, verdict = _accept(report, **kw)
    assert code == 2 and verdict["pass"] is False, verdict
    return verdict["failedCheck"]


def test_parse_cloud_proof_reads_host_and_cwd():
    assert mod().parse_cloud_proof("x\n" + _proof("h1", "/w")) == ("h1", "/w")


def test_parse_cloud_proof_reads_indented_and_padded_screen_text():
    text = "".join(f"   {line}".ljust(60) + "\r\n" for line in _proof("h1", "/w with sp").splitlines())
    assert mod().parse_cloud_proof(text) == ("h1", "/w with sp")


def test_parse_cloud_proof_last_block_wins_and_none_without_block():
    assert mod().parse_cloud_proof(_proof("a", "/a") + "mid\n" + _proof("b", "/b")) == ("b", "/b")
    assert mod().parse_cloud_proof("no proof here\n") is None


def test_accept_explore_passes():
    code, verdict = _accept(_good_report())
    assert code == 0 and verdict["pass"] is True
    assert verdict["evidenceChecks"] == f"cloud-claimed;session={_SESSION};commands=2;tests=5"
    assert "," not in verdict["evidenceChecks"]
    assert len(verdict["results"]) == 2


def test_accept_explore_fails_each_check():
    ok = _good_report()
    cases = {
        "cloud-proof": ok.replace("hostname=cloud-box\npwd=/workspace/repo\n", ""),
        "host": _good_report().replace("cloud-box", "mac.local"),
        "cwd": _good_report().replace("/workspace/repo", "/Users/me/repo/sub"),
        "nonce-missing": ok.replace(f"ROUND: {_NONCE}\n", ""),
        "nonce-wrong": ok.replace(f"ROUND: {_NONCE}", "ROUND: other"),
        "nonce-dup": ok.replace(f"ROUND: {_NONCE}\n", f"ROUND: {_NONCE}\nROUND: {_NONCE}\n"),
        "nonce-after": ok.replace(f"ROUND: {_NONCE}\n", "") + f"ROUND: {_NONCE}\n",
    }
    for name, text in cases.items():
        expected = name.split("-")[0] if name != "cloud-proof" else "cloud-proof"
        assert _failed(text) == expected, name
    result_cases = {
        "missing": ok.replace(_result(_CMD_A), ""),
        "exit1": ok.replace(_result(_CMD_A), _result(_CMD_A, exit_=1, word="fail")),
        "exit0-fail": ok.replace(_result(_CMD_A), _result(_CMD_A, word="fail")),
        "exit1-pass": ok.replace(_result(_CMD_A), _result(_CMD_A, exit_=1)),
        "dup": ok.replace(_result(_CMD_A), _result(_CMD_A) * 2),
        "foreign": ok.replace(_result(_CMD_A), _result(_CMD_A) + _result("rm -rf x")),
        "pipe-missing": ok.replace(_result(_CMD_PIPE, tests="n/a"), _result("python3 x.py", tests="n/a")),
    }
    for name, text in result_cases.items():
        assert _failed(text) == "verify", name


def test_accept_explore_pipe_command_matches_exact_text():
    code, verdict = _accept(_good_report(cmds=(_CMD_PIPE,), tests=("3",)), cmds=(_CMD_PIPE,))
    assert code == 0 and verdict["evidenceChecks"].endswith("commands=1;tests=3")


def test_accept_explore_never_runs_patch_steps():
    log = []

    def boom(*a, **k):
        log.append(("patch-step", a))
        raise AssertionError("explore must not touch patches")

    code, _ = _accept(_good_report(), run=boom, extract=boom, verify_applied=boom)
    assert code == 0 and log == []


def test_accept_echoed_brief_and_two_proofs():
    brief = ("## Round: <nonce>\nROUND: <nonce>\n"
             "RESULT: <command> | exit=<n> | tests=<count or n/a> | pass or fail\n"
             "CLOUD-PROOF\n```\nhostname=\npwd=\n```\n")
    assert _accept(brief + _good_report())[0] == 0
    assert _failed(brief) == "cloud-proof"
    assert _failed(_good_report() + _proof("mac", "/Users/me/repo")) == "host"
    # a real report after an echoed brief that carried its own proof block passes: the last block decides
    assert _accept(_proof("mac", "/Users/me/repo") + _good_report())[0] == 0


def _cli(tmp_path, report, kind="explore", extra=(), verify=None, session=_SESSION):
    rep, ver = tmp_path / "r.txt", tmp_path / "v.txt"
    rep.write_text(report, encoding="utf-8")
    ver.write_text("\n".join([_CMD_A, _CMD_PIPE]) + "\n", encoding="utf-8")
    argv = ["accept", "--kind", kind, "--report", str(rep), "--session", session, "--local-host", "mac",
            "--local-cwd", "/Users/me/repo", "--verify", verify or str(ver), "--nonce", _NONCE, *extra]
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            return _run_main(argv)
        except SystemExit as stop:
            return stop.code, ""


def test_accept_exit_codes(tmp_path):
    good = _good_report()
    code, out = _cli(tmp_path, good)
    assert code == 0 and json.loads(out)["pass"] is True
    code, out = _cli(tmp_path, good.replace(f"ROUND: {_NONCE}", "ROUND: x"), extra=["--json"])
    assert code == 2 and json.loads(out)["failedCheck"] == "nonce"
    assert _cli(tmp_path, good, kind="write")[0] == 3
    assert _cli(tmp_path, good, kind="write", extra=["--scope", "a/**"])[0] == 3
    assert _cli(tmp_path, good, kind="write", extra=["--repo", str(tmp_path)])[0] == 3
    assert _cli(tmp_path, good, verify=str(tmp_path / "missing.txt"))[0] == 3
    for bad in ("session_a,b", "session_a;b", "session a", "sess_1", "session_"):
        assert _cli(tmp_path, good, session=bad)[0] == 3, bad
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            _run_main(["accept", "--kind", "explore", "--report", str(tmp_path / "none"),
                       "--session", _SESSION, "--local-host", "mac", "--local-cwd", "/x",
                       "--verify", str(tmp_path / "v.txt"), "--nonce", _NONCE])
        except SystemExit as stop:
            assert stop.code == 3
        else:
            raise AssertionError("an unreadable report is a usage error")


# -- write kind, against real temporary git repositories --

def _write_repo(tmp_path, files=None, name="repo"):
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    for rel, body in (files or {"src/a.txt": "one\ntwo\n", "other.txt": "keep\n"}).items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(body, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    return repo


def _format_patch(repo, change):
    """Run `change(repo)`, commit it, and return the `git format-patch` text; the repo is reset to base."""
    change(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    text = _subprocess.run(["git", "-C", str(repo), "format-patch", "-1", "--stdout", "-M"],
                           capture_output=True, text=True).stdout
    _git(repo, "reset", "-q", "--hard", "HEAD~1")
    return text


def _edit(repo):
    (repo / "src/a.txt").write_text("one\nTWO\n", encoding="utf-8")


def _report_with_patch(patch, indent="  "):
    body = "".join(f"{indent}{line}\n" if line else "\n" for line in patch.splitlines())
    return f"ROUND: {_NONCE}\n" + _result(_CMD_A) + _result(_CMD_PIPE, tests="n/a") + body + _proof()


class _Seam:
    def __init__(self, repo, fail_reverse=False, tamper=False):
        self.repo, self.log, self.fail_reverse, self.tamper = str(repo), [], fail_reverse, tamper

    def run(self, args, input_text=None):
        self.log.append(list(args))
        if self.fail_reverse and args[:2] == ["apply", "-R"]:
            return _subprocess.CompletedProcess(args, 1, "", "boom")
        done = _subprocess.run(["git", "-C", self.repo, *args], capture_output=True, text=True,
                               input=input_text)
        if self.tamper and args == ["apply", "--unidiff-zero"] and done.returncode == 0:
            (pathlib.Path(self.repo) / "src/a.txt").write_text("one\nSOMETHING ELSE\n", encoding="utf-8")
        return done

    def mutating(self):
        return [a for a in self.log
                if a[0] == "apply" and not {"--check", "--numstat", "--summary"} & set(a)]


def _accept_write(report, repo, scope=("src/**",), seam=None, **kw):
    kw.setdefault("run", (seam or _Seam(repo)).run)
    return _accept(report, kind="write", scope=list(scope), repo=str(repo), **kw)


def test_accept_write_real_repo_passes(tmp_path):
    repo = _write_repo(tmp_path)
    report = _report_with_patch(_format_patch(repo, _edit))
    code, verdict = _accept_write(report, repo)
    assert code == 0, verdict
    assert (repo / "src/a.txt").read_text(encoding="utf-8") == "one\nTWO\n"
    assert verdict["evidenceChecks"].startswith("cloud-claimed;session=")


def test_accept_write_fails_each_check(tmp_path):
    repo = _write_repo(tmp_path)
    good = _format_patch(repo, _edit)
    report = _report_with_patch(good)
    assert _failed(_report_with_patch(""), kind="write", scope=["src/**"], repo=str(repo)) == "patch"
    lines = good.splitlines()
    cut = _report_with_patch("\n".join(lines[:lines.index("+TWO")]))
    assert _failed(cut, kind="write", scope=["src/**"], repo=str(repo)) == "patch-incomplete"
    assert _failed(report, kind="write", scope=["docs/**"], repo=str(repo)) == "scope"
    other = _format_patch(repo, lambda r: (r / "other.txt").write_text("keep\nmore\n", encoding="utf-8"))
    assert _failed(_report_with_patch(other), kind="write", scope=["src/**"], repo=str(repo)) == "scope"
    # git apply --check fails: the worktree no longer matches the patch's pre-image
    (repo / "src/a.txt").write_text("changed\nlocally\n", encoding="utf-8")
    assert _failed(report, kind="write", scope=["src/**"], repo=str(repo)) == "apply-check"
    assert (repo / "src/a.txt").read_text(encoding="utf-8") == "changed\nlocally\n"


def test_accept_write_rename_with_out_of_scope_source_fails(tmp_path):
    repo = _write_repo(tmp_path, {"other.txt": "a\nb\nc\nd\ne\nf\ng\nh\n", "src/x.txt": "x\n"})

    def move(r):
        _git(r, "mv", "other.txt", "src/moved.txt")
        (r / "src/moved.txt").write_text("a\nb\nc\nd\ne\nf\ng\nH\n", encoding="utf-8")

    patch = _format_patch(repo, move)
    assert "rename from other.txt" in patch
    assert _failed(_report_with_patch(patch), kind="write", scope=["src/**"], repo=str(repo)) == "scope"
    assert not (repo / "src/moved.txt").exists()


def test_accept_write_path_with_a_space_in_scope_passes(tmp_path):
    repo = _write_repo(tmp_path)
    patch = _format_patch(repo, lambda r: (r / "src/my file.txt").write_text("hi\n", encoding="utf-8"))
    code, verdict = _accept_write(_report_with_patch(patch), repo)
    assert code == 0, verdict
    assert (repo / "src/my file.txt").exists()


def test_accept_write_blob_mismatch_fails_and_rolls_back(tmp_path):
    repo = _write_repo(tmp_path)
    report = _report_with_patch(_format_patch(repo, _edit))
    # tamper with the post-image blob id on the screen: apply works, verify_applied sees a mismatch
    report = _re.sub(r"index ([0-9a-f]+)\.\.[0-9a-f]+", lambda m: f"index {m.group(1)}..{'1' * 7}", report)
    seam = _Seam(repo)
    code, verdict = _accept_write(report, repo, seam=seam)
    assert code == 2 and verdict["failedCheck"] == "verify-applied"
    assert (repo / "src/a.txt").read_text(encoding="utf-8") == "one\ntwo\n"


def test_accept_write_rollback_keeps_unrelated_edits(tmp_path):
    repo = _write_repo(tmp_path)
    report = _report_with_patch(_format_patch(repo, _edit))
    (repo / "other.txt").write_text("keep\nmy unrelated edit\n", encoding="utf-8")
    report = _re.sub(r"index ([0-9a-f]+)\.\.[0-9a-f]+", lambda m: f"index {m.group(1)}..{'1' * 7}", report)
    seam = _Seam(repo)
    code, verdict = _accept_write(report, repo, seam=seam)
    assert code == 2 and verdict["failedCheck"] == "verify-applied"
    assert (repo / "src/a.txt").read_text(encoding="utf-8") == "one\ntwo\n"
    assert (repo / "other.txt").read_text(encoding="utf-8") == "keep\nmy unrelated edit\n"
    assert [a[:2] for a in seam.mutating()] == [["apply", "--unidiff-zero"], ["apply", "-R"]]


def test_accept_write_rollback_failure_names_the_files_left_changed(tmp_path):
    repo = _write_repo(tmp_path)
    report = _report_with_patch(_format_patch(repo, _edit))
    report = _re.sub(r"index ([0-9a-f]+)\.\.[0-9a-f]+", lambda m: f"index {m.group(1)}..{'1' * 7}", report)
    code, verdict = _accept_write(report, repo, seam=_Seam(repo, fail_reverse=True))
    assert code == 2 and verdict["failedCheck"] == "rollback-failed"
    assert verdict["files"] == ["src/a.txt"]
    assert (repo / "src/a.txt").read_text(encoding="utf-8") == "one\nTWO\n"


def test_accept_write_order_applies_only_after_every_earlier_check(tmp_path):
    repo = _write_repo(tmp_path)
    good = _report_with_patch(_format_patch(repo, _edit))
    seam = _Seam(repo)
    assert _accept_write(good, repo, seam=seam)[0] == 0
    assert seam.log[-1] == ["apply", "--unidiff-zero"] and seam.mutating() == [["apply", "--unidiff-zero"]]
    assert any("--check" in a for a in seam.log[:-1]) and any("--numstat" in a for a in seam.log[:-1])
    # every failing earlier check leaves the tree untouched and never reaches the real apply
    for text, scope in ((good.replace(f"ROUND: {_NONCE}", "ROUND: x"), ["src/**"]), (good, ["docs/**"])):
        other = _write_repo(tmp_path, name="again" + str(len(seam.log)) + scope[0][:1])
        seam2 = _Seam(other)
        assert _accept_write(text, other, scope=scope, seam=seam2)[0] == 2
        assert seam2.mutating() == []


# -- slice 2: route for review / verify / plan-review, accept purposes --

def _claude_route(*extra, mode="only", host="claude"):
    m = mod()
    with patched(m, "capability", lambda *a, **k: None), patched(m, "_signed_in", lambda: True), \
            patched(m.shutil, "which", lambda name: "/usr/bin/" + name):
        code, out = _run_main(["route", "--host", host, "--mode", mode, "--tasks", "1", *extra])
    return code, json.loads(out)


def test_route_review_and_verify_cloud_under_only():
    for command in ("review", "verify", "plan-review"):
        code, got = _claude_route("--command", command)
        assert code == 0 and got == {"action": "cloud", "reason": None}, command


def test_route_unsupported_flags_stop_under_only():
    table = mod().UNSUPPORTED_UNDER_ONLY
    assert table == {"review": ("all", "mr", "loop", "independent", "perspective", "test"),
                     "verify": ("changed",)}
    for command, flags in table.items():
        for flag in flags:
            code, got = _claude_route("--command", command, "--flag", flag)
            assert code == 2 and got["action"] == "stop", (command, flag)
            assert f"--{flag}" in got["reason"] and "\n" not in got["reason"]
    code, got = _claude_route("--command", "review", "--flag=--include", "--flag=--mr")
    assert code == 2 and "--mr" in got["reason"]
    assert _claude_route("--command", "review", "--flag", "include")[0] == 0
    assert _claude_route("--command", "verify", "--flag", "all")[0] == 0


def test_route_prefer_and_off_keep_review_local():
    for mode in ("prefer", "off"):
        for command in ("review", "verify", "plan-review"):
            code, got = _claude_route("--command", command, "--flag", "all", mode=mode)
            assert code == 0 and got == {"action": "local", "reason": None}, (mode, command)


def test_route_non_launcher_host_stops_for_review():
    code, got = _claude_route("--command", "review", host="codex")
    assert code == 2 and got["action"] == "stop"
    assert "no cloud launcher for host codex" in got["reason"]
    code, got = _run_main(["route", "--host", "claude", "--mode", "only", "--tasks", "2",
                           "--command", "verify"])
    assert code == 2 and "one task at a time" in json.loads(got)["reason"]


def test_route_default_command_is_unchanged():
    base = dict(mode="prefer", cloud_flag=False, inline_flag=False, tasks=1, capability_reason="no claude")
    assert mod().route(**base) == mod().route(**base, command="execute", flags=("all",))
    assert mod().route(**{**base, "mode": "only"})["action"] == "stop"
    assert _claude_route("--flag", "all")[1]["action"] == "cloud"


def _purpose_cli(tmp_path, report, purpose, head="abc1234", verify_lines=(), extra=()):
    rep, ver = tmp_path / "r.txt", tmp_path / "v.txt"
    rep.write_text(report, encoding="utf-8")
    ver.write_text("\n".join(verify_lines), encoding="utf-8")
    argv = ["accept", "--kind", "explore", "--report", str(rep), "--session", _SESSION,
            "--local-host", "mac", "--local-cwd", "/Users/me/repo", "--verify", str(ver),
            "--nonce", _NONCE, "--purpose", purpose, *(["--head", head] if head else []), *extra]
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            code, out = _run_main(argv)
        except SystemExit as stop:
            return stop.code, {}
    return code, json.loads(out)


def _tail(*lines):
    return "".join(line + "\n" for line in lines) + f"ROUND: {_NONCE}\n" + _proof()


def _fence(items):
    return "```findings-json\n" + json.dumps(items) + "\n```"


def _finding(fid="F1", status="open", severity="Important"):
    return {"id": fid, "summary": "s", "status": status, "severity": severity, "location": "a.py:1"}


def _review(verdict="PASS", items=(), head="abc1234"):
    return _tail("notes", f"VERDICT: {verdict}", f"REVIEWED-HEAD: {head}", _fence(list(items)))


def test_accept_report_purposes_allow_empty_verify(tmp_path):
    ok = _review()
    assert _purpose_cli(tmp_path, ok, "review")[0] == 0
    plan = _tail("VERDICT: PASS", "CRITICAL: 0")
    assert _purpose_cli(tmp_path, plan, "plan-review", head=None)[0] == 0
    assert _purpose_cli(tmp_path, _tail("found"), "research", head=None)[0] == 0
    assert _purpose_cli(tmp_path, _tail("REVIEWED-HEAD: abc1234"), "verify")[0] == 3
    assert _cli(tmp_path, _good_report(), kind="write", verify=str(tmp_path / "v.txt"))[0] == 3
    assert _purpose_cli(tmp_path, ok, "review", head=None)[0] == 3
    assert _purpose_cli(tmp_path, ok, "research", head=None, extra=["--kind", "write"])[0] == 3


def test_accept_review_checks_reviewed_head(tmp_path):
    for report in (_review(head="ffff999"), _tail("VERDICT: PASS", _fence([])),
                   _tail("VERDICT: PASS", "REVIEWED-HEAD: abc1234", "REVIEWED-HEAD: abc1234", _fence([]))):
        code, got = _purpose_cli(tmp_path, report, "review")
        assert code == 2 and got["failedCheck"] == "head", report
    code, got = _purpose_cli(tmp_path, _tail("REVIEWED-HEAD: zzz0000", "RESULT: c | exit=0 | tests=n/a | pass"),
                             "verify", verify_lines=["c"])
    assert code == 2 and got["failedCheck"] == "head"
    code, got = _purpose_cli(tmp_path, _tail("REVIEWED-HEAD: abc1234", "RESULT: c | exit=0 | tests=3 | pass"),
                             "verify", verify_lines=["c"])
    assert code == 0 and got["head"] == "abc1234"


def test_accept_verdict_exactly_once(tmp_path):
    fence, head = _fence([]), "REVIEWED-HEAD: abc1234"
    cases = [_tail(head, fence),
             _tail("VERDICT: PASS", "VERDICT: PASS", head, fence),
             _tail("VERDICT: PASS", "VERDICT: CHANGES_REQUIRED", head, fence),
             _tail("VERDICT: MAYBE", head, fence),
             _tail("VERDICT: PASS|PASS_WITH_WARNINGS|CHANGES_REQUIRED", head, fence),
             _tail("VERDICT: PASSED", head, fence)]
    for report in cases:
        code, got = _purpose_cli(tmp_path, report, "review")
        assert code == 2 and got["failedCheck"] == "verdict", report
    # An echoed template line is ignored when exactly one real verdict is present.
    echoed = _tail("VERDICT: PASS|PASS_WITH_WARNINGS|CHANGES_REQUIRED", "VERDICT: PASS", head, fence)
    assert _purpose_cli(tmp_path, echoed, "review")[0] == 0


def test_accept_review_verdict_matches_findings(tmp_path):
    for sev in ("Critical", "Important"):
        for verdict in ("PASS", "PASS_WITH_WARNINGS"):
            code, got = _purpose_cli(tmp_path, _review(verdict, [_finding(severity=sev)]), "review")
            assert code == 2 and got["failedCheck"] == "verdict", (sev, verdict)
        assert _purpose_cli(tmp_path, _review("CHANGES_REQUIRED", [_finding(severity=sev)]), "review")[0] == 0
    quiet = [_finding("F2", severity="Minor"), _finding("F3", status="fixed", severity="Critical")]
    assert _purpose_cli(tmp_path, _review("PASS_WITH_WARNINGS", quiet), "review")[0] == 0
    code, got = _purpose_cli(tmp_path, _review("CHANGES_REQUIRED", quiet), "review")
    assert code == 2 and got["failedCheck"] == "verdict"
    code, got = _purpose_cli(tmp_path, _review("CHANGES_REQUIRED"), "review")
    assert code == 2 and got["failedCheck"] == "verdict"


def test_accept_findings_severity_is_case_insensitive(tmp_path):
    out = tmp_path / "f.json"
    code, got = _purpose_cli(tmp_path, _review("CHANGES_REQUIRED", [_finding(severity="important")]),
                             "review", extra=["--findings-out", str(out)])
    assert code == 0
    assert json.loads(out.read_text(encoding="utf-8"))[0]["severity"] == "Important"


def test_accept_plan_review_critical_count(tmp_path):
    def run(verdict, count_line):
        lines = [f"VERDICT: {verdict}"] + ([count_line] if count_line else [])
        return _purpose_cli(tmp_path, _tail(*lines), "plan-review", head=None)
    assert run("PASS", "CRITICAL: 0")[0] == 0
    assert run("CHANGES", "CRITICAL: 2")[0] == 0
    for verdict, line in (("PASS", "CRITICAL: 1"), ("CHANGES", "CRITICAL: 0"), ("PASS", None),
                          ("PASS", "CRITICAL: many"), ("MAYBE", "CRITICAL: 0")):
        code, got = run(verdict, line)
        assert code == 2 and got["failedCheck"] == "verdict", (verdict, line)


def test_accept_findings_out_round_trips(tmp_path):
    out = tmp_path / "f.json"
    items = [_finding("F1"), _finding("F2", status="fixed", severity="Minor")]
    code, got = _purpose_cli(tmp_path, _review("CHANGES_REQUIRED", items), "review",
                             extra=["--findings-out", str(out)])
    assert code == 0 and got["findingsOut"] == str(out) and got["findingCount"] == 2
    assert oct(out.stat().st_mode & 0o777) == "0o600"
    assert json.loads(out.read_text(encoding="utf-8")) == items
    import sys as _sys
    _sys.path.insert(0, str(SCRIPT.parent))
    import task_state
    assert task_state.load_review_findings(tmp_path, str(out)) == items
    bad_blocks = ["```findings-json\n{nope\n```", "```findings-json\n{\"id\": \"F1\"}\n```", "",
                  _fence([{"summary": "s", "status": "open", "severity": "Minor"}]),
                  _fence([_finding(status="closed")]), _fence([_finding(severity="Huge")]),
                  _fence([_finding("F1"), _finding("F1")]), _fence([5]),
                  _fence([]) + "\n" + _fence([])]
    for block in bad_blocks:
        gone = tmp_path / "g.json"
        report = _tail("VERDICT: PASS", "REVIEWED-HEAD: abc1234", block)
        code, got = _purpose_cli(tmp_path, report, "review", extra=["--findings-out", str(gone)])
        assert code == 2 and got["failedCheck"] == "findings", block
        assert not gone.exists()


def test_accept_verify_purpose_keeps_comma_free_checks(tmp_path):
    report = _tail("REVIEWED-HEAD: abc1234", _result(_CMD_A, tests="4").strip())
    code, got = _purpose_cli(tmp_path, report, "verify", verify_lines=[_CMD_A])
    assert code == 0
    assert got["evidenceChecks"] == f"cloud-claimed;session={_SESSION};commands=1;tests=4"
    assert "," not in got["evidenceChecks"]


def test_accept_result_note_passes_with_warning():
    report = _good_report().replace("| pass\n", "| pass (flaky once)\n", 1)
    code, verdict = _accept(report)
    assert code == 0, verdict
    assert verdict["warnings"] == [f"RESULT for {_CMD_A} carried a note: flaky once"]
    assert verdict["results"][0]["note"] == "flaky once" and "note" not in verdict["results"][1]
    assert _failed(_good_report().replace("| pass\n", "| fail (x)\n", 1)) == "verify"
    bad_exit = _good_report().replace("exit=0 | tests=5 | pass\n", "exit=1 | tests=5 | pass (x)\n", 1)
    assert _failed(bad_exit) == "verify"


def test_accept_result_bad_trailing_text_names_the_rule():
    for tail in ("pass and more", "pass (x) tail", "pass (" + "a" * 201 + ")"):
        report = _good_report().replace("| pass\n", f"| {tail}\n", 1)
        code, verdict = _accept(report)
        assert code == 2 and verdict["failedCheck"] == "verify", tail
        assert "no valid RESULT line for" in verdict["detail"], tail
        assert "must end with | pass or | fail, optionally followed by (note)" in verdict["detail"], tail


def test_accept_patch_failures_carry_next(tmp_path):
    repo = _write_repo(tmp_path)
    good = _format_patch(repo, _edit)
    lines = good.splitlines()
    cut = _report_with_patch("\n".join(lines[:lines.index("+TWO")]))
    for report, check in ((_report_with_patch(""), "patch"), (cut, "patch-incomplete")):
        code, verdict = _accept_write(report, repo)
        assert code == 2 and verdict["failedCheck"] == check
        for text in ("cloud_launch.py followup", "--kind patch", "--nonce", "--followup-report"):
            assert text in verdict["next"], (check, text)


# -- TASK-373: patch return, per-failure next, follow-up kinds --

import argparse as _argparse


def _big_patch(repo, target):
    """A one-file add whose format-patch text is about `target` bytes."""
    rows = max(1, (target - 200) // 36)

    def change(r):
        (r / "src/big.txt").write_text("".join(f"line {i:06d} {'x' * 22}\n" for i in range(rows)), encoding="utf-8")
    return _format_patch(repo, change)


def test_pointer_path_gets_patch_next(tmp_path):
    repo = _write_repo(tmp_path)
    code, verdict = _accept_write(_report_with_patch("the patch is in /tmp/claude-0/p.patch"), repo)
    assert code == 2 and verdict["failedCheck"] == "patch" and verdict["pointer"] == "path"
    assert "--kind patch" in verdict["next"]


def test_pointer_above_gets_patch_next(tmp_path):
    repo = _write_repo(tmp_path)
    code, verdict = _accept_write(_report_with_patch("the patch is in the tool output above"), repo)
    assert verdict["failedCheck"] == "patch" and verdict["pointer"] == "above"
    assert "--kind patch" in verdict["next"]


def test_missing_patch_pointer_none(tmp_path):
    repo = _write_repo(tmp_path)
    code, verdict = _accept_write(_report_with_patch(""), repo)
    assert verdict["failedCheck"] == "patch" and verdict["pointer"] == "none"
    assert verdict["detail"].endswith("cause: missing)") and "--kind patch" in verdict["next"]
    assert mod().patch_pointer("no diff here") == "none"
    assert mod().patch_pointer("see x.patch") == "path"
    assert mod().patch_pointer("output above") == "above"
    assert mod().patch_pointer("run git format-patch and git diff") == "none"


def test_binary_patch_has_no_next(tmp_path):
    repo = _write_repo(tmp_path)
    code, verdict = _accept_write(_report_with_patch("diff --git a/src/f b/src/f\nGIT binary patch\nliteral 1\nAb\n\nthe end\n"), repo)
    assert code == 2 and verdict["failedCheck"] == "patch" and "next" not in verdict


def test_apply_check_failure_names_reprint(tmp_path):
    repo = _write_repo(tmp_path)
    bad = _format_patch(repo, _edit).replace("-two", "-tXo")
    code, verdict = _accept_write(_report_with_patch(bad), repo)
    assert verdict["failedCheck"] == "apply-check" and "--kind reprint" in verdict["next"]


def test_patch_large_warning(tmp_path):
    repo = _write_repo(tmp_path, name="big")
    code, verdict = _accept_write(_report_with_patch(_big_patch(repo, 41000)), repo)
    assert code == 0, verdict
    sizes = [int(w.split()[1]) for w in verdict["warnings"] if w.startswith("patch-large: ")]
    assert len(sizes) == 1 and 40000 < sizes[0] < 42500
    small = _write_repo(tmp_path, name="small")
    patch = _big_patch(small, 39000)
    assert 38000 < len(patch.encode()) <= 40000
    code, verdict = _accept_write(_report_with_patch(patch), small)
    assert code == 0 and "warnings" not in verdict


def test_followup_message_kinds():
    m = mod()
    # TASK-511: every follow-up asks the reply to echo the ROUND line.
    closing = ("Do not run the full suite or the affected command.\n"
               "Put the line `ROUND: n9` on its own line right before the CLOUD-PROOF block.\n"
               "End with the CLOUD-PROOF block (hostname= and pwd=).\n")
    for kind in ("patch", "reprint"):
        text = m.followup_message(kind, "n9")
        assert text.startswith("ROUND: n9\n") and text.endswith(closing)
        assert "tool result" in text and "never retype" in text
    assert "40000" in m.followup_message("patch", "n9")
    reprint = m.followup_message("reprint", "n9")
    assert "git apply --check" in reprint
    assert not any(w in reprint for w in ("recommit", "amend", "new commit"))
    assert "Commit once" in m.followup_message("patch", "n9")
    base = ["ROUND: n9", "Your report had no patch. Commit once if you have not, then print the full patch."]
    assert m.followup_message("write", "n9") == "\n".join(
        base + ["Print `git format-patch -1 -U0 --stdout` right after the RESULT lines."]) + "\n" + closing
    assert m.followup_message("explore", "n9") == "\n".join(base) + "\n" + closing
    try:
        m.followup_message("bogus", "n9")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown kind must raise")


def test_followup_cli_kind(tmp_path):
    m = mod()
    calls = []
    real = m.subprocess.run
    m.subprocess.run = lambda argv, **kw: calls.append(argv) or _subprocess.CompletedProcess(argv, 0, "", "")
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            assert m.main(["followup", "--session", _SESSION, "--kind", "patch", "--nonce", "abc123"]) == 0
            msg = tmp_path / "m.txt"
            msg.write_text(m.followup_message("patch", "abc123"), encoding="utf-8")
            assert m.main(["followup", "--session", _SESSION, "--message-file", str(msg)]) == 0
        assert calls[0] == m.build_followup(_SESSION, m.followup_message("patch", "abc123")) == calls[1]
        for extra in (["--kind", "patch", "--nonce", "x", "--message-file", str(msg)], [],
                      ["--kind", "patch"], ["--message-file", str(msg), "--nonce", "x"]):
            with contextlib.redirect_stderr(io.StringIO()):
                try:
                    m.main(["followup", "--session", _SESSION, *extra])
                except SystemExit as err:
                    assert err.code not in (0, None)
                else:
                    raise AssertionError(extra)
        assert len(calls) == 2
    finally:
        m.subprocess.run = real


def test_patch_limit_values_equal():
    spec = importlib.util.spec_from_file_location("cloud_brief_for_limit", SCRIPT.parent / "cloud_brief.py")
    brief = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(brief)
    assert mod().PATCH_LIMIT_BYTES == brief.PATCH_LIMIT_BYTES == 40000


def test_five_failure_shapes_next_is_one_line(tmp_path):
    repo = _write_repo(tmp_path)
    good = _format_patch(repo, _edit)
    lines = good.splitlines()
    shapes = (("see /tmp/p.patch", "patch"), ("in the tool output above", "patch"),
              (good.replace("-two", "-tXo"), "reprint"), ("", "patch"),
              ("\n".join(lines[:lines.index("+TWO")]), "patch"))
    for patch, kind in shapes:
        code, verdict = _accept_write(_report_with_patch(patch), repo)
        assert code == 2 and f"--kind {kind}" in verdict["next"], (patch, verdict)
        assert "\n" not in verdict["next"]


def test_no_manual_cd_claude_pointer():
    root = SCRIPT.parents[1]
    for sub in ("commands", "skills", "agents"):
        for path in (root / sub).rglob("*.md"):
            assert not _re.search(r"cd .* && claude", path.read_text(encoding="utf-8")), path


def test_flagged_round_section():
    path = SCRIPT.parents[1] / "skills/cloud-dispatch/references/channel-ladder.md"
    text = path.read_text(encoding="utf-8")
    section = text.split("## Flagged round", 1)[1].split("\n## ", 1)[0]
    assert len(section.encode()) <= 900
    for word in ("stop", "never reword", "fresh session", "compact"):
        assert word in section.lower(), word
    assert "--kind patch|reprint" in text
    assert "above 40000 bytes" in text.lower()
    assert len(text.encode()) <= 11838 + 1300


# ---- authoring purposes (TASK-375): spec-check and plan-author ----

_AUTHOR = ("spec-check", "plan-author")


def test_route_authoring_stages_cloud_under_only_and_local_otherwise():
    for command in _AUTHOR:
        code, got = _claude_route("--command", command)
        assert code == 0 and got == {"action": "cloud", "reason": None}, command
        for mode in ("prefer", "off"):
            code, got = _claude_route("--command", command, "--flag", "all", mode=mode)
            assert code == 0 and got == {"action": "local", "reason": None}, (mode, command)
        code, got = _claude_route("--command", command, host="codex")
        assert code == 2 and got["action"] == "stop"
        assert "no cloud launcher for host codex" in got["reason"]
        code, got = _run_main(["route", "--host", "claude", "--mode", "only", "--tasks", "2",
                               "--command", command])
        assert code == 2 and "one task at a time" in json.loads(got)["reason"]


_PLAN_BODY = """# Plan
## Steps
1. First
   - nested item
     - deeper item
## Files
- `a.py`
## Verification
```text
# not a heading
```
Trailing spaces here   """
_SPEC_BODY = """# Spec
## Goal
Do it.
## Requirements
- R1
## Out of scope
- nothing
## Success criteria
- S1
"""
_OPEN_QUESTIONS = "## Open questions\n- Which one?\n"


def _canonical(body):
    return "\n".join(line.rstrip() for line in body.split("\n")).strip("\n") + "\n"


def _doc_report(purpose, body, sha=None, hash_of=None, questions="0", sha_lines=1, proof=True,
                round_line=True):
    import hashlib
    begin, end = {"spec-check": ("SPEC-BEGIN", "SPEC-END"),
                  "plan-author": ("PLAN-BEGIN", "PLAN-END")}[purpose]
    digest = sha or hashlib.sha256(_canonical(hash_of or body).encode()).hexdigest()
    text = "Notes\n" + begin + "\n" + body.rstrip("\n") + "\n" + end + "\n"
    if purpose == "spec-check" and questions is not None:
        text += f"QUESTIONS: {questions}\n"
    text += f"DOC-SHA256: {digest}\n" * sha_lines
    if round_line:
        text += f"ROUND: {_NONCE}\n"
    return text + (_proof() if proof else "")


def _doc_path(tmp_path, name, task="TASK-1"):
    folder = tmp_path / ".planning" / "tasks" / task
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


def _doc_cli(tmp_path, purpose, report, name="plan.md", task="TASK-1"):
    out = _doc_path(tmp_path, name, task)
    code, got = _purpose_cli(tmp_path, report, purpose, head=None, extra=("--doc-out", str(out)))
    return code, got, out


def test_accept_author_purposes_save_the_block_byte_for_byte(tmp_path):
    code, got, out = _doc_cli(tmp_path, "plan-author", _doc_report("plan-author", _PLAN_BODY))
    assert code == 0, got
    assert out.read_text() == _canonical(_PLAN_BODY)
    assert "   - nested item\n     - deeper item\n" in out.read_text()
    assert "# not a heading\n" in out.read_text() and "Trailing spaces here\n" in out.read_text()
    assert got["docOut"] == str(out) and got["docBytes"] == len(out.read_bytes())
    assert got["purpose"] == "plan-author" and "doc" not in got
    assert (out.stat().st_mode & 0o777) == 0o600
    body = _SPEC_BODY + _OPEN_QUESTIONS
    code, got, out = _doc_cli(tmp_path, "spec-check", _doc_report("spec-check", body, questions="2"),
                              "spec.md", task="TASK-2")
    assert code == 0 and got["questions"] == 2 and out.read_text() == _canonical(body)
    code, got = _purpose_cli(tmp_path, _doc_report("spec-check", _SPEC_BODY), "spec-check", head=None)
    assert code == 0 and got["questions"] == 0 and "docOut" not in got


def test_accept_author_purposes_fail_closed_and_save_nothing(tmp_path):
    plan, spec = _PLAN_BODY, _SPEC_BODY
    fenced_files = plan.replace("## Files\n- `a.py`\n", "```\n## Files\n```\n")
    cases = [
        ("plan-author", "doc", _doc_report("plan-author", plan).replace("PLAN-BEGIN\n", "")),
        ("plan-author", "doc", _doc_report("plan-author", plan).replace("PLAN-BEGIN\n", "PLAN-BEGIN\nPLAN-BEGIN\n")),
        ("plan-author", "doc", _doc_report("plan-author", plan).replace("PLAN-BEGIN", "PLAN-X")
         .replace("PLAN-END", "PLAN-BEGIN").replace("PLAN-X", "PLAN-END")),
        ("plan-author", "doc-hash", _doc_report("plan-author", plan.replace("a.py", "TASK-367"),
                                                hash_of=plan.replace("a.py", "TASK-357"))),
        ("plan-author", "doc-hash", _doc_report("plan-author", plan, sha_lines=0)),
        ("plan-author", "doc-hash", _doc_report("plan-author", plan, sha_lines=2)),
        ("plan-author", "doc-hash", _doc_report("plan-author", plan, sha="abc")),
        ("plan-author", "doc-structure", _doc_report("plan-author", plan.replace("## Verification", "## Other"))),
        ("plan-author", "doc-structure", _doc_report("plan-author", fenced_files)),
        ("plan-author", "doc-structure", _doc_report("plan-author", plan + "\n```text\nopen")),
        ("spec-check", "doc-structure", _doc_report("spec-check", spec, questions=None)),
        ("spec-check", "doc-structure", _doc_report("spec-check", spec).replace(
            "QUESTIONS: 0\n", "QUESTIONS: 0\nQUESTIONS: 0\n")),
        ("spec-check", "doc-structure", _doc_report("spec-check", spec, questions="two")),
        ("spec-check", "doc-structure", _doc_report("spec-check", spec, questions="2")),
        ("spec-check", "doc-structure", _doc_report("spec-check", spec.replace("## Goal", "## Aim"))),
        ("spec-check", "cloud-proof", _doc_report("spec-check", spec, proof=False)),
        ("plan-author", "nonce", _doc_report("plan-author", plan, round_line=False)),
    ]
    for n, (purpose, check, report) in enumerate(cases):
        code, got, out = _doc_cli(tmp_path, purpose, report, "plan.md" if purpose == "plan-author" else "spec.md",
                                  task=f"TASK-{n + 10}")
        assert code == 2 and got["failedCheck"] == check, (n, got)
        assert not out.exists(), n


def test_accept_spec_check_zero_count_cannot_hide_listed_questions(tmp_path):
    listed = _SPEC_BODY + _OPEN_QUESTIONS
    code, got, out = _doc_cli(tmp_path, "spec-check", _doc_report("spec-check", listed, questions="0"),
                              "spec.md", task="TASK-3")
    assert code == 2 and got["failedCheck"] == "doc-structure" and "lists questions" in got["detail"], got
    assert not out.exists()
    for marker in ("None", "none", "N/A", "-", "\u2014"):
        body = _SPEC_BODY + f"## Open questions\n{marker}\n"
        code, got, out = _doc_cli(tmp_path, "spec-check", _doc_report("spec-check", body, questions="0"),
                                  "spec.md", task="TASK-4")
        assert code == 0 and got["questions"] == 0, (marker, got)
    code, got, out = _doc_cli(tmp_path, "spec-check", _doc_report("spec-check", _SPEC_BODY, questions="0"),
                              "spec.md", task="TASK-5")
    assert code == 0, got
    code, got, out = _doc_cli(tmp_path, "spec-check", _doc_report("spec-check", listed, questions="2"),
                              "spec.md", task="TASK-6")
    assert code == 0 and got["questions"] == 2, got


def test_accept_spec_check_accepts_a_dotted_no_questions_marker(tmp_path):
    for i, marker in enumerate(("None.", "none.", "N/A."), start=7):
        body = _SPEC_BODY + f"## Open questions\n{marker}\n"
        code, got, out = _doc_cli(tmp_path, "spec-check", _doc_report("spec-check", body, questions="0"),
                                  "spec.md", task=f"TASK-{i}")
        assert code == 0 and got["questions"] == 0, (marker, got)
    for i, text in enumerate(("None. Maybe a flag?", "Which one."), start=10):
        body = _SPEC_BODY + f"## Open questions\n{text}\n"
        code, got, out = _doc_cli(tmp_path, "spec-check", _doc_report("spec-check", body, questions="0"),
                                  "spec.md", task=f"TASK-{i}")
        assert code == 2 and got["failedCheck"] == "doc-structure", (text, got)


def test_accept_author_hash_without_final_newline_passes(tmp_path):
    import hashlib
    sha = hashlib.sha256(_canonical(_PLAN_BODY)[:-1].encode()).hexdigest()
    code, got, out = _doc_cli(tmp_path, "plan-author", _doc_report("plan-author", _PLAN_BODY, sha=sha))
    assert code == 0, got
    assert out.read_text() == _canonical(_PLAN_BODY)
    wrong = hashlib.sha256((_canonical(_PLAN_BODY) + "\n").encode()).hexdigest()
    code, got, out = _doc_cli(tmp_path, "plan-author", _doc_report("plan-author", _PLAN_BODY, sha=wrong),
                              task="TASK-2")
    expected = hashlib.sha256(_canonical(_PLAN_BODY).encode()).hexdigest()
    assert code == 2 and got["failedCheck"] == "doc-hash" and expected in got["detail"], got


def test_accept_spec_check_list_none_marker_counts_as_empty(tmp_path):
    for i, marker in enumerate(("- none", "- None.", "* N/A", "+ none"), start=20):
        body = _SPEC_BODY + f"## Open questions\n{marker}\n"
        code, got, out = _doc_cli(tmp_path, "spec-check", _doc_report("spec-check", body, questions="0"),
                                  "spec.md", task=f"TASK-{i}")
        assert code == 0 and got["questions"] == 0, (marker, got)
    for i, text in enumerate(("- Which flag?", "- none, but maybe X"), start=30):
        body = _SPEC_BODY + f"## Open questions\n{text}\n"
        code, got, out = _doc_cli(tmp_path, "spec-check", _doc_report("spec-check", body, questions="0"),
                                  "spec.md", task=f"TASK-{i}")
        assert code == 2 and got["failedCheck"] == "doc-structure", (text, got)


def test_doc_out_problem_is_pure_and_strict(tmp_path):
    import cloud_launch
    good = _doc_path(tmp_path, "plan.md")
    assert cloud_launch.doc_out_problem(str(good)) is None
    for name in ("spec.md", "plan.md", "plan-review-findings.md"):
        assert cloud_launch.doc_out_problem(str(_doc_path(tmp_path, name, "TASK-77"))) is None
    assert cloud_launch.doc_out_problem("/tmp/plan.md")
    assert cloud_launch.doc_out_problem(str(tmp_path / "plan.md"))
    assert cloud_launch.doc_out_problem(str(_doc_path(tmp_path, "other.md")))
    assert cloud_launch.doc_out_problem(str(_doc_path(tmp_path, "plan.md", "TASKX")))
    link = _doc_path(tmp_path, "spec.md", "TASK-8")
    link.symlink_to(tmp_path / "elsewhere.md")
    assert "symlink" in cloud_launch.doc_out_problem(str(link))
    real = tmp_path / ".planning" / "tasks" / "TASK-8"
    alias = tmp_path / ".planning" / "tasks" / "TASK-88"
    alias.symlink_to(real, target_is_directory=True)
    assert "symlink" in cloud_launch.doc_out_problem(str(alias / "plan.md"))


def test_accept_doc_out_refuses_bad_paths_before_writing(tmp_path):
    ok = _doc_report("plan-author", _PLAN_BODY)
    outside = tmp_path / "plan.md"
    wrong = _doc_path(tmp_path, "notes.md", "TASK-20")
    target = tmp_path / "victim.md"
    target.write_text("keep")
    link = _doc_path(tmp_path, "plan.md", "TASK-21")
    link.symlink_to(target)
    for path in (outside, wrong, link):
        code, _ = _purpose_cli(tmp_path, ok, "plan-author", head=None, extra=("--doc-out", str(path)))
        assert code == 3, path
    assert not outside.exists() and not wrong.exists() and target.read_text() == "keep"
    for name in ("spec.md", "plan.md", "plan-review-findings.md"):
        purpose, report = (("plan-review", _tail("VERDICT: CHANGES", "CRITICAL: 1"))
                           if name == "plan-review-findings.md" else ("plan-author", ok))
        path = _doc_path(tmp_path, name, "TASK-22")
        code, got = _purpose_cli(tmp_path, report, purpose, head=None, extra=("--doc-out", str(path)))
        assert code == 0 and path.exists(), (name, got)
        assert not list(path.parent.glob("*.tmp"))


def test_accept_doc_out_usage_and_plan_review_report(tmp_path):
    out = _doc_path(tmp_path, "plan-review-findings.md")
    ok = _tail("VERDICT: CHANGES", "- F1 broken thing   ", "CRITICAL: 1")
    for purpose in ("review", "verify", "research"):
        code, _ = _purpose_cli(tmp_path, ok, purpose, verify_lines=(_CMD_A,) if purpose == "verify" else (),
                               extra=("--doc-out", str(out)))
        assert code == 3, purpose
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            _run_main(["accept", "--kind", "write", "--report", "r", "--session", _SESSION,
                       "--local-host", "mac", "--local-cwd", "/x", "--verify", "v", "--nonce", _NONCE,
                       "--scope", "a", "--repo", str(tmp_path), "--doc-out", str(out)])
        except SystemExit as stop:
            assert stop.code == 3
        else:
            raise AssertionError("expected a usage error")
    assert not out.exists()
    code, got = _purpose_cli(tmp_path, ok, "plan-review", head=None, extra=("--doc-out", str(out)))
    assert code == 0, got
    assert out.read_text() == "VERDICT: CHANGES\n- F1 broken thing\nCRITICAL: 1\n"
    assert "CLOUD-PROOF" not in out.read_text() and "ROUND" not in out.read_text()
    bad = _doc_path(tmp_path, "plan-review-findings.md", "TASK-9")
    code, got = _purpose_cli(tmp_path, _tail("VERDICT: PASS", "CRITICAL: 2"), "plan-review", head=None,
                             extra=("--doc-out", str(bad)))
    assert code == 2 and not bad.exists()


# --- TASK-370: the stop reasons the orchestrate up-front gate quotes ---------------------

def _route_cli(mode, *flags, tasks=1):
    proc = _subprocess.run(
        [_sys.executable, str(SCRIPT), "route", "--host", "claude", "--mode", mode,
         *flags, "--tasks", str(tasks)], capture_output=True, text=True)
    return proc.returncode, json.loads(proc.stdout)


def test_route_upfront_table_for_orchestrate():
    one_task = "cloud runs one task at a time"
    for mode in ("off", "prefer", "only"):
        # --inline
        got = _route(mode=mode, inline_flag=True)
        if mode == "only":
            assert got["action"] == "stop"
            assert "this work does not run on this machine" in got["reason"]
            assert "/axon:cloud set prefer" in got["reason"]
        else:
            assert got == {"action": "local", "reason": "cloud skipped on request"}
        # --cloud
        got = _route(mode=mode, cloud_flag=True, tasks=2)
        if mode == "off":
            assert got["action"] == "stop"
            assert "execute.cloud is off" in got["reason"]
            assert "/axon:cloud set prefer" in got["reason"]
        else:
            assert got == {"action": "stop", "reason": one_task}
        # more than one task, no flag
        got = _route(mode=mode, tasks=2)
        expected = {"off": {"action": "local", "reason": None},
                    "prefer": {"action": "local", "reason": one_task},
                    "only": {"action": "stop", "reason": one_task}}[mode]
        assert got == expected
    assert _route(mode="off") == {"action": "local", "reason": None}


def test_route_upfront_cli_exit_codes():
    code, got = _route_cli("off")
    assert (code, got) == (0, {"action": "local", "reason": None})
    code, got = _route_cli("off", "--cloud")
    assert code == 2 and "execute.cloud is off" in got["reason"]
    code, got = _route_cli("only", "--inline")
    assert code == 2 and "this work does not run on this machine" in got["reason"]
    code, got = _route_cli("prefer", "--inline")
    assert (code, got["reason"]) == (0, "cloud skipped on request")
    code, got = _route_cli("only", tasks=2)
    assert (code, got["reason"]) == (2, "cloud runs one task at a time")
    code, got = _route_cli("prefer", tasks=2)
    assert (code, got["action"]) == (0, "local")
