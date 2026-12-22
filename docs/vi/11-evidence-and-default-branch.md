# Evidence, nhánh mặc định và hồ sơ AXON

> Thuật ngữ kỹ thuật dùng xuyên suốt: **evidence** = bằng chứng review/verify; **default branch** =
> nhánh mặc định; **profile** = hồ sơ người dùng toàn cục.

> Bản cập nhật quy trình "liền mạch, ít xác nhận, dễ kiểm soát". Tài liệu này mô tả các cơ chế mới
> bổ sung vào vòng đời task: chuyển `review → ship` dựa trên **bằng chứng (evidence)** thay vì cổng
> phê duyệt thừa, **default branch** chuẩn hoá, **dirty-tree guard** dùng chung, và **profile** toàn cục.

## 1. Chuyển `review → ship` dựa trên evidence (bỏ `beforeShip`)

Trước đây `review → ship` cần một cổng phê duyệt `beforeShip` riêng. Cổng này đã **bị bỏ**. Thay vào
đó, engine chỉ cho vào `ship` khi **cả `review` và `verify` đều PASS trên cùng một commit**.

Bất biến chính xác để được vào ship:

```text
review.status == verify.status == PASS
review.headSha == verify.headSha == HEAD của task branch hiện tại
review.baseSha == verify.baseSha == HEAD của default branch hiện tại
```

- `verify`/`execute` ghi `evidence.verify`; `review` PASS ghi `evidence.review`:
  - `<literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN record --kind verify --status PASS --checks test,lint,build`
  - `<literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN record --kind review --status PASS`
- `/ship` đọc trạng thái trước, **không chạy lại toàn bộ test** khi evidence còn tươi. Nguồn đọc là
  khối `evidence` của `preflight … --include evidence` (mỗi kind `{status, fresh, reason, headSha,
  baseSha, bindingHash}`). Muốn xem cả `userReadiness` thì gọi lệnh đọc riêng (verb `evidence`
  không có cờ `--json`; output vốn đã là JSON `{"fresh":true|false,"stale":[...]}`):
  - `<literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN status`
- **bindingHash (TASK-194).** Record evidence mới mang `bindingHash`. `evidence_freshness` tính lại
  hash từ task hiện tại (fileScope, scope note, links, dependsOn, contract version); lệch thì kind đó
  stale với lý do `binding stale`. Record cũ không có hash giữ ngữ nghĩa legacy.
- **Restamp giữ binding (TASK-199).** Mọi đường restamp evidence PASS sang head/base/scope mới —
  `ship reconcile-head`, `mode switch` hai chiều, `ship materialize-inline` — đều giữ check binding
  còn hiệu lực. Binding còn khớp trước restamp → tính lại `bindingHash` theo workspace mới. Binding
  đã lệch từ trước (vd. đổi `fileScope` rồi mới switch/reconcile) → vẫn restamp head/base/scope
  nhưng giữ nguyên hash cũ, evidence tiếp tục `binding stale` (không "tẩy" evidence cũ). Record
  legacy không có hash thì restamp xong vẫn không có hash.
- Nếu code đổi sau review/verify → evidence **stale** → engine chặn transition và trả payload có cấu
  trúc `{"error":"stale_evidence","stale":["review"|"verify"|"base"]}`. Command đọc payload để route:
  `verify` stale → chạy `/verify`; `review` stale → chạy lại review; `base` stale → default branch đã
  tiến lên, dựng integration candidate rồi chạy lại review+verify.

**Quan trọng:** `--force` **không** vượt qua được evidence stale. Đây là chốt chặn cuối nằm trong
engine (`enforce_transition_guards`), nên mọi caller (kể cả gọi CLI trực tiếp) đều bị chặn.

### Version-bump qua nhiều lần `/ship`

Khi `/ship` tự tạo commit (bump phiên bản / metadata), ghi lại để lần `/ship` sau vẫn thấy branch
tươi:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . evidence TASK-NNN ship-commit --pre <literal-pre-bump-sha> --generated <literal-bump-sha>
```

Freshness chỉ chấp nhận **đúng** các commit AXON đã ghi (theo ancestry liên tục) và commit chỉ đụng
`.planning/`. Bất kỳ commit code lạ nào (kể cả user tự sửa version file) → stale.

## 2. Default branch chuẩn hoá

Nguồn canonical: `.planning/config.json` → **`project.defaultBranch`**.

Đọc giá trị canonical (rỗng nếu chưa xác nhận):

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch get
```

