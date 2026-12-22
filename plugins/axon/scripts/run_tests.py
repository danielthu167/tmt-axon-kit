#!/usr/bin/env python3
"""Run axon verification tiers without external test dependencies."""

from __future__ import annotations

import argparse
import functools
import inspect
import io
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest

PLUGIN_ROOT = pathlib.Path(__file__).parents[1]
REPO_ROOT = PLUGIN_ROOT.parents[1]

# Phần cây mà một lượt suite THỰC SỰ đọc. Mặc định là CẢ REPO, vì vùng đọc rộng
# hơn `plugins/axon` nhiều: contract test mở `docs/**` và `README.md` ở gốc,
# manifest test mở `scripts/build-release.sh`. Liệt kê tay vài thư mục là cách
# chắc chắn bỏ sót — và một guard mù đúng chỗ nó phải canh thì tệ hơn không có.
#
# Loại trừ duy nhất là `.planning`: máy này chạy nhiều phiên AXON song song, ghi
# control-plane (`state.json`, `tasks/**`, journal) trong lúc suite chạy là
# chuyện thường và vô hại với suite. Guard hay báo động giả thì người ta tắt đi.
READ_SURFACE = (".", ":(exclude).planning")
# Ngoại lệ của ngoại lệ: effect project-local nằm trong `.planning` nhưng ĐƯỢC
# contract test đọc từ đĩa, nên vẫn thuộc vùng đọc. Phải hỏi riêng — pathspec
# loại trừ của git thắng pathspec bao gồm, nên không gộp chung một lệnh được.
EFFECTS_SURFACE = (".planning/effects",)

FAST_FILES = (
    "plugins/axon/tests/test_core.py",
    "plugins/axon/tests/test_codebase_map.py",
    "plugins/axon/tests/test_policy_conflicts.py",
    "plugins/axon/tests/test_platform_contract.py",
    "plugins/axon/tests/test_platform_smoke.py",
    "plugins/axon/tests/test_import_surface.py",
    "plugins/axon/tests/test_rendering.py",
    "plugins/axon/tests/test_local_time_display.py",
    "plugins/axon/tests/test_test_runner.py",
    "plugins/axon/tests/test_cloud_brief.py",
    "plugins/axon/tests/test_cloud_brief_engine.py",
    "plugins/axon/tests/test_cloud_launch.py",
    "plugins/axon/tests/test_cloud_api.py",
    "plugins/axon/tests/test_cloud_loop.py",
    "plugins/axon/tests/test_cloud_guard.py",
    "plugins/axon/tests/test_contract_about.py",
    "plugins/axon/tests/test_contract_brainstorming_scripts.py",
    "plugins/axon/tests/test_contract_cloud_coverage.py",
    "plugins/axon/tests/test_contract_execution.py",
    "plugins/axon/tests/test_contract_gates.py",
    "plugins/axon/tests/test_contract_lifecycle.py",
    "plugins/axon/tests/test_contract_misc.py",
    "plugins/axon/tests/test_contract_native_choice.py",
    "plugins/axon/tests/test_contract_researching_web.py",
    "plugins/axon/tests/test_contract_skill_visibility.py",
    "plugins/axon/tests/test_default_branch_hygiene.py",
    "plugins/axon/tests/test_control_plane_branch_docs.py",
    "plugins/axon/tests/test_command_doc_invariants.py",
    "plugins/axon/tests/test_hook_command_shapes.py",
    "plugins/axon/tests/test_sandbox_contract.py",
    "plugins/axon/tests/test_axon_state_shim.py",
    "plugins/axon/tests/test_hygiene_digest_sync.py",
    "plugins/axon/tests/test_prose_budget.py",
    "plugins/axon/tests/test_bundle_sync.py",
    "plugins/axon/tests/test_links.py",
    "plugins/axon/tests/test_install_global.py",
    "plugins/axon/tests/test_install_cursor_hooks.py",
    "plugins/axon/tests/test_install_wizard.py",
    "plugins/axon/tests/test_refresh_all_ai_effect.py",
    "plugins/axon/tests/test_install_registry.py",
    "plugins/axon/tests/test_workspace_registry.py",
    "plugins/axon/tests/test_refresh_all.py",
    "plugins/axon/tests/test_refresh_installs_effect.py",
    "plugins/axon/tests/test_check_multi_ai_effect.py",
    "plugins/axon/tests/test_install_gemini.py",
    "plugins/axon/tests/test_ship_merge_permission.py",
    "plugins/axon/tests/test_build_release_manifest.py",
    "plugins/axon/tests/test_publish_public.py",
    "plugins/axon/tests/test_gitio_hardening.py",
    "plugins/axon/tests/test_tree_freeze_guard.py",
    "plugins/axon/tests/test_state_portability.py",
    "plugins/axon/tests/test_provider_local.py",
    "plugins/axon/tests/test_ship_provider_remote.py",
    "plugins/axon/tests/test_portable_paths.py",
    "plugins/axon/tests/test_bench_harness.py",
    "plugins/axon/tests/test_model_bench.py",
    "plugins/axon/tests/test_preflight_payload.py",
    "plugins/axon/tests/test_agents_bootstrap.py",
    # TASK-404: reads command prose and repo guides only.
    "plugins/axon/tests/test_contract_host_guide_discovery.py",
    # TASK-427: reads hooks.json, prose and the git index only.
    "plugins/axon/tests/test_contract_exec_bits.py",
    "plugins/axon/tests/test_team_lease.py",
    # TASK-272: peers.py unit cases with fake ports, no git.
    "plugins/axon/tests/test_peers_unit.py",
    # TASK-384: static prose read of commands/orchestrate.md, tracked but unregistered on base.
    "plugins/axon/tests/test_orchestrate_cloud_gate.py",
)
SLOW_FILES = (
    # TASK-233. Measured 4.2s with the unit cases alone, 28.7s once the Task 3
    # CLI/doctor cases landed: each spawns task_state.py, a ~17k-line module.
    "plugins/axon/tests/test_source_home.py",
    # TASK-287: both git-init an origin + clone per case; the CLI file also spawns task_state.py.
    "plugins/axon/tests/test_update_check.py",
    "plugins/axon/tests/test_self_update_cli.py",
    # TASK-297: builds git worktrees per case to probe unfinished code.
    "plugins/axon/tests/test_suggested_next.py",
    "plugins/axon/tests/test_task_state_git_identity.py",
    "plugins/axon/tests/test_task_state_core.py",
    "plugins/axon/tests/test_task_state_docs_debt.py",
    "plugins/axon/tests/test_task_state_evidence.py",
    "plugins/axon/tests/test_task_state_journal.py",
    "plugins/axon/tests/test_task_state_liveness.py",
    "plugins/axon/tests/test_task_state_misc.py",
    "plugins/axon/tests/test_task_state_planning_sync.py",
    # TASK-314: explore commit-note — temp planning repo + CLI/git, same band as planning sync.
    "plugins/axon/tests/test_explore_commit_note.py",
    "plugins/axon/tests/test_task_state_policy.py",
    # ~45s: every case drives the real CLI as a subprocess against a temp repo.
    "plugins/axon/tests/test_research_log.py",
    "plugins/axon/tests/test_task_state_profile.py",
    "plugins/axon/tests/test_task_state_hardening.py",
    "plugins/axon/tests/test_task_state_hardening_gitsync.py",
    "plugins/axon/tests/test_task_state_hardening_concurrency.py",
    "plugins/axon/tests/test_task_state_link_sync.py",
    "plugins/axon/tests/test_execution_scope.py",
    "plugins/axon/tests/test_inline_accept_base.py",
    "plugins/axon/tests/test_ship_landed.py",
    "plugins/axon/tests/test_execution_guard.py",
    "plugins/axon/tests/test_link_design_gates.py",
    "plugins/axon/tests/test_ship_materialize_inline.py",
    "plugins/axon/tests/test_inline_checkpoint.py",
    "plugins/axon/tests/test_worktree_status_selector.py",
    "plugins/axon/tests/test_branch_naming.py",
    "plugins/axon/tests/test_mode_switch.py",
    "plugins/axon/tests/test_ship_inline_to_l3.py",
    "plugins/axon/tests/test_ship_l3_gate.py",
    "plugins/axon/tests/test_ship_completion.py",
    "plugins/axon/tests/test_effect_artifacts.py",
    "plugins/axon/tests/test_ship_reconcile_head.py",
    "plugins/axon/tests/test_stale_auth_skip_notice.py",
    "plugins/axon/tests/test_ship_work.py",
    "plugins/axon/tests/test_codebase_map_cli.py",
    "plugins/axon/tests/test_skill_proposals.py",
    "plugins/axon/tests/test_control_root_pointer.py",
    "plugins/axon/tests/test_focus_runtime.py",
    "plugins/axon/tests/test_doctor_portability.py",
    # TASK-169: moved down from `fast`. These spawn a hook or an installer per case,
    # so they cost seconds per test while the contract tests around them cost
    # milliseconds. Measured after the engine fix: 42.5s / 28.9s / 28.4s / 8.6s /
    # 7.6s / 4.8s -- together they were most of what `fast` spent.
    "plugins/axon/tests/test_session_start_hook.py",
    "plugins/axon/tests/test_session_language.py",
    "plugins/axon/tests/test_global_rules.py",
    "plugins/axon/tests/test_pre_tool_use_hook.py",
    "plugins/axon/tests/test_cursor_before_shell_hook.py",
    # TASK-231: same reason -- every case git-inits a repo and runs a full adapter
    # install, twice over for the project/global pair.
    "plugins/axon/tests/test_install_prune.py",
    "plugins/axon/tests/test_orchestrate_until.py",
    "plugins/axon/tests/test_permission_seed.py",
    "plugins/axon/tests/test_session_brief.py",
    # TASK-169: these had never been tiered at all, so neither `fast` nor `slow` ran
    # them. Measured here: 22.9s / 7.7s / 4.6s / 3.3s.
    "plugins/axon/tests/test_rule_preset.py",
    "plugins/axon/tests/test_config_approval.py",
    "plugins/axon/tests/test_scope_registry.py",
    # TASK-353: every case git-inits a repo and drives the real CLI as a subprocess.
    "plugins/axon/tests/test_cloud_settings.py",
    # TASK-184: drives the real CLI as a subprocess against a temp repo per case.
    "plugins/axon/tests/test_plan_review_gate.py",
    # TASK-185: mỗi ca dựng một temp repo và gọi CLI thật qua subprocess.
    "plugins/axon/tests/test_cross_session_lock.py",
    # TASK-250: hai temp repo mỗi ca, gọi CLI thật và create xuyên repo.
    "plugins/axon/tests/test_improve_mode.py",
    # TASK-244: temp repos + real CLI per case.
    "plugins/axon/tests/test_session_end.py",
    # TASK-503: temp repo + bare remote per case, real git push.
    "plugins/axon/tests/test_wip_push.py",
    # TASK-264: two workspaces + a bare remote per case, real git push races.
    "plugins/axon/tests/test_task_state_team_sync.py",
    # TASK-272: three temp repos per case driven through the real CLI.
    "plugins/axon/tests/test_peer_links.py",
    # TASK-336: two temp repos + real CLI per case.
    "plugins/axon/tests/test_peer_waiting.py",
)
# Chưa được xếp tier. `ALL_FILES` có nhặt, nhưng `fast` và `slow` — hai lệnh
# dùng làm bằng chứng lúc ship — thì KHÔNG: mọi file rơi vào đây là vùng mà một
# lượt verify xanh vẫn không hề chạy tới. Thêm file test mới thì xếp tier ngay
# (đo thời gian chạy thật rồi chọn `FAST_FILES` hay `SLOW_FILES`), đừng để đây.
#
# TASK-169 dọn hết sáu file từng nằm đây và `test_tier_partition_is_total` giữ cho
# nó rỗng — một file lọt vào đây là một vùng code mà `fast` lẫn `slow` đều không
# chạm tới, và cả hai đều được dùng làm bằng chứng.
UNCATEGORIZED_FILES: tuple[str, ...] = ()
ALL_FILES = FAST_FILES + SLOW_FILES + UNCATEGORIZED_FILES
# Files that must run whole inside one worker. Sharding a file across workers is safe
# only because nothing in this suite defines `setUpClass`/`setUpModule` — a fixture at
# class or module level would otherwise run once per worker and could share state that
# the split silently breaks. `test_suite_has_no_class_or_module_fixtures` enforces that
# invariant and points here: declare the file, and the planner keeps it in one piece.
UNSPLITTABLE_FILES: tuple[str, ...] = (
    # FieldReplacesTests dựng một repo tạm và chạy preflight --include thật một lần
    # ở setUpClass, rồi mọi test trong class dùng chung payload đó (TASK-194 Step 8).
    "plugins/axon/tests/test_command_doc_invariants.py",
)

