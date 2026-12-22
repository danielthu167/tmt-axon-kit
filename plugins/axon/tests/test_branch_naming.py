import json, pathlib, subprocess, sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from task_state_test_helpers import task_state  # noqa: E402

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "task_state.py"


def run(repo, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                          capture_output=True, text=True)


def init_repo(repo, account="alice"):
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    run(repo, "init")
    run(repo, "config", "git", "set", "--account", account)


def branch_of(repo, task_id):
    data = json.loads((repo / ".planning/state.json").read_text(encoding="utf-8"))
    task = next(t for t in data["tasks"] if t["id"] == task_id)
    return task["workspace"]["branch"]


def test_default_template_matches_legacy_shape(tmp_path):
    init_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "add scale parser",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"alice/axon/{tid}-add-scale-parser"


def test_custom_template_is_rendered(tmp_path):
    init_repo(tmp_path)
    assert run(tmp_path, "config", "git", "set",
               "--branch-template", "{tool}/{id}-{slug}").returncode == 0
    tid = run(tmp_path, "create", "--title", "add scale parser",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"axon/{tid}-add-scale-parser"


def test_type_token_is_rendered(tmp_path):
    init_repo(tmp_path)
    run(tmp_path, "config", "git", "set", "--branch-template", "{type}/{id}-{slug}")
    tid = run(tmp_path, "create", "--title", "fix leak", "--type", "bugfix",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"bugfix/{tid}-fix-leak"


def test_unknown_token_is_refused_at_config_time(tmp_path):
    init_repo(tmp_path)
    res = run(tmp_path, "config", "git", "set", "--branch-template", "{oops}/{id}")
    assert res.returncode != 0
    assert "oops" in (res.stderr + res.stdout)


def test_template_without_id_is_refused(tmp_path):
    init_repo(tmp_path)
    res = run(tmp_path, "config", "git", "set", "--branch-template", "{tool}/{slug}")
    assert res.returncode != 0


def test_template_producing_invalid_ref_is_refused(tmp_path):
    init_repo(tmp_path)
    res = run(tmp_path, "config", "git", "set", "--branch-template", "{id}..{slug}")
    assert res.returncode != 0


def test_malformed_token_braces_are_refused(tmp_path):
    """Regex token chỉ thấy chữ thường viết đúng, còn git thì CHO PHÉP dấu ngoặc
    nhọn trong tên ref — nên `{ID}` từng chui thẳng vào tên branch thật."""
    init_repo(tmp_path)
    res = run(tmp_path, "config", "git", "set",
              "--branch-template", "{tool}/{ID}-{id}-{slug}")
    assert res.returncode != 0
    assert "{ID}" in (res.stderr + res.stdout)
    # Ngoặc mở không đóng cũng vậy: check-ref-format không phản đối.
    assert run(tmp_path, "config", "git", "set",
               "--branch-template", "{id}/{tool").returncode != 0
    # Không có cái nào lọt vào config.
    assert "branchTemplate" not in json.loads(
        run(tmp_path, "config", "git", "show", "--json").stdout)


def test_malformed_template_cannot_reach_a_real_branch_name(tmp_path):
    """Đường ĐỌC cũng phải chặn: `.planning/config.json` được commit + push nên
    template hỏng có thể tới từ merge của người khác, không qua `config git set`."""
    init_repo(tmp_path)
    path = tmp_path / ".planning/config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config.setdefault("git", {})["branchTemplate"] = "{tool}/{ID}-{id}-{slug}"
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    res = run(tmp_path, "create", "--title", "second task here", "--preset", "fast-track")
    assert res.returncode != 0
    assert "{ID}" in (res.stderr + res.stdout)


def test_non_string_template_fails_cleanly_instead_of_crashing(tmp_path):
    """Cùng đường ĐỌC đó, nhưng sai KIỂU chứ không sai cú pháp: `re.sub` ném
    `TypeError` trần và create chết bằng traceback — không manh mối nào nối về
    config. Kiểm tra kiểu chỉ tồn tại ở `validate_branch_template`, mà hàm đó chỉ
    đường GHI mới với tới."""
    for index, bad in enumerate((7, {"a": 1}, ["x"], True)):
        repo = tmp_path / f"repo-{index}-{type(bad).__name__}"
        repo.mkdir()
        init_repo(repo)
        path = repo / ".planning/config.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        config.setdefault("git", {})["branchTemplate"] = bad
        path.write_text(json.dumps(config, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        res = run(repo, "create", "--title", "second task here",
                  "--preset", "fast-track")
        assert res.returncode != 0, (bad, res.stdout)
        combined = res.stderr + res.stdout
        assert "Traceback" not in combined, (bad, combined)
        assert "TypeError" not in combined, (bad, combined)
        assert "branchTemplate" in combined, (bad, combined)
        # Thông điệp phải chỉ được cả chỗ hỏng lẫn đường thoát.
        assert ".planning/config.json" in combined, (bad, combined)
        assert "--branch-template ''" in combined, (bad, combined)


def test_blank_string_template_fails_cleanly(tmp_path):
    """Chuỗi toàn khoảng trắng là truthy nên nó ĐI TỚI `re.sub`, render ra tên
    rỗng, rồi chết ở `check-ref-format` với một câu nói về "authenticated git
    account" — sai chỗ, sai lúc. Chặn tại đường đọc, nói đúng tên field."""
    init_repo(tmp_path)
    path = tmp_path / ".planning/config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config.setdefault("git", {})["branchTemplate"] = "   "
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    res = run(tmp_path, "create", "--title", "second task here", "--preset", "fast-track")
    assert res.returncode != 0
    assert "branchTemplate" in (res.stderr + res.stdout)


def test_empty_branch_template_clears_the_key(tmp_path):
    """Không có đường này thì cách DUY NHẤT quay về template mặc định là sửa tay
    `config.json`: mọi giá trị khác chỉ ghi đè chứ không gỡ được key."""
    init_repo(tmp_path)
    assert run(tmp_path, "config", "git", "set",
               "--branch-template", "{tool}/{id}-{slug}").returncode == 0
    res = run(tmp_path, "config", "git", "set", "--branch-template", "")
    assert res.returncode == 0, res.stderr
    assert "branchTemplate" not in json.loads(res.stdout)
    tid = run(tmp_path, "create", "--title", "add scale parser",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"alice/axon/{tid}-add-scale-parser"


def test_empty_token_between_separators_is_collapsed():
    # Task 3 will blank {account} when git.namespace equals the account, relying on
    # render_branch_template to clean up the resulting empty segment. This test
    # exercises the collapse behavior by blanking a token that sits BETWEEN two
    # literal separators in the template, producing `//` before cleanup.
    rendered = task_state.render_branch_template(
        "{account}/{tool}/{id}-{slug}",
        {"account": "acme", "tool": "", "type": "task", "id": "TASK-1", "slug": "x"})
    assert "//" not in rendered
    assert rendered == "acme/TASK-1-x"


def test_empty_leading_token_is_stripped():
    # Task 3 will blank {account} when git.namespace equals the account. This test
    # exercises the leading/trailing-slash cleanup by blanking the first token,
    # which leaves a leading slash to be stripped.
    rendered = task_state.render_branch_template(
        "{account}/{tool}/{id}-{slug}",
        {"account": "", "tool": "axon", "type": "task", "id": "TASK-1", "slug": "x"})
    assert not rendered.startswith("/")
    assert not rendered.endswith("/")
    assert rendered == "axon/TASK-1-x"


def test_account_segment_dropped_when_namespace_matches(tmp_path):
    init_repo(tmp_path, account="alice")
    run(tmp_path, "config", "git", "set", "--namespace", "alice")
    tid = run(tmp_path, "create", "--title", "add scale parser",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"axon/{tid}-add-scale-parser"


def test_account_segment_kept_when_namespace_differs(tmp_path):
    init_repo(tmp_path, account="alice")
    run(tmp_path, "config", "git", "set", "--namespace", "acme-team")
    tid = run(tmp_path, "create", "--title", "add scale parser",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"alice/axon/{tid}-add-scale-parser"


def test_account_segment_kept_when_namespace_unset(tmp_path):
    init_repo(tmp_path, account="alice")
    tid = run(tmp_path, "create", "--title", "add scale parser",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"alice/axon/{tid}-add-scale-parser"


# A title long enough that slugify() must cut it, losing the words that carry the
# point. This is the exact shape the branch names in this repo actually take.
LONG_TITLE = "tai lieu gui khach phai standalone khong phu thuoc file ngoai"


def test_long_title_without_slug_is_refused(tmp_path):
    # The whole point of the task: silently shipping a truncated slug is the bug.
    init_repo(tmp_path)
    result = run(tmp_path, "create", "--title", LONG_TITLE, "--preset", "fast-track")
    assert result.returncode != 0
    # The message must show what would be lost AND how to fix it, because the error
    # text is the delivery channel for the naming rule on hosts that never read the
    # command docs.
    assert "tai-lieu-gui-khach-phai" in result.stderr
    assert "--slug" in result.stderr


def test_long_title_with_explicit_slug_uses_it(tmp_path):
    init_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", LONG_TITLE,
              "--slug", "standalone-customer-docs",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"alice/axon/{tid}-standalone-customer-docs"


def test_short_title_still_needs_no_slug(tmp_path):
    # Regression guard: the fail-closed path must not spread to titles that lose
    # nothing, or every existing caller breaks for no benefit.
    init_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", "add scale parser",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"alice/axon/{tid}-add-scale-parser"


def test_explicit_slug_strips_vietnamese_accents(tmp_path):
    init_repo(tmp_path)
    tid = run(tmp_path, "create", "--title", LONG_TITLE,
              "--slug", "tài liệu gửi khách",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"alice/axon/{tid}-tai-lieu-gui-khach"


def test_explicit_slug_over_limit_is_refused(tmp_path):
    # Refuse rather than truncate: truncating an explicit slug would re-commit the
    # very bug this task removes, and here there is a human to ask for a shorter one.
    init_repo(tmp_path)
    result = run(tmp_path, "create", "--title", "add scale parser",
                 "--slug", "a" * 33, "--preset", "fast-track")
    assert result.returncode != 0
    assert "32" in result.stderr


def test_explicit_slug_of_only_punctuation_is_refused(tmp_path):
    init_repo(tmp_path)
    result = run(tmp_path, "create", "--title", "add scale parser",
                 "--slug", "!!!", "--preset", "fast-track")
    assert result.returncode != 0


def test_explicit_slug_works_with_custom_template(tmp_path):
    init_repo(tmp_path)
    run(tmp_path, "config", "git", "set", "--branch-template", "{tool}/{id}-{slug}")
    tid = run(tmp_path, "create", "--title", LONG_TITLE,
              "--slug", "standalone-customer-docs",
              "--preset", "fast-track").stdout.strip().splitlines()[-1]
    assert branch_of(tmp_path, tid) == f"axon/{tid}-standalone-customer-docs"
