# 06 · Kiến trúc

> **Phiên bản:** `1.185.14-beta`

Kiến trúc sản phẩm: các tầng, quyền sở hữu trạng thái và cách phục hồi.

---

## Planning Git và bảo vệ dữ liệu

`.planning` là một Git repository độc lập, được repo code loại khỏi index bằng `.git/info/exclude`.
Project mới bật `policy.git.autoCommit` mặc định: mỗi command mutation chỉ sync một lần ở cuối, sau
khi state, events, journal và artifact đã ổn định. Khi tắt auto-commit, command không tự commit mà
nhắc chạy `sync --manual` hoặc bật lại bằng `config-git --auto-commit on`.

**Local mặc định, remote tùy chọn.** `.planning` có thể chỉ ở **local** (mặc định: chỉ commit, không
fetch/push) hoặc đồng bộ qua **Git remote** (`project init --sync remote --remote <url>` hoặc
`config-git --sync remote --remote <url>`). Remote dùng cho backup cá nhân **hoặc** chia sẻ team —
cùng một cơ chế. URL nằm ở `.planning/.git/config`; `config.json` lưu `planning.sync` cùng
`project`/`ship` (xem [11](11-evidence-and-default-branch.md)) và block `git` (provider metadata
non-secret — xem ngay dưới đây); branch chia sẻ luôn là `main`; remote bắt buộc `autoCommit` on.

**Block `git` trong `config.json` — chỉ metadata non-secret.** Ngoài `planning`/`project`/`ship`,
`config.json` có thể chứa một block `git` lưu `host`, `provider`, `cli`, `remoteName`,
`defaultBranchSource`, `account`, `namespace` — quản lý qua các subcommand `config git show` và
`config git set` của canonical state shim.
Đây **chỉ** là metadata phi bí mật để `resolve_authenticated_git_account` resolve provider/account
config-first trước khi fallback probe `origin` + `glab`/`gh` sống; **không bao giờ** lưu
token/PAT/mật khẩu/credential ở đây — bất kỳ key nào giống secret hoặc không nằm trong danh sách
cho phép đều bị `save_git_config` từ chối.

**Một mutation chokepoint** (`planning_mutation`) giữ state lock xuyên suốt
`pending-push guard → flush residue → kiểm tra sạch → preflight (fetch --no-write-fetch-head + rebase offline lên origin/main) →
mutate → commit → push`. Preflight chạy **trước** khi mutate; nếu rebase conflict thì dừng trước khi
mutate (`mutationApplied=false`) và liệt kê file để người dùng tự xử lý — engine không tự resolve.
Push không bao giờ force.

Mọi verb ghi `.planning` đều đi qua chokepoint này, kể cả `link add`/`link remove` (ghi
`links.json` ở **cả hai** repo: mỗi bên một `planning_mutation` riêng, chạy lần lượt, không lồng
nhau, nên không bao giờ giữ state lock của hai repo cùng lúc; mỗi bên chỉ push theo
`planning.sync` của chính nó) và các verb ghi `policy.json` (`policy rule/event`, `style set/unset`
tầng workspace, `config approval set`; khoá `state_lock` ngoài, `policy_lock` trong). Workspace
chưa init thì `policy rule`/`policy event` vẫn ghi mà không commit, còn `style set`/`style unset`
tầng workspace thì báo lỗi ngay (TASK-235).

Verb `end` (chốt phiên, TASK-244) không tự mở lock riêng: nó tái dùng `cmd_pause`/`cmd_checkpoint`
cho từng task đang giữ nên vẫn đi qua đúng chokepoint trên. Phần dựng nội dung Handoff (đọc/ghi
khối `## Handoff` trong `summary.md`, định dạng git snapshot) nằm ở module riêng
`axon_state/session_end.py`, để `task_state.py` chỉ giữ phần điều phối (`cmd_end`/`_end_one`).

**Durable Checkpoints và phân biệt với Residue.** Mọi milestone, hand-off có artifact control-plane (`summary.md`, `spec.md`, `plan.md`, v.v.) hoặc quyết định chờ người dùng (`pendingDecision`) đều phải tạo checkpoint bền vững thông qua `checkpoint TASK-NNN --kind <kind> [--artifacts <paths>] [--pending-decision <json|kind>]`. Checkpoint kiểm tra và đưa các artifact khai báo vào commit atomic của `.planning` dưới thông điệp `[planning] checkpoint(<kind>): …`, đảm bảo provenance minh bạch và ngăn chặn drift trước khi trả quyền điều khiển cho người dùng. Nếu finalizer commit thất bại, engine dừng ngay và trả về lỗi có cấu trúc `planning_checkpoint_failed` (với `mutationApplied: true, planningCommitted: false`). `--pending-decision` nhận JSON object có `kind`, hoặc chỉ tên kind (`--pending-decision ship_choice`), hoặc object mất dấu nháy do shell (`{kind:ship_choice}`). Checkpoint inline ghi file đã xoá trong scope thành deletion và bỏ qua path đã biến mất khỏi cả chain lẫn đĩa (TASK-443/445). Residue ledger `research/` khi planning sync remote là lỗi dùng sai (exit 2), không phải lỗi engine (TASK-444).

Hai ngoại lệ có chủ đích (TASK-316). Một: file dirty trong `.planning` nằm **ngoài** thư mục của task (ví dụ `research/` do `/axon:plan` ghi) không khai báo được qua `--artifacts`, nên checkpoint tự commit riêng đúng các path đó dưới `[planning] residue: …` rồi mới tạo commit checkpoint; file chưa khai báo **trong** thư mục task vẫn bị từ chối, và khi `planning.sync=remote` hành vi giữ nguyên như cũ (vẫn từ chối). Hai: nếu giữa lúc băm artifact và lúc giữ lock chỉ có khối engine-owned của `summary.md` (giữa hai marker `axon:summary`) thay đổi — do một lệnh state khác vừa kết thúc — thì không coi là `changed during checkpoint validation`; mọi thay đổi khác vẫn bị từ chối.

Ngược lại, **Residue** chỉ là cơ chế bảo vệ và dọn dẹp tương thích ngược (legacy fallback) cho các file ghi ngoài checkpoint hoặc tiến trình bị gián đoạn giữa chừng. Auto-sync chạy bên trong `planning_mutation`, và `flush_planning_residue` dọn các file dirty còn sót lại ở đầu mutation kế tiếp dưới thông điệp `[planning] residue: …`. Các luồng tracked chuẩn không bao giờ được ỷ lại vào residue để dọn dẹp sau khi command kết thúc; `preflight` báo cáo tồn dư qua trường `planningResidue` và `project doctor` qua warning `planning_tree_dirty` để phục vụ giám sát và sửa chữa sự cố.

**Recovery idempotent.** Khi commit xong nhưng push lỗi, engine ghi `.planning/runtime/remote-sync.json`
(local-only, gitignore) gồm `operationId`/`recordedCommit` và chặn mọi mutation mới (`pending-push`).
Khôi phục bằng `sync --retry-push` (HEAD chưa đổi) hoặc `sync --resume-after-rebase` (sau khi rebase
thủ công — xác minh operationId còn trong commit) — không bao giờ replay mutation. Onboarding remote
là rollback-safe: chỉ persist `planning.sync=remote` sau khi thành công; thất bại thì khôi phục
config/branch/ref và để lại backup ref `refs/axon/pre-remote-backup-<op>`.
Mọi gợi ý `pending_push` của engine (doctor, cảnh báo lease, chặn mutation) đều chỉ `sync --retry-push`;
`planning-git` không có action `sync`.

Các helper `planning-git status|log|diff|verify|restore-preview` chỉ đọc, phục vụ kiểm tra/recovery
cục bộ; recovery cho chế độ remote nằm ở `sync --retry-push`/`--resume-after-rebase` (xem trên).
`verify` đối chiếu revision của `state.json` trong working tree với HEAD. `restore-preview` chỉ
hiển thị diff, không checkout/reset. `project doctor` (read-only; chỉ fetch khi `--network`) cảnh báo
divergence/conflict/pending-push và hướng dẫn migration thủ công nếu repo code cũ vẫn track file
dưới `.planning`.

Phạm vi hiện tại không có delete/purge/tombstone, relation graph, detailed reporting hoặc submodule.
`cancel`, `archive` và `ship` không xóa thư mục artifact.

## 1. Các tầng

```text
                  Người dùng
                       │  /command (task-id hoặc alias)
                       ▼
        ┌──────────────────────────────┐
        │ 1 · COMMAND                  │
        └───────────────┬──────────────┘
                        ▼
        ┌──────────────────────────────┐
        │ 2 · TASK RESOLVER            │
        └───────────────┬──────────────┘
                        ▼
        ┌──────────────────────────────┐
        │ 3 · STATE GUARD              │
        └───────────────┬──────────────┘
                        ▼
        ┌──────────────────────────────┐
        │ 4 · SKILL / AGENT ORCHESTR.  │
        └───────────────┬──────────────┘
                        ▼
        ┌──────────────────────────────┐
        │ 5 · ARTIFACT STORE           │
        └───────────────┬──────────────┘
                        ▼
        ┌──────────────────────────────┐
        │ 6 · VERIFY / REVIEW          │
        └───────────────┬──────────────┘
                        ▼
            chuyển trạng thái task (ghi nguyên tử vào state.json)
```

| # | Tầng | Vai trò |
| :-- | :-- | :-- |
| 1 | COMMAND | Lệnh: lớp mỏng, không chứa logic quy trình |
| 2 | TASK RESOLVER | Giải-task: chọn đúng task theo resolver (nhận `TASK-NNN` hoặc alias) |
| 3 | STATE GUARD | Canh trạng thái: kiểm guard theo status/step |
| 4 | SKILL / AGENT ORCHESTRATION | Điều phối kỹ năng/tác nhân (quy trình thực thi) |
| 5 | ARTIFACT STORE | Kho sản phẩm: `state.json` + `tasks/TASK-xxxxxx/*` |
| 6 | VERIFY / REVIEW | Kiểm chứng & rà soát (cổng chất lượng) |

## 2. Thành phần

| Thành phần | Vai trò |
| :-- | :-- |
| **Command** | Lớp mỏng: nhận lệnh, giải-task, canh guard, điều phối, cập nhật trạng thái. |
| **Skill** | Chứa quy trình thực sự (trao đổi, lập kế hoạch, thực thi, gỡ lỗi, rà soát). |
| **Agent** | Tác nhân chuyên biệt được điều phối: rà soát mã, nghiên cứu, lập bản đồ mã nguồn. |
| **State store** | `.planning/state.json` (index) + `tasks/<task-id>/*` (hồ sơ task). |

