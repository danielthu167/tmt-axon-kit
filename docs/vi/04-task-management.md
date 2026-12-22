# 04 · Quản lý task

> **Phiên bản:** `1.185.14-beta`

Đây là phần cốt lõi để hiểu enum trạng thái, ma trận chuyển trạng thái, lược đồ dữ liệu và
các bất biến (invariants).

---

## 1. Khái niệm

Một **task** là một đơn vị công việc độc lập. Mỗi task có hồ sơ riêng, trạng thái riêng, một
nhánh + worktree riêng. Một dự án chứa nhiều task cùng lúc.

**Định danh task (`id`).** ID mới dùng số nguyên tăng dần, không đệm 0: `TASK-1`, `TASK-2`, ...
`TASK-10`. Các ID cũ có đệm 0 (`TASK-001`, `TASK-000001`) **vẫn hợp lệ và không bị đổi tên**.
Khi cấp ID tiếp theo, hệ thống so sánh phần số nên sau `TASK-000009` là `TASK-10`, không tạo ID
trùng. Mỗi command nhận `id` cũng nhận **alias `externalRef`** (Jira/custom, vd `IOT-123`) — alias
là một trường độc lập, không bao giờ có dạng `TASK-\d+`, duy nhất trong một repo;
`update --external-ref ""` xoá alias.

**Người chịu trách nhiệm vs người thực hiện.** Phân biệt ba khái niệm:

- **`owner`** — người chịu trách nhiệm chính cho task. Là **snapshot** trong task (`.planning`, được
  commit/chia sẻ). Mặc định lấy từ tài khoản GitLab/GitHub đang xác thực lúc tạo task; có thể
  override bằng `--owner` hoặc đổi qua `task update --owner <nickname>`. Override owner không đổi
  account đã lưu trong tên branch. Owner KHÔNG tự đổi khi người khác thao tác task.
- **`actor`** — người **thực hiện một mutation cụ thể**, ghi trong từng event (`events.jsonl`) lấy từ
  profile của người đang thao tác. Dùng để audit "ai đã làm gì"; không thay đổi `owner`.
- **`assignee`** — có thể là **AI/session executor** hỗ trợ; KHÔNG thay cho human owner.

Hiển thị (ví dụ):

```text
TASK-123 · IOT-456 · Export invoice PDF
Owner: minh.nguyen
Last actor: lan.tran
Status: review · Progress: 5/5
```

> **Privacy.** Profile chỉ lưu **nickname/account công ty đã xác nhận** (cùng `name`/`addressing`/
> `language`) ở global `~/.axon/profile.json` (ngoài workspace, không commit). KHÔNG bao giờ tự
> thu thập email, token hay credential. Chỉ `owner`/`actor` (nickname) được đưa vào `.planning` dùng
> chung. *Tổng hợp workload/đóng góp theo owner/actor là nền tảng dữ liệu cho báo cáo tương lai —
> hiện chưa triển khai dashboard tổng hợp; report hiện lọc theo `owner`.*

## 2. Bố cục kho trạng thái

```text
.planning/
├── state.json                  # control plane: index dự án (nhỏ)
├── tasks/                       # control plane: hồ sơ từng task
│   ├── TASK-001/
│   │   ├── task.md             # mục tiêu & phạm vi
│   │   ├── spec.md             # thiết kế đã duyệt (có thể vắng với preset fast-track/debug)
│   │   ├── plan.md             # kế hoạch (có thể vắng với preset fast-track/debug)
│   │   ├── progress.json       # tiến độ máy-đọc
│   │   ├── summary.md          # tóm tắt bàn giao ngữ cảnh
│   │   ├── events.jsonl        # nhật ký máy chỉ-thêm (audit)
│   │   └── journal.md          # nhật ký người-đọc (quyết định, lifecycle) — optional cho task cũ
│   └── TASK-002/ …
├── archive/                     # control plane: task đã hoàn tất lâu (mục 10)
├── codebase/                    # control plane: tài liệu /axon:project map
├── journal/                     # nhật ký người-đọc cấp project: YYYY-MM.md
├── research/
│   └── explorations/            # project note độc lập từ /axon:explore
├── project/
│   ├── context.md               # sản phẩm, người dùng, mục tiêu, ràng buộc
│   ├── architecture.md          # component, data flow, integration boundary
│   ├── standards.md             # coding, test, review, delivery
│   └── policy.json              # guardrail thực thi cho team
└── runtime/                     # KHÔNG commit: lock, lease, run limit, worker report
```