IMPACT_MAP = {
    "plugins/axon/scripts/axon_state/codebase_map.py": (
        "plugins/axon/tests/test_codebase_map.py",
        "plugins/axon/tests/test_codebase_map_cli.py",
    ),
    "plugins/axon/tests/test_codebase_map.py": (
        "plugins/axon/tests/test_codebase_map.py",
    ),
    "plugins/axon/tests/test_codebase_map_cli.py": (
        "plugins/axon/tests/test_codebase_map_cli.py",
    ),
    "plugins/axon/scripts/axon_state/policy_conflicts.py": (
        "plugins/axon/tests/test_policy_conflicts.py",
        "plugins/axon/tests/test_task_state_policy.py",
        "plugins/axon/tests/test_global_rules.py",
    ),
    "plugins/axon/tests/test_policy_conflicts.py": (
        "plugins/axon/tests/test_policy_conflicts.py",
    ),
    "plugins/axon/scripts/axon_state/peers.py": (
        "plugins/axon/tests/test_peers_unit.py",
        "plugins/axon/tests/test_peer_links.py",
    ),
    "plugins/axon/tests/test_peers_unit.py": (
        "plugins/axon/tests/test_peers_unit.py",
    ),
    "plugins/axon/tests/test_peer_links.py": (
        "plugins/axon/tests/test_peer_links.py",
    ),
    "plugins/axon/tests/test_peer_waiting.py": (
        "plugins/axon/tests/test_peer_waiting.py",
    ),
    "plugins/axon/scripts/axon_state/team_lease.py": (
        "plugins/axon/tests/test_team_lease.py",
        "plugins/axon/tests/test_task_state_team_sync.py",
    ),
    "plugins/axon/tests/test_team_lease.py": (
        "plugins/axon/tests/test_team_lease.py",
    ),
    "plugins/axon/tests/test_task_state_team_sync.py": (
        "plugins/axon/tests/test_task_state_team_sync.py",
    ),
    "plugins/axon/scripts/axon_state/session_end.py": (
        "plugins/axon/tests/test_session_end.py",
    ),
    "plugins/axon/tests/test_session_end.py": (
        "plugins/axon/tests/test_session_end.py",
    ),
    "plugins/axon/tests/test_wip_push.py": (
        "plugins/axon/tests/test_wip_push.py",
    ),
    "plugins/axon/scripts/axon_state/paths.py": (
        "plugins/axon/tests/test_control_root_pointer.py",
        "plugins/axon/tests/test_import_surface.py",
        "plugins/axon/tests/test_task_state_docs_debt.py",
    ),
    "plugins/axon/tests/test_control_root_pointer.py": (
        "plugins/axon/tests/test_control_root_pointer.py",
    ),
    "plugins/axon/scripts/axon_state/core.py": (
        "plugins/axon/tests/test_core.py",
        "plugins/axon/tests/test_platform_contract.py",
        "plugins/axon/tests/test_check_multi_ai_effect.py",
        "plugins/axon/tests/test_install_wizard.py",
        "plugins/axon/tests/test_improve_mode.py",
    ),
    "plugins/axon/scripts/axon_state/platforms.py": (
        "plugins/axon/tests/test_core.py",
        "plugins/axon/tests/test_platform_contract.py",
        "plugins/axon/tests/test_install_gemini.py",
        "plugins/axon/tests/test_install_global.py",
        "plugins/axon/tests/test_refresh_all.py",
    ),
    "plugins/axon/scripts/platform_smoke.py": (
        "plugins/axon/tests/test_platform_smoke.py",
        "plugins/axon/tests/test_platform_contract.py",
    ),
    "plugins/axon/examples/effects/check-multi-ai-support.py": (
        "plugins/axon/tests/test_check_multi_ai_effect.py",
    ),
    "plugins/axon/tests/test_check_multi_ai_effect.py": (
        "plugins/axon/tests/test_check_multi_ai_effect.py",
    ),
    "plugins/axon/scripts/install_gemini.py": (
        "plugins/axon/tests/test_install_gemini.py",
        "plugins/axon/tests/test_refresh_all.py",
    ),
    "plugins/axon/tests/test_install_gemini.py": (
        "plugins/axon/tests/test_install_gemini.py",
    ),
    "plugins/axon/scripts/axon_state/rendering.py": (
        "plugins/axon/tests/test_rendering.py",
    ),
    "plugins/axon/scripts/axon_state/gitio.py": (
        "plugins/axon/tests/test_gitio_hardening.py",
        "plugins/axon/tests/test_provider_local.py",
        "plugins/axon/tests/test_ship_provider_remote.py",
        "plugins/axon/tests/test_branch_naming.py",
        "plugins/axon/tests/test_task_state_git_identity.py",
    ),
    "plugins/axon/tests/test_core.py": ("plugins/axon/tests/test_core.py",),
    "plugins/axon/tests/test_state_portability.py": (
        "plugins/axon/tests/test_state_portability.py",
    ),
    "plugins/axon/tests/test_focus_runtime.py": (
        "plugins/axon/tests/test_focus_runtime.py",
    ),
    "plugins/axon/tests/test_cross_session_lock.py": (
        "plugins/axon/tests/test_cross_session_lock.py",
    ),
    "plugins/axon/tests/test_doctor_portability.py": (
        "plugins/axon/tests/test_doctor_portability.py",
    ),
    "plugins/axon/tests/test_provider_local.py": (
        "plugins/axon/tests/test_provider_local.py",
    ),
    "plugins/axon/tests/test_ship_provider_remote.py": (
        "plugins/axon/tests/test_ship_provider_remote.py",
    ),
    "plugins/axon/scripts/axon_state/portable.py": (
        "plugins/axon/tests/test_portable_paths.py",
        "plugins/axon/tests/test_pre_tool_use_hook.py",
        "plugins/axon/tests/test_import_surface.py",
    ),
    "plugins/axon/tests/test_portable_paths.py": (
        "plugins/axon/tests/test_portable_paths.py",
    ),
    "plugins/axon/tests/test_mode_switch.py": (
        "plugins/axon/tests/test_mode_switch.py",
    ),
    "plugins/axon/tests/test_execution_scope.py": (
        "plugins/axon/tests/test_execution_scope.py",
    ),
    "plugins/axon/tests/test_execution_guard.py": (
        "plugins/axon/tests/test_execution_guard.py",
    ),
    "plugins/axon/tests/test_inline_accept_base.py": (
        "plugins/axon/tests/test_inline_accept_base.py",
    ),
    "plugins/axon/tests/test_ship_landed.py": (
        "plugins/axon/tests/test_ship_landed.py",
    ),
    "plugins/axon/tests/test_ship_l3_gate.py": (
        "plugins/axon/tests/test_ship_l3_gate.py",
    ),
    "plugins/axon/tests/test_ship_work.py": (
        "plugins/axon/tests/test_ship_work.py",
    ),
    "plugins/axon/tests/test_rendering.py": (
        "plugins/axon/tests/test_rendering.py",
    ),
    "plugins/axon/tests/test_local_time_display.py": (
        "plugins/axon/tests/test_local_time_display.py",
    ),
    "plugins/axon/tests/test_test_runner.py": (
        "plugins/axon/tests/test_test_runner.py",
    ),
    # Cố ý KHÔNG có entry cho scripts/run_tests.py: chưa map thì `affected` chọn
    # ALL_FILES, thêm map vào là âm thầm thu hẹp phạm vi của một thay đổi runner.
    "plugins/axon/tests/test_bundle_sync.py": (
        "plugins/axon/tests/test_bundle_sync.py",
    ),
    "plugins/axon/scripts/bundle_sync.py": (
        "plugins/axon/tests/test_bundle_sync.py",
        "plugins/axon/tests/test_install_global.py",
        "plugins/axon/tests/test_install_cursor_hooks.py",
    ),
    "plugins/axon/tests/test_tree_freeze_guard.py": (
        "plugins/axon/tests/test_tree_freeze_guard.py",
    ),
    "plugins/axon/tests/test_contract_execution.py": (
        "plugins/axon/tests/test_contract_execution.py",
    ),
    "plugins/axon/tests/test_contract_cloud_coverage.py": (
        "plugins/axon/tests/test_contract_cloud_coverage.py",
    ),
    "plugins/axon/tests/test_research_log.py": (
        "plugins/axon/tests/test_research_log.py",
    ),
    "plugins/axon/tests/test_contract_researching_web.py": (
        "plugins/axon/tests/test_contract_researching_web.py",
    ),
    # Deliberately no entry for the skill/agent/command markdown this contract
    # covers: unmapped means `affected` widens to ALL_FILES, and those files are
    # read by more contract suites than the obvious one. Mapping them would trade a
    # slow correct answer for a fast incomplete one.
    "plugins/axon/tests/test_contract_gates.py": (
        "plugins/axon/tests/test_contract_gates.py",
    ),
    "plugins/axon/tests/test_contract_lifecycle.py": (
        "plugins/axon/tests/test_contract_lifecycle.py",
    ),
    "plugins/axon/tests/test_contract_misc.py": (
        "plugins/axon/tests/test_contract_misc.py",
    ),
    "plugins/axon/tests/test_contract_native_choice.py": (
        "plugins/axon/tests/test_contract_native_choice.py",
    ),
    "plugins/axon/tests/test_contract_brainstorming_scripts.py": (
        "plugins/axon/tests/test_contract_brainstorming_scripts.py",
    ),
    "plugins/axon/skills/brainstorming/visual-companion.md": (
        "plugins/axon/tests/test_contract_brainstorming_scripts.py",
    ),
    "plugins/axon/skills/brainstorming/SKILL.md": (
        "plugins/axon/tests/test_contract_brainstorming_scripts.py",
    ),
    "plugins/axon/tests/test_pre_tool_use_hook.py": (
        "plugins/axon/tests/test_pre_tool_use_hook.py",
    ),
    "plugins/axon/tests/test_sandbox_contract.py": (
        "plugins/axon/tests/test_sandbox_contract.py",
    ),
    "plugins/axon/tests/test_command_doc_invariants.py": (
        "plugins/axon/tests/test_command_doc_invariants.py",
    ),
    "plugins/axon/tests/test_axon_state_shim.py": (
        "plugins/axon/tests/test_axon_state_shim.py",
    ),
    "plugins/axon/tests/test_task_state_core.py": (
        "plugins/axon/tests/test_task_state_core.py",
    ),
    "plugins/axon/tests/test_task_state_docs_debt.py": (
        "plugins/axon/tests/test_task_state_docs_debt.py",
    ),
    "plugins/axon/scripts/format_session_brief.py": (
        "plugins/axon/tests/test_session_brief.py",
        "plugins/axon/tests/test_task_state_docs_debt.py",
    ),
    "plugins/axon/tests/test_task_state_evidence.py": (
        "plugins/axon/tests/test_task_state_evidence.py",
    ),
    "plugins/axon/tests/test_task_state_journal.py": (
        "plugins/axon/tests/test_task_state_journal.py",
    ),
    "plugins/axon/tests/test_task_state_liveness.py": (
        "plugins/axon/tests/test_task_state_liveness.py",
    ),
    "plugins/axon/tests/test_task_state_misc.py": (
        "plugins/axon/tests/test_task_state_misc.py",
    ),
    "plugins/axon/tests/test_task_state_planning_sync.py": (
        "plugins/axon/tests/test_task_state_planning_sync.py",
    ),
    "plugins/axon/tests/test_explore_commit_note.py": (
        "plugins/axon/tests/test_explore_commit_note.py",
    ),
    "plugins/axon/tests/test_task_state_policy.py": (
        "plugins/axon/tests/test_task_state_policy.py",
    ),
    "plugins/axon/tests/test_task_state_profile.py": (
        "plugins/axon/tests/test_task_state_profile.py",
    ),
    "plugins/axon/tests/test_task_state_hardening.py": (
        "plugins/axon/tests/test_task_state_hardening.py",
    ),
    "plugins/axon/tests/test_task_state_hardening_gitsync.py": (
        "plugins/axon/tests/test_task_state_hardening_gitsync.py",
    ),
    "plugins/axon/tests/test_task_state_hardening_concurrency.py": (
        "plugins/axon/tests/test_task_state_hardening_concurrency.py",
    ),
    "plugins/axon/tests/test_task_state_link_sync.py": (
        "plugins/axon/tests/test_task_state_link_sync.py",
    ),
    "plugins/axon/scripts/axon-state.cmd": (
        "plugins/axon/tests/test_axon_state_shim.py",
    ),
    "plugins/axon/hooks/pre-tool-use": (
        "plugins/axon/tests/test_pre_tool_use_hook.py",
        "plugins/axon/tests/test_hook_command_shapes.py",
        "plugins/axon/tests/test_sandbox_contract.py",
        "plugins/axon/tests/test_cursor_before_shell_hook.py",
    ),
    "plugins/axon/hooks/cursor-before-shell": (
        "plugins/axon/tests/test_cursor_before_shell_hook.py",
    ),
    "plugins/axon/tests/test_cursor_before_shell_hook.py": (
        "plugins/axon/tests/test_cursor_before_shell_hook.py",
    ),
    "plugins/axon/tests/test_hook_command_shapes.py": (
        "plugins/axon/tests/test_hook_command_shapes.py",
    ),
    "plugins/axon/hooks/hooks.json": (
        "plugins/axon/tests/test_pre_tool_use_hook.py",
        "plugins/axon/tests/test_session_start_hook.py",
    ),
    "plugins/axon/tests/test_session_brief.py": (
        "plugins/axon/tests/test_session_brief.py",
    ),
    "plugins/axon/tests/test_session_start_hook.py": (
        "plugins/axon/tests/test_session_start_hook.py",
    ),
    "plugins/axon/tests/test_install_global.py": (
        "plugins/axon/tests/test_install_global.py",
    ),
    "plugins/axon/tests/test_install_wizard.py": (
        "plugins/axon/tests/test_install_wizard.py",
    ),
    "plugins/axon/tests/test_refresh_all_ai_effect.py": (
        "plugins/axon/tests/test_refresh_all_ai_effect.py",
    ),
    "plugins/axon/tests/test_install_registry.py": (
        "plugins/axon/tests/test_install_registry.py",
    ),
    "plugins/axon/tests/test_refresh_all.py": (
        "plugins/axon/tests/test_refresh_all.py",
    ),
    "plugins/axon/tests/test_refresh_installs_effect.py": (
        "plugins/axon/tests/test_refresh_installs_effect.py",
    ),
    "plugins/axon/scripts/install_registry.py": (
        "plugins/axon/tests/test_install_registry.py",
        "plugins/axon/tests/test_refresh_all.py",
        "plugins/axon/tests/test_source_home.py",
    ),
    "plugins/axon/tests/test_source_home.py": (
        "plugins/axon/tests/test_source_home.py",
    ),
    "plugins/axon/tests/test_update_check.py": (
        "plugins/axon/tests/test_update_check.py",
    ),
    "plugins/axon/tests/test_self_update_cli.py": (
        "plugins/axon/tests/test_self_update_cli.py",
    ),
    "plugins/axon/scripts/axon_state/update_check.py": (
        "plugins/axon/tests/test_update_check.py",
        "plugins/axon/tests/test_self_update_cli.py",
        "plugins/axon/tests/test_session_start_hook.py",
    ),
    "plugins/axon/scripts/axon_state/source_home.py": (
        "plugins/axon/tests/test_update_check.py",
        "plugins/axon/tests/test_source_home.py",
        "plugins/axon/tests/test_install_registry.py",
        "plugins/axon/tests/test_refresh_all.py",
        "plugins/axon/tests/test_session_language.py",
        # Deliberately included although `grep -n "doctor_data("` does NOT match it:
        # it exercises doctor through the CLI rather than through the function.
        "plugins/axon/tests/test_doctor_portability.py",
        # The eight suites that DO call doctor_data() directly. Without them, dropping
        # a key from load_source_home()'s return shape makes doctor_data raise KeyError
        # in these files while an `affected` run over source_home.py alone stays green.
        "plugins/axon/tests/test_task_state_misc.py",
        "plugins/axon/tests/test_task_state_core.py",
        "plugins/axon/tests/test_control_root_pointer.py",
        "plugins/axon/tests/test_task_state_docs_debt.py",
        "plugins/axon/tests/test_task_state_policy.py",
        "plugins/axon/tests/test_task_state_journal.py",
        "plugins/axon/tests/test_task_state_planning_sync.py",
        "plugins/axon/tests/test_ship_l3_gate.py",
    ),
    "plugins/axon/scripts/permission_seed.py": (
        "plugins/axon/tests/test_permission_seed.py",
    ),
    "plugins/axon/tests/test_permission_seed.py": (
        "plugins/axon/tests/test_permission_seed.py",
    ),
    "plugins/axon/platforms/codex/sandbox-behavior.md": (
        "plugins/axon/tests/test_sandbox_contract.py",
    ),
    "plugins/axon/platforms/cursor/sandbox-behavior.md": (
        "plugins/axon/tests/test_sandbox_contract.py",
    ),
    "plugins/axon/platforms/cursor/rule.mdc": (
        "plugins/axon/tests/test_sandbox_contract.py",
        "plugins/axon/tests/test_contract_misc.py",
    ),
    "plugins/axon/skills/using-git-worktrees/SKILL.md": (
        "plugins/axon/tests/test_sandbox_contract.py",
        "plugins/axon/tests/test_contract_misc.py",
    ),
    "plugins/axon/skills/task-state/SKILL.md": (
        "plugins/axon/tests/test_sandbox_contract.py",
        "plugins/axon/tests/test_prose_budget.py",
    ),
    "plugins/axon/skills/interaction-contract/SKILL.md": (
        "plugins/axon/tests/test_prose_budget.py",
    ),
    "plugins/axon/scripts/prose_budget.py": (
        "plugins/axon/tests/test_prose_budget.py",
    ),
    "plugins/axon/scripts/model_bench.py": (
        "plugins/axon/tests/test_model_bench.py",
    ),
    "plugins/axon/tests/test_model_bench.py": (
        "plugins/axon/tests/test_model_bench.py",
    ),
    **{f"plugins/axon/tests/bench/model/{name}": ("plugins/axon/tests/test_model_bench.py",)
       for name in ("README.md", "rubric.json", "examples/simulated.json",
                    "fixtures/mechanical.json", "fixtures/integration.json",
                    "fixtures/debugging.json", "fixtures/risky-change.json")},
    **{
        f"plugins/axon/skills/task-state/references/{name}.md": (
            "plugins/axon/tests/test_prose_budget.py",
            "plugins/axon/tests/test_contract_misc.py",
            "plugins/axon/tests/test_contract_gates.py",
            "plugins/axon/tests/test_contract_lifecycle.py",
            "plugins/axon/tests/test_sandbox_contract.py",
            "plugins/axon/tests/test_cross_session_lock.py",
        )
        for name in ("invocation-hygiene", "sandbox-errors", "engine-and-git", "setup-and-types",
                     "session-focus", "concurrent-sessions", "common-operations")
    },
    **{
        f"plugins/axon/skills/interaction-contract/references/{name}.md": (
            "plugins/axon/tests/test_prose_budget.py",
            "plugins/axon/tests/test_contract_misc.py",
            "plugins/axon/tests/test_contract_gates.py",
            "plugins/axon/tests/test_contract_native_choice.py",
            "plugins/axon/tests/test_scope_registry.py",
            "plugins/axon/tests/test_session_language.py",
        )
        for name in ("dispatch", "routing-taxonomy", "policy-enforcement", "checkpoints",
                     "autonomous", "journal-and-sync")
    },
    "plugins/axon/scripts/refresh_all.py": (
        "plugins/axon/tests/test_install_global.py",
        "plugins/axon/tests/test_install_wizard.py",
        "plugins/axon/tests/test_refresh_all.py",
    ),
    "plugins/axon/scripts/install_wizard.py": (
        "plugins/axon/tests/test_install_wizard.py",
        "plugins/axon/tests/test_refresh_all_ai_effect.py",
        "plugins/axon/tests/test_refresh_all.py",
    ),
    ".planning/effects/refresh-installs.py": (
        "plugins/axon/tests/test_refresh_installs_effect.py",
    ),
    ".planning/effects/refresh-all-ai.py": (
        "plugins/axon/tests/test_refresh_all_ai_effect.py",
    ),
    "plugins/axon/hooks/session-start": (
        "plugins/axon/tests/test_session_start_hook.py",
        "plugins/axon/tests/test_session_language.py",
    ),
    "plugins/axon/skills/task-state/command-hygiene-digest.md": (
        "plugins/axon/tests/test_hygiene_digest_sync.py",
        "plugins/axon/tests/test_session_start_hook.py",
    ),
    "plugins/axon/scripts/sync_hygiene_digest.py": (
        "plugins/axon/tests/test_hygiene_digest_sync.py",
    ),
    "plugins/axon/scripts/axon_state/hygiene_digest.py": (
        "plugins/axon/tests/test_hygiene_digest_sync.py",
        "plugins/axon/tests/test_import_surface.py",
    ),
    "plugins/axon/tests/test_hygiene_digest_sync.py": (
        "plugins/axon/tests/test_hygiene_digest_sync.py",
    ),
    "plugins/axon/scripts/format_session_brief.py": (
        "plugins/axon/tests/test_session_brief.py",
        "plugins/axon/tests/test_session_start_hook.py",
    ),
    "plugins/axon/commands/cloud.md": (
        "plugins/axon/tests/test_cloud_settings.py",
        "plugins/axon/tests/test_contract_execution.py",
        "plugins/axon/tests/test_contract_native_choice.py",
        "plugins/axon/tests/test_prose_budget.py",
        "plugins/axon/tests/test_scope_registry.py",
    ),
    "plugins/axon/tests/test_cloud_brief_engine.py": (
        "plugins/axon/tests/test_cloud_brief_engine.py",
    ),
    "plugins/axon/tests/test_cloud_loop.py": (
        "plugins/axon/tests/test_cloud_loop.py",
    ),
    "plugins/axon/scripts/cloud_launch.py": (
        "plugins/axon/tests/test_cloud_brief_engine.py",
        "plugins/axon/tests/test_cloud_launch.py",
        "plugins/axon/tests/test_cloud_loop.py",
        "plugins/axon/tests/test_cloud_settings.py",
    ),
    "plugins/axon/scripts/cloud_guard.py": (
        "plugins/axon/tests/test_cloud_guard.py",
        "plugins/axon/tests/test_cloud_settings.py",
    ),
    "plugins/axon/hooks/cloud-edit-guard": (
        "plugins/axon/tests/test_cloud_guard.py",
        "plugins/axon/tests/test_cloud_settings.py",
    ),
    "plugins/axon/scripts/install_cursor.py": (
        "plugins/axon/tests/test_session_language.py",
        "plugins/axon/tests/test_install_global.py",
        "plugins/axon/tests/test_install_wizard.py",
        "plugins/axon/tests/test_install_registry.py",
        "plugins/axon/tests/test_install_cursor_hooks.py",
        "plugins/axon/tests/test_install_prune.py",
    ),
    "plugins/axon/tests/test_install_cursor_hooks.py": (
        "plugins/axon/tests/test_install_cursor_hooks.py",
    ),
    # TASK-231: one row only. This key was listed twice before (the earlier copy was
    # shadowed, so its test_install_wizard / test_install_registry entries never ran);
    # this is the union of both.
    "plugins/axon/scripts/install_antigravity.py": (
        "plugins/axon/tests/test_session_language.py",
        "plugins/axon/tests/test_install_gemini.py",
        "plugins/axon/tests/test_install_global.py",
        "plugins/axon/tests/test_install_wizard.py",
        "plugins/axon/tests/test_install_registry.py",
        "plugins/axon/tests/test_install_prune.py",
    ),
    # install_common also hosts git_output / resolve_common_bundle, imported by every
    # installer and both refresh paths. An unmapped path selects ALL_FILES, so a row
    # narrower than the real fan-out would trade the conservative default for a gap.
    "plugins/axon/scripts/install_common.py": (
        "plugins/axon/tests/test_install_prune.py",
        "plugins/axon/tests/test_install_global.py",
        "plugins/axon/tests/test_install_gemini.py",
        "plugins/axon/tests/test_install_wizard.py",
        "plugins/axon/tests/test_install_registry.py",
        "plugins/axon/tests/test_install_cursor_hooks.py",
        "plugins/axon/tests/test_refresh_all.py",
        "plugins/axon/tests/test_refresh_installs_effect.py",
        "plugins/axon/tests/test_refresh_all_ai_effect.py",
        "plugins/axon/tests/test_session_language.py",
    ),
    "plugins/axon/tests/test_install_prune.py": (
        "plugins/axon/tests/test_install_prune.py",
    ),
    "plugins/axon/platforms/cursor/command-template.md": (
        "plugins/axon/tests/test_install_prune.py",
        "plugins/axon/tests/test_install_global.py",
        "plugins/axon/tests/test_install_wizard.py",
    ),
    "plugins/axon/tests/test_bench_harness.py": (
        "plugins/axon/tests/test_bench_harness.py",
    ),
    "plugins/axon/tests/test_preflight_payload.py": (
        "plugins/axon/tests/test_preflight_payload.py",
    ),
    "plugins/axon/tests/test_links.py": (
        "plugins/axon/tests/test_links.py",
    ),
}


