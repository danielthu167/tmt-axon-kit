# AXON test-suite benchmark

Máy đo: MacBook Air (Darwin, 8 core, Python 3.13.12). Số dao động theo tải máy ±25% — mọi
kết luận dưới đây đều dựa trên khoảng cách lớn hơn biên độ đó nhiều lần.

## Đọc số ở đây thì phải đo kèm mốc chuẩn

Máy này không có quạt. Chạy suite liên tục vài giờ là nó tụt xung, và mức tụt **không nhỏ**: đúng
lệnh `fast --jobs 1` đo được 16.2s lúc máy nguội, 56.5s sau một buổi chạy — **3.5x**, trong khi
code không đổi một dòng. Cùng lúc đó `all --jobs 1` đo ra 58.5 phút, tức còn tệ hơn cả mốc gốc;
nghỉ 15 phút rồi đo lại chính nó ra 15.3 phút.

Nên: **trước và sau mỗi phép đo dài, chạy `fast --jobs 1` làm mốc chuẩn.** Lệch quá ~30% so với
~17s nghĩa là máy đang tụt xung và con số dài vừa đo là rác — nghỉ rồi đo lại. Một lượt đo nóng
trông y hệt một lượt hồi quy, và đó là cách người ta đổ oan cho một thay đổi vô tội.

## Mốc 2026-08-26 (trước TASK-169)

| Tier | #file | #test | Thời gian |
| --- | ---: | ---: | ---: |
| `fast` | 44 | 1172 | ~190s |
| `slow` | 24 | 873 | ≥1854s (11/24 file đo riêng) |
| `all` | 74 | 2130 | **~40 phút** |

Lệnh CLI thật trên chính repo này (trung vị 5 lần):

| Lệnh | Trước |
| --- | ---: |
| `preflight` | **18.717s** |
| `status TASK-NNN` | 0.433s |
| `status --all` | 0.392s |
| `show TASK-NNN` | 0.370s |

## Nguyên nhân gốc (cProfile, 6 test `ShipGateTest`, 144.1s)

Chi phí **không** nằm ở việc test spawn CLI — nó nằm trong đường nóng của engine, thứ mà mọi lệnh
AXON thật cũng trả:

```
5366 gitio._git                    140.2s   → ~894 lệnh git mỗi test
3945 paths.control_root            101.1s   → mỗi lần spawn `git rev-parse --git-common-dir`
5366 gitio._hermetic_git_env         59.2s   → 11ms/lệnh, thuần overhead
1047370 gitio._path_under            44.8s   → pathlib.relative_to, 195 lần mỗi lệnh git
10843 subprocess.run                 75.9s   → ĐÚNG 2 tiến trình cho mỗi 1 `_git`
```

Ba khoản độc lập:

1. `paths.git_common_dir()` spawn Git mỗi lần gọi, trong khi `gitio._git_dir()` đã tính đúng câu
   trả lời đó bằng Python thuần.
2. `_hermetic_git_env()` quét lại PATH **ba lần** cho mỗi lệnh git (`_trusted_executable("git")`,
   `_safe_ssh_command` → `_trusted_executable("ssh")`, `_safe_path`).
3. `_effective_config_names()` spawn thêm một tiến trình git thứ hai trước mỗi lệnh git thật.

## Sau TASK-169

Vá (1) và (2). Khoản (3) **cố ý để nguyên**: `git config --includes` kéo theo
`include.path`/`includeIf`, nên không có khoá cache nào dựa trên `stat` mà chắc chắn không bỏ sót
một include — đổi một guard bảo mật lấy tốc độ là cái giá không trả.

| Đo | Trước | Sau | |
| --- | ---: | ---: | ---: |
| `ShipGateTest` (6 test) | 144.1s | **25.4s** | 5.7x |
| `_git` (6 test đó) | 5366 lệnh | **1403** | 3.8x |
| `subprocess.run` (6 test đó) | 10843 | **2917** | 3.7x |
| CLI `preflight` | 18.717s | **0.316s** | **59x** |
| CLI `status TASK-NNN` | 0.433s | **0.168s** | 2.6x |
| CLI `status --all` | 0.392s | **0.153s** | 2.6x |
| CLI `show TASK-NNN` | 0.370s | **0.155s** | 2.4x |