Tạo candidate để đề xuất:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch candidate
```

Sau khi người dùng xác nhận, lưu nhánh literal:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . default-branch set --branch <literal-default-branch>
```

- Khi `project.defaultBranch` **chưa có** → luôn hiển thị candidate và **hỏi xác nhận một lần**, rồi
  mới persist. Không tự migrate âm thầm. Nếu user từ chối → không persist, không tạo branch/worktree,
  không đổi Git ref, dừng workflow cần branch với hướng dẫn rõ.
- `ship.defaultBranch` và `state.json` `baseBranch` cũ chỉ còn là **candidate migration**.
- **Task branch luôn tạo từ default branch đã sync**, không phải HEAD hiện tại của session: fetch →
  fast-forward local default an toàn → `git worktree add … -b <branch> <default>`.
- **Sau handoff L1/L2/L3:** event `ship.after:complete` trả main checkout sạch về default đã cấu
  hình; có remote thì fetch + fast-forward, local-only thì chỉ checkout nhánh default đang tồn tại.
  Open MR vẫn chưa merge và task chưa terminal; feature branch/worktree được giữ nguyên.
  `completion.integrated` tách biệt với `completion.localDefaultSync`. Nếu dirty, nhánh default
  bị chiếm bởi worktree khác, ahead/diverged hoặc checkout không khả dụng → **dừng** có hướng dẫn,
  không tự stash/discard.

## 2b. Từ vựng execution scope (đọc trước khi đụng ship/execute/review/verify)

- **`executionMode`** (hình dạng run: `inline`/`sequential`/`parallel`) là lớp hiển thị cho user.
  **`workspace.executionScope`** (`default-branch`, `worktree`, hoặc `primary`) mới là nguồn sự thật
  engine dùng để quyết định guard, lease, và cách `ship materialize-inline` xử lý diff.
- Cờ `--inline`/`--parallel`/multi-select chỉ **set hoặc validate** `executionScope` đã lưu trên
  task, không phải một cấu hình song song riêng.