def normalize_changed(path: str) -> str:
    candidate = pathlib.Path(path)
    if candidate.is_absolute():
        try:
            candidate = candidate.resolve().relative_to(REPO_ROOT.resolve())
        except ValueError:
            return path
    return candidate.as_posix().removeprefix("./")


def changed_outside_tree(changed: list[str]) -> list[str]:
    """`--changed` paths this checkout does not have: deleted, or another tree's."""
    root = REPO_ROOT.resolve()
    missing = []
    for raw in changed:
        path = (root / normalize_changed(raw)).resolve()
        if not path.is_relative_to(root) or not path.exists():
            missing.append(raw)
    return missing


def affected_files(changed: list[str]) -> tuple[str, ...]:
    """Return a conservative suite: unknown/cross-cutting changes select all."""
    selected: set[str] = set()
    for raw in changed:
        path = normalize_changed(raw)
        mapped = IMPACT_MAP.get(path)
        if mapped is None:
            return ALL_FILES
        selected.update(mapped)
    return tuple(path for path in ALL_FILES if path in selected) or ALL_FILES


def _function_test_case(function):
    signature = inspect.signature(function)
    parameters = tuple(signature.parameters.values())
    supported_tmp_path = (
        len(parameters) == 1
        and parameters[0].name == "tmp_path"
        and parameters[0].kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        )
    )
    unsupported = (
        inspect.iscoroutinefunction(function)
        or inspect.isgeneratorfunction(function)
        or (parameters and not supported_tmp_path)
    )

    if unsupported:
        @functools.wraps(function)
        def reject_unsupported_signature():
            raise TypeError(
                "unsupported fixture signature for "
                f"{function.__module__}.{function.__qualname__}{signature}; "
                "the AXON unittest bridge supports no parameters or exactly "
                "one tmp_path parameter"
            )

        return unittest.FunctionTestCase(reject_unsupported_signature)

    if not parameters:
        return unittest.FunctionTestCase(function)

    @functools.wraps(function)
    def invoke_with_tmp_path():
        with tempfile.TemporaryDirectory(prefix="axon-test-") as temp:
            tmp_path = pathlib.Path(temp)
            if parameters[0].kind == inspect.Parameter.KEYWORD_ONLY:
                function(tmp_path=tmp_path)
            else:
                function(tmp_path)

    return unittest.FunctionTestCase(invoke_with_tmp_path)