### Tier sau khi xếp lại

| Tier | #file | #test | Thời gian |
| --- | ---: | ---: | ---: |
| `fast` | 40 | 965 | **16.2s** |
| `slow` | 34 | 1174 | — |
| `all` | 74 | 2139 | (xem bảng dưới) |

`UNCATEGORIZED_FILES` rỗng, và `test_tier_partition_is_total` giữ nó rỗng. Sáu file từng nằm đó
(85 test) chưa từng được `fast` lẫn `slow` chạy tới, dù cả hai đều dùng làm bằng chứng ship.

Sáu file bị đẩy từ `fast` xuống `slow` — mỗi ca spawn một hook hoặc một installer (đo **sau** khi
vá engine): `test_session_start_hook` 42.5s, `test_output_style` 28.9s, `test_pre_tool_use_hook`
28.4s, `test_orchestrate_until` 8.6s, `test_permission_seed` 7.6s, `test_session_brief` 4.8s.

### Chạy song song

`run_tests.py` chia việc theo **từng test**, không theo file. Chia theo file không cân được:
`test_task_state_misc.py` một mình chiếm 1085s của mốc gốc, và 65/113 test của nó nằm trong đúng
một class — nên chia theo file hay theo class đều để lại một bin ~15 phút.

| Lệnh | #test | Thời gian | so với mốc gốc |
| --- | ---: | ---: | ---: |
| `all --jobs 1` | 2152 | **15.3 phút** (920s) | 2.6x |
| `all` (mặc định 7 worker) | 2152 | **4.6 phút** (275s) | **8.7x** |
| `fast --jobs 1` | 965 | **~17s** | 11x |

Song song cho 3.3x trên 7 worker, không phải 7x: mỗi worker vẫn spawn Git, nên 8 core bão hoà
trước khi hết worker, và mỗi worker phải import lại các module test nó chạm tới.

Hai cái bẫy đã gặp thật khi dựng phần này, ghi lại để người sau không mất lại thời gian:

- **Ống dẫn (pipe) làm worker treo.** Gom stdout worker qua `subprocess.PIPE` rồi đọc tuần tự:
  worker nào lấp đầy buffer 64KB là đứng chờ cho tới khi cha đọc tới nó, và cha thì đọc theo thứ
  tự — cả lượt chạy bị nối đuôi lại sau con worker ồn nhất. Chatter của worker đi vào **file**.
- **Fork bomb.** Hai suite trong repo này chạy chính runner như tiến trình con
  (`test_test_runner`, `test_tree_freeze_guard`). Khi song song thành mặc định, lượt lồng nhau lại
  toả ra tiếp, và lượt lồng của nó cũng vậy — lần thử đầu để lại ~50 tiến trình đói CPU qua sáu
  thế hệ. Biến môi trường `AXON_RUN_TESTS_CHILD` bắt mọi hậu duệ mặc định chạy tuần tự.

## Harness đếm lời gọi state CLI (TASK-194)

`scripts/axon_bench.py` đếm số lời gọi state CLI mà các command doc bắt agent thực hiện. Nó đọc
các fence `text` đứng ngay sau dòng `<!-- axon-call -->` trong 8 doc lifecycle (và
`skills/executing-tasks/SKILL.md`), thay placeholder bằng fixture, rồi chạy thật trên repo tạm với
`AXON_CALL_LOG` bật. Không có chuỗi viết tay: sửa doc là kịch bản đổi theo. Sổ đối chiếu từng fence
với prose gốc nằm ở `tests/bench/doc-normalization.md`.

Tham số:

- `--scenario {quick,fast-track,full,two-repo,missing-peer}` — một kịch bản; bỏ trống là chạy hết.
- `--mode {cold,warm,both}` — `cold` dựng repo tạm mới mỗi lần lặp, `warm` lặp trên cùng repo.
  Mặc định `both`.