- Multi-task luôn `worktree`; inline luôn single-task và chỉ chặn một lease `default-branch` khác
  đang sống (không chặn một run `worktree` song song). Xem chi tiết + ví dụ scheduler ở
  [07 §6b](07-parallel-and-team.md#6b-từ-vựng-execution-scope--đừng-nhầm-executionmode-với-executionscope).
- `review`/`verify`/`ship` đọc `executionScope` đã persist trên task để biết nguồn diff (worktree
  branch hay uncommitted default-branch diff) — chúng không suy luận lại từ `executionMode`.

## 3. Dirty-tree guard dùng chung

Trước mọi thao tác sửa code / tạo worktree, kiểm tra repo **code** (không phải `.planning`):

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . worktree status --json
```

Áp dụng đồng nhất cho `/execute`, `/do`, `/debug`, `/quick`, `/orchestrate` và review-fix:

- **File overlap** với `fileScope` của task **mà chưa attach** vào task → **luôn dừng** (guardrail
  chống hai luồng sửa cùng file, không phải giới hạn git). File đã attach (`update --attach`) là việc
  của chính task, không chặn.
- **Task có worktree riêng**, dirty không overlap → cảnh báo, tiếp tục (worktree độc lập).
- **File bẩn chưa attach, không overlap** (`/execute`, `/do`, `/debug`; `/orchestrate` không hỏi):
  AI đánh giá từng file trước khi lấy lease — mọi file đều liên quan tới task thì tự attach hết và
  báo lại; chỉ cần một file không liên quan hoặc không chắc thì không attach gì và hỏi người dùng
  một lần giữa chạy inline, sang worktree, hoặc dừng.
- **Chạy inline không có task** (`/quick`), tree dirty → **dừng**, yêu cầu user tự stash/commit. Không bao giờ
  tự stash / discard / hấp thụ thay đổi của user.

## 4. Profile toàn cục

`~/.axon/profile.json` (ngoài source plugin nên không mất khi update). Chỉ chứa dữ liệu **không
nhạy cảm**: tên, cách xưng hô, ngôn ngữ. **Không** lưu token/credential/email nhạy cảm.

Đọc toàn bộ profile:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . profile get
```

Đọc tên:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . profile get --field name
```

Ghi profile đã xác nhận:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . profile set --name <literal-name> --language <literal-language>
```

Cơ chế load theo nền tảng:

- **Claude Code:** session-start hook đọc profile một lần và inject vào ngữ cảnh.
- **Codex / Cursor / Antigravity / Gemini CLI / Copilot:** đọc thẳng file mỗi
  command khi host không có session hook (file nhỏ, rẻ; không cache theo process).

Chỉ `/axon` (hoặc `project init`) hỏi tên một lần rồi lưu; **không** command nào khác chặn workflow
vì thiếu profile (fallback `git config user.name` → xưng hô trung tính).

## 5. Confirmation policy & Orchestrate intake

- **Tự chạy:** read-only, bookkeeping, transition sau khi evidence đã fresh PASS.
- **Luôn xác nhận:** push / merge / PR / discard / dirty-tree override / scope expansion.
- **Orchestrate** gom workflow decisions (default branch, dirty-tree, test strategy, scope) thành
  **một lượt intake đầu**; permission công cụ dự đoán được nêu trước; permission/scope phát sinh
  ngoài dự đoán vẫn hỏi tại thời điểm xảy ra.
- **Platform approval tách khỏi AXON confirm:** lệnh routine dùng literal stable
  path và prefix hẹp; không trust bare Git/Python/`gh`/`glab`. Codex/Copilot ưu
  tiên `~/.axon/<host>/axon` khi installer đã tạo.

## 6. Auto-commit `.planning` (cơ chế & kiểm chứng)

Auto-commit **không** còn là lời nhắc mềm cho agent — nó là **finalizer trong engine**. Finalizer
bao phủ mutation task (`create`, `transition`, `approval`, `evidence`, `update`,
`pause/block/resume/cancel/fail`, `ship`, `progress`, `note`, `select`, `archive`, `review`) và
writer cấp project (`init`, `configure`, `doctor --fix`, `default-branch set`, `journal add`).

- **Commit khi nào:** ngay sau khi mutation được lưu, engine `git add -A` trong `.planning` và tạo
  **một** commit (`[TASK-NNN] <command>(<step>): <title>`), no-op nếu không có gì đổi. Agent không
  thể "quên" commit.
- **Sync thất bại → kết quả partial-failure:** mutation vẫn được lưu, nhưng CLI trả exit code `4`
  cùng một payload `planning_sync_failed` có
  `mutationApplied=true, planningCommitted=false`. Lỗi stage/commit hoặc `.planning` còn dirty sau
  commit đều đi theo nhánh này; command không được tuyên bố hoàn tất.
- **Kiểm tra `.planning` sạch:**
  `<literal-axon-root>/scripts/axon-state.cmd --repo . planning-git status` (hoặc `git -C .planning status
  --porcelain`). Sạch = đã commit.
- **Khôi phục khi còn pending:** chạy
  `<literal-axon-root>/scripts/axon-state.cmd --repo . sync --command <literal-command> --manual`
  để commit thủ công
  (commit bất kể flag), hoặc bật lại auto-commit.
- **AutoCommit off:** finalizer là no-op có chủ đích; hand-off đưa **lựa chọn trực tiếp** (không phải
  một dòng nhắc): `1. Bật auto-commit lại ngay (gợi ý)` · `2. Commit lần này (sync --manual)` ·
  `3. Để nguyên` — nằm trong cùng một hand-off. Chọn bật lại sẽ commit ngay policy cùng toàn bộ
  planning changes đang tồn đọng và trả commit SHA.

## 7. Migration

- Workspace cũ có `beforeShip` trong `policy.requiredGates` → engine tự bỏ khi load (không gây gate
  chết); không cần sửa tay.
- `ship.defaultBranch` / `baseBranch` cũ → chỉ là candidate; chạy `/ship` hoặc tạo task lần đầu sẽ
  hỏi xác nhận để ghi `project.defaultBranch`.