class AxonTestLoader(unittest.TestLoader):
    """Load TestCase classes plus pytest-shaped functions without pytest."""

    def loadTestsFromModule(self, module, *, pattern=None):
        suite = super().loadTestsFromModule(module, pattern=pattern)
        for name, function in inspect.getmembers(module, inspect.isfunction):
            if (
                name.startswith(self.testMethodPrefix)
                and function.__module__ == module.__name__
            ):
                suite.addTest(_function_test_case(function))
        return suite


def load_tests_from_module(module: types.ModuleType) -> unittest.TestSuite:
    """Public seam used by runner regression tests."""
    return AxonTestLoader().loadTestsFromModule(module)


def _module_name(file: str) -> str:
    candidate = pathlib.Path(file)
    if not candidate.is_absolute():
        candidate = REPO_ROOT / candidate
    try:
        relative = candidate.resolve().relative_to(REPO_ROOT.resolve())
    except ValueError as exc:
        raise ValueError(f"test file is outside repository: {file}") from exc
    if relative.suffix != ".py":
        raise ValueError(f"test file is not a Python module: {file}")
    parts = relative.with_suffix("").parts
    if not all(part.isidentifier() for part in parts):
        raise ValueError(f"test file is not importable as a module: {file}")
    return ".".join(parts)


