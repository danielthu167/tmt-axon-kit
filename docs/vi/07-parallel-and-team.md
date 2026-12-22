# 07 · Song song & làm việc nhóm

> **Phiên bản:** `1.185.14-beta`

Phân biệt ba mức song song và định nghĩa cách phối hợp khi nhiều người/agent cùng dự án.

---

## 1. Ba mức song song (đừng nhầm lẫn)

| Mức | Mô tả | Cô lập |
| :-- | :-- | :-- |
| **(1) Subtask trong một task** | Một task có nhiều hạng mục độc lập, chung spec/plan | Worktree riêng cho mỗi worker trong cùng task |
| **(2) Nhiều task trong dự án** | Các task độc lập chạy đồng thời | Mỗi task một nhánh + worktree + tiến độ riêng |
| **(3) Nhiều người/phiên** | Nhiều developer/agent cùng repository | Lease theo task; commit để chia sẻ artifact |

## 2. Cô lập git là bắt buộc

Hai tiến trình thực thi trong cùng một working tree dùng chung **một index** và **một HEAD**:
dù sửa tệp khác nhau, chúng vẫn va nhau ở `git add`/`git commit`, ở formatter/codegen sinh
tệp chung, và ở chính HEAD. Vì vậy mọi tiến trình thực thi đồng thời **phải có worktree +
nhánh riêng**. Kiểm tra trùng phạm vi tệp chỉ giúp giảm xung đột khi hợp nhất — không thay thế
việc cô lập git.

Focus theo section/session chỉ quyết định command không truyền ID sẽ chọn task nào. Nó không phải
quyền thực thi và không dùng chung worktree cho hai tiến trình ghi code; lease, nhánh và worktree
riêng vẫn là ranh giới bắt buộc.

## 3. Mỗi task chạy song song cần

- Nhánh riêng lấy từ `workspace.branch`, hình dạng do `git.branchTemplate` quyết định (mặc định
  `{account}/{tool}/{id}-{slug}`, đoạn `{account}` có thể vắng — ví dụ
  `tmtelectronic/axon/TASK-81-use-authenticated-git-account`) và worktree riêng
  (`.worktrees/TASK-NNN`). Task cũ giữ nguyên branch đã lưu.
- Chủ điều phối (coordinator) và/hoặc người phụ trách.
- Khai báo `dependsOn`; `blockedBy` được tính từ dependency chưa hoàn tất và link `downstream`
  xuyên repo.
- Phạm vi tệp dự kiến (để phát hiện xung đột sớm).
- **Lease** (quyền thực thi tạm thời) để không hai phiên cùng chạy một task.
- `progress.json` riêng và vòng rà soát riêng.
- Tích hợp **tuần tự theo thứ tự phụ thuộc**.

> **Không dùng một sổ tiến độ chung cho nhiều task.** Mỗi task ghi `progress.json` của mình;
> chỉ coordinator cập nhật index tổng hợp trong `state.json`.

## 4. Bộ lập lịch (scheduler)

Khi chạy `/axon:execute --ready --parallel N`:

> **Cloud và song song loại trừ nhau.** Khi `execute.cloud` đang `only` (trước đây gọi là `enabled`), mode `cloud` chỉ chạy
> **một task mỗi lần**: chạy nhiều task mà không nói rõ `--inline`/`--parallel N` sẽ dừng với "cloud
> runs one task at a time". Dưới mode `only`, gõ `--inline`/`--parallel N` tường minh sẽ dừng kèm gợi ý
> `/axon:cloud set prefer`; dưới `prefer`/`off`, nó bỏ qua cloud ("cloud skipped on request"). Không có đường nào
> im lặng chạy local thay cloud.

```text
1. Lọc các task có status=active, step=ready
2. Tính blockedBy từ dependsOn và link downstream xuyên repo — bỏ qua task còn chờ
3. Kiểm tra trùng phạm vi tệp giữa các task ứng viên — tách sang đợt sau nếu trùng
4. Acquire lease cho mỗi task được chọn
5. Tạo (hoặc khôi phục) worktree + nhánh cho từng task
6. Dispatch worker (tối đa N đồng thời, mỗi worker một worktree)
7. Rà soát từng task (tầng 1 spec → tầng 2 chất lượng)
8. Giữ từng task branch độc lập ở step=review; KHÔNG merge vào base
9. Release execution lease khi worker đã dừng
10. Coordinator cập nhật state.json + summary bằng write transaction
```

Sau đó `/axon:review TASK-NNN` đưa task đạt sang `ship`; chỉ `/axon:ship` mới được merge/open PR/discard
task branch. Scheduler không được bypass cổng bàn giao.

## 5. Subtask song song trong một task (mức 1)

Khi một task có nhiều hạng mục độc lập (chung spec/plan), điều phối tương tự nhưng trong phạm
vi một task: chia thành các **đợt (wave)** ≤ N, mỗi subtask một worktree. Sau review,
coordinator tích hợp tuần tự **subtask branch vào task branch** và ghi `progress.json`. Việc
này không tích hợp task branch vào base. Đây là cơ chế đã có dạng sơ khai trong bản hiện tại.

## 6. Lease & quyền sở hữu (mức 3)

Lease nằm trong backend runtime, không nhét vào task record đã commit:

```json
{ "taskId": "TASK-001", "holder": "session-abc", "host": "macbook-minh",
  "identity": "session", "acquiredAt": "ISO-8601", "heartbeatAt": "ISO-8601",
  "expiresAt": "ISO-8601" }
```

`identity` là `"session"` khi `acquire` được gọi kèm `--context <session>`, ngược lại
`"unverified"` — xem [06 §5](06-architecture.md#5-lease-quyền-thực-thi).

Quy tắc:

- Nhiều phiên có thể **đọc** trạng thái.
- Một task chỉ có **một chủ thực thi** tại một thời điểm (giữ lease) — bảo đảm cứng cho backend
  `local` (cùng máy); với `shared-filesystem` chỉ chắc chắn khi FS hỗ trợ `flock` phân tán thật.
- Artifact được coordinator commit vào git repo riêng `.planning/` (remote sync lên `origin/main`
  của repo đó), không vào repo workspace; lease là runtime và **không commit**.
- **Không dùng khóa toàn cục** chặn cả dự án — khóa theo **task** hoặc theo **phạm vi tệp**.
- Backend `local` serialize các session cùng máy bằng `flock` (kernel tự nhả khi tiến trình chết).
  Làm việc nhóm đa máy phải cấu hình `shared-filesystem` trỏ tới thư mục chung; lưu ý đây là
  **advisory trừ khi FS bảo đảm `flock` phân tán** — TTL không tự ngăn hai máy cùng acquire.
  Chi tiết + giới hạn: [06 §5](06-architecture.md#5-lease-quyền-thực-thi).

**Owner vs actor khi nhiều người dùng chung planning repo.** Lease (`holder`/`host`) là quyền *thực
thi runtime*, khác với trách nhiệm. Mỗi task giữ `owner` (người chịu trách nhiệm, snapshot nickname)
được commit trong `.planning` nên cả team thấy; mỗi mutation ghi `actor` riêng trong `events.jsonl`.
Khi một thành viên khác tiếp nhận (handoff) và thao tác task, **`actor` đổi theo người thao tác nhưng
`owner` giữ nguyên** cho tới khi đổi rõ ràng bằng `task update --owner <nickname>`. Nhờ vậy
accountability (ai chịu trách nhiệm) và audit (ai đã làm gì) tách bạch và đều đồng bộ qua remote
dùng chung. `assignee` có thể là AI/session executor, không thay cho human owner.

## 6b. Từ vựng execution scope — đừng nhầm `executionMode` với `executionScope`

- **`executionMode`** — "AI nào viết": `inline` / `sequential` / `parallel`. Đây là lớp UX. Nó
  **không** còn quyết định chỗ chạy, và với task đơn thì không còn menu nào hỏi cả.
- **`workspace.executionScope`** — "viết ở đâu", nguồn sự thật của engine, có ba giá trị:
  `default-branch` (inline trên checkout chính), `worktree` (worktree riêng), hoặc `primary`
  (sau `ship materialize-inline`: tip nhánh task trên checkout chính, không worktree). Mọi guard
  (`execution-guard`, `lease`, `ship materialize-inline`) đọc/ghi giá trị này, không đọc
  `executionMode`.
- Hai trục này tách hẳn nhau: `inline` + `worktree` là một cặp hợp lệ. Chỗ quyết định scope cho
  một task là `execution-guard --mode single --task TASK-NNN`, và caller phải truyền lại kết quả
  đó vào `lease acquire --scope ...` một cách tường minh.
- **Multi-task luôn là `worktree`** — không có ngoại lệ; `default-branch` chỉ dành cho đúng một
  task tại một thời điểm.
- **Task đã khởi động thì không hỏi lại:** nếu task đã có `workspace.executionScope` hoặc lease
  của chính nó đang sống, guard trả đúng chỗ đó kèm `resuming: true` và không xét bậc nào khác.
  Muốn đổi chỗ chạy của một task đang dở thì dùng `mode switch`, vì lệnh đó có guard riêng
  (copy diff, `apply --check`, đòi cây sạch) mà đường lease không có.
- **Lease `default-branch` là bất đối xứng:** một lease `default-branch` đang sống chặn một lần
  acquire `default-branch` khác, nhưng **không** chặn việc bắt đầu một run `worktree` — worktree
  branch off SHA đã commit chứ không phải cây bẩn của ai.
- **Lease `worktree` đang sống KHÔNG còn chặn cứng task đơn.** Trước đây nó chặn; nay guard cho
  task mới cũng đi worktree (`placement: "worktree"`), vì lý do gốc — default branch xê dịch dưới
  chân các task worktree đang chạy — được phục vụ tốt hơn bằng cách đó, thay vì bắt người dùng chờ.
  Chi tiết cơ chế lease xem §6 ở trên.

## 7. Hợp nhất & phục hồi

- `/axon:ship` theo thứ tự phụ thuộc; mỗi lần một task, giải quyết xung đột trước khi tiếp.
- Nếu một worker không độc lập như dự kiến (cần thay đổi chưa tích hợp của task khác) → đánh
  dấu `blocked`, hoàn tất đợt hiện tại, rồi xếp lại vào đợt sau.
- `/axon:project doctor --fix` giải phóng lease quá hạn và sửa active task terminal.
  Dọn worktree/branch mồ côi vẫn cần xác nhận vì là thao tác có thể phá hủy dữ liệu.