- `--reps N` — số lần lặp mỗi kịch bản/mode.
- `--output <file>` — ghi JSON kết quả.
- `--compare <baseline> <after>` — so hai file kết quả; exit khác 0 khi `full`
  không giảm (strict decrease), hoặc có kịch bản nào tăng. `fast-track` và
  các kịch bản khác được phép đứng yên (không giảm cũng qua), miễn không tăng.
- `--commands-dir <dir>` — đo trên thư mục doc khác (test dùng doc mẫu).

Chạy nhanh một kịch bản (chạy từ repo root):

```text
python3 plugins/axon/scripts/axon_bench.py --reps 1 --scenario full --mode cold
```

Đo đủ để làm mốc:

```text
python3 plugins/axon/scripts/axon_bench.py --reps 3 --mode both --output plugins/axon/tests/bench/after.json
```

So với baseline:

```text
python3 plugins/axon/scripts/axon_bench.py --compare plugins/axon/tests/bench/baseline.json plugins/axon/tests/bench/after.json
```

**Bề mặt so được:** `calls` (total, byVerb), `docReads` (số lệnh đọc đứng trước mutation đầu tiên
của mỗi doc) và `prompts` (số dòng `AskUserQuestion`). `failures` chỉ để chẩn đoán; thời gian
(`medianMs`, `worstMs`) phụ thuộc máy, không dùng để kết luận. Lưu ý: lời gọi chết ngay ở argparse
(ví dụ cờ không tồn tại) exit 2 trước khi call log kịp ghi, nên không vào `calls` — `docReads` đọc
từ doc nên vẫn thấy nó.

### Notes migration (TASK-194)

1. **bindingHash vào freshness.** Evidence ghi mới mang `bindingHash`; `evidence_freshness` tính
   lại hash từ task hiện tại. Đổi `fileScope`, scope note, `links`, `dependsOn` hay contract version
   sau khi ghi evidence thì kind đó **stale** (`binding stale`) — kể cả evidence của task đang dở.
   Chặt hơn, không lỏng hơn: chạy lại verify/review. Record cũ không có hash giữ ngữ nghĩa legacy.
2. **Link malformed chặn transition.** Link không phải object, hoặc thiếu/sai `direction`, giờ là
   blocker cứng (`link-malformed`) trong `cross_repo_blockers`: `transition --to executing` từ chối,
   kể cả với `--force`, và `execution-guard --task` trả `allowed:false`. Sửa bằng
   `update TASK-NNN --unlink "<repo>|<taskId>"` rồi thêm lại link đúng.
3. **Snapshot binding chứa đường dẫn tuyệt đối của control root.** Di chuyển hoặc clone lại
   workspace thì evidence đang dở thành `binding stale` (fail-closed) — ghi lại evidence.

### Notes migration (TASK-199)

1. **Restamp không còn làm rơi `bindingHash`.** Trước đây `mode switch` (inline↔worktree) và
   `ship materialize-inline` xoá hash khi restamp, khiến task đó mất check binding vĩnh viễn.
   Nay cả 4 đường restamp (kể cả `ship reconcile-head`) tính lại hash theo workspace mới — nhưng
   chỉ khi binding còn khớp trước restamp. Binding đã `binding stale` từ trước thì giữ hash cũ,
   evidence vẫn stale: chạy lại verify/review. Record legacy không có hash vẫn không được thêm hash.

## Đường đã tắc — đừng thử lại

**TASK-106 S9:** đổi `init_temp_repo` gọi `cmd_init` in-process thay vì spawn subprocess. Đo:
**không cải thiện** (misc 91→99s, core 66→73s, trong biên độ nhiễu) → revert.

**TASK-169:** dùng repo mẫu + `copytree` thay `git init` + `axon init` trong fixture. Bỏ, vì
cProfile cho thấy `ShipGateTest.setUp` **đã** gọi `cmd_init` in-process rồi mà vẫn 24 s/test — chi
phí nằm ở engine chứ không ở việc dựng repo. Vá engine xong thì khoản này còn lại không đáng kể.