Phân tách bốn mặt phẳng (chi tiết topology + Git: [06-architecture.md](06-architecture.md#4-topology-trạng-thái--git)):

| Mặt phẳng | Gồm | Git |
| :-- | :-- | :-- |
| **Control plane** | `state.json`, `tasks/*`, `archive/*`, `codebase/*`, `research/*`, `project/*` | Commit vào git repo riêng `.planning/` (branch `main`); remote sync lên `origin/main` của repo đó |
| **Source code** | mã nguồn | Nhánh do `git.branchTemplate` quyết định hình dạng (mặc định `{account}/{tool}/{id}-{slug}`, đoạn account có thể vắng), chỉ merge khi `/axon:ship` |
| **Runtime** | `runtime/state.lock`, `runtime/focus.json`, `runtime/leases/*`, `runtime/runs/*`, worker reports | `.gitignore`; lease local hoặc shared-filesystem |

> **Quy tắc:** chỉ **coordinator đang giữ quyền ghi** được cập nhật control plane. Nhánh task
> **không** được chạm `.planning/`; worker gửi kết quả về coordinator qua worker report. Vì
> vậy merge mã nguồn không xung đột với `state.json`.

## 3. `state.json` — index dự án

Focus (`activeTaskId`, `focusContexts`) **không** nằm trong file này: `state.json` được commit và
push, còn focus thuộc về một máy chứ không phải về repo. Nó nằm ở `.planning/runtime/focus.json`
(gitignore). Hình dạng state trong bộ nhớ vẫn mang hai khoá đó, nên mọi mô tả ở dưới về ý nghĩa
focus vẫn đúng — chỉ chỗ bền hoá là khác. Xem [06 §4](06-architecture.md#4-topology-trạng-thái--git).

```json
{
  "schemaVersion": 2,
  "revision": 12,
  "project": {
    "id": "project-slug",
    "name": "Tên dự án",
    "baseBranch": "main",
    "controlBranch": null
  },
  "tasks": [
    {
      "id": "TASK-001",
      "title": "Xuất hóa đơn ra PDF",
      "type": "feature",
      "preset": "full",
      "status": "active",
      "step": "executing",
      "result": null,
      "priority": "high",
      "owner": "minh",
      "assignee": "agent-1",
      "dependsOn": ["TASK-000"],
      "fileScope": ["src/invoice/**"],
      "executionMode": "sequential",
      "approvalMode": "checkpoints",
      "checkpoints": {
        "design": true,
        "spec": true,
        "plan": true,
        "beforeExecute": true,
        "afterEachSubtask": false
      },
      "evidence": {
        "review": { "status": "PASS", "headSha": "…", "baseSha": "…" },
        "verify": { "status": "PASS", "headSha": "…", "baseSha": "…" }
      },
      "workspace": { "branch": "tmtelectronic/axon/TASK-001-export-pdf", "worktree": ".worktrees/TASK-001" },
      "createdAt": "2026-06-18T08:00:00Z",
      "updatedAt": "2026-06-18T09:32:00Z"
    }
  ]
}
```

`controlBranch=null` là mode mặc định: `.planning` nằm ngay workspace khởi tạo. Chỉ khi người dùng
chạy `/project init --control-path <path>` thì `controlBranch` là `tmt/control`.

**Bắt buộc:** `tasks[]` chỉ chứa **metadata định tuyến**. Spec/plan/log/kết quả review nằm
trong `tasks/TASK-xxx/`, không nhét vào đây. `blockedBy` **không** lưu (là giá trị tính toán —
mục 8).

### Định danh
- **Task ID:** `TASK-NNN`, số tăng dần, không tái sử dụng. Cấp **dưới project-state lock/CAS**
  (mục [06 §3](06-architecture.md#3-đồng-thời-concurrency)) nên không đụng độ khi nhiều session
  cùng tạo. (Tùy chọn thay bằng ULID nếu cần tạo phân tán.)
- **Nhánh:** hình dạng do `git.branchTemplate` trong `.planning/config.json` quyết định — mặc
  định `{account}/{tool}/{id}-{slug}` (ví dụ `tmtelectronic/axon/TASK-81-use-authenticated-git-account`).
  Đoạn `{account}` bị lược khi namespace của remote trùng với account (không phân biệt được gì nên
  không tốn chỗ trên branch), và bị lược khi rỗng — không suy đoán. Account được lấy một lần từ
  `glab`/`gh` khi tạo task; task cũ giữ nguyên branch đã lưu (template chỉ áp cho task mới tạo, đổi
  template không đổi tên nhánh của task đang chạy). **Worktree:** `.worktrees/TASK-NNN`.

## 4. Năm trường trạng thái (KHÔNG gộp)

| Trường | Ý nghĩa | Giá trị |
| :-- | :-- | :-- |
| `status` | Tình trạng tổng thể | `active` · `blocked` · `paused` · `failed` · `completed` · `cancelled` |
| `step` | Vị trí quy trình (khi `active`) | `draft` · `discuss` · `plan` · `ready` · `executing` · `review` · `ship` · `done` |
| `result` | Kết cục (khi terminal) | `merged` · `discarded` · `cancelled` (chỉ đặt khi `completed`/`cancelled`) |
| `executionMode` | Cách chạy | `inline` · `sequential` · `parallel` |
| `approvalMode` | Mức kiểm soát | `manual` · `checkpoints` · `autonomous` |
| `testStrategy` | Cách test | `ask` (mặc định, hỏi ở `/plan`) · `auto` (TDD + tự chạy test) · `manual` (tự test tay, không auto-chạy test) |

> `type` và `preset` là **hai trường khác nhau**: `type ∈ {feature, bugfix, refactor,
> maintenance, research, work}` (bản chất; `work` = commit của `/axon:work` được
> `ship work adopt` nhận vào task) công việc); `preset ∈ {full, fast-track, debug}` (hình
> dạng quy trình). Không dùng thay cho nhau.

## 5. Enum `step` chuẩn & vòng đời

Một dãy `step` **duy nhất** — không có `execute`, `plan-ready`, hay `review/ship`:

```text
draft → discuss → plan → ready → executing → review → ship → done
```

Luồng mặc định bỏ qua `plan`/`ready`: `draft|discuss → executing` qua `/axon:work`. Task preset
`full` cần `spec.md` đã duyệt (cổng design + spec); `plan.md` chỉ bắt buộc khi task đi qua `ready`.
Task đang ở `plan` mà chưa có `plan.md` được đi thẳng `plan → executing` (`nextCommand` là
`/axon:work`); đã có `plan.md` hoặc đang có lock `plan.review` thì phải qua `ready`, kể cả `--force`.

Ý nghĩa: `draft` (mới tạo) · `discuss` (đang/để trao đổi) · `plan` (đã có spec, để lập kế
hoạch) · `ready` (đã có kế hoạch, sẵn sàng thực thi) · `executing` (đang thực thi) · `review`
(đã thực thi xong, chờ rà soát toàn nhánh) · `ship` (đã rà soát đạt, chờ bàn giao) · `done`.

Trạng thái ngoại lệ (giữ nguyên `step` đã lưu để quay lại): `blocked`, `paused`, `failed`.
`failed` nghĩa là lần chạy gần nhất kết thúc lỗi nhưng task còn có thể tiếp tục sau khi người
dùng xem bằng chứng và chạy `/axon:task resume`. Trạng thái kết thúc: `completed`
(kèm `step=done`) và `cancelled`.

## 6. Ma trận chuyển trạng thái

Đây là **bảng chính thức**; command nào cũng phải tạo đúng một transition trong đây.

| Lệnh | Precondition (`step`) | `step` khi đang chạy | Khi đạt | Khi không đạt |
| :-- | :-- | :-- | :-- | :-- |
| `/axon:discuss` | `draft` \| `discuss` | `discuss` | giữ `discuss` (spec đã duyệt) | giữ `discuss` |
| `/axon:plan` | `plan` | `plan` | → `ready` (plan đã duyệt) | giữ `plan` |
| `/axon:execute` | `ready` \| `executing` | `executing` | → `review` (đã thực thi hết) | → `blocked` hoặc `failed`, giữ `executing` |
| `/axon:review` | `review` | `review` | → `ship` | → `executing` (có issue, làm lại) |
| `/axon:ship` | `ship` | `ship` | xem **bảng /axon:ship** bên dưới | test đỏ → giữ `ship` |

**Bảng kết cục `/axon:ship`:**

| Outcome (CLI) | `status` | `step` | `result` | Cấp độ | Ghi chú |
| :-- | :-- | :-- | :-- | :-- | :-- |
| `merge-local` | `completed` | `done` | `merged` | L2 | Đã merge `--no-ff` vào `defaultBranch` |
| `pr-merged` | `completed` | `done` | `merged` | L3 | MR/PR đã merge (yêu cầu `prRef` có sẵn) |
| `open-pr` | `active` | `ship` | `null` | L3 | **Chưa** merge; chờ MR/PR (lưu `prRef`) |
| `keep` | `active` | `ship` | `null` | L0/L1 | Đã commit/push nhưng chưa tích hợp vào base |
| `discard` | `cancelled` | `ship` | `discarded` | — | Bỏ nhánh |

Cấp độ ship (L0–L3) và hành vi bump version/push/merge do `<repo>/.planning/config.json → ship` của
**từng dự án** quyết định; thiếu cấu hình thì giữ hành vi mặc định cũ (`defaultLevel=L1`, không bump).
Chi tiết: [05 §ship](05-commands.md).

Lệnh quản lý: `/axon:task pause` (`active→paused`, giữ `step`), `/axon:task resume`
(`paused|blocked|failed→active` sau khi điều kiện tiếp tục được xác nhận), `/axon:task cancel`
(`→cancelled`, `result=cancelled`).

## 7. Hồ sơ từng task & lược đồ tối thiểu

`progress.json`:

```json
{
  "taskId": "TASK-001",
  "step": "executing",
  "subtasks": [
    { "id": "schema", "title": "schema", "status": "completed", "commit": "e4f5g6h" },
    { "id": "endpoint", "title": "endpoint", "status": "in_progress" }
  ],
  "updatedAt": "2026-06-18T09:32:00Z"
}
```

`events.jsonl` (chỉ-thêm, một sự kiện mỗi dòng):

```json
{ "ts": "2026-06-18T09:00:00Z", "type": "step_changed", "to": "ready", "status": null, "result": null }
{ "ts": "2026-06-18T09:05:00Z", "operationId": "op-01J...", "type": "approval", "gate": "plan", "by": "minh" }
{ "ts": "2026-06-18T09:32:00Z", "type": "progress_updated", "subtaskId": "schema", "status": "completed", "commit": "e4f5g6h" }
```

`journal.md` (người-đọc; bổ sung cho `events.jsonl`, KHÔNG thay thế) — ghi qua CLI `journal`, KHÔNG
sửa tay. Engine ghi các phase gắn-state (`created/approved/cancelled/started/completed/blocked/
failed`) trong cùng lock với mutation; command ghi `proposed`/`cancelled` lúc preview. Bản project
ở `.planning/journal/YYYY-MM.md` gộp mọi task theo tháng. Thiếu `journal.md` ở task cũ **không** phải
lỗi; `project doctor --fix` backfill. Mỗi mục:

```markdown
## 2026-06-18T09:05:00Z · TASK-001 · /plan · approved
- Gate: plan
- By: minh
<!-- op:op-01J... -->
```

`checkpoints` (trong task record — xem [05 §approval](05-commands.md#chính-sách-phê-duyệt-approval)):

```json
{ "approvalMode": "checkpoints",
  "checkpoints": { "design": true, "spec": true, "plan": true,
                   "beforeExecute": true, "afterEachSubtask": false } }
```

> **Lưu ý:** không còn checkpoint `beforeShip`. Việc chuyển `review → ship` được kiểm soát bằng
> **evidence freshness** (review + verify cùng PASS trên một commit), không phải một cổng phê duyệt.
> Xem [11 — Evidence](11-evidence-and-default-branch.md).

`lease` (lưu ở `runtime/leases/TASK-NNN.json`, **không** commit — [06 §5](06-architecture.md#5-lease-quyền-thực-thi)):

```json
{ "taskId": "TASK-001", "holder": "session-abc", "host": "macbook-minh",
  "backend": "local", "identity": "session", "acquiredAt": "ISO-8601",
  "heartbeatAt": "ISO-8601", "expiresAt": "ISO-8601" }
```

`identity` là `"session"` khi `acquire` được gọi kèm `--context <session>`, ngược lại
`"unverified"` — xem [06 §5](06-architecture.md#5-lease-quyền-thực-thi).

Run tự động có giới hạn được lưu ở `runtime/runs/TASK-NNN.json`: `runId`, `budget`, `until`,
`attempts`, `maxAttempts`, `deadlineAt`, `status`, `stopReason`. CLI từ chối attempt mới sau
deadline hoặc khi đã hết số lần thử.

Lý do chặn/lỗi: trường `blockReason` / `failReason` (chuỗi) trong task record khi `status`
là `blocked` hoặc `failed`. Khi resume thành công, giữ lý do trong event log và xóa trường
đang hoạt động khỏi task record.

## 8. Phụ thuộc (một nguồn sự thật)

- **Chỉ `dependsOn` được lưu** trong task record (danh sách task-id phải xong trước).
- **`blockedBy` là giá trị tính toán** (computed), không lưu. Ba nguồn: dependency nội bộ
  chưa hoàn tất; link `direction=downstream` xuyên repo có peer chưa `completed` (fail-closed
  trừ `peer-repo-missing`, TASK-187); và `blockReason` thủ công. Blocker xuyên repo hiển thị
  dạng gọn `TASK-NNN@tên-repo`; thông báo từ chối transition mới có nhãn đầy đủ.
- Bất biến: mọi phần tử `dependsOn` phải là task-id tồn tại; không được tạo chu trình.

Bảng ngữ nghĩa quan hệ (khoá cố định, `task_state.py: blocked_by`/`cross_repo_blockers`/
`enforce_cross_repo_order`):

| Quan hệ | Phạm vi | Điều kiện chặn | `--force` bỏ qua được? |
| --- | --- | --- | --- |
| `dependsOn` | Cùng repo — thứ tự task nội bộ | Task liệt kê trong `dependsOn` chưa `status=completed` | Có — cùng nhánh `enforce_transition_guards`, `--force` bỏ qua toàn bộ |
| `links[].direction=downstream` | Xuyên repo — người giữ link đi SAU đích (Ngọn chờ Gốc) | Peer (`link.repo`+`link.taskId`) chưa `status=completed`, trừ nhóm mềm `peer-repo-missing` (chỉ cảnh báo, không chặn) | **Không** — `enforce_cross_repo_order` gọi tách rời, sống sót `--force`; không có cờ override, chỉ có đường sửa: gỡ bằng `update TASK-NNN --unlink "<repo>\|<taskId>"` rồi gắn lại bằng `--link-to` |
| `links[].direction=upstream` | Xuyên repo — người giữ link đi TRƯỚC đích (Gốc làm trước) | Không bao giờ chặn holder (chiều ngược lại, đích tự mang `downstream` trỏ lại) | N/A — không tạo blocker nào để bỏ qua |
| `blockReason` (thủ công) | Bất kỳ | Có giá trị chuỗi khác rỗng | Có — cùng nhánh `enforce_transition_guards`; `resume` không cần `--force` vì chính nó xoá `blockReason` (chỉ `dependsOn`/link xuyên repo còn mở mới chặn `resume`) |

**Quy tắc thực thi Gốc trước - Ngọn sau (Root-to-Leaf Execution Order):**
- Trong chuỗi hệ thống phân tầng (vd: `esp/firmware` -> `backend` -> `frontend`), các task ở repo ngọn (`frontend`) mang `direction=downstream` trỏ về repo gốc (`backend`/`esp`).
- **Bắt buộc**: Repo ngọn không được phép execute trước khi repo gốc hoàn thành (`completed`). Nếu cố tình chạy `/axon:execute` ở repo ngọn, engine sẽ chặn cứng với lỗi `crossRepoBlockers`.
- **Cô lập Working Directory (`Cwd`) & `--repo` khi làm task ngoại repo**: Khi điều phối task của repo khác từ session này, tất cả lệnh AXON phải truyền `--repo <peer-root>`, và mọi thao tác terminal/git/test phải đặt `Cwd` trỏ về task worktree của repo đó. Tuyệt đối không chạy lệnh git/build cho peer task ngay trong checkout của anchor repo để tránh ô nhiễm state và git history.

Chỉ `status=completed` mới thoả một blocker xuyên repo; peer vẫn `status=active` dù bản thân
đã đi tới step `review`/`ship` (status và step là hai trục khác nhau) vẫn chặn. Nhóm mềm `peer-repo-missing` (repo peer chưa clone trên máy này) là ngoại lệ DUY NHẤT
được đi tiếp kèm cảnh báo `[axon] ...: cross-repo order was NOT checked for that link` —
mọi lỗi đọc khác trên một entry hợp lệ về hình dạng (state hỏng, task peer không tồn tại,
field bên trong méo — vd taskId sai định dạng) đều chặn cứng. Riêng một entry trong `links[]`
**không phải dict** (vd một chuỗi lẫn vào do state bị chỉnh tay) bị `cross_repo_blockers` bỏ
qua hoàn toàn — không tạo blocker, khác với `affected_repositories` (mục dưới) vốn fail-closed
cho đúng trường hợp này ở cổng ship.

**`affectedRepos` (`task_state.py: affected_repositories`) là một khoá khác, không phải
`blocked_by`.** Nó không quyết định task được transition hay không — nó chỉ được
`enforce_ship_evidence` đọc, tức là chỉ ràng buộc **ship**, chưa ràng buộc việc ghi
evidence review/verify (`evidence record` không gọi hàm này).
Owner luôn có mặt (`reasonCode=owner`). Một peer chỉ được thêm vào khi link mang
`contractDependency=true` (đặt bằng hậu tố `|contract` trên `--link-to`, xem
`commands/task.md`) — `reasonCode=linked-contract` — hoặc khi `fileScope` hiện tại của
peer **cùng repo** với owner chồng lấn danh sách file đã đổi của owner — peer ở repo khác chỉ
vào qua `contractDependency=true` (TASK-426) — `reasonCode=linked-scope-overlap` (nhánh
này chỉ có tác dụng khi task chạy ở `executionScope=worktree` có commit thật; task inline
trên default branch chưa có code commit nào để so diff nên nhánh scope-overlap chưa sống
được ở đó — theo dõi ở TASK-194). `direction` không tự mở rộng tập này. Một entry
`unresolvable` mang `required=true` khi CHÍNH link đó buộc ship phải chặn — luôn đúng cho
mọi lý do "cứng" (`peer-state-corrupt`, `peer-task-missing`, `link-malformed`) và cho một
link `contractDependency=true` dù lý do gì; chỉ nhóm mềm `peer-repo-missing` không mang
`contractDependency` mới được `required=false` (không lây từ một link khác trong cùng task
đang là contract). `enforce_ship_evidence` chặn cứng ship khi có entry `required=true`, khi
một peer đọc được nhưng evidence của nó cũ, hoặc khi peer đã kết thúc vòng đời (terminal) mà
không `result=merged` — không chỉ một trong số đó
— sửa bằng cách phục hồi/khởi tạo lại peer qua setup/doctor; `update --link-to` upsert
back-ref theo `(repo, taskId)`, không xoá được link sai. Link `|contract` hỏng vĩnh viễn (peer mất hẳn/hỏng hẳn,
gõ nhầm) gỡ bằng `update TASK-NNN --unlink "<repo>|<taskId>"` (TASK-197): xoá mọi entry
khớp cả `repo` lẫn `taskId`, fail và không đổi gì nếu một đích không khớp entry nào; peer
đã mất thư mục vẫn gỡ được. Engine gỡ luôn bản mirror bên peer (TASK-272); chỉ khi ghi
lỗi hoặc entry bên peer do người viết tay thì mới in lệnh `--unlink` cần chạy ở repo peer.
`create`/`update --link-to` tự ghi bản mirror ngược (`mirrored: true`, hướng đảo, giữ cờ
`contract` để hiển thị) lên task peer; mirror không bao giờ chặn thứ tự, evidence hay ship.
`doctor` cảnh báo `link-one-sided`, `link-peer-unreadable`, `link-mismatch`. Gộp `--unlink` và `--link-to` cùng đích trong một lệnh để repoint (gỡ chạy
trước, TASK-196). Không có cờ override. Một peer đọc được nhưng đã `status` kết thúc
(terminal) và `result=merged` được
tin theo đúng ship gate của chính nó, không bị dò lại freshness trên workspace hiện tại
(workspace đó có thể đã đổi/xoá sau khi peer ship).

Lệch có chủ đích so với danh sách `reasonCode` trong plan TASK-193: `unresolvable` mang
mã chi tiết của resolver (`peer-repo-missing`/`peer-state-corrupt`/`peer-task-missing`/
`link-malformed`) thay vì một mã gộp `unresolvable-peer`; mã `stale-scope` (peer đọc được
nhưng scope đã trôi so với snapshot lúc link) chưa được phát ra ở đây — `link show` đã tính
`scopeStale` nhưng `affected_repositories` chưa đọc nó (theo dõi ở TASK-194).

## 9. Bất biến (invariants)

Validation phải đảm bảo:

```text
status=completed   ⇒ step=done ∧ result=merged
status=cancelled   ⇒ result ∈ {discarded, cancelled}
status=active      ⇒ result=null
status∈{blocked,paused,failed} ⇒ result=null ∧ giữ nguyên step để resume
step=ready         ⇒ tồn tại plan.md (trừ preset fast-track/debug)
step ≥ plan        ⇒ tồn tại spec.md (trừ preset fast-track/debug)
preset=full        ⇒ có spec đã duyệt trước executing; plan là tùy chọn
dependsOn          ⇒ mọi id tồn tại, không có chu trình
một task           ⇒ tối đa một lease còn hiệu lực tại một thời điểm
transition → executing ⇒ dependency đã hoàn tất + lease còn hiệu lực tại thời điểm transition
```

(`step ≥ plan` theo thứ tự dãy ở mục 5.)

Focus — **cả** `activeTaskId` lẫn `focusContexts` — **cố ý không** có bất biến ở đây. Nó là định
tuyến chứ không phải tính toàn vẹn: focus nằm trên máy này (`runtime/focus.json`) còn `state.json`
thì pull về, nên chỉ cần một peer archive task là con trỏ trỏ vào khoảng không. Nếu coi đó là lỗi
toàn vẹn thì `validate_state` — vốn chạy trong mọi `save_state` — giết mọi lệnh ghi trên máy này,
`pause`/`block`/`update` chết hết với người vừa `git pull`. Con trỏ như vậy bị bỏ qua khi định
tuyến (context rơi về global; global rơi về "không có focus"), `doctor` báo
(`foreign_focus_context`, `terminal_focus_context`, `terminal_active_task`,
`unroutable_focus_context`), `doctor --fix` dọn
và nói ra đã dọn cái gì.

Ngoại lệ có chủ ý: focus trỏ task **terminal** vẫn được định tuyến, để chính lệnh đó báo lỗi ồn ào
thay vì lặng lẽ đẩy phiên sang task của phiên khác. Giới hạn của ngoại lệ này: khi **chính
workspace này** đóng task bằng `cancel`, `archive`, `ship`, hoặc `transition --to done`, engine xoá
mọi tham chiếu focus tới nó — đúng theo spec. Ngoại lệ chỉ áp cho entry engine không xoá: state pull
về từ peer đã đóng task bên họ, bản AXON cũ, sửa tay, hoặc `transition --status cancelled` không đi
qua `--to done` (nhánh này KHÔNG dọn tham chiếu). Ở ca engine đã xoá, phiên đó rơi về
con trỏ global và `list`/`report` in `Active (global fallback)` chứ không in `Focused (this
session)`.

Một project có thể có nhiều task `status=active`; đây là trạng thái vòng đời, không phải task
đang được một UI chọn. `activeTaskId` là focus global/legacy cho CLI đơn giản, còn
`focusContexts` lưu focus riêng theo section/session. Focus chỉ định tuyến command; branch và
worktree cô lập nơi sửa code, còn lease mới là quyền thực thi runtime.

Trên host tự đặt tên phiên, mỗi phiên nhận sẵn một context ID đục ở session-start và truyền lại
bằng `--context <id>`; hai phiên trên cùng một checkout do đó không ghi đè focus của nhau. Host
không cấp session id thì không có ID nào cả, và mọi lệnh rơi về `activeTaskId` global đúng như
trước. Chi tiết ở [10 · Hỗ trợ sáu nền tảng](10-platform-support.md).

Lease không phải thuộc tính vĩnh viễn của `step`. Task có thể giữ
`step=executing` nhưng không còn lease sau khi bị `blocked|paused|failed` hoặc sau cleanup; khi
resume phải acquire lease mới trước khi tiếp tục.

## 10. Quy tắc chọn task (resolver)

1. Có `task-id` tường minh → dùng task đó.
2. Không có ID nhưng command truyền context → dùng focus của context đó.
3. Context **có** focus riêng nhưng không phù hợp → báo `incompatible` kèm status/step thật và
   dừng; không rơi về global, vì con trỏ global là task phiên khác vừa chạm.
4. Context **không có** focus riêng (hoặc không truyền `--context`) → dùng `activeTaskId`
   global/legacy.
5. Không có focus nhưng chỉ **một** task phù hợp → có thể chọn task đó.
6. **Nhiều** task phù hợp → liệt kê và yêu cầu chọn.
7. **Không bao giờ** âm thầm chọn ngẫu nhiên.

Khi người dùng không nhớ task hoặc không có `activeTaskId`, điểm vào chuẩn là `/axon:tasks`.
Lệnh này chạy bộ chọn tương tác trên các task **chưa hoàn thành**:

```text
open = status ∈ {active, blocked, paused, failed}
```

Nó hiển thị danh sách đánh số, đánh dấu task đang chọn, đề xuất task theo thuật toán
`/axon:task next`, rồi hỏi người dùng chọn số/ID. Chọn với context chỉ đổi focus context đó; chọn
không có context giữ hành vi cũ là đặt `activeTaskId`. Bộ chọn **không bao giờ tự gắn** vào task
(kể cả khi chỉ còn một task), nhưng khi người dùng đã chọn thì đó chính là lời đồng ý: đọc
`summary.md` rồi chạy tiếp lệnh bước trong `nextCommand`, không hỏi xác nhận lần hai.

Task fast-track tạo ngoài `/axon:do` có thể nằm ở `ready` mà chưa có gate `scope`. Engine báo
`waitingOn: scope-approval` và trỏ `nextCommand` về `/axon:task show TASK-NNN` (không phải
`/axon:execute`, vì execute sẽ từ chối); `doctor` cảnh báo `ready_without_scope_approval`.

## 11. Vòng đời index & lưu trữ

- Task `completed`/`cancelled` quá hạn giữ trong index active → chuyển sang `archive/` qua
  `/axon:task archive`; index active chỉ giữ task đang hoạt động hoặc gần đây.
- Archive giữ record ở `archive/TASK-NNN.json`; dependency resolver tra cả active index và
  archive. Không xóa hồ sơ task khi archive.
- `/axon:task list` mặc định tương đương `--open`: hiện `active|blocked|paused|failed`, không hiện
  task đã kết thúc. `--all` / `--archived` để xem thêm.
- Cập nhật `state.json` theo CAS trên `revision` + lock ngắn hạn (chi tiết
  [06 §3](06-architecture.md#3-đồng-thời-concurrency)); ghi nguyên tử (ghi tạm → đổi tên);
  `schemaVersion` cho di trú.