def load_tests(files: tuple[str, ...]) -> unittest.TestSuite:
    repo_path = str(REPO_ROOT)
    if repo_path not in sys.path:
        sys.path.insert(0, repo_path)
    return AxonTestLoader().loadTestsFromNames([_module_name(file) for file in files])


def _git(*args: str) -> str | None:
    """Read-only git, standalone on purpose.

    Không import `axon_state.gitio`: runner phải chạy được cả khi package engine
    hỏng — đó chính là lúc cần test nhất.
    """
    try:
        completed = subprocess.run(
            ("git", *args),
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, ValueError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout


def tree_fingerprint() -> dict:
    """HEAD toàn repo + porcelain của vùng đọc (repo trừ `.planning`, cộng effect)."""
    head = _git("rev-parse", "HEAD")
    dirty = _git("status", "--porcelain", "--", *READ_SURFACE)
    effects = _git("status", "--porcelain", "--", *EFFECTS_SURFACE)
    if head is None or dirty is None or effects is None:
        return {"available": False, "head": None, "dirty": None}
    entries = [chunk for chunk in (dirty.strip(), effects.strip()) if chunk]
    return {"available": True, "head": head.strip(), "dirty": "\n".join(entries)}


def dirty_entries(fingerprint: dict) -> list[str]:
    return [line for line in (fingerprint["dirty"] or "").splitlines() if line.strip()]


def format_fingerprint(fingerprint: dict) -> str:
    if not fingerprint["available"]:
        return "provenance unknown (git unavailable)"
    head = (fingerprint["head"] or "")[:12] or "unknown"
    entries = dirty_entries(fingerprint)
    if not entries:
        return f"{head} clean"
    return f"{head} dirty ({len(entries)} file(s))"


def _report_void_run(launch: dict, settled: dict) -> None:
    print("", flush=True)
    print("!! VERIFICATION VOID - the tree moved while the suite was running", flush=True)
    print("   at launch :", format_fingerprint(launch), flush=True)
    print("   at exit   :", format_fingerprint(settled), flush=True)
    print(
        "   This result is void, not failed: tests read files from disk as they run "
        "while modules import once at start-up, so no assertion here can be tied to "
        "a revision.",
        flush=True,
    )
    print("   Re-run on a settled tree.", flush=True)


def _test_file(test: unittest.TestCase) -> str:
    """Portable test-file path of one loaded test (`<unknown>` when unaddressable)."""
    module = type(test).__module__
    if module == "unittest.case":
        module = getattr(getattr(test, "_testFunc", None), "__module__", None) or module
    if not module or module.startswith("unittest"):
        return "<unknown>"
    return module.replace(".", "/") + ".py"


class _TimedResult(unittest.TextTestResult):
    """Same output as the stock result; additionally times each test by file."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.file_seconds: dict[str, float] = {}
        self._started = 0.0

    def startTest(self, test):
        self._started = time.perf_counter()
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        key = _test_file(test)
        elapsed = time.perf_counter() - self._started
        self.file_seconds[key] = self.file_seconds.get(key, 0.0) + elapsed


def write_timing(path: str, data: dict) -> None:
    """Best-effort observability output: a write failure must never change the
    verdict, selection, stdout or exit code of the run being measured."""
    try:
        pathlib.Path(path).write_text(
            json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass


def _timing_document(*, mode: str, jobs: int, files: tuple[str, ...], launch: dict,
                     settled: dict, tests_run: int, failures: int, errors: int,
                     crashed_workers: int, wall: float, exit_code: int,
                     file_seconds: dict[str, float], workers: list[dict],
                     plan_seconds: float | None) -> dict:
    """Timing JSON. `freeze.valid` is the same launch/settle equality the runner
    uses to void a run; the verdict is void > failed > passed, never inferred
    from timing."""
    valid = settled == launch
    if not valid:
        verdict = "void"
    elif exit_code != 0:
        verdict = "failed"
    else:
        verdict = "passed"
    return {
        "schema": 1,
        "mode": mode,
        "jobs": jobs,
        "selection": list(files),
        "testsRun": tests_run,
        "failures": failures,
        "errors": errors,
        "crashedWorkers": crashed_workers,
        "wallSeconds": round(wall, 6),
        "planSeconds": None if plan_seconds is None else round(plan_seconds, 6),
        "exitCode": 1 if verdict == "void" else exit_code,
        "verdict": verdict,
        "freeze": {"valid": valid, "launch": launch, "settled": settled},
        "files": {name: {"seconds": round(sec, 6)}
                  for name, sec in sorted(file_seconds.items())},
        "workers": workers,
    }


def run(files: tuple[str, ...], timing_path: str | None = None) -> int:
    started = time.perf_counter()
    launch = tree_fingerprint()
    print("tree at launch:", format_fingerprint(launch), flush=True)
    print("+", sys.executable, "-m unittest", *files, flush=True)
    caller_cwd = pathlib.Path.cwd()
    try:
        os.chdir(REPO_ROOT)
        if timing_path is None:
            result = unittest.TextTestRunner().run(load_tests(files))
        else:
            result = unittest.TextTestRunner(resultclass=_TimedResult).run(
                load_tests(files))
    finally:
        os.chdir(caller_cwd)
    exit_code = 0 if result.wasSuccessful() else 1
    settled = tree_fingerprint()
    if settled != launch:
        _report_void_run(launch, settled)
        exit_code = 1
    if timing_path is not None:
        write_timing(timing_path, _timing_document(
            mode="serial", jobs=1, files=files, launch=launch, settled=settled,
            tests_run=result.testsRun, failures=len(result.failures),
            errors=len(result.errors), crashed_workers=0,
            wall=time.perf_counter() - started, exit_code=exit_code,
            file_seconds=result.file_seconds, workers=[], plan_seconds=None))
    return exit_code


# --------------------------------------------------------------------------------
# Parallel execution (TASK-169)
#
# The unit of work is one TEST, not one file. File-level sharding cannot balance this
# suite: `test_task_state_misc.py` alone ran 1085s of a ~40 minute total, and 65 of its
# 113 tests live in a single class — so file-level *and* class-level splits both leave
# one worker holding a ~15 minute bin while the rest idle.
#
# A test is addressed as `(file, index)` rather than by `test.id()` because the pytest-
# shaped module-level functions this runner bridges all report the same unaddressable
# id (`unittest.case.FunctionTestCase (body)`). Both sides compute the index the same
# way — `load_tests((file,))` then flatten — and the ordering is deterministic:
# `unittest` sorts test methods by name and `inspect.getmembers` returns sorted names.
# --------------------------------------------------------------------------------


def flatten_suite(suite: unittest.TestSuite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten_suite(item)
        else:
            yield item


# Parts of this suite run the runner itself as a subprocess (`test_test_runner.py`,
# `test_tree_freeze_guard.py`). Once parallel is the default, such a nested run would
# fan out again -- and its tests would fan out again -- which is a fork bomb, not a
# speed-up: the first attempt at this left ~50 starved processes across six
# generations. Any descendant of a run therefore defaults to serial. Only the process a
# human (or a hook) launched fans out.
_CHILD_ENV = "AXON_RUN_TESTS_CHILD"


def default_jobs() -> int:
    """Leave one core for the machine; tests spawn Git, so this is not oversubscribed."""
    if os.environ.get(_CHILD_ENV):
        return 1
    return max(1, (os.cpu_count() or 2) - 1)


def plan_atoms(files: tuple[str, ...]) -> list[tuple[str, tuple[int, ...]]]:
    """Split `files` into schedulable atoms of `(file, indices)`."""
    atoms: list[tuple[str, tuple[int, ...]]] = []
    for file in files:
        count = len(list(flatten_suite(load_tests((file,)))))
        if file in UNSPLITTABLE_FILES:
            if count:
                atoms.append((file, tuple(range(count))))
            continue
        atoms.extend((file, (index,)) for index in range(count))
    return atoms


def assign_atoms(
    atoms: list[tuple[str, tuple[int, ...]]], jobs: int
) -> list[dict[str, list[int]]]:
    """Round-robin. Test durations are unknown, so spread every file across workers."""
    buckets: list[dict[str, list[int]]] = [{} for _ in range(jobs)]
    for position, (file, indices) in enumerate(atoms):
        buckets[position % jobs].setdefault(file, []).extend(indices)
    return [bucket for bucket in buckets if bucket]


def status_path_for(out_path: pathlib.Path) -> pathlib.Path:
    """Where a worker names the test it is running (next to its result file)."""
    return out_path.with_name(out_path.name + ".current")


def _write_status(path: pathlib.Path, text: str) -> None:
    # Liveness only: a failed write must never fail the test it describes.
    # Written whole (temp file + replace) so the parent never reads a torn name.
    try:
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass


def _status_result(path: pathlib.Path, file: str) -> type:
    class _StatusResult(unittest.TextTestResult):
        def startTest(self, test):
            _write_status(path, f"{file} :: {test}")
            super().startTest(test)

    return _StatusResult


def run_selection(selection: dict[str, list[int]],
                  status_path: pathlib.Path | None = None) -> dict:
    """Worker body: run the assigned tests, return a JSON-shaped report.

    With `status_path`, the id of each test is written there as it starts, so the
    parent can tell a slow worker from a stuck one and name the stuck test.
    """
    report = {"testsRun": 0, "problems": [], "crashed": False,
              "seconds": 0.0, "fileSeconds": {}}
    for file, indices in selection.items():
        started = time.perf_counter()
        tests = list(flatten_suite(load_tests((file,))))
        chosen = unittest.TestSuite(tests[index] for index in indices)
        extra = {} if status_path is None else {
            "resultclass": _status_result(status_path, file)}
        result = unittest.TextTestRunner(
            stream=io.StringIO(), verbosity=0, **extra
        ).run(chosen)
        elapsed = time.perf_counter() - started
        report["fileSeconds"][file] = report["fileSeconds"].get(file, 0.0) + elapsed
        report["seconds"] += elapsed
        report["testsRun"] += result.testsRun
        position = {id(test): index for index, test in enumerate(tests)}
        for kind, entries in (("FAIL", result.failures), ("ERROR", result.errors)):
            for test, traceback in entries:
                report["problems"].append(
                    {
                        "kind": kind,
                        "file": file,
                        "index": position.get(id(test), -1),
                        "label": str(test),
                        "traceback": traceback,
                    }
                )
    return report


def _sandbox_axon_home() -> None:
    """Point AXON's machine-wide home at a throwaway directory for this run.

    TASK-233 made `install_registry.record_install()` also record the plugin source
    home into `$AXON_KIT_HOME/config.json`. Pre-existing cases in
    `test_install_registry.py`, `test_refresh_all.py`, `test_permission_seed.py` and
    the installer suites call `record_install` without isolating that home, so
    without this a plain test run would create and rewrite the developer's real
    `~/.axon/config.json`. A per-file `setUpModule` is not an option here:
    `test_suite_has_no_class_or_module_fixtures` forbids module/class fixtures.

    Written as an `if` rather than `os.environ.setdefault(..., mkdtemp(...))`
    because Python evaluates the default argument first, so the `setdefault`
    spelling would create and abandon a temp directory on every call even when the
    variable is already set. A deliberate outer override still wins.
    """
    if not os.environ.get("AXON_KIT_HOME"):
        os.environ["AXON_KIT_HOME"] = tempfile.mkdtemp(prefix="axon-test-home-")
    # TASK-320: `install_cursor.install_global()` merges its shell hook into the
    # user-level Cursor `hooks.json`. A case that isolates only the common bundle
    # replaced the developer's real `~/.cursor/hooks.json` entry with a path inside
    # a temp directory that the test then deleted, so Cursor's hook silently stopped
    # running after every test run.
    if not os.environ.get("CURSOR_HOOKS_HOME"):
        os.environ["CURSOR_HOOKS_HOME"] = tempfile.mkdtemp(prefix="axon-test-cursor-")


def worker_main(payload_path: str, out_path: str) -> int:
    os.environ[_CHILD_ENV] = "1"
    _sandbox_axon_home()
    os.chdir(REPO_ROOT)
    selection = json.loads(pathlib.Path(payload_path).read_text(encoding="utf-8"))
    report = run_selection({file: indices for file, indices in selection.items()},
                           status_path=status_path_for(pathlib.Path(out_path)))
    pathlib.Path(out_path).write_text(json.dumps(report), encoding="utf-8")
    return 0


# A long `--jobs N` run prints a liveness line to stderr this often (and when a
# worker finishes after the first one); tests patch both values.
PROGRESS_INTERVAL_SECONDS = 30.0
PROGRESS_POLL_SECONDS = 0.5
# A worker whose current test has not changed for this long is stuck (a test
# blocked on a pipe or a lock never returns). It is killed and reported as a
# crash naming that test, so a hang fails the run instead of blocking it forever.
# `AXON_TEST_STALL_SECONDS` overrides it; 0 turns the check off.
WORKER_STALL_SECONDS = 900.0
_STALL_ENV = "AXON_TEST_STALL_SECONDS"


def stall_seconds() -> float:
    raw = os.environ.get(_STALL_ENV)
    if raw is None:
        return WORKER_STALL_SECONDS
    try:
        return max(0.0, float(raw))
    except ValueError:
        return WORKER_STALL_SECONDS


def _read_status(path: pathlib.Path) -> tuple[str | None, int | None]:
    """The test a worker last named and a change stamp; (None, None) if unknown.

    The stamp only tells one write from the next. Idle time is measured by the
    parent on its own monotonic clock, so a Mac that sleeps mid-run (the wall
    clock keeps going, monotonic does not) never makes a healthy worker look stuck.
    """
    try:
        stamp = path.stat().st_mtime_ns
        return path.read_text(encoding="utf-8", errors="replace").strip() or None, stamp
    except OSError:
        return None, None


def _own_session() -> dict:
    # Top-level workers get their own process group, so a stall kill takes the
    # stuck test's children too. A nested run (a test that runs this runner)
    # stays in its worker's group, so killing that worker reaches it as well.
    if os.name == "posix" and not os.environ.get(_CHILD_ENV):
        return {"start_new_session": True}
    return {}


def _kill_worker(process) -> None:
    # A worker that leads its own group is killed with its children (the
    # multiprocessing resource tracker, a git call); otherwise just the worker.
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except (OSError, AttributeError):
        try:
            process.kill()
        except (OSError, AttributeError):
            pass
    try:
        process.wait(timeout=10)
    except Exception:  # noqa: BLE001 - best effort; the report already says crashed
        pass


def _spawn_workers(buckets: list[dict[str, list[int]]], scratch: pathlib.Path) -> list[dict]:
    # Worker chatter goes to a FILE, never to a pipe. These tests print a lot, and a
    # pipe whose 64KB buffer fills blocks the writer until the parent reads it — with
    # the parent waiting on one worker at a time, that serialises the whole run behind
    # whichever worker is noisiest. A file never blocks.
    processes = []
    files = [len(bucket) for bucket in buckets]
    started = time.monotonic()
    for number, bucket in enumerate(buckets):
        payload = scratch / f"chunk-{number}.json"
        out = scratch / f"result-{number}.json"
        log = scratch / f"log-{number}.txt"
        payload.write_text(json.dumps(bucket), encoding="utf-8")
        handle = log.open("w", encoding="utf-8")
        processes.append(
            (
                number,
                out,
                log,
                handle,
                subprocess.Popen(
                    [
                        sys.executable,
                        str(pathlib.Path(__file__).resolve()),
                        "--worker-ids",
                        str(payload),
                        "--worker-out",
                        str(out),
                    ],
                    cwd=str(REPO_ROOT),
                    stdout=handle,
                    stderr=subprocess.STDOUT,
                    **_own_session(),
                ),
            )
        )

    def _collect(number, out, log, handle, process) -> dict:
        handle.close()
        if process.returncode != 0 or not out.exists():
            chatter = log.read_text(encoding="utf-8", errors="replace")[-4000:]
            # A worker that dies takes its assigned tests with it. Never let that
            # read as "those tests passed" — surface it as a problem and fail.
            return (
                {
                    "testsRun": 0,
                    "crashed": True,
                    "seconds": None,
                    "fileSeconds": {},
                    "problems": [
                        {
                            "kind": "ERROR",
                            "file": f"<worker {number}>",
                            "index": -1,
                            "label": f"worker {number} exited {process.returncode}",
                            "traceback": chatter or "(no output)",
                        }
                    ],
                }
            )
        return json.loads(out.read_text(encoding="utf-8"))

    def _stalled(number, out, log, handle, process, current, idle) -> dict:
        _kill_worker(process)
        handle.close()
        chatter = log.read_text(encoding="utf-8", errors="replace")[-4000:]
        where = current or "before its first test"
        return {
            "testsRun": 0,
            "crashed": True,
            "seconds": None,
            "fileSeconds": {},
            "problems": [
                {
                    "kind": "ERROR",
                    "file": f"<worker {number}>",
                    "index": -1,
                    "label": (f"worker {number} stalled {idle:.0f}s in {where}; killed "
                              f"(a hang, or one test slower than {_STALL_ENV})"),
                    "traceback": chatter or "(no output)",
                }
            ],
        }

    limit = stall_seconds()
    total = len(processes)
    reports: list = [None] * total
    pending = set(range(total))
    last = started
    # Per worker: the last status stamp seen and when (monotonic) it changed.
    seen: list = [None] * total
    changed_at = [started] * total
    restore = _exit_on_termination()
    try:
        while pending:
            finished_now = False
            for n in sorted(pending):
                if processes[n][4].poll() is not None:
                    reports[n] = _collect(*processes[n])
                    pending.discard(n)
                    finished_now = True
                    continue
                if limit:
                    current, stamp = _read_status(status_path_for(processes[n][1]))
                    if (current, stamp) != seen[n]:
                        seen[n], changed_at[n] = (current, stamp), time.monotonic()
                    idle = time.monotonic() - changed_at[n]
                    if idle >= limit:
                        reports[n] = _stalled(*processes[n], current, idle)
                        pending.discard(n)
                        finished_now = True
            if not pending:
                break
            now = time.monotonic()
            if now - started >= PROGRESS_INTERVAL_SECONDS and (
                finished_now or now - last >= PROGRESS_INTERVAL_SECONDS
            ):
                tests = sum(r["testsRun"] for r in reports if r is not None)
                # Workers launch together, so the lowest unfinished number has run longest.
                slow = min(pending)
                current, _ = _read_status(status_path_for(processes[slow][1]))
                print(
                    f"progress: {total - len(pending)}/{total} workers done, "
                    f"{tests} tests reported, "
                    f"{now - started:.0f}s elapsed, slowest running: worker {slow} "
                    f"({files[slow]} files, {now - started:.0f}s)"
                    + (f", on {current}" if current else ""),
                    file=sys.stderr,
                    flush=True,
                )
                last = now
            time.sleep(PROGRESS_POLL_SECONDS)
    except BaseException:
        # Ctrl-C, a harness kill turned into an exception, or a bug here: workers in
        # their own session would not get the terminal's signal, so stop them now
        # rather than leave them running the suite after their scratch dir is gone.
        for n in pending:
            _kill_worker(processes[n][4])
            processes[n][3].close()
        raise
    finally:
        restore()
    return reports


def _exit_on_termination():
    """Turn SIGTERM/SIGHUP into SystemExit while waiting, so the cleanup above runs.

    Returns the undo. Only the main thread may set handlers; elsewhere this is a
    no-op (the caller then relies on its own shutdown).
    """
    previous = {}
    for name in ("SIGTERM", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is None:
            continue
        try:
            previous[number] = signal.signal(
                number, lambda signum, _frame: sys.exit(128 + signum))
        except (ValueError, OSError):
            pass

    def restore():
        for number, handler in previous.items():
            try:
                signal.signal(number, handler)
            except (ValueError, OSError, TypeError):
                pass

    return restore


def run_parallel(files: tuple[str, ...], jobs: int,
                 timing_path: str | None = None) -> int:
    started = time.perf_counter()
    launch = tree_fingerprint()
    print("tree at launch:", format_fingerprint(launch), flush=True)
    print(
        "+", sys.executable, str(pathlib.Path(__file__).resolve()),
        f"--jobs {jobs}", f"({len(files)} files)", flush=True,
    )
    caller_cwd = pathlib.Path.cwd()
    try:
        os.chdir(REPO_ROOT)
        atoms = plan_atoms(files)
        buckets = assign_atoms(atoms, jobs)
        plan_seconds = time.perf_counter() - started
        with tempfile.TemporaryDirectory(prefix="axon-jobs-") as scratch:
            reports = _spawn_workers(buckets, pathlib.Path(scratch))
    finally:
        os.chdir(caller_cwd)

    total = sum(report["testsRun"] for report in reports)
    problems = [problem for report in reports for problem in report["problems"]]
    # Report order follows the suite, not whichever worker finished first.
    problems.sort(key=lambda problem: (problem["file"], problem["index"]))
    for problem in problems:
        print("=" * 70, flush=True)
        print(
            f"{problem['kind']}: {problem['label']}  "
            f"[{problem['file']}#{problem['index']}]",
            flush=True,
        )
        print("-" * 70, flush=True)
        print(problem["traceback"], flush=True)
    print("-" * 70, flush=True)
    print(f"Ran {total} tests across {len(buckets)} workers", flush=True)
    print("FAILED" if problems else "OK", flush=True)

    exit_code = 1 if problems else 0
    settled = tree_fingerprint()
    if settled != launch:
        _report_void_run(launch, settled)
        exit_code = 1
    if timing_path is not None:
        file_seconds: dict[str, float] = {}
        for report in reports:
            for name, seconds in report.get("fileSeconds", {}).items():
                file_seconds[name] = file_seconds.get(name, 0.0) + seconds
        write_timing(timing_path, _timing_document(
            mode="parallel", jobs=jobs, files=files, launch=launch,
            settled=settled, tests_run=total,
            failures=sum(p["kind"] == "FAIL" for p in problems),
            errors=sum(p["kind"] == "ERROR" for p in problems),
            crashed_workers=sum(bool(r.get("crashed")) for r in reports),
            wall=time.perf_counter() - started, exit_code=exit_code,
            file_seconds=file_seconds, plan_seconds=plan_seconds,
            workers=[{"worker": number, "testsRun": r["testsRun"],
                      "seconds": None if r.get("seconds") is None
                      else round(r["seconds"], 6),
                      "crashed": bool(r.get("crashed")),
                      "problems": len(r["problems"]),
                      "files": {k: round(v, 6)
                                for k, v in sorted(r.get("fileSeconds", {}).items())}}
                     for number, r in enumerate(reports)]))
    return exit_code


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument(
        "targets",
        nargs="+",
        help=(
            "Tier (fast|slow|affected|all) OR one+ paths under "
            "plugins/axon/tests/*.py"
        ),
    )
    result.add_argument(
        "--jobs",
        type=int,
        default=None,
        help=(
            "worker processes to split the tests across "
            f"(default {default_jobs()} here); 1 runs the plain serial path"
        ),
    )
    result.add_argument("--changed", nargs="*", default=[])
    result.add_argument(
        "--timing-json",
        metavar="PATH",
        default=None,
        help=(
            "also write run timing (selection, jobs, test counts, per-worker and "
            "per-file seconds, failures/crashes, freeze validity, verdict) to PATH; "
            "observability only, never changes selection, execution or the verdict"
        ),
    )
    result.add_argument(
        "--require-clean",
        action="store_true",
        help=(
            "refuse to start unless the read surface is clean; use when the output "
            "becomes evidence, so the recorded SHA means something"
        ),
    )
    return result


_TIERS = frozenset({"fast", "slow", "affected", "all"})
_TESTS_DIR = REPO_ROOT / "plugins" / "axon" / "tests"


def resolve_explicit_test_files(paths: list[str]) -> tuple[str, ...]:
    """Resolve CLI paths to portable plugins/axon/tests/*.py entries.

    Raises ValueError when any path escapes that tree or is not a .py file.
    """
    resolved: list[str] = []
    tests_root = _TESTS_DIR.resolve()
    for raw in paths:
        candidate = pathlib.Path(raw)
        if not candidate.is_absolute():
            candidate = (REPO_ROOT / candidate).resolve()
        else:
            candidate = candidate.resolve()
        try:
            candidate.relative_to(tests_root)
        except ValueError as exc:
            raise ValueError(
                f"test path must stay under plugins/axon/tests/: {raw}"
            ) from exc
        if candidate.suffix != ".py" or not candidate.is_file():
            raise ValueError(f"expected an existing .py test file: {raw}")
        portable = candidate.relative_to(REPO_ROOT).as_posix()
        resolved.append(portable)
    return tuple(resolved)


def _refuse_unclean_launch() -> int | None:
    """Trả về exit code khi `--require-clean` không chứng minh được tiền đề."""
    fingerprint = tree_fingerprint()
    if not fingerprint["available"]:
        print("refusing --require-clean:", format_fingerprint(fingerprint), flush=True)
        print(
            "   the freeze precondition cannot be verified without git; "
            "drop the flag to run anyway.",
            flush=True,
        )
        return 2
    entries = dirty_entries(fingerprint)
    if entries:
        print(
            "refusing --require-clean: the read surface is dirty before the suite starts",
            flush=True,
        )
        for entry in entries:
            print("  ", entry, flush=True)
        print("   commit or stash first, then re-run.", flush=True)
        return 2
    return None


def main() -> int:
    # `--worker-ids` is internal: it is how a parent addresses one shard of the suite,
    # never something a tier or a user command produces. Handling it before argparse
    # keeps it out of the user-facing parser (and out of `--help`) entirely.
    if "--worker-ids" in sys.argv:
        worker = argparse.ArgumentParser(add_help=False)
        worker.add_argument("--worker-ids", required=True)
        worker.add_argument("--worker-out", required=True)
        known, _ = worker.parse_known_args()
        return worker_main(known.worker_ids, known.worker_out)
    args = parser().parse_args()
    if args.jobs is not None and args.jobs < 1:
        print("--jobs must be at least 1", flush=True)
        return 2
    if args.require_clean:
        refusal = _refuse_unclean_launch()
        if refusal is not None:
            return refusal
    first = args.targets[0]
    if first in _TIERS:
        if len(args.targets) > 1:
            print(
                "tier mode takes a single target "
                f"({first!r}); got extra: {args.targets[1:]!r}",
                flush=True,
            )
            return 2
        if first == "fast":
            files = FAST_FILES
        elif first == "slow":
            files = SLOW_FILES
        elif first == "all":
            files = ALL_FILES
        else:
            missing = changed_outside_tree(args.changed)
            if missing:
                print(f"warning: --changed paths not in {REPO_ROOT}, so this run may not cover "
                      f"them; is this the right checkout? {', '.join(missing)}", flush=True)
            files = affected_files(args.changed)
            print("Selected:", ", ".join(files), flush=True)
    else:
        if args.changed:
            print("--changed is only valid with the affected tier", flush=True)
            return 2
        try:
            files = resolve_explicit_test_files(args.targets)
        except ValueError as exc:
            print(exc, flush=True)
            return 2
        print("Selected:", ", ".join(files), flush=True)
    jobs = default_jobs() if args.jobs is None else args.jobs
    # Every process this run starts -- worker, or a test shelling out to the runner --
    # inherits the serial default. See `_CHILD_ENV`.
    os.environ[_CHILD_ENV] = "1"
    _sandbox_axon_home()
    timing = {} if args.timing_json is None else {"timing_path": args.timing_json}
    if jobs > 1:
        return run_parallel(files, jobs, **timing)
    return run(files, **timing)


if __name__ == "__main__":
    raise SystemExit(main())