Danh mục kỹ năng/tác nhân và nguyên tắc điều phối: phụ lục cuối tài liệu này
([mục 8](#8-phụ-lục-kỹ-năng--tác-nhân)).

`scripts/token_baseline.py` đo byte tải trước phiên (SessionStart, catalog skill, output state CLI)
và ghi `tests/bench/token-baseline.json` (`before`/`after`/`delta`); `SESSION_START_BUDGET` trong
`scripts/prose_budget.py` là ngưỡng ratchet cho payload SessionStart (TASK-383).

### Ngôn ngữ chat đi hai kênh (TASK-246)

`lang.chat` không đợi agent tự hỏi. `hooks/session-start` gọi `policy enforce --scope lang.chat
--json` và, khi `decision` là `lock`/`default` và giá trị chỉ gồm `[A-Za-z0-9_-]`, chèn khối
`<AXON-CHAT-LANGUAGE>…</AXON-CHAT-LANGUAGE>` vào phần mở phiên không bao giờ bị cắt; `tier=builtin`
không chèn gì. Kênh dự phòng là `chat_language()` trong `task_state.py`: mọi nhánh preflight trả
`chatLanguage: {value, tier}`, và trả `null` thay vì làm sập preflight khi `policy.json` hỏng. Cả hai
kênh fail-open. `interaction-contract` đọc khối hook trước, rồi `chatLanguage`.

### `policy.json` là input KHÔNG tin cậy ở đường đọc

`.planning/project/policy.json` được commit và push chung, nên nó tới tay engine qua merge, qua tay
người sửa, qua checkout của người khác — không chỉ qua CLI của chính mình. Vì vậy `validate_policy`
phải chạy ở đường **đọc** (`load_policy`), không chỉ ở đường ghi. Trước TASK-146, `validate` chỉ kiểm
`state.json`; một `policy.json` có `execution.autonomousUntil` gọi tên một step không tồn tại lọt qua
`validate`, `doctor`, `preflight` lẫn `report`, rồi mới nổ giữa một run. Nay `validate` nạp policy nên
nó từ chối ngay tại chỗ người ta gõ lệnh để kiểm tra.

Cùng lý do, `load_policy` không gọi `Path.exists()` trần: hàm đó nuốt `ENOENT`/`ENOTDIR` nhưng **ném**
trên `EACCES`, nên một thư mục bị chặn quyền hay mount chết sẽ giết lệnh bằng traceback. Nó bắt
`OSError` và báo `cannot read <path>: <errno>` như mọi file cấu hình không đọc được khác — **fail
closed**, chứ không im lặng rơi về `default_policy()`. Chạy tiếp bằng policy bịa trong khi policy thật
nằm đó không đọc được là kiểu hỏng nguy hiểm nhất ở file này, vì nó quyết định một run tự động được đi
tới đâu. Khác chủ đích với `path_present()` trong `axon_state/paths.py`: hàm kia trả `True` khi "không
biết được" để không ghi đè con trỏ control-root; ở đây "không biết được" phải là dừng.

### Sổ workspace máy cục bộ (`~/.axon/registry.json`)

Ngoài `state.json` per-repo, `workspace_registry.py` giữ một **sổ máy cục bộ** liệt kê mọi
workspace từng `project init` trên máy này (controlRoot, repoRoot, defaultBranch, lastSeen). Ghi
tại cuối `cmd_init` (guarded bằng `try/except OSError` — sổ tiện ích không được phép làm hỏng
bootstrap); engine đọc nó để tìm repo upstream của task. Khác biệt có chủ đích với mọi state khác trong
tài liệu này: nó **không** nằm trong `.planning`, **không** commit, và không đại diện cho một repo
cụ thể — hỏng hay mất file này chỉ làm rớt gợi ý task upstream, không ảnh hưởng task state.

### Bản public: snapshot một chiều (`publish_public.py`)

Repo làm việc (GitLab) giữ toàn bộ lịch sử; repo public (GitHub `tmt-axon-kit`) chỉ nhận **snapshot
sạch**, mỗi lần phát hành đúng một commit `Release v<version>`. `scripts/publish_public.py` là đường
duy nhất, không ai push tay sang repo public:

- **Xuất:** `git archive <ref>` — path mang `export-ignore` trong `.gitattributes` (`.planning`,
  `docs/superpowers`, chính `.gitattributes`) không bao giờ rời repo. Lịch sử riêng không đi theo vì
  cây được chép vào một clone tạm của repo public.
- **Kiểm vệ sinh trước khi commit:** từ chối nếu path nội bộ lọt vào bản xuất, có file tên giống
  secret (`.env`, `*.pem`, `id_rsa`…), có dạng token/khoá riêng, hoặc khớp một mẫu trong
  `.planning/public-export-deny` (regex, không phân biệt hoa thường; file này nằm trên đĩa, không
  được git theo dõi, thiếu file là lỗi chứ không phải "bỏ qua"). Kiểm cả tên path, đích symlink,
  file nhị phân và UTF-16. Thông báo chỉ in `path:dòng`, không in chuỗi khớp hay tên riêng.
- **Cô lập git:** mọi lệnh git chạy với cấu hình trung tính (không hook, không ký, không template,
  không đổi xuống dòng, không attribute toàn cục) và bỏ các biến `GIT_DIR`/`GIT_WORK_TREE` thừa hưởng;
  blob đã stage phải trùng từng byte với file đã quét; commit phát hành chỉ có tối đa một parent là
  đỉnh public hiện tại.
- **An toàn mặc định:** chạy thử nếu không có `--yes`; không bao giờ force push; remote không tới
  được là lỗi, không bị coi là repo rỗng; repo public có commit mới hơn bản phát hành gần nhất (PR
  cộng đồng) thì dừng cho tới khi đã port về repo làm việc và chạy lại với `--ported`.


## 3. Đồng thời (concurrency)

Atomic rename chỉ chống tệp hỏng; nó không chống hai session cùng đọc một revision rồi ghi
đè nhau. Mọi cập nhật control plane phải theo transaction ngắn:

```text
1. Acquire runtime/state.lock (chờ tối đa 10 s; dòng holder ghi `<pid> <ts> <host> <command>`)
2. Đọc state.json + expected revision
3. Validate command precondition và invariant
4. Ghi tệp tạm với revision+1
5. fsync + atomic rename
6. Release lock
```

Nếu revision đã đổi trước bước ghi, transaction thất bại theo **compare-and-swap (CAS)**:
đọc lại state mới, tính lại thay đổi và retry. Không được ghi đè mù.

Ở chế độ **remote**, `git fetch` của control plane chạy **trước** khi lấy `state.lock` (fetch hỏng
thì thử lại một lần trong lock); rebase/commit/push nằm **trong cùng `state.lock`** với mutation:
một mutation chokepoint giữ lock xuyên suốt `pending-push guard → preflight (rebase lên
origin/main) → mutate → commit → push`. Giữ lock liên tục để hai session cùng workspace không thể
mutate trên state cũ giữa preflight và push. Mỗi lần fetch/push bị chặn 30 s
(`PLANNING_NETWORK_TIMEOUT_SECONDS`); push quá hạn là `push-failed`, khôi phục qua pending-push.
Hết thời gian chờ lock khi holder còn sống (hoặc ở host khác) là refusal `lock.busy`: báo pid,
lệnh đang giữ, "nothing was mutated; safe to retry", và không bị ghi thành lỗi engine. Ở fallback
không có `fcntl`, holder cùng host đã chết được giành lại ngay, không chờ 60 s.
Ở chế độ **local** chỉ có commit (không fetch/push).
Mọi fetch của planning repo dùng `--no-write-fetch-head` và rebase lên ref tường minh `origin/main` (không dùng `git pull`), nên không đọc hay ghi `FETCH_HEAD`; fetch của verb đọc (ngoài lock) hay fetch bên ngoài chạy đồng thời không làm hỏng preflight.

Side effect có thể mang `operationId`; event journal bỏ qua ID đã tồn tại. `state.json` được
ghi nguyên tử và là nguồn sự thật nếu tiến trình dừng giữa state write và journal append.
State và `events.jsonl` không thể atomically commit như một tệp duy nhất; chúng được serialize
dưới cùng lock và phục hồi theo state canonical. Tạo task hỗ trợ retry cùng `operationId`;
side effect bên ngoài như mở PR/merge phải kiểm tra trạng thái đích trước khi lặp.

Trên nhiều máy (remote sync), local lock không đủ; Git push lên `origin/main` đóng vai distributed
CAS. Vì preflight đã fetch + rebase **trước** mutation, push thường fast-forward. Nếu một push vẫn bị
từ chối non-fast-forward (race hiếm khi hai bên commit gần như đồng thời), các verb `lease` và
`task new` **tự rollback đúng commit chưa push của mình** rồi chạy lại trên state vừa fetch (tối đa
5 lượt, lượt cuối không rollback). Lượt cuối vẫn giữ đường cũ: dừng, giữ commit local, người
dùng rebase thủ công rồi gọi `sync --resume-after-rebase` (engine xác minh `operationId` còn trong commit đã rebase trước khi
push). Mọi verb khác vẫn dừng và giữ nguyên commit local ngay lần đầu. Không force-push.

Task ID được cấp trong transaction này. Hai coordinator không thể cùng giữ một ID: khi push của
`task new` bị từ chối, lần chạy lại cấp ID mới từ state vừa đồng bộ (bên kia giữ TASK-N, bên này
nhận TASK-N+1).

Lệnh chỉ đọc cũng thấy thay đổi của người khác: ở chế độ remote, `list`/`status`/`report`/
`preflight` fetch tối đa 30 giây một lần (mốc lưu ở `runtime/remote-read.json`) và chỉ
fast-forward khi cây `.planning` sạch, không có push treo, không rebase dở và HEAD là tổ tiên của
`origin/main`. Chúng không bao giờ rebase, commit hay push. Mất mạng, hoặc local có thay đổi chưa
đồng bộ, thì lệnh vẫn chạy trên state local và in một dòng ghi chú ra stderr.

`preflight` chỉ có một dạng đầu ra là JSON. Cờ `--json` được chấp nhận ở vị trí bất kỳ sau chữ
`preflight` và không đổi gì (TASK-324): agent quen thêm cờ này từ các lệnh đọc khác, và trước đây lỗi tham số khiến nó không
nhận được payload nào.

`preflight --include documentation` đọc policy và dùng parser/matcher `docs-in-sync` để
trả `{advisory, unknownScope, scopeReason, rules, requiredDocs}`. Mỗi rule đang bật có
`id`, `when`, các cặp chuẩn hoá với `matched`, và `error` nếu cặp sai. Chỉ scope file literal
được loại cặp không khớp; scope chưa rõ trả mọi cặp. Không chạy effect hay tạo docs-debt;
ship vẫn kiểm tập file thực sự đổi. Không yêu cầu include thì output giữ nguyên; chưa có
task thì khối là `null`.

CAS/lock ở trên chống ghi đè state; nó không phân biệt được **hai phiên cùng muốn làm việc trên
cùng một task**. Cơ chế đó là dấu chiếm mềm và lease — xem mục 5 § *Dấu chiếm mềm (claim)*.

## 4. Topology trạng thái & Git

| Mặt phẳng | Vị trí | Ai ghi | Đồng bộ |
| :-- | :-- | :-- | :-- |
| **Control plane** | `<workspace>/.planning/` mặc định; control worktree nếu cấu hình | Coordinator giữ write transaction | Git repo riêng `.planning/` (branch `main`); `planning.sync=remote` fetch + rebase + push lên `origin/main` của repo đó |
| **Source code** | Nhánh theo `git.branchTemplate` (mặc định `{account}/{tool}/{id}-{slug}`) | Worker của task | Merge/PR vào base chỉ qua `/axon:ship` |
| **Runtime** | `.planning/runtime/` | Session hiện hành | Không commit; lease local hoặc shared-filesystem |
| **Worker report** | Runtime report theo worker/subtask | Worker ghi, coordinator đọc | Local/shared tùy execution backend |

Mặc định coordinator lưu và cập nhật `.planning/` ngay workspace nơi chạy `/project init`.
Worker worktree **không sửa `.planning/`**; worker trả commit SHA, trạng thái và bằng chứng qua
report. Coordinator mới cập nhật `progress.json`, `summary.md`, `events.jsonl` và index.

Lịch sử điều phối vốn đã tách khỏi repo dự án vì `.planning/` là git repo riêng.
`/project init --control-path <path>` chỉ đổi chỗ đặt thư mục `.planning/` sang một control
worktree (branch `tmt/control`); branch đó không mang commit planning.

`/axon:project init` không truyền path sẽ tạo `.planning` ngay workspace hiện tại và đăng ký
workspace đó cho mọi linked worktree. `/axon:project info` hiển thị workspace, control root,
planning root và state path đã resolve.

### `profile.json` mô tả người, `.planning` mô tả repo

`~/.axon/profile.json` là mặt phẳng thứ năm, nằm **ngoài mọi repo** và không commit: nó giữ những
điều đúng về **người dev** bất kể đang đứng ở repo nào — tên, cách xưng hô, nickname, và
`language`. Ranh giới này là ranh giới thiết kế, không phải chuyện lưu trữ: một giá trị ở tầng máy
mà lặng lẽ đổi hành vi của repo không liên quan là thứ engine từ chối, đúng như comment ở
`GLOBAL_FALLBACK_SCOPES` nói.

Vì thế `profile.language` chỉ nuôi `lang.chat` — "nói chuyện với tôi bằng tiếng gì". Năm scope còn
lại (`lang.docs`, `lang.comment`, `lang.content`, `lang.git`, `lang.default`) là **chính sách của repo**, nên
chúng lấy câu trả lời từ rule trong `.planning/project/policy.json`, hoặc từ mặc định xuất xưởng khi
repo chưa khai gì. Chi tiết chuỗi phân giải và bảng mặc định nằm ở `12-rules-engine.md`.

Hệ quả cần nhớ khi đọc trạng thái: hai máy cấu hình profile khác nhau vẫn cho ra **cùng** một quyết
định ngôn ngữ cho cùng một repo, trừ đúng một trục là ngôn ngữ hội thoại.

### Nhà của mã nguồn AXON (`~/.axon/config.json`)

Bản mirror runtime mà host nạp (`~/.axon/<host>/axon`, hoặc plugin cache của Claude) **không** phải
chỗ sửa bug của kit. Đứng ở một repo ứng dụng, agent cần biết **checkout phát triển** — cái repo mà
`plugins/axon` được commit vào — mới mở được task đúng control root. Lúc cài là thời điểm duy nhất
đường dẫn ấy được biết chắc chắn, nên nó được ghi lại ngay lúc đó.

`~/.axon/config.json` (cùng file với các thiết lập máy khác) vì thế giữ thêm bốn khóa:
`pluginSourceRoot`, `pluginSourcePackage`, `pluginSourceUrl`, `pluginSourceRecordedAt` — do
`install_registry.record_install()` ghi, qua `axon_state/source_home.py`. Bốn khóa này **cố ý không**
nằm trong `task_state.GLOBAL_CONFIG_ALLOWED_FIELDS`: allow-list đó điều khiển `save_global_config`,
vốn xóa các khóa được-quản-lý vắng mặt trong dict nó nhận, nên khai ở đó sẽ khiến một lần
`style set --global` xóa sạch chúng. Khóa ngoài allow-list được cả hai writer bảo toàn.

Ba bất biến của giá trị này:

- **Luôn là main worktree.** `/axon:ship` chạy effect refresh từ một task worktree mà bước sau đó
  xóa đi, nên đường dẫn worktree tuyệt đối không được ghi — đúng mối nguy mà
  `install_wizard.marketplace_root()` sinh ra để chặn. `package` được đo theo checkout mà plugin
  đang thực sự nằm trong, không theo root, vì từ một linked worktree hai thứ đó khác nhau.
- **Mirror không bao giờ bị ghi nhầm thành nguồn.** Một bản copy runtime nằm dưới thư mục tình cờ
  là git checkout sẽ khiến repo lạ bị ghi thành nhà của AXON, nên câu trả lời chỉ được chấp nhận
  khi cây nguồn thật sự mang plugin tại `package` (`<root>/<package>/.claude-plugin/plugin.json`).
  Không thỏa thì trả `None` — thà thú nhận không biết còn hơn chỉ sai.
- **Machine-local, không bao giờ commit.** Giá trị khác nhau giữa các máy, phải sống sót qua
  `/plugin update`. Trên máy thứ hai nó đơn giản là vắng mặt cho tới khi có installer chạy ở đó, và
  `doctor` nói `plugin_source_unknown` chứ không ngụ ý đã kiểm tra và thấy ổn.

Đọc ra bằng verb CLI `source` và khối `pluginSource` trong `doctor`. URL được bóc userinfo
(`user:pass@`) trước khi lưu, đúng lập trường về secret mà `task_state.py` đang giữ với git config.

### Con trỏ control-root

Thứ làm cho "mọi linked worktree" nhìn về **cùng một** `.planning` là một file con trỏ:
`<git-common-dir>/axon-control-root`, nội dung là đường dẫn tuyệt đối của control root.
`git rev-parse --git-common-dir` từ một linked worktree trả về `.git` **dùng chung** của primary
checkout, nên một file duy nhất phục vụ cả checkout gốc lẫn mọi worktree con.

`control_root()` đọc con trỏ đó; **thiếu con trỏ thì nó rơi về chính `repo`** — im lặng, không lỗi.
Đứng ở primary checkout, cú rơi đó đúng một cách tình cờ nên workspace trông vẫn lành. Đứng trong
task worktree thì `planning_root()` trỏ tới `<worktree>/.planning`, chỗ không bao giờ tồn tại, và
mọi lần đọc sổ (rõ nhất là `docs-debt.json`) trả về rỗng thay vì báo lỗi.

Trước đây chỉ `init` ghi con trỏ, nên workspace khởi tạo từ trước cơ chế này không có nó và không
gì ghi bù. Nay `ensure_control_root_pointer()` vá tiến (heal-forward) ở mỗi lần gọi CLI và ngay
trước khi engine tạo worktree. Nó chỉ ghi khi chứng minh được, theo thứ tự rẻ-trước nên đường
đã-có-con-trỏ chỉ tốn vài lần `stat`, không tốn subprocess:

1. `repo` là primary checkout — `.git` là **thư mục**. Linked worktree có `.git` là *file*, và một
   worktree tự đăng ký chính nó sẽ đóng đinh gốc sai vào `.git` dùng chung.
2. Chưa có con trỏ nào. Con trỏ sẵn có — kể cả con trỏ `--control-path` cố ý — không bị ghi đè.
3. `repo` có `.planning/state.json` — bằng chứng đây đúng là control root. Chính điều kiện này giữ
   nguyên chế độ `--control-path`, nơi primary checkout cố tình không có `.planning`.
4. Git xác nhận common dir đúng là `.git` của chính checkout này.

**File con trỏ là input không đáng tin.** Nó nằm trong `.git`, sửa tay được, và trên checkout dùng
chung có thể thuộc uid khác. Mọi ca biên đều thoái lui chứ không chết và không đoán:

- **Rỗng** thì coi như không có. `pathlib.Path("")` chính là `Path(".")`, mà `.exists()` của nó luôn
  đúng — không chặn thì con trỏ bị cụt biến control root thành *thư mục làm việc của tiến trình*,
  mỗi lần gọi một đáp án sai khác nhau.
- **Không đọc được** thì trả về rỗng, hành xử y như không có, thay vì ném `PermissionError` ra một
  lệnh chẳng liên quan.
- **Ghi nguyên tử**: file tạm cùng thư mục + `fsync` + `os.replace`, chứ không `write_text` cắt file
  rồi ghi đè — chính kiểu ghi đó đẻ ra con trỏ rỗng. Mode trả về `0644` (`mkstemp` tạo `0600`, sẽ
  giấu con trỏ khỏi mọi user khác trên checkout dùng chung), và `os.replace` thử lại vài nhịp vì
  trên Windows nó lỗi khi tiến trình khác đang mở file đích — một lượt đọc `control_root()` chạy
  song song là đúng tình huống đó.
- **Xét tồn tại bằng `path_present()`, không bao giờ bằng `Path.exists()`**: trên Python 3.13
  `.exists()` **ném lỗi** khi thư mục cha bị chặn quyền, bản cũ hơn thì trả `False`. Cả hai đều sai
  ở đây — cái đầu giết lệnh khác, cái sau khiến một control root còn sống nhưng tạm không với tới
  được bị đọc thành "đã mất" rồi bị `--fix` bẻ đi chỗ khác. Chỉ `ENOENT`/`ENOTDIR` mới là "không có";
  lỗi khác nghĩa là "không biết, đừng đụng".

`project doctor` báo hai mã:

| Mã | Khi nào | Mức |
| :-- | :-- | :-- |
| `control_root_unregistered` | thiếu con trỏ, **và** suy ra được một control root | `warning` từ primary checkout (đường dẫn hiện vẫn đúng), `error` từ worktree (đã sai thật) |
| `control_root_stale` | đích là **chính workspace này** và không có `.planning/state.json` | `warning` từ primary checkout; `error` từ worktree, kèm tên thư mục phải chạy init |
| `control_root_stale` | đích là thư mục **khác**, còn tồn tại nhưng không có `.planning/state.json` | `error` — path vẫn resolve **vào đích đó**, và `--fix` cố tình không đụng |
| `control_root_stale` | đích không tồn tại, nhưng suy ra được gốc | `error` — nêu đúng đích mà `--fix` sẽ ghi |
| `control_root_stale` | đích không tồn tại và không suy ra được gì | `warning` — trỏ về `/axon:project init` |
| `control_root_unreachable` | với tới control root không được (quyền, mount chết) | `error` — `doctor` trả JSON bình thường thay vì ném traceback |

Chỉ mã mức **error** mới nuốt `missing_state`. Lý do: lỗi con trỏ giải thích việc thiếu state file,
mà dòng `missing_state` chỉ nói trống không "Run /axon:project init" — câu đó nghe theo khi đang
đứng trong worktree là hỏng, vì `cmd_init` đăng ký đúng thư mục nơi nó chạy.

Đó cũng là lý do ca thứ hai trong bảng tách theo chỗ đứng. `cmd_init` ghi con trỏ **trước**
`state.json`, và ghi đúng đường dẫn của chính checkout — một thư mục luôn tồn tại — nên một lần init
đứt giữa chừng KHÔNG rơi vào ca "đích không tồn tại" mà rơi vào đây. Đứng ở primary checkout thì
`/axon:project init` đúng là đường thoát, để `missing_state` đi cùng cũng không sao. Đứng trong
worktree thì lời khuyên phải **nêu tên thư mục** và nói rõ đừng chạy tại chỗ, còn `missing_state`
phải bị nuốt.

Dòng `missing_state` cũng theo chỗ đứng như vậy: phát từ worktree thì nó nêu tên thư mục phải chạy
init và nói rõ "đừng chạy ở đây".

Phòng thủ lớp hai, ở chính vũ khí: `cmd_init` **từ chối** khi đang ở một linked worktree mà branch
không phải `tmt/control`. Nó không chặn mọi worktree — `/project init --control-path` cố tình init
vào một control worktree riêng, mà `skills/setup` luôn dựng trên đúng branch `tmt/control` ở cả hai
nhánh lệnh của nó; còn worktree của task thì không bao giờ nằm trên branch đó (`git.branchTemplate`
là `{account}/{tool}/{id}-{slug}`). Nên **branch mới là tín hiệu ý định**, không phải "đã có con trỏ
hay chưa" — lấy con trỏ làm tín hiệu vừa phá luồng `--control-path` trên workspace đã init, vừa để
lọt đúng ca worktree trên workspace chưa có con trỏ. Và khi từ chối thì **báo lỗi rồi dừng**, chứ
không lặng lẽ bỏ qua: một lệnh `init` trả về 0 mà làm ngược điều được yêu cầu còn tệ hơn cái bẫy nó
định canh.

**"Linked worktree" là câu hỏi phải hỏi git, không suy từ `.git`.** Lối tắt "`.git` là file" nhìn
thì tiện nhưng sai: **submodule** và checkout dùng **`--separate-git-dir`** cũng có `.git` là file
trong khi vẫn là checkout chính bình thường, có git dir riêng đầy đủ. Lấy lối tắt đó làm cổng thì
`init` thành bất khả thi ở cả hai layout, kèm câu lỗi gọi sai tên layout và chỉ một lối thoát không
đi được. Cách đúng: so `git rev-parse --absolute-git-dir` với `--git-common-dir` — hai giá trị này
chỉ khác nhau ở đúng linked worktree. Cùng một phép thử đó được dùng cho cả mức severity và câu chữ
của doctor, để phân loại sai không rò được sang thông báo.

`project doctor --fix` vá được từ cả hai phía. Từ primary checkout nó gọi thẳng
`ensure_control_root_pointer()`. Từ linked worktree — đúng chỗ lỗi này cắn — nó suy ra control root
là thư mục cha của common dir khi common dir tên `.git` và thư mục cha đó có `.planning/state.json`;
không chứng minh được thì không ghi gì (fail-closed). Con trỏ có sẵn chỉ bị ghi đè khi đích
**không còn tồn tại**; đích còn đó mà thiếu `.planning/state.json` thì để yên — một control worktree
đang đậu ở branch khác trông y hệt vậy, và bẻ cả workspace ra khỏi nó là quyết định của người, không
phải của lệnh sửa. Khi có ghi thật, `--fix` in một dòng ra **stderr** (`[axon] control-root pointer
-` …): đây là hành động `--fix` duy nhất sửa state dùng chung trong `.git`, không được im lặng, và
để ở stderr thì JSON trên stdout vẫn parse được.

```text
plugins/axon/scripts/axon-state.cmd --repo . doctor --fix
```

### State chia sẻ không được mang path của một máy

`.planning/state.json` được commit và push. Mọi giá trị trong đó đi qua git tới máy người khác, nên
một đường dẫn tuyệt đối nằm ở đấy chỉ đúng trên đúng một máy — copy repo sang chỗ khác là hỏng, mà
hỏng im lặng.

Hai biên giới giữ luật đó. Đường **ghi** đi qua `relative_worktree_value()`: nó luôn cho ra đường
tương đối so với control root của task, dấu `/` kiểu POSIX. Đường **đọc** đi qua
`task_worktree_path()`: nó nuốt cả hai hình dạng lịch sử — giá trị tương đối thì nối vào control
root, còn giá trị tuyệt đối của một máy khác thì lấy đuôi `.worktrees/TASK-NNN` và nối lại
(heal-forward). Không có cái đuôi đó nghĩa là giá trị vốn trỏ chính repo root, tức task chạy inline.

Đừng viết `control_root(repo) / value` ở nơi khác: với `value` tuyệt đối, `pathlib` **vứt bỏ vế
trái** và trả lại nguyên path của máy kia. Đó đúng là lỗi từng làm `doctor` báo sai chỗ.

Đường đọc heal được nên không có gì hỏng ngay, nhưng giá trị vẫn sai và vẫn đang được push đi —
im lặng chữa cháy mãi thì không ai biết. Vì vậy `doctor` báo `absolute_path_in_state` (severity
`warning`) khi thấy `workspace.worktree` tuyệt đối, và `doctor --fix` quy nó về tương đối.

**Focus thì không thuộc về repo, nó thuộc về máy.** `activeTaskId` và `focusContexts` là trạng thái
của một phiên trên một máy: để chúng trong `state.json` nghĩa là focus của người này đi lạc sang máy
người khác qua git, và hai phiên chạy song song trên cùng repo cướp focus của nhau. Chỗ đúng là
`.planning/runtime/focus.json`, vốn đã được gitignore.

Hình dạng **in-memory** giữ nguyên hai khoá cũ nên mọi nơi đọc `state["activeTaskId"]` không phải
đổi một dòng; chỉ nơi bền hoá đổi. `load_state` nối focus từ file runtime vào state sau khi đọc,
`save_state` tách nó ra trước khi ghi. Repo nâng cấp từ bản cũ lấy tạm giá trị còn nằm trong
`state.json` làm fallback, và lần `save_state` kế tiếp dời nó sang đúng chỗ.

Hệ quả cho **test**: đọc thô `state.json` để lấy focus sẽ ra `KeyError`. Hỏi qua `load_state`, và
tiêm focus thì phải ghi cả hai chỗ — ghi mỗi `state.json` là ghi thiếu, vì `load_state` chỉ lấy giá
trị ở đó khi file runtime vắng mặt.

`doctor` cũng báo `foreign_focus_context` khi focus trỏ tới một id không sống ở workspace này — dấu
vết của máy khác, hoặc của một `.planning` đã bị dọn. Áp cho **cả** `activeTaskId` lẫn từng entry
trong `focusContexts`, và đọc từ mapping thô: đọc qua view định tuyến thì nhánh này chết cho
`focusContexts`, vì view đã bỏ đúng những entry mà nó sinh ra để gọi tên.

Vì cùng lý do "focus thuộc về máy", `validate_state` **không** coi focus là bất biến: nó chạy bên
trong mọi `save_state`, nên fail ở đó là brick mọi lệnh ghi của người vừa `git pull` về một task
peer đã archive. Focus hỏng là việc của `doctor` — `foreign_focus_context` (id không có ở đây),
`terminal_focus_context` (context trỏ task đã đóng), `terminal_active_task` (con trỏ global trỏ
task đã đóng), `unroutable_focus_context` (key sai khuôn) — và của `doctor --fix`, vốn in ra đã
dọn key nào.

### Biên giới path giữa tầng bash và tầng Python

`hooks/pre-tool-use` là một polyglot: vỏ bash tìm interpreter, rồi phần quyết định chạy bằng Python.
Cursor Agent dùng cùng logic qua `hooks/cursor-before-shell` (stdin Cursor → Claude Bash payload →
`pre-tool-use` → map `permission`); common bundle đồng bộ thư mục `hooks/` cùng `commands/skills/…`.
`bundle_sync` bỏ qua bytecode (`__pycache__`, `*.pyc`, `*.pyo`) khi kiểm tra, băm và chép: tiến trình
khác import script có thể ghi lại chúng giữa chừng, làm hash nguồn lệch bản stage (TASK-441).
Trên Git Bash, `cd -P && pwd` ở tầng bash trả `/c/Users/...`; một Python native Windows đọc chuỗi đó
thành `C:\c\Users\...`. Hai tầng cùng nói về một thư mục bằng hai hệ toạ độ và không tầng nào biết.

Cách chữa không phải là chuyển đổi qua lại, mà là **bỏ hẳn đường truyền**: tầng bash không đưa path
của workspace sang Python nữa, tầng Python tự đi lên tìm `.git` bằng API của chính nó. Mọi phép so
path và mọi lần tách token sau đó đi qua đúng một module — `axon_state/portable.py`:

| Hàm | Việc |
| :-- | :-- |
| `normalize_path` | một cách viết duy nhất cho một thư mục: dạng MSYS `/c/...`, prefix extended-length, UNC |
| `is_absolute` | tuyệt đối theo flavour đang xét, không theo platform đang chạy |
| `under` | `child` có nằm trong `root` không — so theo **thành phần**, không theo chuỗi |
| `split_command` | tách token theo shell THẬT sẽ chạy lệnh, không theo platform |

Hai chi tiết đáng nhớ vì cả hai đều từng là lỗi thật:

- `under` so theo thành phần vì `startswith` nói `/home/x/repo-other` nằm trong `/home/x/repo`. Nó
  cũng **từ chối chuỗi rỗng ở cả hai vế**: danh sách thành phần rỗng là tiền tố của mọi danh sách,
  nên một gốc rỗng lọt vào sẽ nói "có" cho mọi path — mở toang đúng cái cổng nó sinh ra để canh.
- `split_command` cần tham số `shell` vì `shlex` mặc định chạy POSIX mode, coi backslash là ký tự
  escape, nên `C:\Users\x` biến thành `C:Usersx`. Đúng với bash, sai với cmd/PowerShell. Giá trị này
  suy từ **môi trường** (`os.name` + `MSYSTEM`), không đọc từ payload: payload là input không tin
  được của một hook bảo mật, để nó chọn cách câu lệnh được cắt ra trước khi bị soi là nới bề mặt
  tấn công mà không đổi lại được gì.

`flavour` là **tham số** chứ không phải `os.name` đọc thẳng, để nhánh Windows được test thật trên
máy POSIX. Không có nó thì nhánh đó không bao giờ được chạy tới cho tới khi một người dùng Windows
gặp lỗi. Biến `AXON_HOOK_FLAVOUR` làm việc tương ứng ở tầng hook.

Hook **luôn fail open**: import `portable` hỏng, hay không xác định được repo root, thì passthrough
để host hỏi như thường — không bao giờ deny vì lỗi nội bộ của chính nó. Một chỗ phải chặt tay hơn:
`PLUGIN_ROOT` phải tuyệt đối trước khi được đưa vào `sys.path`, vì rỗng thì
`os.path.join("", "scripts")` ra `"scripts"` — một mục **tương đối**, và Python sẽ import
`axon_state` từ `<cwd>/scripts/`. Repo là input không tin được của chính hook này, nên đó là đường
cho repo chạy code ngay trong tiến trình đang quyết định lệnh có được duyệt hay không.

**Quét git config thu về đúng phạm vi repo.** `dangerous_git_config` từng đọc `git config --list`
gồm cả system scope. Git for Windows cài mặc định `filter.lfs.clean/smudge/process` và
`diff.astextplain.textconv` ở đó, cả bốn đều khớp luật nguy hiểm, nên trên **mọi** máy Windows
`git status/diff/log/show` đều rơi về prompt — không phải tai nạn của một máy. Mô hình mối đe doạ
đúng: repo là input không tin được, còn config system/global là thứ chính người dùng cài trên máy
mình. `git_config_output` vì vậy quét theo `--show-origin` và chỉ tính khoá đến từ file thuộc repo
này; không đọc được xuất xứ thì fail closed. "Thuộc repo" lấy từ `rev-parse --git-dir
--git-common-dir` chứ không phải cây làm việc — trong linked worktree `.git` là một FILE và config
thật nằm ở git dir chung, nên lấy theo cây làm việc sẽ làm config của chính repo vô hình ở mọi
worktree. Tiêm qua biến môi trường vẫn bị chặn riêng ở `dangerous_git_environment`; chỗ đó không nới.

### Quyền của host trong worktree task

Host đọc file permission của project từ **gốc checkout**. Gốc của một linked worktree không có
`.claude/`, nên phiên mở trong worktree task bắt đầu với allow-list rỗng và hỏi lại từ đầu mọi thứ
checkout chính đã duyệt — kể cả việc ghi `spec.md` của chính task đó.

`hooks/session-start` chép các rule đó sang trước lượt đầu tiên. Ba lựa chọn thiết kế đáng nêu:

1. **Seam là hook, không phải một câu dặn agent chạy lệnh.** Worktree task do agent tự chạy
   `git worktree add`, nên "nhớ chạy `worktree seed` sau khi tạo" sẽ bị bỏ qua đúng như mọi con trỏ
   khác — cùng lý do khiến luật hygiene phải được **chép** vào định nghĩa subagent thay vì trỏ
   đường. Verb `axon-state.cmd --repo <đường-dẫn-tuyệt-đối> worktree seed <TASK-NNN>` vẫn còn, làm
   công cụ sửa tay cho worktree dựng từ trước.
2. **AXON không tự soạn rule nào.** Chỉ chép thứ người dùng đã duyệt cho chính project này — cách
   viết do host tự ghi nên không có gì phải đoán. Rule kiểu `Bash(plugins/axon/...)` từng được cân
   nhắc: chúng chỉ đúng trong repo AXON, còn ở project người dùng thì plugin nằm trong cache của
   host nên khớp rỗng — vẫn tạo file, vẫn báo thành công, người dùng vẫn bị hỏi.
3. **`deny` và `ask` đi cùng `allow`.** Chép mỗi allow-list là trao cho worktree quyền **rộng hơn**
   checkout sinh ra nó: project ghép `allow: Bash(git *)` với `deny: Bash(git push *)` sẽ thành
   worktree tự duyệt push. Rule phá hoại hoặc đi ra ngoài (`rm`, `git push`, `gh`, `glab`, `curl`,
   `ssh`) thì **giữ lại**, không kế thừa.

Cùng nguyên tắc "chép, không trỏ đường" áp cho Cursor: nó không có hook per-session để tiêm text
vào context như SessionStart của Claude, nên `scripts/install_cursor.py` chép nguyên văn
`skills/task-state/command-hygiene-digest.md` vào `platforms/cursor/rule.mdc` và
`GLOBAL_BOOTSTRAP` lúc install (thay thế `{{COMMAND_HYGIENE_DIGEST}}`, cùng cơ chế với
`{{COMMON_BUNDLE}}`) — thiếu file digest nguồn thì raise lỗi ngay thay vì âm thầm render rule chỉ
còn một dòng trỏ tới SKILL.md.

### Seam dùng chung cho thin adapter: ownership + prune

`scripts/install_common.py` từ chỗ chỉ giữ hai primitive (`resolve_common_bundle`, `git_output`)
nay giữ thêm seam quyền-sở-hữu cho các adapter sinh file Markdown (Cursor, Antigravity):
`AXON_GENERATED_MARKER`, `axon_command_filenames`, `is_axon_generated_command`,
`prune_stale_commands`, `report_prune`. Ba điểm thiết kế đáng nhớ:

- **Một công thức tên file cho cả ghi lẫn prune (TASK-231).** `axon_command_filename` là nơi duy
  nhất quyết tên: `"axon"` render thành `axon<ext>` chứ **không** phải `axon-axon<ext>` (leftover
  cũ). Vòng ghi của `install_cursor.py`/`install_antigravity.py` và `axon_command_filenames` (tập
  prune đối chiếu) đều gọi nó, nên hai bên không thể lệch tới mức prune xoá file vừa ghi. Symlink:
  ownership xét bằng cách đọc *xuyên qua* link, còn `unlink` chỉ xoá link, không đụng đích. File
  giữ lại được báo là "không nhận ra là AXON-generated", không gọi là "của user", vì thư mục con
  hay symlink treo cũng rơi vào đây.
- **Nhận diện hai bậc.** Marker là bằng chứng cho mọi file cài từ bản này trở đi; bậc legacy đòi lại
  file sinh trước khi có marker, nhưng phải gọi đúng tên command của chính file đó. File không đọc
  hoặc không decode được thì theo định nghĩa không phải của AXON → giữ lại (cùng lựa chọn với
  adapter Gemini).
- **Predicate là tham số tiêm được.** Giả định "dòng `<!-- -->` ở cuối file là vô hại với parser của
  host" chưa chứng minh được (không cài được Cursor/Antigravity trong môi trường test). Nếu sai,
  chuyển ownership sang một khóa front-matter chỉ tốn đúng một hàm, không phải viết lại prune.

`install_gemini.py` **không** gộp vào seam này: format `.toml` cộng đường atomic-write/validate
riêng khác đủ xa để việc hợp nhất xứng đáng là một task riêng.

Câu hỏi "tôi có đang ở worktree không, checkout chính ở đâu" hỏi git chứ không hỏi con trỏ
control-root: con trỏ nằm trong `.git` nên **clone không mang theo**, và bản dựa vào nó báo
`supported: true, added: []` rồi không làm gì trên mọi repo clone. Vị trí checkout chính còn phải
**xác minh ngược** — ứng viên phải trả lời `--git-common-dir` đúng bằng common dir đang xét — chứ
không suy đoán là thư mục cha: với `--separate-git-dir`, suy đoán đó nạp allow-list của thư mục
hàng xóm vào worktree. Không xác minh được thì **không ghi gì**, kèm lý do.

File seed được đăng ký vào `info/exclude` của **common dir** (`info/` là đường dẫn dùng chung; ghi
vào gitdir riêng của worktree thì git không bao giờ đọc), nên nó không lọt vào diff của task. Không
seed được gì thì cũng không đăng ký exclude — không đụng config dùng chung cho một lượt không làm gì.

### Hai tập file thay đổi

Không phải commit nào trên nhánh task cũng do người viết. Đến bước ship, engine tự tạo commit bump
version và đóng dấu ngày, rồi ghi lại cặp `pre → generated` của commit đó vào
`task.shipGeneratedCommits`. Sổ này là nguồn provenance duy nhất cho câu hỏi "commit này do AXON
sinh hay do người viết".

Vì vậy context truyền cho effect mang **hai** tập file chứ không phải một:

| Tập | Cách tính | Dùng để |
| :-- | :-- | :-- |
| `changedFiles` | diff `base...head` đầy đủ | khớp glob, xác định phạm vi thay đổi |
| `authoredChangedFiles` | duyệt từng commit trong khoảng, bỏ những commit có trong sổ ship | phân biệt "người viết" với "máy đóng dấu" |

Ở `policy check --changed`, glob (fileScope) được mở rộng tại CLI theo file đổi thật (working tree +
diff nhánh); glob vẫn được giữ trong cả hai tập. Không hỏi được git thì giữ nguyên như cũ.

Effect nào cần phân biệt hai loại đó thì đọc tập thứ hai; hiện chỉ `docs-in-sync` dùng, để một
commit bump không tự trả nợ doc hộ nhánh. Task chưa có commit ship nào thì hai tập bằng nhau.
Link đã bị rebase ghi đè sẽ bị loại khỏi sổ trước khi tính, nên một commit thật không bao giờ bị
nhận nhầm là do AXON sinh. Chi tiết hành vi rule xem [12 · Rules engine](12-rules-engine.md).

Cả hai tập nằm trong `context` cùng với `repoRoot`; `finalTaskHeadSha` thì nằm cao hơn một tầng,
trong `authorizationEnvelope`. `proposalFingerprint` băm cả envelope đó nên cả bốn giá trị đều nằm
trong dấu vân tay. Vì vậy hai đường tính chúng — `policy propose` lúc xin authorization và
`ship create-mr` lúc áp — phải dựng context y hệt nhau, nếu không fingerprint lệch và ship kẹt.
Effect project đổi nội dung thì authorization hết khớp: engine dừng ở `needs-confirmation` và in sẵn
lệnh `policy rule replace … --effect-authorization <token>` để người dùng duyệt lại.

### Đề xuất skill cục bộ (TASK-415)

`skill_proposals.py` đọc lịch sử nhánh mặc định và gom task đã ship theo `type(scope)` cùng file đổi.
Trạng thái dismissed/accepted nằm trong `.planning`, nên ứng viên đã tắt vẫn im ở mọi checkout. Verb
`skill-proposal` có `check` chỉ đọc, `dismiss` và `accept`; `accept --apply` chỉ chạy trên nhánh task
và từ chối `AGENTS.md` là symlink hỏng hoặc trỏ ra ngoài repo.

### `changedExpectedTree` và `ship reconcile-head` (TASK-183)

`ship create-mr` chụp thêm một trường trên marker `shipGate`: `changedExpectedTree` — bản đồ
đường-dẫn→blob (`changed_content_tree`; `effectExpectedTree` dùng `expected_effect_tree` cho riêng
`effectPaths`), nhưng tính cho `sorted(changedFiles ∪ effectPaths)` — diff PHẲNG giữa hai commit,
không lọc theo provenance/ancestry. Mỗi entry có mode `100644`/`100755` (file), `120000` (symlink,
blob = đích link) hoặc `160000` (submodule, commit id từ index); chỉ đường dẫn do effect báo mới bắt
buộc là file thường hoặc xoá. Đây là snapshot NỘI DUNG thuần, bền vững qua thời gian vì nó
chỉ là dữ liệu JSON — không phụ thuộc commit head cũ còn resolve được hay không.

**Vì sao không dùng `authoredChangedFiles`:** bản nháp đầu của tính năng này neo vào
`authoredChangedFiles` (lọc theo provenance — loại bỏ commit nằm trong `shipGeneratedCommits` bằng
quan hệ TỔ TIÊN). Review bắt lỗi: rebase phá vỡ đúng quan hệ tổ tiên đó, nên sau rebase, commit
bump do chính AXON tạo sẽ không còn là hậu duệ của `generatedHeadSha` cũ → bị tính nhầm thành nội
dung "mới, chưa review" → `reconcile-head` tự chặn đúng ca nó sinh ra để giải quyết (TASK-96 vốn dĩ
LÀ một xung đột version-bump). Diff phẳng không phụ thuộc provenance nên không mắc lỗi này.

Lý do tồn tại: nếu một MR bị provider báo conflict sau khi `create-mr` đã ghi marker, nhánh task
phải rebase + force-push, đổi SHA mọi commit (kể cả commit sạch không conflict) vì cha đổi.
`require_current_published_task_result` (check SHA-exact mặc định, dùng cho MỌI ship) đúng đắn từ
chối vĩnh viễn trong trường hợp đó — và **vẫn giữ nguyên**, không bị nới lỏng.

Đường phục hồi duy nhất là verb riêng `ship reconcile-head TASK-NNN --after-rebase|--after-base-merge`
(`cmd_ship_reconcile_head`, `task_state.py`): chỉ re-stamp `finalTaskHeadSha`/`authorizedBaseSha`
sang head mới sau khi tự chứng minh (a) provider xác nhận chính head mới đã merge, khớp identity
marker, VÀ merge commit đó thực sự nằm trên nhánh đích ở remote (containment); (b) commit merge của
provider có đúng hình 2-cha `[base mới, head mới]` theo đúng thứ tự; (c) với `--after-rebase`,
khoảng `base mới..head mới` không chứa merge commit nào (buộc rebase phải tuyến tính — một merge commit có thể giấu nội
dung chưa review mà cả walk-theo-commit lẫn diff phẳng đơn thuần đều có thể bỏ sót nếu không chặn
thẳng); và (d) `changedFiles ∪ effectPaths` không đổi và nội dung của chúng ở head mới khớp y hệt
`changedExpectedTree` đã chụp — vì tập này đã bao trùm `effectPaths`, không cần check riêng
`effectExpectedTree` nữa. Sai bất kỳ điều nào thì fail-closed, không sửa gì. Marker ghi trước khi
tính năng này tồn tại (thiếu `changedExpectedTree`) không phục hồi được — giới hạn có chủ đích. Chi
tiết dùng lệnh xem [05 · Commands](05-commands.md).

**`--after-base-merge` (TASK-431):** thay (c) bằng hình dạng head — đúng một merge commit ở đỉnh,
cha thứ nhất là tip đã gate, cha thứ hai (base side) là tổ tiên của base mới và là hậu duệ của
`authorizedBaseSha` đã gate (nếu không, `tree(base side)` cũ sẽ revert thay đổi đích khi provider merge). (d) neo diff vào base
side chứ không vào base mới: base có thể tiến thêm giữa lúc task merge base vào và lúc provider
merge, diff với base mới khi đó sẽ từ chối nhầm một ca đúng; containment của base side trong base
mới giữ nó gắn với nhánh đích. Khi tập file `diff(base side, head) ∪ effectPaths` bằng khoá
`changedExpectedTree` và blob khớp, cây của head bị cố định hoàn toàn thành `tree(base side)` phủ
blob đã gate — nên nội dung giấu trong merge commit bị chặn bởi check tập file/nội dung, không cần
cấm merge theo lịch sử. Blob-map ở head đọc qua `commit_tree_entry` (từ commit, không từ working
tree), cho cả hai chế độ; scope `primary` chỉ được bỏ qua issue `primary_gated_tip_mismatch`.
TASK-453 nới đúng một chỗ của (d) cho `--after-base-merge`: path chỉ có trong anchor (base sở hữu,
gate trước khi vào base) được nhận khi entry đã lưu bằng entry ở base side, base mới và head.
TASK-543 áp cùng luật đó cho `--after-rebase` (không có base side: so ở base mới và head). Đây
không phải phép "tập con": path thừa trong diff vẫn bị từ chối và `effectPaths` luôn thuộc diff.

### Hậu merge L3: điểm bắn và khả năng quan sát

Khi `ship` xác nhận trạng thái **đã merge vào default branch** theo bằng chứng có thẩm quyền
(outcome `pr-merged`), engine tự động gọi event `ship.l3`. Đây là một điểm bắn hậu merge, không
phải lời nhắc để agent tự chạy thêm lệnh. Nếu lần kiểm tra thành công (`status: "ok"`), `ship`
in một JSON có cấu trúc ra **stdout**, gồm `task`, `event: "ship.l3"`, `status` và `report`; bên
trong `report.results` có kết quả của từng rule/effect đã khớp (rule id, effect, mode, status,
message và các trường bổ sung mà effect trả về).

Vì rule là cấu hình theo từng project, `report.results` có thể là mảng rỗng khi project không khai
rule; bản thân `report` vẫn là phần của success payload. Ngược lại,
nếu project đã cấu hình một effect project-local kiểu `sync-default-branch`, kết quả effect đó
(ví dụ các thay đổi/đường dẫn đã áp dụng) cũng được phản ánh trong report stdout sau khi auto-fire
thành công. Không nên suy ra rằng mọi project đều có effect này.

Nếu aggregate có status khác `ok` (`warn`, `needs-confirmation` hoặc `block`), engine không đóng
gói success payload mà ghi một mục `ship.l3` debt để retry/resolve về sau và chỉ phát thông tin debt
trên stderr. Nếu auto-fire gặp lỗi/exception trước khi có aggregate, engine cũng đi vào nhánh debt
và không phát success payload. Trạng thái hoàn tất của task không biến một effect hậu merge không
thành công thành một báo cáo thành công.

Thứ tự đẩy planning (TASK-524): trạng thái kết thúc được commit và push **trước** mọi effect
`ship.l3` và `ship.after:complete`; effect chạy ngoài state lock, kết quả của chúng (sổ debt, bản
ghi `ship-completions.json`) vào commit planning tiếp theo, push theo kiểu cố gắng. Nếu push thất
bại, effect vẫn chạy, các commit tiếp theo nằm chồng cục bộ lên commit chưa push, bản ghi pending
push được giữ lại, và JSON của `ship` mang `planningPushed: false` cùng `pendingPush.recovery`
(thường là `sync --retry-push`). `sync --retry-push` cũng tự xoá bản ghi khi commit đã ghi là tổ
tiên của nhánh planning trên remote (đã được push từ chỗ khác), dù HEAD đã đổi.

Context còn mang `taskType` — type của chính task đang ship. Nó có mặt ở đây vì proposer semver đọc
nó thay vì đếm `changedFiles`: số file **đổi giữa hai lần propose** của cùng một lần ship (commit
bump chạm 16 file), còn task type thì không. Bảng ánh xạ và câu chuyện đằng sau nằm ở
[12 · Rules engine](12-rules-engine.md).

#### `repoRoot` của effect là worktree — và nó sắp bị xoá

`repoRoot` trong payload effect trỏ vào **task worktree**, không phải checkout chính. Đó là chủ
đích: effect bump phải sửa file trên nhánh task thì bump mới nằm trong MR.

Hệ quả mà mọi effect đều phải nhớ: `/axon:ship` **xoá worktree đó** ngay sau khi merge. Cho nên
effect nào ghi ra thứ **sống lâu hơn lần ship** — cấu hình người dùng, đăng ký marketplace, bundle
cài đặt — đều phải tự quy về main worktree trước khi ghi. Ghi thẳng `repoRoot` vào những chỗ đó là
để lại một con trỏ chết.

Đây không phải giả định: `refresh-all-ai` từng đăng ký `.worktrees/TASK-NNN` làm marketplace root
cho Claude/Codex/Copilot, và AXON biến mất khỏi host sau **mỗi** lần ship. Chỗ thực thi luật này
giờ là `install_wizard.marketplace_root()` — nó hỏi `git rev-parse --git-common-dir` thay vì suy từ
`__file__`, nên dù ai gọi wizard từ đâu cũng không đăng ký được một đường dẫn dùng-một-lần. Vá ở
một chỗ vì cả ba host marketplace lấy đường dẫn từ cùng hàm đó.

### Chuỗi WIP của task (`wip push`, TASK-503)

`wip push TASK-NNN --path <p>... [--patch <file>]` lưu việc dở lên remote mà không đụng nhánh task.
Commit `wip(TASK-NNN): <tên>` được dựng bằng một index tạm, nên HEAD, index và working tree của
người dùng giữ nguyên. Chuỗi `wip/<nhánh task>` nối vào lần WIP trước hoặc mốc base của task, không
bao giờ nối vào checkpoint cục bộ, và chỉ chứa file đã nêu cùng file trong patch. Engine từ chối
trước khi ghi: task đã kết thúc, task chạy ở worktree, file sạch, file task mở khác đang giữ,
`--branch` không bắt đầu bằng `wip/`. Remote lệch thì báo lỗi kèm lý do của git, không force. Chạy
lại khi không có gì mới thì không ghi gì; `show` có dòng `WIP push`.

### Tên nhánh task

Nhánh của một task được render từ template `git.branchTemplate` (đặt bằng `config git set
--branch-template`), năm token hợp lệ: `{account}` `{tool}` `{type}` `{id}` `{slug}`. Mặc định
`{account}/{tool}/{id}-{slug}` — giữ nguyên hình dạng đã dùng từ trước khi có template. Token rỗng
để lại dấu `/` treo nên bị gom lại và cắt ở hai đầu, vì vậy cùng một template dùng được cho cả repo
solo lẫn repo team. Template thiếu `{id}` hoặc chứa token lạ bị từ chối ngay lúc `config git set` —
nhưng chỉ khi chính lệnh đó đụng tới `branchTemplate`; một giá trị hỏng đã nằm sẵn trong
`.planning/config.json` (file này commit và có thể tới qua đồng bộ từ máy khác) không được phép
chặn các lệnh `config git set` khác không đụng tới field đó.

Hệ quả của luật đó: một template hỏng đã nằm sẵn trong config **không** tự gỡ được bằng cách set
giá trị khác. Đường thoát là `config git set --branch-template ""` — chuỗi rỗng nghĩa là **xoá key**
chứ không phải "đặt template rỗng", và config quay về mặc định. Đây là cách duy nhất phục hồi khi
template hỏng tới qua merge của người khác.

Đường ĐỌC (`build_task_branch`) tự soi lại giá trị chứ không tin config: brace hỏng bị chặn tại chỗ
render, còn giá trị sai **kiểu** (số, dict, list) hoặc chuỗi toàn khoảng trắng bị chặn ngay trước
`re.sub` — nếu không, `create` chết bằng `TypeError` trần, sai chỗ và không manh mối nào nối về
config. Ở đây fail chứ không âm thầm rơi về mặc định: rơi về mặc định sẽ đẻ ra nhánh mang hình dạng
khác hẳn thứ config đang nói mà không ai được báo. Chỉ giá trị falsy (key vắng mặt, hoặc `""` — đúng
ngữ nghĩa "xoá key" ở trên) mới về mặc định.

Token `{account}` bị lược khi `git.namespace` trùng với account đã resolve (cache trong `git.account`
hoặc probe sống) — lúc đó namespace không phân biệt được gì, chỉ tốn chỗ trên mọi branch.
`git.namespace` chưa đặt thì hành vi giữ nguyên, không suy đoán.

Token `{account}` lấy từ đâu phụ thuộc **provider** của remote. `git_provider_for_remote` không bao
giờ từ chối: nhận ra `gitlab.com` hay `github.com` thì trả đúng forge đó, còn lại trả `local` — câu
trả lời trung thực cho "không có forge nào để hỏi", không phải một lỗi. Trước đây nó `fail` với mọi
host khác, và vì nó nằm đúng trên đường đặt tên branch lúc `create`, một repo dùng bare repo cục bộ
hoặc GitLab self-hosted **không tạo nổi task**.

Repo **không có** remote (`git.remoteName`, mặc định `origin`) thì `init` (TASK-392) tự ghi
`git.provider=local` và `git.host=local` vào `.planning/config.json`, nên `create` ngay sau `init`
chạy được mà không cần `config git set --provider local --host local`. Chỉ ghi khi provider và host
đều chưa khai; `init` lại trên repo đã khai giữ nguyên lời khai, và repo có remote giữ đường dò cũ.

`git.provider` khai trong config chỉ được dùng khi dò tự động **không** nhận ra host — đó là cách
duy nhất nhận diện self-hosted. Cho lời khai thắng cả một host đã nhận ra sẽ giết guard
"provider/host không khớp remote": khai `gitlab` cho một remote `github.com` làm hai vế cùng ra
`gitlab`, guard so thấy bằng nhau, và AXON đi gọi `glab` vào GitHub.

Query MR/PR (`query_provider_merge_record`) dùng remote mà ship đã chọn — `remote` trong ship
marker, cái đã fetch/push; không có marker mới dùng `git.remoteName`. Provider/host luôn lấy từ
URL của remote đó. `git.provider` rỗng hoặc `local` và `git.host` rỗng coi như không khai, nên
config không khai forge không bao giờ chặn ship. Khai lệch forge của remote thì refusal
`ship.gate` nêu key, giá trị config, tên remote, URL, provider/host suy ra và đúng một lệnh sửa
`config git set --provider <provider> --host <host>`. glab/gh timeout được thử lại tối đa 3 lần
(20s/40s/60s, không ngủ giữa các lần); hết lượt thì refusal `provider.timeout` nói rõ đây là
timeout CLI/mạng, không đổi state, chạy lại đúng lệnh ship là an toàn. Lỗi exit khác 0, `OSError`
hay JSON hỏng không retry.

Với provider `local` không có ai để hỏi "tôi là ai", nên `{account}` lấy từ git identity của máy:
`user.name`, rồi phần trước `@` của `user.email`, cuối cùng mới tới hằng `local`. Cả hai nguồn đều
phải đi qua `local_account_slug` — `normalize_account_segment` từ chối mọi khoảng trắng, mà tên git
thật gần như luôn có dấu cách, nên bỏ bước slug hoá thì nhánh `local` vẫn chết đúng chỗ nó vừa mở
ra. Khác `slugify`: hàm này **không** có giá trị thay thế mặc định, chuỗi rỗng là câu trả lời thật
để người gọi thử nguồn tiếp theo thay vì đặt tên branch theo một chữ bịa ra.

Remote `local` không có MR/PR, nên ship ở đó là **L2** (merge tại chỗ); mọi đường mở/merge MR báo
thẳng điều này thay vì `fail` mơ hồ.

`slugify` cắt title thành slug tối đa 32 ký tự (`SLUG_MAX_LEN`): cắt cứng theo số ký tự trước rồi
mới lùi về dấu `-` cuối cùng trong ngưỡng đó (ranh giới từ), và chỉ strip dấu `-` thừa **sau** khi đã
lùi — nên không còn vừa cụt từ giữa chừng (`across-commands` → `across-comma` như lát cắt 48 ký tự
cũ) vừa để lại đuôi treo `-`. Một từ đơn dài hơn ngưỡng vẫn bị cắt cứng vì không có ranh giới nào để
lùi về.

### Mode và placement: hai trục, một chỗ quyết

`execute.mode` (`inline`/`subagent`/`parallel`/`cloud`) trả lời **ai viết code**. `executionScope`
(`default-branch`/`worktree`) trả lời **code nằm ở đâu**. `EXECUTE_MODE_SCOPE_MAP` trong
`task_state.py` vẫn là bảng dịch giữa hai thứ, nhưng chỉ còn là **mặc định**: `inline` chạy trong
worktree là tổ hợp hợp lệ và thường gặp.

Chỗ quyết duy nhất là `resolve_execution_placement()`, phơi ra qua
`execution-guard --mode single --task TASK-NNN`. Thang khớp đầu tiên thắng: **task đã khởi động →
trả đúng chỗ nó đang chạy, kèm `resuming: true`**; file bẩn đụng `fileScope` mà chưa attach →
dừng; task **khác** giữ lease `default-branch` → worktree; có lease `worktree` của task **khác**
đang sống → worktree; còn file bẩn chưa attach vào task → worktree; còn lại (sạch, hoặc mọi file
bẩn đã attach qua `update --attach`) → `default-branch`. Trước khi rẽ sang worktree vì file bẩn
chưa attach, AI đánh giá từng file: mọi file đều liên quan tới task thì tự attach hết và báo lại;
chỉ cần một file không liên quan hoặc không chắc thì không attach gì và hỏi người dùng một lần.

Với `mode=cloud`, `scripts/cloud_launch.py` lo phần đường về của patch và không đụng state:
`extract-patch` dựng lại patch `git apply`-được từ chữ trên màn hình terminal và **từ chối** thay vì
sửa (hunk không khớp số dòng ở header `@@`, hunk mồ côi, văn bản bị ngắt dòng hoặc cụt, số file không
khớp diffstat `N files changed`, patch nhị phân); `verify-applied` so hash blob của từng file trên đĩa
với dòng `index` của patch để bắt thay đổi mà `git apply --check` không thấy (mất khoảng trắng cuối
dòng `+`, file xoá còn tồn tại). Nếu hash lệch (ví dụ sau rebase sửa dòng khác của cùng file) thì file chỉ
qua khi áp đoạn diff của file lên blob gốc (pre-image) trong một index tạm cho đúng blob post-image và
`git apply -R --unidiff-zero --check` thành công trên đĩa; thiếu hoặc mơ hồ blob gốc thì từ chối, kèm
trường `reason`. `scope_violations` kiểm file của patch với `fileScope` trước khi áp.
Khi `extract-patch` hoặc `verify-applied` báo lỗi, quy trình rơi về đường `manual`, không có đường
sửa tay.

**Kiến trúc API backend (TASK-367).** Bên cạnh launcher session trên desktop Terminal, module `cloud_api.py` cung cấp runner cho backend `api`:
- **Snapshot cách ly:** tạo clone tạm thời với metadata Git mới tinh, chứa source đã commit và dirty có tracking, lọc bỏ hoàn toàn `.planning/`, file bí mật và lịch sử git cũ.
- **Biến môi trường sạch:** subprocess chỉ thừa hưởng key đích (đổi tên thành `ANTHROPIC_API_KEY`), model/effort và biến tối thiểu; loại bỏ credential của mọi provider khác.
- **Runner độc lập:** gọi `claude --bare --print` với quyền/tool hạn chế và timeout chặt chẽ; tự giữ bằng chứng xuất xứ runner (provenance).
  `--bare` không nạp tool mặc định, MCP, hook hay guide của host; chỉ có các tool trong `--tools`.
  Mọi run có Read/Glob/Grep và Bash theo allowlist; run `write` thêm Edit/Write; run `explore`
  thêm WebSearch/WebFetch (TASK-410). Run `write` không có web, cần tra cứu thì chạy `explore` trước.
- **Kiểm định output:** stage `write` sinh patch git gồm cả file mới, kiểm phạm vi file và secrets trước khi áp; stage `explore` xác thực báo cáo theo hợp đồng purpose và cấm sửa đổi code. Dọn sạch snapshot sau khi chạy.
- **Lỗi worker:** `failedCheck: worker` kèm lý do ngắn (subtype/result của JSON, hoặc dòng stderr cuối, tối đa 200 ký tự), bỏ hẳn nếu output có dấu hiệu credential (kiểm trên toàn bộ output trước khi cắt), đường dẫn máy thay bằng `<path>`. Scope là một thư mục nguồn thì vẫn bỏ qua các đường dẫn artifact nằm trong nó (ví dụ ảnh golden lỗi); chỉ pattern artifact khớp chính mục scope hoặc thư mục cha của nó (kiểu gitignore, kể cả glob như `*.pyc`) mới được bỏ loại trừ.
- **Số task:** `next_task_id` tính cả thư mục `tasks/TASK-N` chưa từng vào `state.json` (create bị ngắt rồi commit lẫn), để lần create sau không hỏng vì `FileExistsError`.

**Runner (TASK-526).** `runner` không phải scope riêng: `task_state.cloud_runner(mode, backend)` suy ra `local` (mode `off`), `cloud` (backend `session`) hoặc `api` từ hai scope sẵn có, và `cloud set --field runner` ghi `CLOUD_RUNNERS` thành backend rồi mode qua cùng `_cloud_set_apply` của `cloud set`. Dòng `line` của gate nêu backend để không còn lần chạy API key nào bị ẩn sau chữ "cloud".

**Runner thật và khác biệt repo / máy (TASK-549).** `_cloud_gate` suy `effectiveRunner` từ `route.action` (chỉ `cloud` mới là backend đã cấu hình; `local` là `local`; `stop` là rỗng). `_cloud_layer_fields` đọc riêng từng tầng các trường mode, backend, apikey mà tầng đó thật sự quyết định, đúng cách resolver đọc (rule không phải lock của mode là `off`, của backend/apikey là mặc định, giá trị sai là `invalid`); `_cloud_conflict` chỉ báo khi cả hai tầng cùng đặt một trường với giá trị khác và id runner (`_cloud_runner_id`, tầng trước thắng từng trường) đổi, bỏ qua khi máy hỏng (`_cloud_id_invalid` so cả id). Khác biệt chưa xác nhận làm gate ra `stop` trước mọi lần dò máy hay gọi mạng. Xác nhận là lock `execute.cloud.ack.<host>` ở tầng project, giá trị là id runner của máy lúc chọn; `cloud choose` ghi trong một `policy_mutation` + `policy_lock`, đọc store máy một lần, không đụng host khác.

Bảng `CLOUD_POLICY` trong `scripts/axon_state/platforms.py` (TASK-371) phân loại từng lệnh: `gate:<kind>`, `own-gate`, `local-gate` hoặc `exempt:<lý do>`; test hợp đồng `test_contract_cloud_coverage.py` fail khi một lệnh không thuộc loại nào.
Test hợp đồng `test_contract_exec_bits.py` (TASK-427) đọc `hooks/hooks.json`, các hook do `run-hook.cmd` gọi và mọi dòng prose bắt đầu bằng `<literal-axon-root>/…`: mỗi file được gọi trực tiếp phải có mode git `100755` và dòng đầu `#!` (shim polyglot `.cmd` dùng `: << 'CMDBLOCK'`).

Guard `cloud-edit-guard` của host Claude (`scripts/cloud_guard.py`, TASK-407) là hook PreToolUse cho `Bash|Edit|Write|MultiEdit|NotebookEdit`. Ở mode `only` nó chặn Edit/Write vào file nguồn, chặn Edit/Write file `.patch`/`.diff` ở mọi nơi (TASK-464, để `git apply` không thành đường lách) và chặn mọi lệnh Bash có thể sửa workspace. Lệnh được cho qua gồm lệnh chỉ đọc mà bộ phân loại auto-approve của `pre-tool-use` chấp nhận, script state của AXON và `git apply [--check] [--index] <patch>` với patch đuôi `.patch`/`.diff` (tên khác thì ở `only` bị từ chối, TASK-464). Lệnh có ký tự điều khiển shell không bao giờ được cho qua. Mode được đọc ngay trong tiến trình bằng `resolve_cloud_mode`, cùng hàm mà `cloud get` dùng, không chạy subprocess. Đọc lỗi thì guard cho qua (fail open).

Brief và việc nhận kết quả cũng đi qua code: `task_state.py cloud brief TASK-NNN --host <id> --kind write|explore
--out FILE --verify-out FILE` dựng brief từ task và sidecar verify (mode 0600). Backend gắn theo host,
nên brief cần `--host <id>`: backend `api` nâng trần 20000/40000 ký tự của backend `session` (TASK-449);
`--answers FILE` chỉ đi với `--purpose spec-check`, đưa câu trả lời của owner vào brief sau khi quét
secret (TASK-447). `cloud_launch.py launch` thoát 2 in `{"error","stage"}`: `start` là trước lệnh
`do script` (launch lại được), `banner` là từ lệnh đó trở đi (có thể đã có phiên); lỗi osascript tạm
thời lúc chờ banner không làm launch thất bại (TASK-439). `cloud_launch.py
accept` (exit 0 đạt, 2 kiểm tra trượt, 3 sai cú pháp) kiểm lần lượt:

| Kiểm tra | Kind |
|---|---|
| Khối CLOUD-PROOF, host khác, cwd khác, dòng ROUND khớp nonce | `write`, `explore` |
| Mỗi lệnh verify có một dòng RESULT exit 0 và pass | `write`, `explore` |
| Patch đủ, scope, `git apply --check`, áp, `verify-applied` kèm rollback | chỉ `write` |

Kết quả đạt mang `evidenceChecks` bắt đầu bằng `cloud-claimed;session=`; việc ghi nó thành evidence do
bên gọi làm.

Cổng cloud cho plan-review, review và verify (TASK-361, chỉ ở mode `only`): `cloud_launch.py route
--command {execute,plan-review,review,verify} [--flag F ...]` (mặc định `execute`). Ba lệnh mới chỉ trả
`cloud` ở mode `only`; `prefer` và `off` trả `local` với lý do null. Ở `only`, cờ chưa có bản cloud dừng với
lý do một dòng nêu tên cờ; bảng `UNSUPPORTED_UNDER_ONLY` trong `cloud_launch.py`: review `all`, `mr`, `loop`,
`independent`, `perspective`, `test`; verify `changed`. `accept --purpose {plan-review,review,verify,research}
[--head SHA] [--findings-out F]` giữ mọi kiểm tra trên và thêm: `head` (dòng `REVIEWED-HEAD` bằng `--head`, review
và verify), `verdict` (đúng một dòng `VERDICT` hợp lệ; review PASS/PASS_WITH_WARNINGS không được có finding
Critical/Important còn mở, CHANGES_REQUIRED phải có; plan-review PASS cần `CRITICAL: 0`, CHANGES cần
`CRITICAL >= 1`), `findings` (một khối `findings-json` hợp lệ, ghi ra `--findings-out` mode 0600 đúng dạng
`review save --findings-file`). `--verify` rỗng chỉ được với plan-review, review và research.

Vòng lặp tự động (TASK-360) nằm trong cùng package: `cloud_launch.py check` (phân loại text trang, fail-closed), `wait` (chờ có hạn, heartbeat cùng `--ttl`), `fetch-result` (cổng `done` cho phiên write, worktree tạm dưới `.claude/worktrees`, chép output lớn ra trước khi dọn), `followup` (cùng phiên) và `accept --followup-report`. Mọi `git apply` dùng `--unidiff-zero`; phiên được ghi bằng `cloud session record|get|scan|close` vào file runtime bị gitignore (trạng thái `launched|running|done|closed|unknown`; `scan` chỉ đọc, offline; task xong/hủy thì tự đóng phiên, người dùng tự lưu trữ trên claude.ai). Công thức patch lớn: `skills/cloud-dispatch/references/channel-ladder.md`. `check` nhận `--nonce` (tín hiệu `ROUND` xuất hiện từ 2 lần; khi brief bị thu gọn thì 1 lần sau nhãn `Claude responded:`/`Claude đã phản hồi:`; hiểu cả giao diện tiếng Anh `You said:`/`Loading`), `accept --local-verify` (mode `prefer`, cloud thiếu nền tảng: RESULT hỏng không chặn apply, verdict báo `localVerifyRequired` để chạy verify ở local), heartbeat chạy `task_state.py` bằng `sys.executable`, `accept` chấp nhận ghi chú cuối dòng RESULT dưới dạng cảnh báo.

Patch lớn (TASK-373): `PATCH_LIMIT_BYTES = 40000` có ở `cloud_brief.py` và `cloud_launch.py` (test so sánh hai giá trị). Vượt giới hạn thì `accept` vẫn chạy và chỉ thêm cảnh báo `patch-large`. `accept` gắn `next` theo từng lỗi: `--kind patch` (thiếu patch, trỏ tới file hoặc "ở trên", cắt dở), `--kind reprint` (`apply-check` lỗi); `fetch-result` đưa cùng gợi ý khi chưa có patch. Vòng bị cờ an toàn: xem mục `Flagged round` trong `channel-ladder.md`. Brief `spec-check` và `plan-author` chỉ yêu cầu dòng `DOC-SHA256` một lần, ở các dòng cuối báo cáo (TASK-385); `accept` vẫn đòi đúng một dòng. Mục Open questions của spec-check chấp nhận `None.`, `N/A.` có dấu chấm cuối như dấu hiệu không có câu hỏi (TASK-387); dòng khác vẫn tính là câu hỏi.

Handoff xuyên repo thêm `--coordinator-root <session-anchor-root>`. Engine canonicalize cả
coordinator và owner control root; khác nhau thì task peer mới buộc vào worktree. Với task đã chạy,
placement không tự đổi: worktree resume tại chỗ, còn peer inline bị yêu cầu mode-switch thay vì
tiếp tục ghi lên default branch.

Bậc "đã khởi động" đứng trước tất cả và là bậc dễ quên nhất. Không có nó, hàm chỉ nhìn `id` +
`fileScope` — không nhìn chỗ task đang thật sự chạy — nên nó trả `default-branch` cho một task mà
việc đang nằm trong `.worktrees/`; caller làm đúng như tài liệu bảo (`lease acquire --scope`), và
`cmd_lease` ghi đè `workspace.executionScope`. Kết quả là một `mode switch --to inline` không có
guard nào của lệnh đó, bỏ branch và worktree lại mồ côi.

Dấu "đã khởi động" đọc từ ba nguồn, theo thứ tự: `workspace.executionScope` đã ghi, lease của
chính task đang sống, và cuối cùng là một worktree **đã đăng ký** trong `git worktree list` đứng
trên branch của task (`infer_execution_scope`, chỉ nhận nhánh `worktree` — nhánh `default-branch`
của hàm đó chỉ kiểm "checkout đang đứng trên default branch", nhận nó sẽ biến mọi task mới thành
"đã khởi động"). Khoá `workspace.executionScope` không tồn tại lúc tạo task; năm chỗ ghi nó là
`lease acquire`, `mode switch`, `ship materialize-inline`, `ship work adopt`, và nhánh backfill
legacy của `resolve_execution_workspace` — cả năm đều nằm từ lúc task chạy trở đi (task adopt vào
thẳng `review`).

**`ship work adopt`** nhận commit `/axon:work` để trên local default (đi trước
`origin/<default>`) vào một task `type=work` thật, rồi đi ship flow không đổi. Thứ tự ghi ref giữ
checkout sạch và commit luôn reachable: (1) `update-ref refs/heads/<B> <head> ""` (CAS: B chưa tồn
tại); (2) `symbolic-ref HEAD refs/heads/<B>` (cùng commit, tree không đổi); (3)
`update-ref refs/heads/<default> <remoteSha> <head>` (CAS: default vẫn ở head). Bất biến: tại mọi
thời điểm `head` được `refs/heads/<default>` hoặc `refs/heads/<B>` trỏ tới. `adoptedFrom` được ghi
**trước** lần dời ref đầu tiên; bước cuối ghi workspace `primary` với
`preExecuteHeadSha = remoteSha` (để vòng sửa review lấy lại lease `--scope default-branch` được),
các gate `by=user`, và `step=review`. Hỏng sau khi tạo B → rollback có kiểm chứng từng bước: trả
default về head, kiểm lại default == head rồi mới trả HEAD, và chỉ xoá B khi cả hai đã kiểm xong;
không thì giữ B và in `[rollback] kept …`; task bị `cancelled`. Tiến trình bị kill giữa chừng để lại
task `work` active ở `ready` có `adoptedFrom.headSha` = HEAD; lần adopt sau từ chối, nêu tên task và
các lệnh khôi phục (mỗi lệnh một lần gọi): `git update-ref refs/heads/<default> <head> <remoteSha>`
(nếu default đã bị dời), `git symbolic-ref HEAD refs/heads/<default>`, `git branch -D <B>`,
`cancel TASK-NNN --reason "adopt interrupted"`, rồi dry run lại.

**`ship work adopt --task TASK-NNN`** (dry run và `--yes --head`) nhận commit vào một task **có
sẵn** thay vì tạo task mới, giữ nguyên id. Điều kiện: task `active`, `step` thuộc
`draft`/`discuss`/`plan`/`ready` (chưa execute), nhánh của task (`workspace.branch`, thiếu thì dựng
bằng `build_task_branch` như `create`) **chưa tồn tại**, và chưa từng adopt; sai một điều → exit 2
`work.adopt`, không ghi gì. Không đi kèm `--title`/`--slug`. Dry run trả `task.taskId` (không
`predictedTaskId`) và `nextCommand` có `--task`. `adoptedFrom.intoExisting=true` đánh dấu lần adopt
này: tiến trình bị kill để lại task ở bước cũ có `adoptedFrom.headSha` = HEAD; lần adopt không
`--task` từ chối và gợi ý chạy lại `--task` (không gợi ý `cancel`), còn chạy lại cùng `--task` khi
ref chưa dời thì làm tiếp. Rollback trả lại các trường `adoptedCommits`, `adoptedFrom`,
`workspace`, `approvals`, `step` như trước và **không bao giờ** huỷ task.

Bậc này cũng là lý do placement `default-branch` dùng được: task chạy ở đó **chính là** một diff
chưa commit nằm trong `fileScope` của nó, nên nếu xét bẩn trước thì mọi lần resume đều tự chặn
chính mình.

Cái giá phải trả, và phải nói thẳng: sau khi bậc 0 khớp thì thang **không chặn trên bất cứ thứ gì
nữa** — không riêng việc của chính task. Ở tầng đường dẫn file không có cách nào tách diff của task
khỏi diff của luồng khác. Nên bậc 0 vẫn đo cây và vẫn trả `dirty`/`dirtyTotal`/`overlap` THẬT kèm
`conflicting`: nó không quyết định bằng mấy số đó, nhưng caller cần chúng để cảnh báo. Trả về mảng
rỗng cho một cây chưa hề nhìn là nói dối, không phải đánh đổi — và cuối chuỗi thì
`ship materialize-inline` commit toàn bộ working tree lên branch task, tức việc chưa commit của
người khác bị dời sang branch không phải của họ.

Hai chi tiết là quyết định đúng/sai chứ không phải khẩu vị:

- Phép đo bẩn dùng `dirty_code_paths()`, trả `None` khi không hỏi được git. Không tái dùng
  `git_worktree_dirty()` vì hàm đó cố tình đọc probe hỏng thành "sạch" — ở đây nó sẽ thành "cứ chạy
  trên default branch" trong khi ta không biết gì. `None` → `allowed=false`, fail-closed.
- `.planning/` bị loại khỏi phép đo: control plane do chính AXON ghi ở mọi transition, tính nó là
  bẩn thì placement không bao giờ ra `default-branch` trong repo thật.

Chỉ rule `op=lock` mới lái được scope của lease (`execution_scope_from_policy`); `default`/`filter`
là lời khuyên cho command, không phải mệnh lệnh cho engine. Vì vậy command **luôn truyền `--scope`
tường minh** khi `lease acquire`: bỏ trống thì engine rơi qua lease đang sống →
`workspace.executionScope` → rule lock → `worktree`, rồi **ghi ngược** kết quả vào
`task.workspace`, âm thầm xoá công của một `mode switch` trước đó. Luật này áp cho MỌI command
acquire lease: `/execute`, `/do`, `/orchestrate`, và cả nhánh dispatch-fix của `/review`.

### Task inline: materialize trước khi xin proposal

Task chạy ở placement `default-branch` giữ diff ngay working tree của default branch,
chưa có commit task. Snapshot dựng từ lịch sử đã commit, nên xin proposal ở trạng
thái đó là mù: `changedFiles` rỗng, `finalTaskHeadSha` bằng authorized base. Mà `repoRoot`,
`changedFiles` và `authoredChangedFiles` đều đổi khi `ship materialize-inline` chạy, nên fingerprint
xin trước materialize không bao giờ khớp cái tính lại sau đó.

Vì vậy `/axon:ship` materialize ở bước 2 rồi mới xin proposal ở bước 3. `materialize-inline` là
ngoại lệ duy nhất được đi trước authorization: nó commit diff của chính người dùng lên nhánh task
**trên checkout chính**, lật `executionScope` sang `primary` (không `git worktree add`), và để HEAD
ở nhánh task đến hết create-MR — sau đó engine trả HEAD về `project.defaultBranch`. Không push,
không merge, không đụng base, không gọi provider, không giả định mức hay outcome nào. Mọi hành
động hướng ra ngoài vẫn nằm sau cổng authorization. Task chạy worktree từ đầu không đi qua đường
này; `mode switch --to worktree` vẫn dùng helper cũ tạo worktree.

**Checkpoint trong lúc chạy.** Từ lúc lease inline sống, mỗi lần `progress record` engine thử ghi
một checkpoint commit thẳng lên `refs/heads/<task-branch>` bằng git plumbing (`read-tree` →
`add` → `write-tree` → `commit-tree` → `update-ref`) chạy trên một index tạm — không phải
`checkout -b` + `commit`, vì task đang chạy dở và mọi file phải giữ nguyên trạng thái dirty để agent
làm tiếp; đổi branch giữa chừng là hỏng run. HEAD không nhích, checkout chính không đổi, index thật
không bị đụng, working tree cố tình vẫn dirty. Vì `update-ref` chỉ viết vào ref của nhánh task,
khoảng `preExecuteHeadSha..HEAD` mà guard default-branch soi không hề đổi — đây không phải né guard,
commit vốn đã thuộc về nhánh của task.

Quyền ghi tiếp là compare-and-swap: engine chỉ nối vào một ref mà chính nó tạo ra — ref chưa tồn tại
thì tạo mới, ref đã tồn tại thì phải khớp `inlineCheckpointSha` đã lưu trong state, hoặc (khi ref chạy
trước state vì một lượt mutate chết giữa chừng) mọi commit thừa ra so với baseline đều mang đúng
subject của checkpoint. `mode switch --to inline` xoá branch cũ của task và detach worktree, không xoá worktree; head cũ giữ
ở `refs/axon/mode-switch/TASK-NNN/<sha>`. Task ghi scope `worktree` nhưng chưa từng có worktree
lẫn branch (TASK-479) thì switch chỉ lật scope (cả lease của chính task) và không copy gì, kể cả khi
main đang bẩn. `preExecuteHeadSha` đã ghi thì giữ nguyên. Chưa có thì lấy HEAD của default branch,
kèm cảnh báo kiểm `git log` tìm commit của task nằm dưới đó. File bẩn ngoài scope được liệt kê trong
`warnings` để attach hoặc stash. Gặp nhánh mang commit thật của người khác (ví dụ git từ chối gỡ
nhánh đó), engine từ chối ghi, in cách khôi phục và report qua `inlineCheckpointSkipped` trong event
log của task — im lặng ở đây coi như tắt lưới an toàn cho tới hết đời task mà không ai biết. Ghi hỏng (git subprocess lỗi) thì report qua `inlineCheckpointError`;
lưới an toàn không bao giờ raise ra ngoài làm hỏng run.

Branch của task cũng KHÔNG BAO GIỜ được là default branch: `write_inline_checkpoint` chặn thẳng ca
`workspace.branch` trùng `project.defaultBranch` (state sửa tay, migrate hỏng, default branch đổi
giữa chừng) và report `inlineCheckpointSkipped` với `reason: branch-is-default-branch`. Đây là khẳng
định trực tiếp của tiền đề "không đụng ref default branch", không phải hệ quả phụ của luật range rỗng.

`preExecuteHeadSha` là mốc bất biến từ khi task vào execution. Reacquire sau lease release/expiry
không dời mốc; nếu task đã chạy mà mất mốc thì lease inline fail-closed. Trước mọi mutation
`progress`, engine chỉ hard-stop lỗi `default_branch_code_commit_detected`; các lỗi probe/checkpoint
khác vẫn được ghi thành warning/skip để giữ bằng chứng phục hồi cũ. Trên repo chưa có commit nào
(HEAD unborn), `lease acquire --scope default-branch` ghi `preExecuteBaseline: "unborn"` thay cho
SHA: mốc là "trước mọi commit", guard soi toàn bộ `rev-list <head>` và checkpoint inline tạo root
commit.

Commit lạ trên default branch (TASK-488/528/486): khi task có `fileScope` cụ thể, hoặc không có
`fileScope` mà có `attachedPaths`, commit (cả merge, so với parent đầu) không chạm path nào trong
`fileScope` ∪ `attachedPaths` được coi là không liên quan và bỏ qua; path bẩn không được xét vì trên
checkout dùng chung nó là của phiên khác. Scope rỗng hoặc mở đầu bằng glob vẫn chặn như cũ. Commit
đúng SHA mà task khác ghi trong `shipGeneratedCommits` (commit bump/effect của ship, đã được
`ship-commit` đối chiếu path và tree) cũng bỏ qua. Ở `step=ship`, commit lạ chạm scope vẫn được mời
`workspace accept-base`; chỉ khi message commit nhắc mã task này (hoặc task không có `fileScope` cụ
thể) mới ra nhánh "externally untracked merge".

Chỉ đúng MỘT ca được im lặng: "không có gì để làm" (task không inline, cây sạch, cây không đổi so
với parent). Mọi ca "không chạy được" đều phải kêu:

- Repo chưa xác nhận `project.defaultBranch` thì `lease acquire --scope default-branch` không đóng
  dấu `preExecuteHeadSha`, nên checkpoint không có parent để nối và guard default-branch cũng vô
  hiệu. Ca này report `inlineCheckpointSkipped` với `reason: no-checkpoint-baseline` — trước đây nó
  no-op câm ở MỌI lượt `progress` của MỌI lượt chạy (repo unborn có `preExecuteBaseline` thì
  không skip).
- Probe `git status --porcelain` mà trả returncode khác 0 thì là "không biết cây có bẩn không", chứ
  không phải "cây sạch". `_git` có thể trả kết quả tổng hợp (`returncode=128`, `stdout` rỗng) mà
  không hề chạy git — probe config quá hạn, hoặc repo mang `core.worktree`/`core.alternateRefsCommand`.
  Đọc mỗi `stdout` ở đây là tắt cả lưới an toàn cho toàn bộ run trong im lặng, nên checkpoint soi
  returncode và report `inlineCheckpointError` với `step: status`.

> **Cảnh báo — checkpoint là lịch sử THẬT, và nó lên remote.** Chuỗi checkpoint không bị squash:
> `ship materialize-inline` chỉ đặt thêm một commit lên trên nó, rồi `/axon:ship` push nguyên cả
> nhánh. Nghĩa là **mọi trạng thái trung gian của một lượt chạy inline trở thành lịch sử vĩnh viễn
> trên remote** — kể cả file tạm, file scratch, dump log, key dán tạm... đã bị xoá trước khi ship.
> Ví dụ: tạo `scratch.txt` (không tracked, không bị `.gitignore` bỏ qua) rồi `progress`, xoá nó rồi
> `progress` lần nữa — cây cuối cùng sạch, nhưng file đó vẫn nằm trong hai commit checkpoint và vẫn
> theo branch lên remote. Với thiết kế cũ (diff nằm im ở working tree tới lúc ship) file đó chưa
> từng được commit.
>
> Task KHÔNG khai `fileScope`: checkpoint gom bằng `git add -A`, nên thứ DUY NHẤT không bị chụp là
> thứ `.gitignore` hoặc `.git/info/exclude` đã loại trừ. Quyết định trước khi bắt đầu chạy inline:
> file rác nào cần gitignore thì gitignore ngay, đừng đợi tới lúc ship.

**Khoanh theo `fileScope` (TASK-303).** Working tree inline dùng chung với mọi phiên khác trên máy.
Scope inline là `fileScope` cộng `attachedPaths`: path đã `--attach` vẫn trong scope kể cả khi
`--file-scope` sau đó bỏ nó khỏi `fileScope` (TASK-400). Task có scope này thì checkpoint chỉ stage
những path bẩn nằm trong scope (`inline_scoped_dirty_paths`). Path ngoài scope không vào cây checkpoint. Chúng được
report qua `inlineCheckpointForeignPaths` trong event `progress_updated`, kèm một dòng stderr
`[axon] inline checkpoint left out dirty paths outside fileScope/attachedPaths`. `.planning/` và `.worktrees/`
không bao giờ bị tính là path ngoài scope.

`ship materialize-inline` và `mode switch --to worktree` thì **từ chối ngay từ đầu**, trước khi
đụng HEAD hay ghi commit, khi còn path bẩn ngoài `fileScope/attachedPaths` (`reason=ship.state`, liệt kê đủ path). Lý
do không commit một phần: đường rollback chạy `reset --hard` về commit của task, nên sẽ xoá sửa đổi
tracked của phiên khác.

**merge-local sau khi ghi lại evidence (TASK-303).** Có thể user đã merge `--no-ff` và push, rồi mới
ghi lại evidence vì gặp lỗi "base stale". Khi đó `baseSha` được đóng dấu bằng chính merge commit.
`require_local_merge_proof` vẫn nhận merge này nếu `baseSha == target head`, merge có đúng 2 parent,
và parent thứ hai là đúng task head đã review. Mọi kiểm khác vẫn giữ nguyên: cây sạch, review +
verify + userReadiness ở trạng thái PASS, head còn fresh, và đã push.

Rủi ro chấp nhận: nội dung riêng của merge commit (phần giải conflict) không được review tách riêng.

`ship materialize-inline` và `mode switch` dùng lại đúng phép kiểm đó (`inline_checkpoint_owns_branch`)
để nối tiếp chuỗi checkpoint này thay vì coi nhánh đã tồn tại là xung đột tự động — từ chối khi nhánh
mang commit không phải của chuỗi checkpoint, hoặc đang được một git worktree khác checkout. Chỉ
`materialize-inline` trả về mã lỗi structured `branch_already_exists`; `mode switch` in ra ERROR plain.

### Back-ref xuyên repo: hash scope tại thời điểm link

Mỗi task lưu `links[]` ngay trên bản ghi task của nó trong `state.json` — back-ref tới task ở repo
peer. (Khác với `.planning/links.json`: đó là sổ đăng ký peer *của cả repo*, do `link add` ghi;
`links[]` trên task là chuyện khác, do `create --link-to`/`update --link-to` ghi.) Back-ref ghi qua
`update --link-to` mang thêm `scopeSnapshotHash`: 12 ký tự đầu của `sha256` trên nội dung `note`
của gate `scope` **đã duyệt tại đúng lúc đó** — không có fallback về `title`. Peer gate luôn link
lúc task còn `draft` (scope chưa duyệt), nên lúc mới link trường này thường là `null`; lần đầu
`approval --gate scope` được ghi cho task đó, engine backfill hash vào mọi back-ref còn `null`
(chốt baseline, không tính là lệch). `link show TASK-NNN` so hash `scope` hiện tại với hash đã lưu
để suy `scopeStale` (đọc thời điểm, không lưu trùng lặp trên task), và đọc trạng thái peer qua
`resolve_link_target` để suy `peerOpen`. `scopeStale` vẫn thuần cảnh báo; từ TASK-187, back-ref
`direction=downstream` mà đích chưa `completed` sẽ chặn task giữ nó khỏi `eligible_next` và
`transition --to executing`. `direction` tả vai của người giữ link: `downstream` là chờ đích,
`upstream` là đi trước đích. Guard sống sót `--force`; đường sửa là hoàn thành task đích hoặc
`update --link-to`. Peer chưa clone (`peer-repo-missing`) được cảnh báo rồi cho qua; state hỏng
(`peer-state-corrupt`), task thiếu (`peer-task-missing`) và link méo (`link-malformed`) bị chặn.

Từ TASK-272, back-ref là đối xứng: engine ghi bản mirror (`mirrored: true`) lên task peer, và
`peers.is_gating_link` loại mirror khỏi mọi gate (`affected_repositories`, `cross_repo_blockers`,
`evidence_binding_snapshot`). Đổi mirror thành link tường minh (`update --link-to`) làm đổi
`links`, nên evidence cục bộ bị cũ theo binding hash. Ghi mirror chạy planning mutation của
chính peer: commit ở peer, và push nếu peer dùng `planning.sync=remote`.

Back-ref còn mang `contractDependency` (bool, mặc định `false`) — đặt bằng hậu tố `|contract`
trên `--link-to` (`"<repo>|<taskId>|<direction>|contract"`, `commands/task.md`). Đây là input
duy nhất của `affected_repositories(repo, task, changed_files)`: peer chỉ vào tập
`affectedRepos` khi `contractDependency=true` (`reasonCode=linked-contract`) hoặc
`fileScope` hiện tại của peer chồng lấn `changed_files` của owner
(`reasonCode=linked-scope-overlap`) — `direction` không tự mở rộng tập này. Nhánh scope-overlap
chỉ tính khi peer cùng repo với owner (cùng control root, TASK-426): `fileScope` của repo khác mô
tả một cây khác, nên peer ở repo khác chỉ vào ship gate qua `contractDependency=true`.
`enforce_ship_evidence` (bước `review → ship`, KHÔNG áp cho `evidence record`) đọc tập này:
peer đọc được và còn hoạt động phải có evidence review+verify tươi; peer đã `status` kết
thúc (terminal) được tin theo `result=merged` của chính nó thay vì dò lại freshness trên
workspace hiện tại (workspace đó có thể đã đổi/xoá sau khi peer ship). Link contract mang
`gates:spec->ship` (TASK-499) cho ship khi peer đã duyệt spec (`approvals.spec=approved`), không
cần evidence của peer; peer chưa duyệt spec thì vẫn cần evidence tươi như cũ. Một link méo (không
phải dict trong `links[]`) luôn fail-closed ở đây, và một peer không đọc được vì lý do CỨNG
(`peer-state-corrupt`/`peer-task-missing`/dict-link méo field) cũng luôn chặn bất kể
`contractDependency`; chỉ nhóm MỀM `peer-repo-missing` mới cần chính link đó
`contractDependency=true` mới chặn — một `peer-repo-missing` ở link khác trong cùng task
không lây sang link này.

## 5. Lease quyền thực thi

Lease và state-write lock là hai cơ chế khác nhau:

- **State-write lock:** khóa rất ngắn khi cập nhật index, dùng `flock` (POSIX) — kernel tự
  nhả khi tiến trình chết (kể cả SIGKILL), nên không có lock "treo" cần dọn tay. Trên nền
  không có `fcntl` (Windows) lùi về lock-file advisory yếu hơn (reclaim theo tuổi).
- **Task lease:** quyền thực thi một task trong thời gian dài.

| Backend | Phạm vi | Mức bảo vệ |
| :-- | :-- | :-- |
| `local` | Các session trên cùng máy/repo | `flock` per-host serialize đúng + TTL trong `runtime/leases/` |
| `shared-filesystem` | Nhiều máy/thành viên | TTL dùng chung; **chỉ bảo đảm "một chủ thực thi" nếu filesystem hỗ trợ `flock` phân tán thật** — nếu chưa xác minh thì xem là **advisory** |

> **Giới hạn cần biết:** TTL/`expiresAt` chỉ giới hạn thời gian một lease bị coi là treo, **không**
> tự nó ngăn hai máy cùng acquire khi `flock` phân tán không hoạt động (vd NFS cấu hình sai). Với
> nhóm đa máy cần bảo đảm cứng, hãy xác minh FS hỗ trợ `flock`, hoặc dùng một backend có
> compare-and-swap thật. Windows fallback giữ cơ chế xóa-file-theo-tuổi nên yếu hơn POSIX.

Mỗi lease có `holder`, `host`, `backend`, `acquiredAt`, `heartbeatAt`, `expiresAt`, `identity`.
`identity` là `"session"` khi `acquire` được gọi kèm `--context <session>` (host phát được id
phiên), ngược lại `"unverified"` (host không phát id, hoặc caller không truyền). Trường này quyết
định `enforce_lease_identity` có siết `acquire`/`heartbeat` sau đó hay không: một lease
`identity="session"` bắt MỌI `acquire`/`heartbeat` kế tiếp trên nó phải khớp cả `--host` lẫn
`--context` với chính phiên đã lấy nó (trừ khi truyền `--force`); một lease `identity="unverified"`
giữ nguyên hành vi cũ, không siết gì thêm. Acquire được serialize bằng lock riêng theo task; holder
heartbeat định kỳ và release khi dừng.
Lease hết hạn được `doctor --fix` hoặc `lease release` dọn **an toàn vì việc xóa giữ chính
`lease_lock` theo task và đọc lại lease dưới lock** — một session acquire lease mới trong lúc dọn
sẽ không bị xóa nhầm. Override lease còn hiệu lực phải hiển thị holder/host và yêu cầu xác nhận.
`lease release` của một lease đã không còn (đã release, hết hạn đã dọn, task terminal như sau
`ship --outcome pr-merged`) là no-op exit 0 kèm note, không đụng team record của holder khác
(kể cả khi có `--force`); lease còn sống của holder khác vẫn bị từ
chối; `heartbeat` lease đã mất vẫn lỗi.

Backend mặc định là `local`. Để phối hợp nhiều máy, đặt trong `policy.json`:

```json
{
  "lease": {
    "backend": "shared-filesystem",
    "sharedDirectory": "/path/shared/tmt-leases",
    "defaultTtlSeconds": 1800
  }
}
```

Thư mục phải được mọi máy truy cập và hỗ trợ atomic file creation. Không có backend dịch vụ
ngoài shared filesystem trong bản beta hiện tại. `defaultTtlSeconds` (mặc định **1800**) nay
**thật sự được đọc** làm mặc định của `--ttl` khi lệnh `lease acquire`/`heartbeat` không tự chỉ
định — không còn là con số minh hoạ; hạ nó xuống thấp hơn thời gian một lệnh engine chạy chỉ sinh
cảnh báo "lease treo" giả. `stalled-run` không suy ra khi run record đọc được có
`status=stopped`, kể cả lease đã hết hạn (`run stop` không nhả lease).

### Vá evidence hoá đá: review đứng trước verify

Khi `waitingOn=stale-evidence`, bảng `STALE_EVIDENCE_REPAIR` chọn lệnh vá theo loại evidence hoá đá
và bước hiện tại. Ở `step=review`, `review` đứng **trước** `verify` một cách có chủ ý: cổng
`review → ship` đòi cả hai evidence trên cùng `headSha`, nên đây không phải chọn giữa hai việc mà
là chọn thứ tự — và verify trước là thứ tự đắt: một Critical review tìm ra sau đó đổi `headSha` và
hoá đá cái verify vừa chạy. Bất biến: `workspace` không bao giờ đi kèm `review` trong cùng danh
sách `stale` (`evidence_freshness` trả sớm khi `workspace` hỏng một mình), nên dòng `workspace`
không bao giờ thắng `review` trên thực tế dù đứng dưới nó trong bảng. Ở mọi step khác `review`
(kể cả `ship`), guard `{"review"}` của dòng `review` tự bỏ qua nên `verify` vẫn thắng như trước.
`workspace` hỏng ở `ready`/`executing` đi `/axon:execute`; ở `review`/`ship` đi
`/axon:task show` (TASK-490), vì preflight của `/axon:execute` chỉ nhận `ready,executing`.
`nextCommand` của `worktree validate` theo cùng luật đó. Ở `review`/`ship` đó là điểm dừng để
người dùng xem và quyết định, không phải một lệnh vá tự động.

`policyEvents` trong payload `preflight` liệt kê tên event mà ít nhất một rule hiện tại thật sự
được hỏi tới (`declared_policy_events`, giải qua `rule_when` nên decision rule ánh xạ đúng về
`command:menu`); một rule `when: "*"` khớp mọi event nhưng báo riêng qua
`policy_events_cover_everything`, không lẫn vào danh sách. Khoá này **chỉ** nằm trong `preflight`,
không nằm trong `session-brief`. Nó chỉ là tối ưu cho điểm bắn `after:` không ai đăng ký — xem
[12-rules-engine.md](12-rules-engine.md).

### Dấu chiếm mềm (claim)

Song song với lease, mỗi `preflight` kèm `--context` **mà thật sự nhắm vào một task** — người gọi
nêu tên task, hoặc task đó đang là focus của chính phiên gọi — đóng một dấu tại
`.planning/runtime/claims/TASK-NNN.json`. Một `preflight` trần rơi về con trỏ global (không nêu
task, không có focus riêng) thì **không** đóng dấu: ngó qua một danh sách không phải là tuyên bố
chủ quyền.

- **TTL** dùng chung knob với lease: `policy.lease.defaultTtlSeconds` (mặc định 1800s), tự làm mới
  ở mỗi lần `preflight` kế tiếp nhắm vào task đó.
- Dấu này **không** ghi `state.json`, **không** đặt `executionScope`, và **không** cấp quyền thực
  thi nào — nó chỉ trả lời "đang có phiên nào khác trong task này không".
- Khi có dấu còn hiệu lực, `preflight`, `report`, `show`, `session-brief` trả thêm trường `heldBy`
  (`holder`, `host`, `since`, `kind`, `step`) ngay trong bản ghi task đó, và `nextCommand` đổi thành
  `/axon:tasks` thay vì bước kế tiếp — mời một phiên thứ hai đi tiếp vào task đang bị giữ là lỗi,
  không phải một việc nên im lặng bỏ qua. `continue` cũng tính `heldBy` nội bộ để suy `nextCommand`,
  nhưng **không** in nó ra — output của `continue` chỉ có `{"taskId", "nextCommand"}`; đọc
  `nextCommand` là đủ, không cần (và không có) `heldBy` ở đó. `list --json` **không** có khoá
  `heldBy` trong từng bản ghi task; nó dùng một khoá riêng ở cấp cao nhất của payload,
  `held[taskId]`, liệt kê hold cho các task đang hiển thị trong kết quả `list` đó.
- Đường ra phụ thuộc `heldBy.kind`, hai lệnh khác nhau, không dùng lẫn:
  - `heldBy.kind == "claim"` — `lease TASK-NNN unclaim --holder <session> --context <session>`
    (chính chủ nhả) hoặc thêm `--force` (tiếp quản có chủ ý, rẻ — advisory). `unclaim` chỉ xoá file
    claim (`release_claim`), không đụng gì tới lease.
  - `heldBy.kind == "lease"` — `unclaim`/`unclaim --force` **không giải quyết được gì** (thoát mã 0
    nhưng `heldBy` vẫn y nguyên). Đường ra đúng là `lease TASK-NNN release --holder <session>
    --force`, một hành động NẶNG HƠN NHIỀU — có thể cướp lease của một tiến trình đang chạy dở.
  `doctor --fix` dọn mọi dấu (claim và lease) đã hết hạn.
- **Giới hạn:** dấu chiếm sống trong `.planning/runtime/`, không commit, nên chỉ có tác dụng giữa
  các phiên trên **cùng một máy và cùng một control root** — giống hệt giới hạn của lease.

## 5b. Cổng review kế hoạch (`planReview`)

Từ TASK-466 cổng này chỉ áp cho đường có plan: luồng mặc định `draft|discuss → executing` không qua nó, và `doctor` chỉ đòi `plan.md` ở `ready` hoặc khi task đã có approval `plan`.

Mỗi bản ghi task giữ một trường `planReview` riêng, tách khỏi `approvals`:

```json
{
  "status": "PASS",
  "by": "plan-reviewer",
  "at": "2026-09-07T09:00:00Z",
  "findings": 0,
  "note": null,
  "planSha": "<sha256 của plan.md tại thời điểm ghi>"
}
```

Verb `plan-review <task> record --status PASS|CHANGES|SKIPPED --by <actor> [--findings N] [--note
<text>]` ghi trường này; `plan-review <task> status` đọc lại kèm phán quyết `fresh` (so `planSha`
đã ghi với sha256 hiện tại của `plan.md` — **nội dung file, không phải mtime**, để một lần
`checkout`/copy cây không làm mất hiệu lực một review chưa hề đổi nội dung).

`approval --gate plan --decision approved` fail-closed theo trường này trước khi ghi gate: không có
bản ghi, bản ghi cũ (`fresh=false`), verdict `CHANGES`, hoặc `SKIPPED` không phải do `--by user` ghi
đều bị chặn (`exit 2`, mã lỗi `plan_review_missing`/`_stale`/`_changes_required`/
`_skip_unauthorized`). Yêu cầu này bật hay tắt theo rule scope `plan.review` (`lock` thắng); không
có rule thì preset `full` là `required`, `fast-track`/`debug` là `skip`. Cổng nằm ở engine, nên một
host bỏ qua phần mô tả review trong `/axon:plan` vẫn không ghi được `plan=approved` — đúng nguyên
tắc chặn command tự sinh phải nằm ở engine/policy, không phải ở lời văn của command.

`plan → executing` chỉ dành cho task chưa có `plan.md` và không có lock `plan.review` `required`;
đã có `plan.md` hoặc có lock thì `transition` từ chối, kể cả `--force`. `task_liveness` tính
`stepRoute` qua `lifecycle_step_route` để `nextCommand` ra `/axon:work` hoặc `/axon:plan` đúng các
trường hợp này.

## 6. Nhật ký sự kiện & phục hồi

- Mỗi task có `events.jsonl` ghi **chỉ-thêm** (append-only): các sự kiện quan trọng (tạo, đổi
  bước, duyệt, rà soát, lỗi). Là **log máy**, chỉ đọc khi audit/debug.
- Song song có **journal người-đọc**: `tasks/<task-id>/journal.md` + `.planning/journal/YYYY-MM.md`
  (cấp project). Journal chỉ ghi **mốc lifecycle + quyết định** (không phải mọi mutation — bản đầy
  đủ là `events.jsonl`), bổ sung chứ KHÔNG thay `events.jsonl`. Engine ghi phase gắn-state trong
  cùng `state.lock` với mutation; command ghi `proposed`/`cancelled` qua CLI `journal`.
- **Serialize chứ KHÔNG atomic.** Thứ tự ghi dưới lock là `state.json` → `events.jsonl` → journal;
  lock chỉ đảm bảo không ghi xen kẽ, KHÔNG phải một commit atomic. Crash giữa chừng có thể khiến
  `state.json` đi trước journal — đây là chiều an toàn: `state.json` + `events.jsonl` là nguồn sự
  thật, journal chỉ **đi sau** và không bao giờ tuyên bố điều chưa xảy ra. Mỗi file journal được ghi
  lại atomically (temp+rename) nên retry cùng `operationId` bù mục thiếu mà không nhân đôi. Marker
  `<!-- op:... -->` lo idempotency (dedup theo từng file). `journal show` chỉ render, không `--json`.
- **Phục hồi không dựa vào trí nhớ hội thoại.** Sau khi đổi phiên hoặc nén ngữ cảnh, trạng
  thái được khôi phục từ `state.json` + `summary.md` của task (+ `progress.json` cho song
  song), và `journal.md` cho lịch sử quyết định. Các commit mà tiến độ tham chiếu vẫn nằm trong
  git kể cả khi hội thoại không còn nhớ.
- **Lời từ chối phải chỉ đường.** Khi engine từ chối (`transition` sai bước, thiếu approval,
  `resume` một task không dừng, `lease heartbeat` khi lease đã nhả), thông báo giữ nguyên phần
  đầu cũ và nối thêm lệnh sửa cụ thể: các bước được phép, lệnh `approval … --gate …`, next command
  của task, hoặc lệnh `lease … acquire`. `evidence ship-commit` nhận SHA viết tắt và luôn ghi SHA
  đầy đủ. Các refusal có hướng sửa cho caller (`fail(..., reason=)` + registry `USAGE_REASONS`
  trong `axon_state/core.py`, quyết định duy nhất ở `is_usage_refusal`) không tạo task improve;
  gồm cả refusal cổng `ship` (`ship.gate`/`ship.state`: thiếu evidence/readiness, chưa
  `ship create-mr`, merge chưa push), glab/gh hết lượt timeout (`provider.timeout`) và
  input `checkpoint` sai dạng; lỗi engine thật vẫn được bắt.
  `resume` trên task chưa dừng/đã kết thúc từ chối với `reason=transition.status`; `--context`
  sai dạng từ chối với `usage.argument` và nhắc rằng cờ này nhận id focus của phiên (in trong
  `<AXON-SESSION-CONTEXT>`), ghi chú tự do dùng `note TASK-NNN "<text>"`; cả hai không tạo task
  improve.

## 7. Di trú từ trạng thái một-pipeline

Bản beta hiện tại dùng mô hình đa-task schema v2 (`state.json` với `tasks[]`). Các bản legacy
từng dùng một pipeline đơn (`STATE.md` với một trường `step`). Khi phát hiện dữ liệu legacy,
engine thực hiện:

1. Đọc `STATE.md` cũ (nếu có).
2. Tạo `state.json` với `schemaVersion: 2`.
3. Chuyển pipeline đang chạy thành **một task** `TASK-001`, ánh xạ `step` cũ sang `status`/
   `step` mới; chuyển `current_spec`/`current_plan` vào `tasks/TASK-001/`.
4. Đổi tên bản legacy thành `STATE.v1.md` và giữ lại chỉ-đọc làm bằng chứng/phục hồi; không tự
   xóa sau di trú.


## 8. Phụ lục: năng lực nội bộ (skill & agent)

> Bạn **không gọi trực tiếp** các skill/agent dưới đây — chúng là năng lực nội bộ mà **AXON tự
> điều phối** khi một command chạy. Lệnh người dùng nằm ở [05-commands.md](05-commands.md); chọn
> luồng nào ở [03-workflows.md](03-workflows.md). Phần này chỉ giải thích AXON dùng năng lực gì,
> theo nhóm — không phải danh sách để học thuộc.

**Theo năng lực (AXON tự kích hoạt trong command tương ứng):**

| Năng lực | AXON dùng khi | Skill nội bộ |
| :-- | :-- | :-- |
| Làm rõ prompt/yêu cầu | `/clarify` | command contract `clarify` |
| Làm rõ & thiết kế | `/discuss`, `/explore` | `brainstorming` |
| Lập kế hoạch | `/plan` | `writing-plans`, `orchestrated-authoring` |
| Thực thi (TDD, isolation) | `/execute`, `/do` | `executing-tasks`, `subagent-driven-development`, `test-driven-development`, `using-git-worktrees` |
| **Rà soát mã** | sau implementation / trước merge trong `/execute`, `/review` | `requesting-code-review` → điều phối agent `code-reviewer`; `receiving-code-review` để xử lý phản hồi |
| Kiểm chứng | `/verify`, trước `/ship` | `verification-before-completion` |
| Gỡ lỗi | `/debug` | `systematic-debugging` |
| **Tra cứu ngoài repo** | bất kỳ lệnh nào cần một dữ kiện web | `researching-the-web` → tầng thi hành R3 là `agent-browser` |
| Hoàn tất nhánh | `/ship` | `finishing-a-development-branch` |
| Lõi gọn cho lệnh nhẹ | `/tasks`, `/report`, `/rule`, `/cloud`, `/stop` | `lean-core` — năm lệnh này chỉ nạp skill này (mỗi lệnh ≤ 20 KiB), không nạp `task-state` hay `interaction-contract` đầy đủ |

> **`requesting-code-review` không phải command.** Nó là bước AXON **tự gọi** một reviewer sau khi
> code xong (trong `/execute`) hoặc trước khi merge (trong `/review`/`/ship`); kết quả là một bản rà
> soát (điểm mạnh, vấn đề theo mức, phán quyết) đính vào task. Người dùng muốn rà soát độc lập nhiều
> góc nhìn thì dùng **command** `/review --independent` — đó mới là cửa người dùng.

**Tác nhân (agent)** — việc chuyên biệt AXON điều phối (người dùng không gọi trực tiếp):

| Tác nhân | Vai trò | Kết quả |
| :-- | :-- | :-- |
| `code-reviewer` | Rà soát mã chỉ-đọc | Điểm mạnh · vấn đề theo mức · khuyến nghị · phán quyết |
| `agent-researcher` | Nghiên cứu trước khi lập kế hoạch | Tài liệu nghiên cứu, mọi nhận định gắn nguồn |
| `codebase-mapper` | Lập bản đồ một mảng mã nguồn | Tài liệu tham chiếu trong `.planning/codebase/` |

Hai tầng rà soát trong `subagent-driven-development`: **tầng 1 — tuân thủ spec** rồi (nếu đạt)
**tầng 2 — chất lượng mã**. Chi tiết song song: [07-parallel-and-team.md](07-parallel-and-team.md).

### Skill lõi và phần nạp theo nhu cầu (TASK-247)

`task-state` và `interaction-contract` được mọi command nạp lại, nên chúng là chỗ tốn token nhất.
Hai file này chỉ giữ phần **mọi command đều cần**; phần theo bước nằm ở
`skills/<skill>/references/<chủ-đề>.md` và chỉ nạp khi command nêu tên đường dẫn đó.

- Tại vị trí cũ của mỗi phần đã tách, file lõi giữ một dòng
  `<!-- axon-ref: references/<chủ-đề>.md -->` và một câu con trỏ. Câu con trỏ không lặp lại tiêu
  đề; test ghép file tham chiếu vào đúng dòng marker nên nội dung ghép lại trùng từng byte với bản
  trước khi tách.
- Ngân sách: `task-state/SKILL.md` ≤ 26 000 byte, `interaction-contract/SKILL.md` ≤ 30 000 byte.
  `tests/test_prose_budget.py` đỏ khi file lõi phình quá ngân sách.
- Đo bằng `python3 plugins/axon/scripts/prose_budget.py --json`: `taskLoad` là tổng prose các
  command discuss→ship nạp. Mốc đo lúc tách: 925 553 byte trước, 573 396 byte sau.
- Host khác nhận thư mục `references/` vì bundle chép nguyên thư mục skill.

### Đánh giá task/model ngoại tuyến (TASK-348)

`plugins/axon/scripts/model_bench.py` tách khỏi replay engine `axon_bench.py`: bốn fixture
versioned (mechanical, integration, debugging, risky-change), rubric chung và JSON interchange
cho các lượt host/model được cấu hình rõ ràng. Mặc định chỉ đọc dữ liệu, không gọi API trả phí
hoặc sửa lifecycle state. Công cụ dành cho source checkout; release không đóng gói tests,
nên bundle cần `--fixtures PATH` tới bộ fixture trong checkout.

Checker so JSON/AST trong phạm vi artifact, không thực thi mã nhập. Reference conformance
không chứng minh code/test/review; quality tự báo và claim kiểm chứng độc lập giữ provenance
riêng. Hướng dẫn collection/schema: [benchmark model](../../plugins/axon/tests/bench/model/README.md).
Simulated, engine replay và live tách cohort; một mẫu hoặc adapter conformance không đủ suy ra
parity. Evaluator không bổ sung ship gate hay tự chuyển model.

### Sổ tra cứu web — hai chỗ ghi, một index

Verb `research log|list|recall` (xem [12-rules-engine.md](12-rules-engine.md)) ghi vào **hai**
nơi, và sự bất đối xứng đó là cố ý:

| Nơi | Khi nào | Vì sao |
| :-- | :-- | :-- |
| `$AXON_KIT_HOME` \| `~/.axon` → `research/history.jsonl` | **luôn luôn** | Nằm **ngoài mọi repo**, không commit — nên nhận được cả lượt tra thực hiện từ repo tài liệu không có `.planning`. Dùng đúng base mà `profile.json`/`config.json` đang dùng, nên tính di động (`AXON_KIT_HOME`) là thừa hưởng, không phải viết lại |
| `.planning/research/SEARCH-LOG.jsonl` + upsert `RESEARCH-INDEX.json` | khi workspace là project đã init | Hai file này **được commit và push**, nên chỉ nhận entry của việc thật, không nhận mọi lượt gõ thử |

Không dựng index thứ hai: entry có `--topic` **và** `--valid-until` được gộp thẳng vào chính
`RESEARCH-INDEX.json` mà `/axon:plan` đang giữ. Index vì thế có **hai người ghi**; `tasks[]`
được hợp nhất chứ không thay thế, nên một topic phiên khác đã tra hiện ra ở đây là **hit còn
hạn** thay vì bị tra lại.

Không resolve được control root thì chỉ ghi sổ máy, và **đó không phải lỗi** — `/axon:explore`,
`/axon:work`, `/axon:quick` chạy ở repo khác đều đi đường này.

**Đường đọc gộp cả hai sổ**, join theo `id`. Sổ máy **không** phải superset: `SEARCH-LOG.jsonl`
đi theo Git, nên lượt tra của đồng đội — hay của chính bạn trên máy khác — chỉ nằm ở đó. Đọc mỗi
sổ máy thì `recall` báo miss cho một topic dự án đã trả lời rồi, và như vậy thì việc commit file
kia thành vô nghĩa.

**Một lượt tra không được dời hạn tài liệu research của người khác.** Row nào có tài liệu thật
đứng sau (`source: plan`) thì `research log` chỉ ghi thêm `lastLookupAt`, giữ nguyên
`researchedAt`/`validUntil`/`confidence` — ba trường đó tả **tài liệu**, mà lượt tra giá thì
không hề làm lại nghiên cứu sinh ra nó.

Vì `SEARCH-LOG.jsonl` được commit + push, đường **đọc** coi nó là **input không tin cậy**: một
dòng JSONL hỏng chỉ mất đúng dòng đó, không hạ cả lượt chạy — cùng tiền lệ với
`read_raw_global_config` và sổ `docs-debt`.

Riêng tư: sổ ghi query, URL, finding tóm tắt, bậc tin cậy, công cụ, ngày. **Không** nội dung
trang, **không** cookie, không gì sau đăng nhập — bộ trường được chốt bằng allow-list ở tầng
ghi, không phải bằng lời dặn người gọi.

### Test runner và guard đóng băng cây

`plugins/axon/scripts/run_tests.py` là entry point kiểm chứng của repo này: bốn tier
(`fast` · `slow` · `all` · `affected --changed …`), không phụ thuộc thư viện ngoài, và **cố ý không
import gói `axon_state`** — runner phải chạy được cả khi engine hỏng, vì đó chính là lúc cần test
nhất. Vì vậy hai lệnh Git chỉ-đọc mà nó dùng đi qua `subprocess` đứng riêng, không qua adapter Git
hermetic ở mục 9. `affected --changed` đối chiếu path với cây đang chạy và cảnh báo, nêu tên cây, khi có path không
ở đây (có thể chạy nhầm checkout). Chỉ cảnh báo, không từ chối, vì file đã xoá là đầu vào hợp lệ.

Runner cô lập hai thư mục cấp người dùng trước khi chạy bất kỳ test nào: `AXON_KIT_HOME` (để
`record_install` không ghi `~/.axon/config.json` thật) và `CURSOR_HOOKS_HOME` (để
`install_cursor.install_global` không ghi `~/.cursor/hooks.json` thật). Thiếu lớp thứ hai, một
lượt chạy test từng trỏ hook Cursor của máy sang một thư mục tạm đã bị xoá. Test nào tự đặt hai
biến này thì phải **trả lại giá trị cũ**, không `del`: xoá biến là gỡ luôn lớp cô lập của runner
cho các test chạy sau trong cùng worker.

**Thêm file test mới thì phải đăng ký hai chỗ** trong chính file đó: một tier (`FAST_FILES` hoặc
`SLOW_FILES`) và một entry `IMPACT_MAP` để `affected` chọn được nó. Bỏ sót tier thì file rơi vào
`UNCATEGORIZED_FILES` — `all` có nhặt, nhưng `fast` và `slow`, hai lệnh dùng làm bằng chứng lúc
ship, thì không: đó là một vùng mà một lượt verify xanh vẫn chưa hề chạy tới.
Với `--jobs N`, runner poll các worker theo thứ tự xong và in dòng `progress: …` ra **stderr** mỗi
`PROGRESS_INTERVAL_SECONDS` (mặc định 30 s) và khi một worker xong sau mốc đầu: số worker xong, số
test đã báo, thời gian, worker chạy lâu nhất; stdout, verdict và `--timing-json` không đổi, lượt chạy
ngắn không in gì thêm.
Test contract `test_contract_brainstorming_scripts.py` (tier `fast`) giữ mọi đường dẫn script visual
companion trong `skills/brainstorming/*.md` ở dạng `skills/brainstorming/scripts/…` tính từ plugin root.

Với command dùng chung, registry platform phải khai cả tên command lẫn wrapper skill của host;
contract test kiểm tra command, menu router và visibility cùng tồn tại.

Bao quanh mỗi lượt chạy là một **guard đóng băng cây**: dấu vân tay (HEAD của repo + porcelain của
vùng đọc) được lấy lúc launch và lúc exit. Lệch nhau nghĩa là cây đã đổi giữa chừng, và kết quả
**vô nghĩa chứ không phải yếu hơn**: test đọc file lúc chạy, module import một lần lúc khởi động,
nên không assertion nào quy được về một revision. Runner in `VERIFICATION VOID` và trả exit khác 0
dù mọi test pass.

Vùng đọc mặc định là **cả repo**, không phải một danh sách thư mục: contract test mở `docs/**` và
`README.md` ở gốc, manifest test mở `scripts/build-release.sh`. Liệt kê tay vài thư mục là cách chắc
chắn bỏ sót, và một guard mù đúng chỗ nó phải canh thì tệ hơn không có guard.

Loại trừ duy nhất là `.planning`: máy dev thường chạy nhiều phiên AXON song song, và ghi
control-plane vào `.planning/state.json` hay `.planning/tasks/**` trong lúc suite chạy là chuyện
thường, vô hại với suite — guard hay báo nhầm thì người ta tắt đi. Ngoại lệ của ngoại lệ là
`.planning/effects`: effect project-local nằm trong `.planning` nhưng **được contract test đọc từ
đĩa**, nên phải hỏi bằng một lệnh `git status` riêng (pathspec loại trừ của git thắng pathspec bao
gồm, nên không gộp chung được). Luật vận hành và cờ `--require-clean` nằm ở
[03-workflows.md](03-workflows.md#7-verify).
Header tuỳ chọn `# axon-touches:` của một effect được parse ngay trong lần đọc snapshot (cùng lần
tính sha256); không có file sidecar nào.

## 9. Git hermetic của Planning

Các lệnh Git do engine chạy bên trong repository `.planning` vô hiệu hóa commit signing và Git
hooks, đồng thời chuẩn hóa file protocol/bare-repository handling. Mục tiêu là để planning commit
không phụ thuộc cấu hình Git toàn cục của từng máy và không bị treo vì prompt ký commit.

Cơ chế này **chỉ áp dụng cho `.planning`**. AXON không tắt signing hoặc hooks khi developer commit
mã nguồn trong repository chính.
