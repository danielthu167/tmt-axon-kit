# 05 · Tham chiếu lệnh

> **Phiên bản:** `1.185.14-beta`

## Ranh giới cấu hình cloud

`/axon:cloud` chỉ cấu hình mode, backend, nguồn API key, model, effort và thời gian
chờ. Lệnh giữ đường nạp nhẹ qua `lean-core`; quyền duyệt task, lease, push và ship
vẫn thuộc coordinator. Bật `prefer`/`only` cần xác nhận quyền tải repo và sử dụng
tài khoản; tắt hoặc đổi backend/nguồn key/model/effort là thay đổi cấu hình thông thường.

Khi chạy cloud, nhánh API dùng runner riêng; nhánh session giữ thứ tự brief → launch
→ wait/check từng đợt → fetch → kiểm proof/scope/patch → evidence. Chỉ đọc headless
write session sau khi Chrome xác nhận xong; giữ nguyên TTL khi heartbeat và không
vá patch bằng tay. Ví dụ lệnh trong hướng dẫn đều là từng lệnh trần độc lập.

Tham chiếu contract cho từng lệnh. Enum và transition xem tại
[04 §5–6](04-task-management.md#5-enum-step-chuẩn--vòng-đời). Các lệnh workflow chính mô tả
Purpose · Syntax · Preconditions · State transition · Approval · Artifacts · Resume · Failure ·
Example; lệnh con ngắn gọn chỉ giữ các mục có ý nghĩa.

Mọi command cần task state đều chạy **preflight chung** trước: xác định state path, kiểm tra đã
init, hiện active task, task tương thích, lease và run. Nếu chưa có `.planning`, command hiện đúng
đường dẫn và hỏi người dùng có muốn init hay không; không tự tạo state. Sơ đồ đầy đủ cho từng
command: [09-command-flows.md](09-command-flows.md).

**Interaction contract (chung cho mọi command).** Ưu tiên UI lựa chọn trực tiếp của host; menu số
`1..N` + phím tắt `n`/`b`/`q` và `TASK-NNN` là fallback. Lời gọi command hoặc lựa chọn trả về là
**một lần ủy quyền** cho đúng hành động routine/reversible đó; preview chỉ để minh bạch và
**không hỏi confirm chung lần hai**. Phân loại theo rủi ro: **read-only**
(`clarify`, `report`, `task status/show/list/log/history`, `verify`,
phần list của `tasks`) chạy ngay rồi hiện **next-action menu**; **nhẹ** (`select`, `note`) làm rồi
báo + menu. Chỉ hỏi khi còn lựa chọn làm đổi kết quả hoặc tác động cao: mở rộng scope,
cancel/archive/discard/force mang tính phá huỷ, credential/external write, ship/push/merge/PR.
Trong `/execute`, **lựa chọn mode** cũng là ủy quyền cho đúng dispatch đó.
Ranh giới bắt buộc: cancel luôn phải confirm; archive và `--force` luôn phải confirm. Rebase/merge
vào default/release/protected, nhánh task khác/nhánh user, base vừa dịch chuyển, conflict resolution
và destructive cleanup cũng confirm chính xác. Riêng tích hợp sạch một worker branch đã commit vào
integration branch của chính task đã được ủy quyền là routine, không hỏi.
Với plan, research còn mới được tái sử dụng tự động; chỉ research hết hạn mới hỏi reuse/refresh
(cờ `--skip-research`/`--refresh-research` chốt sẵn). Lời gọi/selection đã ủy quyền routine nên
không hỏi confirm chung cho `/work` hoặc `/plan`.
Bất kỳ lệnh nào cần một **dữ kiện ngoài repo** đều đi qua skill tra cứu chung
`researching-the-web` ([03-workflows.md §15](03-workflows.md)): thang R0-R4, rào cứng khi mở
trình duyệt, và luật *không có mã `RSCH-…` thì không được ghi kết quả web vào file*.
`/axon:plan` dùng nó như một bước của luồng; `/axon:debug`,
`/axon:work`, `/axon:explore`, `/axon:verify` chỉ **trỏ tới** — không lệnh nào trong bốn lệnh
này có thêm bước bắt buộc.
`--json` (`report`, `task status/list/log/history`) xuất JSON thuần, không menu. Khi host có UI lựa chọn
trực tiếp, mapping của sáu host là: Claude Code = `AskUserQuestion`; Codex = `request_user_input`;
Cursor = `AskQuestion`; Antigravity = `ask_question`; Gemini CLI = `ask_user`;
Copilot = text fallback.
Nếu capability không tồn tại, AXON fallback về menu số có `Enter`/`b`/`q` và vẫn nhận `TASK-NNN`.
Nếu có hơn 3 lựa chọn (ví dụ danh sách nhiều task hoặc menu command tổng), AXON cũng dùng text
fallback trừ khi host có picker native hỗ trợ search/phân trang và không làm mất lựa chọn.
Sau mỗi command (trừ `--json`) kết thúc bằng **một** next-action choice gọn: bước kế gợi ý là
**option 1, nhấn Enter hoặc click lựa chọn là chạy** — không hỏi lắt nhắt nhiều câu. Việc ghi
summary/journal và auto-commit `.planning` chạy
**ngầm** ở cuối, không bắt người dùng nhập gì; chỉ còn đúng một câu hỏi là menu bước kế. Quyết định
được ghi vào **journal** người-đọc — xem [04 §journal](04-task-management.md) và
[06 §6](06-architecture.md).

---

## A. Lệnh quản lý project & task

### `/axon:axon` — cửa vào thân thiện (AXON)
- **Purpose:** đánh thức **AXON — Agent eXecution & Orchestration Node**: một "người bạn" trợ lý kỹ
  thuật chào hỏi tự nhiên, đọc ngữ cảnh, kiểm tra task dang dở và đề xuất bước tiếp theo. Là cửa vào
  thân thiện của AXON Kit — định hướng và route bạn tới đúng command.
- **Syntax:** `/axon:axon [yêu cầu tự do | câu hỏi về axon]`
- **Preconditions:** không bắt buộc init. Nếu chưa có `.planning`, AXON chào trước rồi mới **đề
  xuất** `/axon:project init` (không tự chạy).
- **State transition:** **không** — read-only & hội thoại. AXON không tự mutate state/code, không
  tự init, không bao giờ bỏ qua cổng phê duyệt; muốn làm thật thì route sang command sở hữu việc đó.
- **Approval:** không (chỉ đọc). Command đích tự áp dụng đúng ranh giới routine/high-impact của
  interaction contract; không có blanket confirm chỉ vì command có mutation.
- **Behavior:** đọc git user + `.planning/project/context.md` + active task của **workspace hiện
  tại** (mỗi dự án một `.planning`) để chào đúng người/đúng project, tóm tắt tình hình (active task,
  step, còn lại, blocker, task đề xuất) và gợi ý command kế. Có `$ARGUMENTS` thì hiểu ý định, trả
  lời câu hỏi hoặc đề xuất command phù hợp (xác nhận trước khi route). Giọng điệu thân thiện, vui
  nhẹ, đa dạng, nhận biết thời điểm (chào buổi sáng / khuya rồi…), thỉnh thoảng tự giới thiệu; không
  bịa trạng thái/tiến độ.
- **Example:** `/axon:axon` · `/axon:axon "tôi nên làm gì tiếp"` ·
  `/axon:axon "axon dùng sao"`

### `/axon:tasks` — điểm vào khi không nhớ task
- **Purpose:** liệt kê các task chưa hoàn thành, đề xuất task kế tiếp và mở bộ chọn tương tác.
- **Syntax:** `/axon:tasks`
- **Preconditions:** nếu chưa có `.planning/`, hỏi người dùng có muốn init rồi mới tiếp tục.
- **State transition:** không đổi state cho đến khi người dùng chọn; sau khi chọn,
  `activeTaskId=task-id`, `revision++`. Nếu task đang `paused|blocked|failed`, hỏi có muốn
  resume hay chỉ xem.
- **Approval:** lượt đầu chỉ hiện chooser rồi dừng (kể cả khi chỉ còn 1 task open); không tự
  `select` và không tự chạy lệnh bước. Lượt sau, việc người dùng chọn ID **chính là lời đồng ý**:
  `select` rồi chạy tiếp lệnh bước trong `nextCommand` ngay (giữ mọi guard), không hỏi lại lần hai.
- **Artifacts:** đọc `state.json`, lease runtime và `summary.md` của task được chọn.
- **Resume:** sau khi chọn, in một dòng tóm tắt rồi chạy tiếp bước kế. Ngoại lệ vẫn dừng ở menu:
  task `paused|blocked|failed`, `heldBy` khác `null`, hoặc `nextCommand` không phải lệnh bước (vd
  `/axon:task show` khi `waitingOn=scope-approval` — task ở `ready` mà scope chưa được duyệt).
- **Failure:** không có task open → báo rõ và gợi ý `/axon:task new`.
- **Task đang bị phiên khác giữ:** khi task được chọn (hoặc con trỏ global fallback) đang có
  `heldBy` khác `null`, lệnh **không** dispatch thẳng vào `nextCommand` bước kế tiếp — engine đã đổi
  `nextCommand` thành `/axon:tasks` cho đúng task đó. Đọc `heldBy.kind`, hai trường hợp khác hẳn nhau:
  - `heldBy.kind == "claim"` (dấu chiếm mềm) — hiện rõ ai giữ (`heldBy.holder`), trên máy nào
    (`heldBy.host`), từ lúc nào (`heldBy.since`), rồi đưa ba lựa chọn: chọn task khác, chờ, hoặc tiếp
    quản bằng `lease TASK-NNN unclaim --holder <session> --context <session> --force`. Khi
    `heldBy.host` trùng máy đang chạy, "tiếp quản" đứng đầu danh sách (Enter chọn); khác máy thì "chờ"
    là mặc định. Dấu chiếm chỉ nhìn được trong cùng một máy/control root — nói đúng giới hạn đó khi
    được hỏi.
  - `heldBy.kind == "lease"` (execution lease) — đây là BLOCKER thật: một phiên khác đang **thực
    thi** task này. Không đưa "tiếp quản" như một lựa chọn ngang hàng nhẹ nhàng — dừng lại, báo rõ ai
    đang giữ và không dispatch. Chỉ khi người dùng chủ động khẳng định muốn cướp (biết chắc phiên kia
    đã treo/chết) mới nêu `lease TASK-NNN release --holder <session> --force` — nói rõ đây là hành
    động MẠNH, có thể cướp lease của một tiến trình đang chạy dở. `unclaim` **không** giải quyết được
    trường hợp lease: nó chỉ xoá dấu chiếm, không đụng gì tới lease.
- **Example:**

  ```text
  /axon:tasks

  Các task chưa hoàn thành:
    1. TASK-003  ready      high    Cải thiện tìm kiếm       ← đề xuất
    2. TASK-001  paused     high    Xuất hóa đơn PDF
    3. TASK-005  blocked    normal  Thêm export CSV          chờ TASK-002

  Chọn task để tiếp tục [1-3 hoặc task-id], n = tạo mới, q = thoát:
  ```

`/axon:tasks` là alias dễ nhớ của `/axon:task list --open --interactive`.

### `/axon:report`
- **Purpose:** hiển thị dashboard chỉ đọc về trạng thái và tiến độ task của dự án.
- **Syntax:** `/axon:report [--all] [--health] [--json] [--context <id>]`
- **Preconditions:** nếu chưa có `.planning/`, hỏi người dùng có muốn init.
- **State transition:** không; không thay đổi `activeTaskId` hoặc task state.
- **Approval:** không.
- **Artifacts:** đọc `state.json`, `progress.json`, dependency và archive khi dùng `--all`.
- **Resume:** không liên quan.
- **Failure:** người dùng từ chối init → dừng, không tạo file.
- **Behavior:** mặc định chỉ hiện task chưa hoàn thành. Mỗi dòng gồm ID, status, step,
  progress, priority, owner, blocker, next command và title. `--all` thêm task terminal và
  archived; `--health` thêm các queue stale/unassigned/blocked/review; `--json` trả dữ liệu
  máy đọc được. Với `--context <id>`, dấu `*` và dòng đầu bám focus của **phiên đó** thay vì con
  trỏ global; JSON có `focusedTaskId` (focus đang dùng để định tuyến) bên cạnh `activeTaskId`
  (con trỏ global). `list --json` và `status --all --json` cũng trả `focusedTaskId`. Cả ba payload
  còn trả `focusedTaskStatus` — giá trị `completed`/`cancelled` ở đó chính là lý do một id vừa được
  in ra lại không có dòng nào trong bảng mặc định.
- **Example:**

  ```text
  /axon:report

  Project: shop-api  Revision: 12
  Active: TASK-002  Suggested next: TASK-003

  ID        STATUS   STEP       PROGRESS  BLOCKERS  NEXT COMMAND
  TASK-001  paused   executing  3/5       —         /axon:task resume TASK-001
  TASK-002  active   plan       —         —         /axon:plan TASK-002
  TASK-003  active   ready      0/4       —         /axon:execute TASK-003
  TASK-005  blocked  ready      —         TASK-004  /axon:task show TASK-005
  ```

### `/axon:project init`
- **Purpose:** khởi tạo control plane `.planning/` cho dự án.
- **Syntax:** `/axon:project init [--control-path <path>] [--sync local|remote] [--remote <git-url>]`
- **Preconditions:** đang ở gốc repo Git.
- **State transition:** không đổi task; tạo `state.json` (`schemaVersion: 2`, `revision: 0`,
  `tasks: []`) nếu chưa có.
- **Approval:** command resolve sync mode đúng một lần rồi truyền `resolvedSyncMode` xuống setup.
  Có `--sync` thì bỏ qua câu hỏi local/remote; thiếu flag mới hỏi một lần. Setup không hỏi lại.
- **Artifacts:** mặc định tạo `.planning/{tasks,archive,codebase,runtime}/` + `state.json` ngay
  workspace đang chạy lệnh; thêm `.planning/runtime/` vào `.gitignore`. Chỉ khi có
  `--control-path` mới tạo/khôi phục branch `tmt/control` và control worktree tại path đó.
- **Resume:** idempotent — chạy lại chỉ bổ sung phần thiếu, không ghi đè `state.json` đang có.
- **Failure:** không phải repo Git → báo lỗi, không tạo gì.
- **Example:** `/axon:project init`

### `/axon:project info`
- **Purpose:** cho biết chính xác state của dự án đang nằm đâu.
- **Syntax:** `/axon:project info`
- **Behavior:** chỉ đọc; hiện workspace, control root, `.planning`, `state.json`, storage mode và
  active task.

### `/axon:project configure`
- **Purpose:** khai báo context, kiến trúc, tiêu chuẩn và policy dùng chung của dự án.
- **Syntax:** `/axon:project configure`
- **Artifacts:** `.planning/project/{context.md,architecture.md,standards.md,policy.json}`.
- **Behavior:** đọc tài liệu repo hiện có, đề xuất nội dung ngắn gọn để người dùng duyệt;
  không ghi đè nội dung đã có.
- **Example:** `/axon:project configure`

### `/axon:rule`
- **Purpose:** quản lý **rule cấp project** — ràng buộc cưỡng chế áp cho mọi command. Một rule có thể
  `lock` (ghim cứng), `forbid` (cấm vài lựa chọn), hoặc `default` (đổi mặc định) một điểm quyết định
  (`scope`). Ví dụ: ghim `ship.level=L3` để `/axon:ship` không cho chọn mức khác.
- **Syntax:** `/axon:rule [list|add|edit|remove] [--json]`
- **Artifacts:** `.planning/project/policy.json` → mảng `rules[]`. Không tác động task state, không lease.
- **Cơ chế (generic):** mỗi command trước khi hiện menu cho một `scope` sẽ gọi
  `<literal-axon-root>/scripts/axon-state.cmd --repo . policy enforce --scope <literal-scope>` rồi
  áp `decision` (`lock`/`filter`/`default`/`none`).
  Không hardcode theo từng command — thêm rule cho scope đã đăng ký là có hiệu lực ngay, không sửa code.
  Registry scope nằm trong skill `axon:interaction-contract` (hiện có `ship.level`).
- **Behavior:** list chạy ngay (read-only); với add/edit/remove, lời gọi hoặc lựa chọn field ủy quyền
  đúng mutation local/reversible, preview chỉ để minh bạch và không hỏi confirm chung. Ghi journal
  `command=rule`; mọi ghi đi qua CLI `policy rule`, **không** sửa tay `policy.json`.
  Built-in decision rule vẫn routine; built-in effect theo risk matrix của impact đã khai. Với
  effect project-local không sandbox tại
  `.planning/effects/<name>.py`, add/edit phải preview chính xác path + event + params/match rồi
  confirm **một lần lúc tạo** để cấp standing authorization. Event sau đó chạy đúng declaration
  không hỏi lại; đổi path/event/params hoặc mở rộng scope thì dừng và confirm lại qua `/axon:rule`.
- **Engine CLI:** `policy rule list|show <id>|add|remove <id>`,
  `policy rule add|replace … [--touches …] [--accept-conflict <id> --reason …]`,
  `policy enforce --scope <s> [--candidates a,b]`, `policy lang status [--json]`.
- **`needs-decision`:** add/replace xung đột với rule cùng lớp thì exit 4, không lưu gì; chọn Merge,
  Adjust hoặc Accept (`--accept-conflict <id> --reason …`). Chi tiết: `12-rules-engine.md`.
- **Show language:** lựa chọn `Show language` in giá trị đang hiệu lực của cả sáu scope ngôn ngữ kèm
  nhãn `tier=`, nên đọc được ngay giá trị tới từ đâu:

  ```text
  <literal-axon-root>/scripts/axon-state.cmd --repo . policy lang status
  ```

  Repo chưa khai rule ngôn ngữ nào sẽ ra `lang.comment: en (tier=builtin, source=builtin)` và
  `lang.docs`/`lang.git`/`lang.default` tương tự; `lang.content` ra `auto` (không ràng buộc); riêng `lang.chat`
  hiện `tier=global_profile` khi `~/.axon/profile.json` có khai `language`. **`profile.language` chỉ
  chạm tới `lang.chat`** — năm scope kia là chính sách của repo, không nhận giá trị từ tầng máy.
  Bảng mặc định đầy đủ: [12-rules-engine.md](12-rules-engine.md).
- **Example:** `/axon:rule add` → ghim `ship.level=L3`.

### `/axon:cloud`
- **Purpose:** cửa chính cho các scope `execute.cloud*`: xem và đặt **mode** (`off` / `prefer` /
  `only`), **backend** (`session` / `api`), **apikey** (`env:NAME`), **model** và **effort** của cloud. Lệnh chỉ cấu hình, **không chạy việc**; `execute`,
  `orchestrate`, `explore`, `discuss`, `plan`, `work`, `do`, `quick` và `debug` đọc cấu hình rồi tự kiểm
  điều kiện lúc chạy. `verify` và `review` cố ý chạy local: đó là cổng tin cậy local trên kết quả cloud.
- **Syntax:** `/axon:cloud [get|set|unset] [local|cloud|api|off|prefer|only] [--host <id>] [--global|--workspace] [--live] [--json]`
- **Mode:** `off` (mặc định) cloud không dùng được, gõ `--cloud` cũng dừng và in lệnh bật; `prefer`
  dùng cloud khi đủ điều kiện, không thì chạy local và nói lý do; `only` chỉ cloud hoặc lỗi: mọi lệnh
  đụng code làm phần việc trên source ở session cloud, máy này chỉ giao việc, đọc kết quả, áp patch và
  ghi planning state. Dưới `only`, `--inline` và `--parallel N` dừng với gợi ý `/axon:cloud set prefer`
  (hoặc `off`); dưới `prefer` và `off` chúng bỏ qua cloud như trước.
- **Backend & API key (TASK-367):** `backend` gồm `session` (chạy qua Terminal và phiên claude.ai) hoặc `api` (chạy `claude --bare --print` qua runner độc lập với API key); `apikey` chỉ lưu tên biến môi trường dạng `env:NAME` (mặc định `env:ANTHROPIC_API_KEY`), không bao giờ lưu hay in giá trị key. Cả hai đòi hỏi `--host <id>`. `cloud get --host <id>` hiển thị dòng readiness; `cloud get --host <id> --live` chạy kiểm tra trực tiếp tới endpoint models của Anthropic.
- **Chạy ở đâu — một lựa chọn (TASK-526):** `cloud set --field runner --value local|cloud|api --host <id>` gộp mode và backend: `local` = mode `off`, `cloud` = `prefer` + backend `session` (phiên Claude Code trên claude.ai), `api` = `prefer` + backend `api` (trả theo token bằng API key). `/axon:cloud` hỏi câu này trước tiên. Không có `--host` thì chỉ ghi mode mặc định, `api` bị từ chối và `note` nêu các host còn để backend `api`. `cloud get` (text và `--json`, cả `--gate` và `--all-hosts`) trả thêm `runner`; dòng `line` của gate nói rõ backend: `dispatching to the cloud session` hoặc `dispatching via API key (env:NAME)`. Mode `only` vẫn đặt bằng `--field mode`.
- **Chạy thật hay chỉ cấu hình, và khi repo khác global (TASK-549):** gate trả thêm `effectiveRunner`, đường mà lần chạy này thật sự đi (`local`, `cloud`, `api`, hoặc rỗng khi `stop`), cạnh `runner` là đường đã cấu hình; ví dụ đặt `api` mà thiếu key thì in `runner: api (this run: local)`. Khi tầng repo và tầng máy cùng đặt một trường runner của một host (mode, backend, apikey) với giá trị khác nhau và runner (`local`, `cloud`, `api:env:NAME`) đổi theo, `cloud get` (cả `--all-hosts`) trả `conflict {project, machine, acknowledged}` và gate dừng, chỉ `/axon:cloud` để chọn; `execute` (và `orchestrate`) cũng dừng. Trường chỉ một tầng đặt là xếp lớp bình thường, không tính. `cloud choose --host <id> --use repo|machine`: `repo` giữ nguyên thứ đang chạy, ghim ở scope host đúng các trường repo đã đặt và ghi lại runner của máy (máy đổi thì hỏi lại; giá trị repo hỏng thì từ chối); `machine` gỡ rule host của repo và, nếu còn rule repo quyết định, ghim giá trị máy cho tới khi runner khớp, nêu tên rule bị đè. Sidecar và giá trị máy hỏng không bao giờ tạo khác biệt.
- **Guard (host Claude):** hook PreToolUse `cloud-edit-guard` (`cloud_guard.py`): khi mode là `only`, từ
  chối Edit, Write, MultiEdit, NotebookEdit local trên file source của workspace (file code theo đuôi
  như py, js, ts, sh, json, yaml, toml, css, sql, c, cpp, h, java, go, rs…, cộng file thực thi không đuôi;
  markdown, text, html, pptx, ảnh không bị chặn; thư mục planning và git được miễn). File `.patch`/`.diff` bị chặn ở mọi nơi, kể cả ngoài workspace (TASK-464): patch chỉ do script cloud-dispatch ghi, và ở `only` `git apply` chỉ nhận file `.patch`/`.diff`, nên không thể tự viết một file rồi `git apply` nó. Với Bash, guard chỉ
  cho qua lệnh chứng minh được là chỉ đọc, các script coordinator AXON chuẩn và `git apply [--check]
  [--index] <patch>` (để áp patch cloud trả về); redirect, script tùy ý và
  lệnh có thể ghi workspace bị chặn. Guard fail-open khi lỗi, mode lạ hay policy không đọc được; sau khi
  đọc chắc mode `only`, Bash không chứng minh được là chỉ đọc thì fail-closed. Cần Python 3.10+; host khác
  không có guard tương đương, nên ở đó quy tắc dựa vào lời văn của command và kiểm `route`. Chi phí mỗi
  lần gọi tool: guard đọc mode trong tiến trình (không gọi CLI con), đo khoảng 0,05 s cho lệnh coordinator
  và `git apply`, khoảng 0,17 s cho lệnh Bash khác (trước đây khoảng 0,48 s).
- **Scope:** id vẫn là `execute.cloud`, `execute.cloud.<host>`, `execute.cloud.backend.<host>`, `execute.cloud.apikey.<host>`, `execute.cloud.model`,
  `execute.cloud.effort`, nay áp cho mọi command biết cloud. Quy trình chung nằm ở skill
  `axon:cloud-dispatch`.
- **Tầng và host:** project thắng máy (`~/.axon/rules.json`), máy thắng built-in `off`. Có thể đặt
  riêng cho từng host bằng `--host <id>` (`claude`, `codex`, `cursor`, `antigravity`, `gemini`,
  `copilot`); trong cùng một tầng, giá trị theo host thắng giá trị mặc định. Chỉ rule `lock` có hiệu lực.
- **Đồng ý:** đặt `prefer`/`only` là đồng ý upload lịch sử repo lên hạ tầng Anthropic và tốn hạn
  mức tài khoản, nên lệnh hỏi đúng một xác nhận. `off`, `unset`, backend, apikey, model và effort không cần xác nhận.
- **Artifacts:** không tác động task state, không lease.
- **Init:** tầng project cần `.planning` đã init; tầng global chạy được ở thư mục bất kỳ.
- **Engine CLI:** `cloud get [--host H | --all-hosts] [--live] [--json]` (`--all-hosts`: ma trận chỉ đọc, mỗi host một dòng gồm `mode`, `modeSource`, `modeScope`, `launcher`, `route`, `runner`; không dùng chung với `--host`), `cloud set --field runner|mode|backend|apikey|model|effort --value <v> [--host H] [--global]`, `cloud unset --field <f> [--host H] [--global]`, `cloud choose --host H --use repo|machine`.
- **Brief và nhận kết quả (skill `axon:cloud-dispatch`):** `<literal-axon-root>/scripts/axon-state.cmd --repo . cloud brief TASK-NNN --host <id> --kind write|explore --out FILE --verify-out FILE` (`--host` chọn backend; `api` nâng trần độ dài brief) dựng brief từ chính task (spec slice, plan, finding mở, file scope, base, branch, danh sách verify, nonce mỗi vòng), ghi brief và file verify mỗi dòng một lệnh (mode 0600), in JSON `nonce`, `baseSha`, `baseSource`, `verifyCount`. `cloud_launch.py accept --kind write|explore --report FILE --session ID --local-host H --local-cwd P --verify FILE --nonce N` (thêm `--scope CSV --repo ROOT` cho `write`) quyết định có nhận report không: exit 0 đạt, 2 một kiểm tra trượt (JSON nêu `failedCheck`), 3 sai cú pháp. Kiểm tra: khối CLOUD-PROOF, host khác, cwd khác, dòng ROUND khớp nonce, mỗi lệnh verify có một dòng RESULT exit 0 và pass; với `write` thêm patch (patch chưa đủ thì fetch lại), scope, `git apply --check`, áp patch, `verify-applied` có rollback. Ghi evidence vẫn do bên gọi làm. Vòng lặp tự động dùng thêm `cloud_launch.py check|wait|fetch-result|followup`, `accept --followup-report F --followup-nonce N2` và `cloud session record|get|scan|close` (task xong/hủy tự đóng phiên trong registry; người dùng tự lưu trữ trên claude.ai); thứ tự kênh nằm ở `channel-ladder.md`. `cloud brief --verify-cmd "<lệnh>"` (lặp lại được) đưa danh sách verify của project khi workspace không có `plugins/axon/scripts/run_tests.py`: tối đa 5 lệnh, mỗi lệnh tối đa 200 ký tự, chỉ một dấu cách giữa các từ, cấm `| & ; < > ` $ \ ( )`; có runner thì báo lỗi, purpose `spec-check`/`plan-author` không nhận. `localVerify` lặp lại đúng các lệnh này, JSON thêm `verifySource: project`, và hook không tự duyệt lệnh có `--verify-cmd` (cần host duyệt). Dưới `backend=api`, runner `cloud_api.py run` nhận brief/verify và tự động áp patch hoặc xuất report mà không cần teleport hay registry.
- **Giai đoạn soạn thảo (`only`, TASK-375):** `cloud brief --purpose spec-check|plan-author` dựng brief từ cả `spec.md`/`plan.md` (và `plan-review-findings.md` khi vòng review trước ra `CHANGES`); `accept --purpose spec-check|plan-author --doc-out FILE` kiểm khối `SPEC-BEGIN/END` hay `PLAN-BEGIN/END`, mã băm `DOC-SHA256`, các mục bắt buộc rồi mới ghi file; vòng sửa kế hoạch dừng sau 3 vòng `CHANGES`, vòng 4 không bắt đầu.
- **Example:** `/axon:cloud set prefer --host claude`
- **Công thức "Claude strict, còn lại auto":** `cloud set --field mode --value prefer` rồi `cloud set --field mode --value only --host claude`; một lần xác nhận cho cả hai lệnh. "auto" nghĩa là `prefer`, không có giá trị mới; `--global` áp dụng đồng ý upload cho mọi repo.
- **Gate (TASK-371):** `cloud get --host <id> --gate [--json]` (`<id>` là tên host AXON cố định như `codex`, không phải hostname máy — TASK-414) trả thêm `projectLayer` (`rules`/`uninitialized`/`unresolved`), `route` (`cloud`/`local`/`stop`) và `line`; lỗi nào cũng ra `stop`, không bao giờ `cloud`. Repo git chưa init: `set off` ghi sidecar `<git-common-dir>/axon-cloud.json` (chỉ `off`, xoá file để bỏ). Bảng phủ `CLOUD_POLICY` (`scripts/axon_state/platforms.py`) có đúng một dòng cho mỗi lệnh.
- **Example (xem trạng thái):** `/axon:cloud` — không tham số, tương đương `get`.

### `/axon:project doctor`
- **Purpose:** kiểm tra sức khỏe state, artifact, lock và worktree.
- **Syntax:** `/axon:project doctor [--fix]`
- **State transition:** không.
- **Behavior:** `--fix` tạo layout/template thiếu; xóa `activeTaskId` nếu nó trỏ task terminal
  **hoặc** trỏ một id không có trong index này; và dọn các entry `focusContexts` không còn dùng
  được (key sai khuôn, task vắng mặt, task đã đóng), in ra stderr đúng những key đã dọn kèm lời
  nhắc các phiên đó sẽ rơi về con trỏ global.
  Dọn lease hết hạn **an toàn** (giữ `lease_lock` theo task, đọc lại dưới lock). Với `flock`,
  state lock tự nhả khi tiến trình chết nên **không** xóa file lock (file tồn tại là bình thường);
  chỉ nền không có `fcntl` (Windows) mới dọn lock file advisory theo tuổi. Không tự xóa
  branch/worktree hoặc sửa artifact.
  Doctor còn báo thêm khối `pluginSource` — nơi đặt **mã nguồn AXON** trên máy này, được ghi lúc
  cài — cùng hai cảnh báo: `plugin_source_unknown` (chưa installer nào ghi) và
  `plugin_source_missing` (đường dẫn đã ghi không còn, repo bị di chuyển). Cả hai chữa bằng cách
  chạy lại installer AXON từ chính checkout nguồn. Đây là **nguồn** của plugin, không phải
  `task.origin` (control root của ứng dụng) và cũng không phải bản mirror runtime của host. Cả hai
  đều là `warning` — `healthy` chỉ đếm `severity: error` — nên không chặn cổng nào; khóa
  `pluginSource` có mặt ở **mọi** nhánh trả về của doctor, kể cả hai nhánh thoát sớm.
- **Example:** `/axon:project doctor`

### `/axon:project update`
- **Purpose:** kiểm tra có bản AXON mới hơn trên `origin` của clone nguồn (clone mà installer đã
  ghi lúc cài) và cập nhật máy này.
- **Syntax:** `/axon:project update`
- **State transition:** không.
- **Behavior:** chạy `self-update check`. Nếu không có bản mới thì báo và dừng. `unknown` nghĩa là
  không tới được origin hoặc chưa có clone được ghi, **không** có nghĩa là đã mới nhất. Có bản mới
  thì hỏi xác nhận một lần rồi chạy `self-update apply`: `git pull --ff-only` trên clone nguồn,
  sau đó chạy `refresh_all.py` **của bản vừa pull** để refresh mọi bản cài đã đăng ký (tức là chạy
  code vừa lấy từ origin, cùng mức tin cậy như cài từ clone đó). Lệnh **từ chối** khi clone có thay
  đổi chưa commit hoặc file untracked, clone không ở nhánh phát hành (nhánh mà `origin/HEAD` trỏ
  tới), hoặc nhánh không fast-forward được, và không bao giờ tự stash, reset, checkout hay merge
  thay người dùng. Cập nhật xong, mở phiên mới để nạp bản mới.
- **Thông báo đầu phiên:** hook SessionStart chỉ đọc kết quả đã lưu (không chạy git), rồi tách một
  tiến trình nền để fetch: tối đa một lần mỗi 24 giờ, hoặc sau 1 giờ nếu lần trước lỗi (fetch
  timeout 3 giây, lỗi thì im lặng). Vì vậy bản mới hiện ở **phiên kế tiếp** sau lần fetch, dưới
  dạng một dòng `AXON <cũ> → <mới> available`. Chỉ các host chạy hook này mới thấy thông báo (đã
  kiểm chứng trên Claude Code). Các host khác dùng `/axon:project update` để kiểm tra.
- **Engine CLI:** `self-update check [--json] [--notice] [--cache-only]`, `self-update apply`,
  `self-update off|on` (bật/tắt thông báo cho cả máy, lưu ở `~/.axon/config.json`).
- **Example:** `/axon:project update`

### `/axon:project map`
- **Purpose:** lập bản đồ codebase và tạo bộ tham chiếu dùng chung cho các task.
- **Syntax:** `/axon:project map [--focus tech|architecture|quality|concerns]`
- **Preconditions:** nếu chưa có `.planning/`, hỏi người dùng có muốn init.
- **State transition:** không đổi task state.
- **Approval:** không.
- **Artifacts:** ghi `.planning/codebase/*` trong control plane.
- **Security:** nếu `CONCERNS.md` `## Security` có lỗi Critical/High (secret hardcode, credential
  nằm trong git, endpoint nội bộ), các lỗi này được in lên đầu phần tóm tắt và menu có thêm lựa
  chọn tạo task để sửa. Chỉ ghi `path:line` và loại lỗi, không chép giá trị secret. `/axon:ship`
  cũng nhắc lại các cảnh báo này ở đầu kết quả, nhưng chỉ để báo, không chặn ship.
- **Resume:** chạy lại sẽ làm mới tài liệu theo phạm vi đã chọn.
- **Failure:** một mapper lỗi → báo phần thiếu, giữ phần đã tạo thành công.
- **Example:** `/axon:project map --focus architecture`

### `planning-git` · `config-git` — lịch sử & auto-commit của `.planning`
Đây là **verb của state engine** (chạy qua `task_state.py`), không phải slash command riêng.
`.planning` của **mỗi dự án** là một Git repo cục bộ **độc lập** (tách khỏi repo code). Mỗi mutation
planning hoàn tất được auto-commit theo mặc định cho project mới; các helper này chỉ thao tác cục
bộ — **không bao giờ** push, reset hay xóa artifact.
- **`planning-git status|log|diff|verify|restore-preview`:** chỉ đọc, dùng để soi/khôi phục lịch sử
  planning. `restore-preview <commit>` xem trước nội dung khôi phục (không tự ghi đè).
- **`config-git --auto-commit on|off`:** bật/tắt auto-commit mỗi bước cho dự án hiện tại.
- **Phạm vi bản beta hiện tại:** không gồm planning-git remote/push, submodule mode, delete/tombstone.
- **Example:** `config-git --auto-commit off` · `planning-git log`

### `/axon:task new`
- **Purpose:** tạo task mới và đặt làm task đang chọn.
- **Syntax:** `/axon:task new "<work-description>" [--type feature|bugfix|refactor|maintenance|research|work] [--preset full|fast-track|debug] [--priority low|normal|high] [--test-strategy ask|auto|manual] [--severity low|medium|high|critical] [--owner <id>] [--assignee <id>] [--labels <list>] [--external-ref <id>] [--due-at <date>] [--depends-on TASK-xxx,...] [--scope "<boundary>"] [--file-scope <glob,...>] [--attach <path,...>]`
- **Test strategy:** mặc định `testStrategy=ask` (sẽ hỏi ở `/plan`). Truyền `--test-strategy auto|manual` để khai báo sẵn, khỏi hỏi.
- **Preconditions:** nếu chưa có `.planning/`, hỏi người dùng có muốn init. Nếu đang có task
  selected/running, báo rõ task mới sẽ trở thành `activeTaskId` nhưng không pause task cũ.
- **Git identity:** resolve **config-first, rồi mới probe live**.
  `<literal-axon-root>/scripts/axon-state.cmd --repo . config git show`
  đọc block `git` non-secret trong `.planning/config.json`: có `account` cache sẵn → dùng thẳng,
  không probe gì cả; có `provider`/`host` cache sẵn → bỏ qua bước phát hiện remote nhưng vẫn gọi CLI
  probe account. Không có config nào → fallback về cách cũ: đọc provider từ `origin`, rồi lấy account
  đang xác thực bằng `glab` hoặc `gh`. Owner mặc định là account này; `--owner` chỉ override
  metadata. Branch được render từ template `git.branchTemplate` (mặc định
  `{account}/{tool}/{id}-{slug}`, ví dụ `tmtelectronic/axon/TASK-81-use-authenticated-git-account`)
  — segment `{account}` bị lược khi `git.namespace` trùng account đã resolve. Thiếu CLI/login hoặc
  remote không hỗ trợ thì creation fail atomically và hướng dẫn `glab auth login`/`gh auth login`.
- **`config git show|set` — cấu hình git provider non-secret:**
  `<literal-axon-root>/scripts/axon-state.cmd --repo . config git show
  [--json]` in block `git` hiện tại; `config git set --provider ... --host ... --cli ...
  --remote-name ... --default-branch-source ... --account ... --namespace ...
  --branch-template ...` chỉ ghi các field được truyền (merge, không overwrite toàn bộ). Field cho
  phép: `host`, `provider`, `cli`, `remoteName`, `defaultBranchSource`, `account`, `namespace`,
  `branchTemplate`. `git.provider`/`git.host` phải khớp remote mà ship dùng; nếu không, chạy lệnh
  `config git set --provider <provider> --host <host>` mà refusal in ra. **Không bao giờ lưu token/PAT/mật khẩu/credential ở đây** — bất kỳ key nào
  giống secret (`token`, `pat`, `password`, `secret`, `credential`) hoặc không nằm trong danh sách
  cho phép đều bị từ chối (exit code khác 0).
  `branchTemplate` (`--branch-template`) render tên nhánh từ năm token — `{account}` `{tool}`
  `{type}` `{id}` `{slug}` — và phải chứa `{id}`; giá trị mang token lạ hoặc render ra tên nhánh
  không hợp lệ bị từ chối ngay lúc `config git set`. Chỉ lệnh nào chính nó ghi `branchTemplate` mới
  bị validate — một giá trị hỏng đã nằm sẵn trong `.planning/config.json` (tới qua đồng bộ từ máy
  khác) không chặn các lệnh `config git set` khác không đụng tới field đó. Chính vì vậy
  `--branch-template ""` (chuỗi rỗng) mang nghĩa riêng: **xoá hẳn key**, về lại mặc định
  `{account}/{tool}/{id}-{slug}`. Đây là đường thoát duy nhất khi một template hỏng đã tới qua
  merge — mọi giá trị khác chỉ ghi đè, không gỡ được key, mà giá trị hỏng thì chặn `create`.
  Một giá trị hỏng **kiểu** (không phải chuỗi, hoặc chuỗi toàn khoảng trắng) cũng bị chặn ở đường
  đọc: `create` fail kèm tên field và câu lệnh reset, không rơi âm thầm về mặc định.
- **State transition:** cấp `TASK-NNN` dưới state-lock/CAS; `status=active`; `step=draft` nếu
  `preset=full`, `step=ready` nếu `preset∈{fast-track,debug}`; `activeTaskId=TASK-NNN`;
  `revision++`.
- **Approval:** không (việc tạo task không phải cổng).
- **Artifacts:** tạo `tasks/TASK-NNN/{task.md,summary.md,progress.json,events.jsonl}`; thêm mục
  vào `state.json`.
- **Resume:** mỗi invocation có `operationId`; nếu state đã commit nhưng phản hồi bị ngắt,
  retry cùng `operationId` trả về task đã tạo thay vì tạo trùng. Nếu người dùng chủ động gọi một
  invocation mới với mô tả giống nhau, lệnh cảnh báo task tương tự và hỏi trước khi tạo.
- **Failure:** đụng độ ID → CAS thất bại → đọc lại `revision` và cấp lại; mô tả trống → từ chối.
- **Example:** `/axon:task new "Xuất hóa đơn ra PDF" --type feature --priority high`
- **Liên kết xuyên repo (nếu repo có peer đã `link add`):** sau khi tạo, coordinator hỏi một lần
  có cần tạo task liên quan ở repo peer không; nếu có, tạo stub task ở repo kia
  (`create --link-to`); engine tự ghi back-ref ngược (mirror, không chặn) lên task này — lúc này task
  còn `draft`, chưa duyệt `scope`. Lần đầu `scope` được duyệt sau đó, engine chốt baseline cho
  back-ref; đổi `scope` lần nữa về sau mới tính là lệch. Sau đó `link show TASK-NNN` báo `peerOpen`
  (task peer chưa xong) và `scopeStale` (scope task này đổi so với baseline đã chốt) — thuần cảnh
  báo, không chặn gì. Repo chưa link peer nào thì hoàn toàn im lặng, không đổi hành vi.
  Thêm hậu tố `|contract` vào `--link-to` (`"<repo>|<taskId>|<direction>|contract"`, cả `create`
  lẫn `update`) để đánh dấu link là phụ thuộc hợp đồng tường minh — bắt buộc evidence review+verify
  của peer phải tươi trước khi task này ship, kể cả khi `fileScope` hai bên không chồng lấn
  (`docs/vi/06-architecture.md § Back-ref xuyên repo`). Không có hậu tố này, mặc định
  `contractDependency=false`.
  `--link-to` upsert theo `(repo, taskId)` (link tường minh thay mirror). Gỡ back-ref sai hoặc peer đã mất bằng
  `update TASK-NNN --unlink "<repo>|<taskId>"` (nhiều đích cách nhau dấu phẩy): xoá mọi entry
  khớp cả `repo` lẫn `taskId`, fail và không đổi gì khi một đích không khớp entry nào (thông báo
  lỗi liệt kê các link đang có để chép lại). Engine gỡ luôn mirror bên peer; chỉ khi ghi lỗi hoặc
  entry bên peer viết tay mới in `peer still links back:` ra stderr kèm đúng lệnh `update … --unlink`
  cần chạy ở repo peer (repoint thì không in). `doctor` báo `link-one-sided`,
  `link-peer-unreadable`, `link-mismatch` (cảnh báo). `list`/`session-brief` hiện task anh em ở
  repo khác (`peers`), và sau `pr-merged` engine ghi một note idempotent lên mỗi peer downstream
  còn mở (`notifiedPeers` trong payload `ship.l3`). `link add`/`link remove` thì commit `links.json` ở
  **cả hai** repo (mỗi bên push theo `planning.sync` của chính nó); peer chưa init thì `link remove`
  cảnh báo ra stderr và `--json` trả thêm `peerSkipped: "not-initialized"`. Mỗi lần gỡ ghi
  `unlinked=[...]` vào `events.jsonl` của task. Đổi hướng hoặc cờ `contract` của một link
  (repoint) trong một lệnh: `update TASK-NNN --unlink "<repo>|<taskId>" --link-to
  "<repo>|<taskId>|<direction>[|contract]"` — engine gỡ trước rồi mới thêm, nên link mới
  không bị gỡ theo (TASK-196).

### `/axon:task update`
- **Purpose:** cập nhật metadata điều phối của một task.
- **Syntax:** `/axon:task update <task-id> [--title ...] [--priority ...] [--owner ...] [--assignee ...] [--depends-on ...] [--file-scope ...] [--attach <path,...>] [--detach <path,...>] [--approval-mode ...] [--execution-mode ...] [--test-strategy ask|auto|manual]`
- **Preconditions:** task tồn tại; dependency mới phải tồn tại và không tạo chu trình.
- **`--attach` / `--detach`:** khai báo file bẩn là việc của chính task (`attachedPaths`). Chỉ nhận
  đường dẫn chính xác (không glob, không `.`/`..`). `--attach <thư-mục>` được bung ngay lúc attach
  thành các file bẩn/untracked bên trong nó (theo `git status`), lưu từng file, không lưu thư mục;
  thư mục không có file bẩn bị từ chối, file bẩn sau đó phải attach lại. `--detach` vẫn chỉ nhận
  file. Path attach được gộp vào
  `fileScope`; bị từ chối (cả lệnh) khi một task mở khác đã attach đúng path đó, hoặc task đó đã khởi động
  và path nằm trong `fileScope` của nó; `fileScope` của task chưa chạy không chặn. `execution-guard` nhờ vậy giữ task
  chạy inline thay vì dừng hoặc rơi về worktree. `--detach` không gỡ path khỏi `fileScope`: file
  còn bẩn thì guard sẽ dừng vì nó, nên gỡ luôn bằng `--file-scope`.
  `--attach`/`--detach` lặp được; mọi lần lặp gộp với dạng CSV, nên `--attach A,B --attach C`
  bằng `--attach A,B,C`.
- **State transition:** metadata thường không đổi `status/step`. Đổi preset chỉ được phép
  trước khi workflow bắt đầu: đổi sang `full` đặt `step=draft`; đổi từ `full` sang preset
  rút gọn đặt `step=ready`; `revision++`.
- **Approval:** không. Engine chỉ cho đổi preset khi task vẫn ở `step=draft` hoặc `step=ready`;
  từ `discuss` trở đi phải tạo task mới nếu cần đổi hình dạng quy trình.
- **Artifacts:** cập nhật `state.json`, ghi event `task_updated`.
- **Resume:** không liên quan.
- **Failure:** enum sai, dependency không tồn tại hoặc tạo chu trình → từ chối.
- **Example:** `/axon:task update TASK-003 --owner minh --file-scope "src/search/**"`

### `/axon:task list`
- **Purpose:** liệt kê task để xem/chọn.
- **Syntax:** `/axon:task list [--open] [--status <s>] [--owner me] [--ready] [--all] [--archived] [--interactive] [--json]`
- **Preconditions:** nếu chưa có `.planning/`, hỏi người dùng có muốn init.
- **State transition:** mặc định không. Với `--interactive`, chỉ cập nhật `activeTaskId` sau
  khi người dùng chọn.
- **Approval:** `--interactive` bắt buộc người dùng chọn; không âm thầm chọn task đề xuất.
- **Artifacts:** đọc `state.json` (và `archive/` nếu `--archived/--all`).
- **Resume:** không liên quan.
- **Failure:** người dùng từ chối init → dừng, không tạo file.
- **Behavior:** mặc định tương đương `--open`, với `open = active|blocked|paused|failed`.
  `--ready` chỉ hiện task có `status=active, step=ready`. `--json` không mở prompt tương tác.
- **Example:** `/axon:task list --ready` →

  ```text
  ID        STATUS   STEP        OWNER    TITLE
  TASK-003  active   ready       —        Cải thiện tìm kiếm
  Đang chọn: TASK-001 · Gợi ý tiếp theo: TASK-003
  ```

### `/axon:task show`
- **Purpose:** xem chi tiết một task.
- **Syntax:** `/axon:task show <task-id>`
- **Preconditions:** task tồn tại.
- **State transition:** không.
- **Approval:** không.
- **Artifacts:** đọc `tasks/TASK-xxx/{task.md,summary.md,progress.json}` + mục index.
- **Resume:** không liên quan.
- **Failure:** task-id không tồn tại → báo lỗi + gợi ý `/axon:task list`.
- **Example:** `/axon:task show TASK-001`

### `/axon:task status`
- **Purpose:** cho biết vị trí hiện tại và bước kế.
- **Syntax:** `/axon:task status [task-id | --all]`
- **Preconditions:** nếu chưa có `.planning/`, hỏi người dùng có muốn init.
- **State transition:** không (read-only).
- **Approval:** không.
- **Artifacts:** đọc `state.json` + `summary.md`/`progress.json` của task liên quan.
- **Resume:** đây là điểm khởi đầu để tiếp tục.
- **Failure:** người dùng từ chối init → dừng. Nếu không có active task hoặc người dùng
  không nhớ task, tự chuyển sang bộ chọn `/axon:tasks`.
- **Example:** `/axon:task status --all`

### `/axon:task select`
- **Purpose:** đặt task đang chọn cho các lệnh sau.
- **Syntax:** `/axon:task select <task-id>`
- **Preconditions:** task tồn tại, `status ∉ {completed, cancelled}`.
- **State transition:** `activeTaskId=task-id`; `revision++`.
- **Approval:** không.
- **Artifacts:** cập nhật `state.json`.
- **Resume:** không liên quan.
- **Failure:** task đã kết thúc → từ chối, gợi ý task active.
- **Example:** `/axon:task select TASK-002`

### `/axon:task next`
- **Purpose:** gợi ý (và tùy chọn tự chọn) task nên làm tiếp.
- **Syntax:** `/axon:task next [--select] [--context <id>]`
- **Preconditions:** có task `active`.
- **State transition:** mặc định không đổi (chỉ gợi ý); với `--select` thì như `/axon:task select`.
- **Approval:** không.
- **Artifacts:** đọc `state.json` + `runtime/leases/`.
- **Resume:** không liên quan.
- **Failure:** không có task đủ điều kiện → báo "không có task ready".
- **Thuật toán chọn (theo thứ tự):** (1) `status=active ∧ step=ready`; (2) mọi `dependsOn` đã
  `completed`; (3) không bị lease bởi session khác; (4) `priority` cao trước; (5) `createdAt`
  cũ trước; (6) hòa thì theo task-id tăng dần.
- **Example:** `/axon:task next --select`

### `/axon:task continue`
- **Purpose:** chọn hoặc tiếp tục một task mà không tự chạy bước workflow kế tiếp.
- **Syntax:** `/axon:task continue [task-id] [--resume]`
- **Preconditions:** task tồn tại và chưa terminal. Nếu thiếu ID, mở cùng bộ chọn như `/axon:tasks`.
- **State transition:** đặt `activeTaskId`; nếu task `paused|blocked|failed`, chỉ chuyển về
  `active` sau khi validator xác nhận dependency/blocker đã được xử lý và người dùng đồng ý;
  giữ nguyên `step`.
- **Approval:** task `paused|blocked|failed` cần `--resume` sau khi xác nhận blocker đã xử lý.
- **Artifacts:** cập nhật `state.json`; đọc `summary.md`, `progress.json`; ghi event resume.
- **Resume:** in Goal, Completed, Remaining, Risks và `Next command`.
- **Failure:** task terminal → từ chối và gợi ý `/axon:task list --open`.
- **Example:** `/axon:task continue TASK-001`

### `/axon:task pause` · `/axon:task resume`
- **Purpose:** tạm dừng / tiếp tục một task.
- **Syntax:** `/axon:task pause <task-id>` · `/axon:task resume <task-id>`
- **Preconditions:** pause: `status=active`. resume: `status∈{paused,blocked,failed}` và điều
  kiện tiếp tục đã được xác nhận.
- **State transition:** pause: `active→paused` (giữ `step`). resume: `paused→active` tại `step`
  đã lưu; tương tự cho `blocked/failed`; `revision++`.
- **Approval:** không (non-force). `--force` vẫn bắt buộc confirm trước CLI.
- **Artifacts:** cập nhật index; resume đọc `summary.md`/`progress.json` để khôi phục ngữ cảnh.
- **Resume:** chính là `/axon:task resume`. After resume succeeds: thiếu/invalid `nextCommand` →
  fail closed; lifecycle step → load `commands/<step>.md` ngay (No second next-action menu); không
  phải lifecycle → next-action choice như các subcommand khác.
- **Failure:** sai `status` → từ chối.
- **Example:** `/axon:task pause TASK-001`

### `/axon:task end`
- **Purpose:** chốt phiên trong một lệnh — gói lại mọi task mà context này đang giữ lease/claim
  trước khi rời phiên.
- **Syntax:** `/axon:task end [<task-id> ...] [--note "<text>"] [--artifact <path>]... [--dry-run]`
- **Preconditions:** cần `--context <session>` khi không truyền task id nào.
- **State transition:** với mỗi task đang giữ: dừng run đang chạy → ghi `## Handoff` +
  checkpoint `handoff` → `pause` → giải phóng lease → giải phóng claim, đúng thứ tự đó. Task
  không active (paused/blocked/failed) giữ nguyên status, không pause, nhưng lease/claim của
  chính context này vẫn được giải phóng. Task bị
  context khác lease/claim, hoặc lease không đọc được, bị bỏ qua và giữ nguyên; không có
  `--context` thì mọi task còn lease sống cũng bị bỏ qua. Task được gọi đích danh mà không có
  giữ gì vẫn được `end` bình thường.
- **Approval:** không, light action (resume đảo ngược được).
- **Artifacts:** thu artifact ngoài `.planning` (brief/report của subagent) vào `--artifact`.
- **Failure:** engine không bao giờ tự nhận đã dừng được subagent của host — việc đó phải liệt
  kê tay trong `--note`.
- **Example:** `/axon:task end --context claude:abcd1234`

### `/axon:stop`
- **Purpose:** kết thúc cả phiên trong một lệnh (TASK-503): dừng việc đang chạy, ghi hết vào task
  (chưa có thì tạo một task), lưu file của phiên, rồi `end`. Không ghi memory của host.
- **Syntax:** `/axon:stop [--note "<text>"] [--dry-run]`; câu tự nhiên "dừng", "để làm sau",
  "kết thúc phiên", "stop", "wrap up" cũng được router đưa về đây.
- **Các bước:** (1) preflight `--context`; (2) đọc trạng thái **trước** rồi dừng mọi subagent, lệnh
  chạy nền, workflow, monitor, run AXON/cloud của phiên; (3) kiểm kê repo, file của phiên, file lẫn
  thay đổi của phiên khác, việc dở; (4) task đang giữ thì ghi vào, chưa có mà còn việc dở thì tạo
  **một** task; (5) task xong đủ cổng → `/axon:ship`, chưa xong → `wip push` (commit đúng file của
  phiên lên nhánh `wip/<nhánh task>` và push, không MR, không merge, không force; file dùng chung thì
  đưa patch `git diff HEAD -- <file>` chỉ chứa phần của phiên); (6) bài học theo luật của repo;
  (7) handoff: đã xong, đang chờ ai, **bước tiếp theo**, giả định, việc đang chạy, file; (8)
  `end --context` + tóm tắt kèm lệnh resume.
- **Engine verb mới:** `wip push TASK-NNN --path <p>... [--patch <file>] [--branch <b>]
  [--remote <r>] [--dry-run] [--json]` — dựng commit `wip(TASK-NNN): <tên>` bằng index tạm (không đụng
  HEAD, index, working tree) trên chuỗi riêng `wip/<nhánh task>` (nối lần WIP trước, hoặc mốc của
  task, không bao giờ nối checkpoint cục bộ), chỉ đúng file đã nêu + file trong patch; từ chối file
  sạch, file task khác đang giữ, task chạy ở worktree, `--branch` không bắt đầu bằng `wip/`; remote
  lệch thì báo lỗi kèm lý do của git chứ không force; chạy lại khi không có gì mới thì không ghi gì;
  `--dry-run` kiểm patch áp được: có ghi object git (blob, tree) và có thể fetch, nhưng không đổi
  state hay ref nào; `show` có dòng `WIP push`.
- **Approval:** không, light action.
- **Example:** `/axon:stop` rồi phiên sau `/axon:task resume TASK-NNN`.

### `/axon:task cancel`
- **Purpose:** hủy một task.
- **Syntax:** `/axon:task cancel <task-id> --reason "<reason>"`
- **Preconditions:** `status ∉ {completed}`.
- **State transition:** `→cancelled`, `result=cancelled`, lưu `cancelReason`; giải phóng lease;
  `revision++`.
- **Approval:** cancel luôn phải confirm với preview task/branch/commit/lease, kể cả chưa có commit.
  Lựa chọn exact trả về ủy quyền một lần; không hỏi generic lần hai.
- **Artifacts:** cập nhật index; **không** tự xóa nhánh/worktree (đề xuất dọn ở `/axon:ship discard`).
- **Resume:** không (đã kết thúc).
- **Failure:** đã `completed` → từ chối.
- **Example:** `/axon:task cancel TASK-004 --reason "trùng TASK-002"`

### `/axon:task block` · `note` · `log`
- **Purpose:** quản lý blocker và audit timeline.
- **Syntax:** `/axon:task block TASK-NNN --reason "<reason>"` ·
  `/axon:task note TASK-NNN "<message>" [--by <id>]` ·
  `/axon:task log TASK-NNN [--limit N] [--json]`

### `/axon:task history`

- **Syntax:** `/axon:task history TASK-NNN [--full] [--json]`
- Tổng hợp lịch sử dễ đọc từ metadata, summary, progress, events, approvals, journal và execution
  runs. Mặc định chỉ hiện các mốc chính; `--full` hiện audit chi tiết cùng UTC; `--json` xuất dữ
  liệu máy đọc.
- Giờ trong output text của state CLI (`show`, `list`, `report`, `log`, thông báo claim) hiện theo
  múi giờ của máy, dạng `2026-09-12 08:02:03 +07` (tôn trọng `TZ`). File trạng thái, sổ sự kiện
  và mọi output `--json` vẫn giữ UTC (`...Z`) vì đó là hợp đồng cho máy đọc.
- Khác với `show` (trạng thái hiện tại) và `log` (raw machine events), `history` ghép toàn bộ nguồn
  thành một timeline thống nhất.
- Xuất file bằng shell: `/axon:task history TASK-1 --json > task-history.json`.
- **Behavior:** `block` đổi status thành `blocked`; `note` chỉ ghi event; `log` chỉ đọc.
- **Example:** `/axon:task block TASK-004 --reason "Waiting for API"`

### `/axon:task archive`
- **Purpose:** chuyển task đã kết thúc ra khỏi index active.
- **Syntax:** `/axon:task archive <task-id> [--force]`
- **Preconditions:** `status ∈ {completed, cancelled}`.
- **State transition:** gỡ khỏi `tasks[]`, ghi vào `archive/`; `revision++`.
- **Approval:** archive và `--force` luôn phải confirm. Preview task, trạng thái terminal, phụ thuộc
  và tác động force; lựa chọn exact trả về ủy quyền đúng mutation một lần.
- **Artifacts:** di chuyển mục index sang `archive/`; hồ sơ `tasks/TASK-xxx/` giữ nguyên.
- **Resume:** không liên quan.
- **Failure:** task chưa kết thúc → từ chối; còn task open phụ thuộc → từ chối nếu thiếu `--force`.
- **Example:** `/axon:task archive TASK-004`

---

## B. Lệnh quy trình

### `/axon:discuss`
- **Purpose:** làm rõ thiết kế và viết spec cho task đã tồn tại.
- **Syntax:** `/axon:discuss [task-id]`
- **Preconditions:** task có `status=active`, `step ∈ {draft, discuss}`.
- **State transition:** nếu task ở `draft`, chuyển `draft→discuss`; nếu đã ở `discuss`, resume
  tại chỗ và không transition lại. Khi spec được duyệt, task giữ ở `discuss`; `/axon:work` đưa sang `executing`, `/axon:plan` (opt-in) đưa sang `plan`.
- **Approval:** khi scope đã rõ, chính lời gọi `/axon:discuss` là xác nhận scope, command tự ghi
  `approval --gate scope --by user` rồi mới `draft→discuss` (không hỏi thêm); scope chưa rõ thì
  hỏi 1 lần rồi ghi. Sau đó cổng **design**+**spec** trước khi rời `discuss`.
- **Cloud (`only`, TASK-375):** spec do phiên cloud `spec-check` viết, command không tự soạn ở local; `QUESTIONS` > 0 thì hỏi người dùng mục `Open questions`.
- **Artifacts:** ghi `tasks/TASK-xxx/spec.md`; cập nhật `summary.md`, `events.jsonl`.
- **Resume:** ngắt giữa chừng → tiếp tục ở `step=discuss`, đọc `summary.md`.
- **Failure:** không có active/compatible task → hỏi chọn task phù hợp; không có task phù hợp
  → gợi ý `/axon:explore "<topic>"`. Không tự tạo task.
- **Example:** `/axon:discuss TASK-001`

### `/axon:clarify`
- **Purpose:** hỏi thêm để biến một câu yêu cầu thô thành brief/prompt có thể dùng lại; không tạo
  task và không viết spec.
- **Syntax:** `/axon:clarify "<one-sentence-request>"`
- **Preconditions:** request không rỗng; không yêu cầu task hoặc `.planning`.
- **State transition:** không thay đổi state.
- **Approval:** không có gate; command hỏi từng câu làm rõ và dừng khi đủ thông tin hoặc người dùng
  yêu cầu tổng hợp.
- **Artifacts:** không ghi file. Kết quả cuối là **Clarified Brief** trong conversation gồm title,
  intent, users, context, outcome, scope, non-goals, constraints, acceptance checks, open questions
  và reusable prompt.
- **Failure:** nếu cần so sánh phương án/trade-off sâu → chuyển `/axon:explore "<topic>"`; nếu đã
  đủ rõ và muốn tạo task → dùng `/axon:task new "<title>"` hoặc `/axon:do "<brief>"`.
- **Định tuyến sau brief:** chọn theo thang kích thước mềm (`axon:interaction-contract`
  § *Soft size taxonomy (routing hint)*) và nói rõ mức đã chọn: `tiny` → `/axon:quick`,
  `small` → `/axon:work`, `medium` → `/axon:do` hoặc `/axon:task new`, `large` →
  `/axon:task new` rồi `/axon:work TASK-NNN`. Phân vân giữa `small` và mức có task thì gợi ý
  `/axon:work` trước. Chỉ gợi ý, không tự đổi lệnh.
- **Example:** `/axon:clarify "Thêm command hỗ trợ mô tả yêu cầu trước khi viết spec"`

AXON không có lệnh viết nội dung, tạo ảnh, tài liệu sản phẩm/giải pháp hay slide.

### `/axon:explore`
- **Purpose:** khám phá một ý tưởng mới độc lập với task đang active.
- **Syntax:** `/axon:explore "<topic>"`
- **Preconditions:** topic không rỗng; không yêu cầu task. Trước mọi outcome có ghi (tạo task, gắn
  vào task, lưu note) phải chạy `preflight --context <id>` — verb `preflight` cấp cao nhất, không
  phải một action của `explore` (verb này chỉ có `commit-note`).
- **State transition:** không thay đổi state trong lúc thảo luận.
- **Approval:** người dùng duyệt kết luận và chọn kết quả cuối.
- **Artifacts:** chỉ ghi khi người dùng chọn: `spec.md` của task mới/task có sẵn, hoặc
  `.planning/research/explorations/YYYY-MM-DD-<slug>.md`. Với `Create multiple tasks`: một note
  chung ở đúng đường dẫn đó (bảng ánh xạ task ↔ chủ đề ↔ ranh giới) **cộng** một `spec.md` riêng
  cho từng task được tạo — note và spec không còn loại trừ nhau. Các task cùng cụm trong một repo
  dùng chung label (`--labels <cluster-slug>`), không dùng chung `--external-ref` (alias duy nhất
  mỗi repo); cần gắn ticket cho mọi task thì mỗi task một ref có hậu tố (`IOT-1`, `IOT-1-LIB`).
  `update --external-ref ""` xoá alias. Khi lưu project note (hoặc note
  chung multi-task), agent phải gọi `explore commit-note research/explorations/YYYY-MM-DD-<slug>.md`
  ngay trong cùng lượt ghi để commit vào repo git `.planning` (push theo `planningSync`); không để
  file thành residue chờ mutation sau.
- **Cloud:** khi gate trả `cloud`, ghi một dòng (cloud, provider, model, effort, session) cùng phần
  findings trong note khám phá.
- **Resume:** nếu chưa chọn kết quả thì chưa có thay đổi bền vững; project note có thể dùng lại
  cho lần sau.
- **Failure:** không chốt được hướng → không tạo task và không ảnh hưởng active task.
- **Outcomes:** `Create a new task` · `Attach to an existing task` · `Save as a project note` ·
  `Create multiple tasks` · `Implement with /axon:work` · `Tiny fix with /axon:quick` · `Discard`.
  Hai outcome ngay trước `Discard` **không tạo task**: explore giao brief gọn cho `/axon:work`
  (hoặc `/axon:quick` khi việc thật sự thuộc mức `tiny`) rồi chạy tiếp ở đó. `/axon:quick` chỉ
  được đưa ra khi kết luận vừa giới hạn cứng 3 phút / 3 file; không vừa thì bỏ hẳn khỏi menu và
  lùi về `/axon:work`.
- **Thứ tự menu:** sắp theo thang kích thước mềm trong `axon:interaction-contract`
  § *Soft size taxonomy (routing hint)* — chỉ đổi thứ tự/ẩn bớt, không tự chọn hộ.
- **Example:** `/axon:explore "Should we replace REST with GraphQL?"`

### `/axon:plan`
- **Purpose:** biến spec thành kế hoạch theo bước.
- **Syntax:** `/axon:plan [task-id] [--skip-research] [--refresh-research] [--skip-plan-review]`
- **Preconditions:** `step = plan`; có `spec.md`.
- **State transition:** khi plan được duyệt → `step=ready`.
- **Approval:** lời gọi/task selection ủy quyền routine plan authoring + approval; không có confirm
  plan chung. Research fresh tự reuse; research hết hạn mới hỏi `Reuse`/`Refresh`. `--skip-research`
  và `--refresh-research` chốt sẵn nên bỏ qua câu hỏi. Nếu test strategy còn `ask`, lựa chọn
  auto/manual đồng thời ủy quyền plan chính xác, không hỏi lần hai.
- **Policy check trước review:** ngay sau khi lưu `plan.md` và **trước** khi dispatch reviewer, lệnh
  chạy `policy check --when plan.before:approve`; bị `block` thì sửa plan rồi chạy lại, chưa tốn
  vòng review (sửa sau review làm đổi `sha256` của plan và mất kết quả review). Engine vẫn kiểm lại
  lúc `approval --gate plan`.
- **Vòng review kế hoạch:** sau khi lưu `plan.md`, trước khi ghi `plan=approved`, lệnh hỏi rule
  `plan.review` (scope registry ở [09-command-flows.md](09-command-flows.md)): không có rule thì
  preset `full` bắt buộc dispatch agent `plan-reviewer` đọc `spec.md`+`plan.md` và chạy thử mọi
  lệnh/đường dẫn kế hoạch nhúng; `fast-track`/`debug` bỏ qua. Có Critical thì dừng lại, không ghi
  gate. `--skip-plan-review` (hoặc host không dựng được subagent) chỉ đi tiếp khi người dùng đồng ý
  và bản ghi mang `--by user` — engine từ chối một agent tự ghi bỏ qua. Cổng này nằm ở engine
  (`approval --gate plan`), fail-closed, không phụ thuộc host có đọc đoạn văn này hay không.
- **Cloud (`only`, TASK-375):** kế hoạch do phiên cloud `plan-author` viết; mỗi lần sửa sau `CHANGES` là một phiên mới.
- **Test strategy:** nếu `testStrategy=ask` (mặc định), `/plan` hỏi **một lần** chọn `auto` (TDD + tự
  chạy test) hay `manual` (tự test tay, không auto-chạy — đỡ tốn token), lưu lại rồi mới viết plan;
  đã là `auto`/`manual` thì không hỏi lại. Plan được tạo theo chiến lược đã chọn.
- **Artifacts:** đọc `spec.md` (+ `codebase/`); có thể ghi `research`; ghi `plan.md`, `summary.md`.
- **Research:** bậc R0 dùng `research recall --topic <slug>` của skill tra cứu chung
  ([03-workflows.md §15](03-workflows.md)), nên nó thấy cả lượt tra thực hiện ngoài `/axon:plan`.
  `RESEARCH-INDEX.json` vì thế có **hai người ghi** — lệnh này và `research log`; `tasks[]` hợp
  nhất chứ không thay thế, nên một row mình không ghi là bình thường, không phải hỏng.
- **Resume:** đọc `plan.md` dở (nếu có) + `summary.md`.
- **Failure:** thiếu spec → từ chối, quay `/axon:discuss`.
- **Example:** `/axon:plan TASK-001 --skip-research`

### `/axon:execute`
- **Purpose:** thực thi kế hoạch của task (đơn hoặc nhiều task song song).
- **Syntax:** `/axon:execute [task-id ...] [--parallel N] [--inline] [--cloud] [--approval <mode>] [--budget <preset>] [--ready]`
- **Preconditions:** `step ∈ {ready, executing}`; có `plan.md` (trừ preset fast-track/debug);
  dependency hoàn tất và không có foreign lease còn hiệu lực. Skill `executing-tasks` tự
  acquire/heartbeat/release lease trước và trong lúc thực thi.
- **Commit lạ trên default branch (inline):** người dùng xác nhận các commit không phải của task
  bằng `workspace accept-base TASK-NNN --commit <sha> --by user`. `--commit` lặp được hoặc nhận
  danh sách cách nhau bằng dấu phẩy (TASK-487); một SHA sai thì không ghi SHA nào.
- **State transition:** `step=executing` khi chạy; thực thi hết + rà soát per-task đạt → `step=review`.
- **Approval:** lời gọi, flag hoặc lựa chọn task ủy quyền đúng dispatch; preview luôn được
  hiển thị nhưng không có confirm chung lần hai. `beforeExecute` nhận lại authorization đó; nếu
  `approvalMode=manual` thì vẫn dừng ở các checkpoint mới sau mỗi subtask. Chế độ nhiều task
  (`--ready`/nhiều id) dùng đúng tập multi-select đã chọn (xem
  [§ multi-task preview](#multi-task-preview)).
- **Hai trục tách rời: mode và placement đều không hỏi — trừ một trường hợp: còn file bẩn chưa
  attach mà AI không xác định được là của task.**
  *Mode* trả lời **ai viết**: `inline` (chính phiên hiện tại) hay `subagent`/`parallel` (phái
  agent con). Mặc định `inline`; command tự leo lên `subagent` khi plan đủ lớn và **nói ra lý do
  một dòng**. `--inline`/`--parallel N` và rule `execute.mode` `op=lock` vẫn thắng.
  `--cloud` (một task, chỉ Claude Code) giao việc viết code cho một session cloud; mode này không
  bao giờ được chọn tự động trừ khi `execute.cloud` là `only` (hoặc `prefer` khi đủ điều kiện); mặc
  định `off`. Dưới `only`, `--inline` và `--parallel N` bị dừng. Đặt bằng [`/axon:cloud`](#axoncloud), host phải đạt kiểm tra năng lực (xem
  [12-rules-engine.md](12-rules-engine.md) § Mode `cloud`).
  *Placement* trả lời **code nằm ở đâu**, do engine quyết (xem
  [§ execution-guard](#execution-guard-placement)). Ánh xạ cũ `inline → default branch` giờ chỉ
  còn là **mặc định**: một task `inline` nằm trong worktree là hợp lệ và bình thường — bạn vẫn tự
  viết code, chỉ là viết trong worktree của task.
- **Artifacts:** đọc `plan.md`; ghi `progress.json`, `summary.md`, `events.jsonl`; mã vào đúng
  branch đã lưu ở `task.workspace.branch` (hình dạng theo `git.branchTemplate`, mặc định
  `{account}/{tool}/{id}-{slug}`; task cũ có thể dùng `task/TASK-NNN-*`) trong worktree riêng —
  trừ khi placement là `default-branch`: khi đó **toàn bộ task là diff chưa commit trong checkout
  chính**, và mỗi `progress` chỉ ghi một checkpoint commit lên nhánh task (default branch không hề
  nhúc nhích). Nhánh task chỉ thành commit thật ở `/axon:ship` qua `ship materialize-inline`.
  Checkpoint ghi không được thì `progress` in
  cảnh báo `[axon] inline checkpoint …` ra stderr (exit code vẫn 0) và command nhắc lại cho bạn ít
  nhất một lần mỗi run. **Không** merge vào base (việc đó dành cho `/axon:ship`).
- **Resume:** đọc `progress.json`, bỏ qua subtask `completed`; tiếp ở subtask dang dở.
- **Failure:** subtask hỏng → ghi `failReason`, đặt `blocked` nếu cần; **không** tiến sang review.
- **Example:** `/axon:execute TASK-001 --approval checkpoints`

Bounded autonomous execution:

```text
/axon:execute TASK-001 --autonomous --until review --max-attempts 3 --timeout 45m
```

Luồng tự tiếp tục trong phạm vi đã duyệt, cập nhật progress mỗi vòng và dừng tại review,
blocker, timeout, vượt scope hoặc hết số lần thử. Runtime lưu `runId`, deadline và attempt
counter trong `.planning/runtime/runs/TASK-NNN.json`; mỗi attempt phải được CLI chấp nhận.
Không tự chạy `/ship`. Lõi execute (lease, bounded run, isolation, dispatch, progress, failure)
nằm trong skill `executing-tasks`, dùng chung với `/axon:orchestrate` — không nhân bản logic.
`--budget` điều chỉnh nghi thức kiểm tra trong cả inline và subagent; xem mục 6 của
[Ngữ cảnh & token](08-context-and-token.md). Engine giữ gates/evidence và giới hạn run;
không enforce chất lượng model hay hứa tiết kiệm token tự động.

### `/axon:review`
- **Purpose:** rà soát task — mặc định rà soát toàn nhánh (cổng chuyển sang `ship`), hoặc rà soát
  **độc lập đa góc nhìn** (`--independent`, chỉ đọc, không đổi state). Ngoài ra rà soát được **MR
  đang mở trên server** (`--mr`), thường là MR của đồng nghiệp nên không có task ở máy mình.
- **Syntax:** `/axon:review [task-id] [--mr <id|url>] [--independent] [--perspective code|qa|workflow|ux|product] [--all] [--test|--no-test] [--json]`
- **Cloud (`only`, TASK-361):** review task đơn chạy bằng phiên cloud mới mỗi vòng; các cờ `--all`, `--mr`, `--loop`, `--independent`, `--perspective`, `--test` dừng với lý do.
- **Workspace hỏng (TASK-490):** `worktree validate` fail thì dừng và gợi ý `nextCommand` của
  payload. Ở `step=review`/`ship` lệnh đó là `/axon:task show`, vì preflight của `/axon:execute`
  chỉ nhận `ready,executing`.
- **Preconditions:** `step = review` — **chỉ** cho đích task. Đích MR không cần task, không cần
  lease, và chạy được cả khi workspace chưa có `.planning`.
- **Chọn đích:** gọi trần hoặc kèm `task-id` → đích task (hành vi cũ, không đổi). Đích MR chỉ bật
  khi được gọi tên: cờ `--mr`, dán URL MR, hoặc nói rõ bằng lời. Không suy diễn theo ngữ cảnh;
  `--mr` đi kèm `task-id` bị từ chối vì hai đích loại trừ nhau.
- **State transition:** rà soát toàn nhánh: đạt → `step=ship`; có vấn đề Critical/Important →
  `step=executing` (làm lại). `--independent` **không** đổi state.
- **Approval:** rà soát toàn nhánh là cổng chất lượng. **Không còn approval `beforeShip`** — khi
  review sạch, ghi **evidence review** (`evidence … record --kind review --status PASS`) rồi chuyển
  `review → ship`; engine chặn nếu review **hoặc** verify evidence stale/thiếu. Người dùng vẫn quyết
  kết cục ở `/axon:ship`. `--independent` không cần approval (read-only); khi người dùng chọn tạo
  follow-up task hoặc lưu report, lựa chọn đó ủy quyền đúng routine mutation và preview chỉ để minh
  bạch, không hỏi confirm chung lần hai. Xem [11 — Evidence](11-evidence-and-default-branch.md).
- **Đường sạch tự chạy verification:** khi verdict không có Critical/Important, `/axon:review`
  chạy verification ngay trong cùng lượt và ghi **cả hai** evidence (`review` + `verify`) trên cùng
  `headSha` trước khi hỏi `userReadiness` — không hỏi thêm câu nào. Đường có Critical/Important giữ
  hành vi cũ: xem trước fix, không chạy suite.
- **Một câu cho cả readiness lẫn ship:** khi `ship.level` đã được rule khóa hoặc đặt mặc định,
  câu `userReadiness` có thêm lựa chọn đầu "Sẵn sàng + ship L3 → main (bump theo đề xuất, MR +
  auto-merge)". Chọn lựa chọn này thì AXON ghi readiness, chuyển sang `ship` và gọi `/axon:ship`
  luôn. Ship coi lựa chọn đó là sự cho phép (`returned-choice`) nên không hỏi lại. Ship chỉ hỏi lại
  khi có điều mà câu kia chưa nêu: base đổi, có conflict, evidence cũ, `policy propose` báo
  `needs-confirmation`/`block`/`decisionIssues`, hoặc `canMerge:false`. Effect không có proposer
  mà đã có standing authorization (ví dụ `check-release-manifest`, `docs-in-sync`) không làm ship
  hỏi lại.
  Gọi `/axon:ship` trực tiếp thì vẫn có 1 câu xác nhận như cũ.
- **Rà soát độc lập (`--independent`):** read-only, không journal/transition/planning-git commit.
  `--perspective` chọn một góc, `--all` dispatch cả 5 góc song song; mỗi góc dùng subagent
  `code-reviewer` mới chỉ nhận artifact nguồn (spec/plan/diff/tests/progress/events/journal/
  summary), không nhận kết luận của người implement. 5 góc nhìn: `code` (logic/edge/security/
  compat), `qa` (success-fail/recovery/retry/dữ liệu cũ/JSON contract), `workflow` (ordering
  preview/auth/mutation, resolver, lease, journal), `ux` (menu, copy tiếng Việt, empty/error
  state), `product` (đúng yêu cầu, bước thừa, workflow thiếu). Verdict: `PASS` ·
  `PASS WITH WARNINGS` · `CHANGES REQUIRED`. `--json` chỉ xuất JSON. Lưu report:
  `<literal-axon-root>/scripts/axon-state.cmd --repo . review TASK-NNN save --perspective <literal-perspective> --verdict <literal-verdict>`
  (timestamped, không ghi đè);
  liệt kê: `review TASK-NNN list --json`.
- **Rà soát MR (`--mr`):** chạy hai tầng, có cổng ở giữa. **Tầng 1** lấy metadata MR
  (`glab mr view … --output json`), fetch ref MR về mà không checkout, rồi review diff
  `merge-base(origin/<đích>, head-MR)..head-MR` bằng subagent `code-reviewer`; tiêu đề + mô tả MR
  đóng vai `spec.md` mà MR không có. **Cổng:** có Critical thì dừng luôn, không dựng worktree,
  không chạy test — MR chắc chắn phải sửa nên chạy suite hàng chục phút không đổi kết luận.
  **Tầng 2** dựng worktree tạm detached tại head MR, merge nhánh đích vào đó (chạy test trên bản
  **đã gộp**, vì nhánh MR có thể xanh một mình mà vỡ khi gộp), hỏi xác nhận lệnh test **một lần mỗi
  lần review** — chạy suite của MR là chạy code chưa duyệt của người khác — rồi dọn worktree trên
  **mọi** đường ra. Xung đột merge không phải lỗi công cụ mà là một finding. `--no-test` bỏ tầng 2,
  `--test` ép chạy. Verdict luôn nói rõ test **đã chạy hay chưa**. Ghi kết quả lên MR sau khi
  preview toàn bộ và xác nhận một lần: mỗi finding một comment neo `file:line`
  (`glab mr note create … --file … --line …`) cộng một comment tổng kết
  (`--resolvable=false` để không chặn luật "phải resolve hết thread"). **Không** approve, không
  request-changes, không merge, không sửa code MR, không đụng task state. Đường GitLab (`glab`) đã
  nghiệm thu; đường GitHub (`gh`) viết theo cùng hợp đồng nhưng **chưa chạy thật**. Host khác
  gitlab.com/github.com → dừng và nói rõ repo không có forge.
- **Artifacts:** rà soát toàn nhánh đọc diff toàn nhánh, ghi báo cáo vào `events.jsonl`, cập nhật
  `summary.md`. `--independent` chỉ ghi khi người dùng chủ động lưu report. `--mr` không ghi gì vào
  control plane; có thể chọn lưu report `.planning/reviews/mr-<iid>-YYYY-MM-DD.md`.
- **Resume:** chạy lại an toàn (read-only trên mã).
- **Failure:** không chạy được diff → báo lỗi, giữ `review`.
- **Example:**

  ```text
  /axon:review TASK-001
  /axon:review TASK-001 --independent --perspective qa
  /axon:review TASK-001 --independent --all
  /axon:review --mr 42
  /axon:review --mr 42 --no-test --all
  ```

### `/axon:verify`
- **Purpose:** kiểm chứng thay đổi bằng cách chạy thật (test/lint/build). **Hai vai, không phải
  một bước vòng đời**: chạy trong lúc đang code (`step=executing`) để biết sớm cái gì vỡ, và làm
  bước vá khi engine báo `waitingOn=stale-evidence` trỏ về đây. Đường đi ship thường không gọi tay
  lệnh này — `/axon:review` đã tự chạy verification trên đường sạch.
- **Cloud (`only`, TASK-361):** task đơn chạy verify bằng phiên cloud `--purpose verify`, ghi `--checks "<evidenceChecks>"`; `--changed` dừng với lý do.
- **Syntax:** `/axon:verify [task-id] [--changed]`
- **Preconditions:** không (an toàn mọi `step`).
- **State transition:** không.
- **Approval:** không.
- **Evidence:** khi verify PASS cho task đã chọn, ghi **evidence verify**
  (`evidence … record --kind verify --status PASS --checks test,lint,build`) để `/ship` tin được mà
  không chạy lại suite. `--changed` (không task) không ghi evidence.
- **Artifacts:** đọc phạm vi qua `git diff`; không ghi control plane (chỉ ghi `events.jsonl` nếu gắn task).
- **Resume:** không liên quan.
- **Failure:** báo đạt/không kèm bằng chứng; không tuyên bố thành công khi chưa chạy.
- **Example:** `/axon:verify TASK-001 --changed`

### `/axon:ship`
- **Purpose:** hoàn tất và quyết định tích hợp theo **cấp độ ship** (L0–L3).
- **Syntax:** `/axon:ship [task-id]`
- **Preconditions:** `step = ship`.
- **State transition:** **tin evidence còn tươi — không chạy lại toàn bộ test một cách mù quáng.**
  Đọc `evidence TASK-NNN status` trước: fresh → bỏ qua re-verify (review + verify đã PASS trên đúng
  commit này); stale → **không ship**, route về phần stale (`verify`/`review` chạy lại; `base` →
  default branch đã tiến, preview old/new base + rebase/merge và confirm base-movement chính xác
  trước mutation, dựng integration candidate, rồi review/verify lại). Engine cũng chặn `→ ship`
  khi stale (kể cả `--force`). Sau đó chọn kết cục theo **bảng kết cục `/axon:ship`**
  ([04 §6](04-task-management.md#6-ma-trận-chuyển-trạng-thái)): merge-local → `completed/done/merged`;
  pr-merged → `completed/done/merged`; open-pr → `active/ship` (lưu `prRef`); keep → `active/ship`;
  discard → `cancelled/ship/discarded`.
- **Code đã lên default branch ngoài luồng MR (TASK-485/532):** hai lối ra, không lệnh mới, cùng
  cần `userReadiness` đã duyệt hoặc `--by user`, chạy được từ `step` review hoặc ship và bắn
  `ship.l3` như pr-merged.
  - Task inline mà commit của chính nó đã push thẳng lên default:
    `ship TASK-NNN --outcome landed --commit <sha-đủ-40> --by user` (lặp `--commit` hoặc danh
    sách phẩy). Mỗi sha phải là tổ tiên của `<remote>/<default>` vừa fetch, mới hơn
    `preExecuteHeadSha`, và cả bộ nằm trên một dòng lịch sử. Ghi `shipGate.gateKind=landed`
    + `landedProof.commits`; `default_branch_code_commit_detected` do chính các commit đó gây ra
    không chặn. Commit không phải việc của task thì vẫn dùng `workspace accept-base`.
  - MR/PR provider đã merge trước khi AXON ghi create-mr/open-pr:
    `ship TASK-NNN --outcome pr-merged --pr-ref <url> --provider-state merged`. Engine hỏi provider:
    phải `merged`, target là default, merged sha nằm trong `<remote>/<default>`, head khớp nhánh
    task nếu nhánh còn. Ghi `shipGate.externallyMerged=true`, không chạy bump của create-mr.
- **Cấu hình per-repo (`<repo>/.planning/config.json`):** nhánh mặc định canonical là
  **`project.defaultBranch`** (xem [11](11-evidence-and-default-branch.md)); chưa có thì đưa
  candidate vào đúng preview ship và lựa chọn trả về xác nhận cả target + action một lần, rồi mới
  ghi. Section `ship` khai báo hành vi finish; thiếu thì mặc định không bump version,
  `defaultLevel=L1`.
  - `versionBump` — `{ "enabled": bool, "file": "package.json", "field": "version" }`; bật thì gợi
    ý cấp semver theo `task.type`, xác nhận trước khi bump.
  - `defaultLevel` — `"L0" | "L1" | "L2"` (mặc định `L1`), seed menu cấp độ ở bước finish.
  - `ship.defaultBranch` (cũ) chỉ còn là **candidate migration** cho `project.defaultBranch`.
- **Rule cấp project (`scope = ship.level`):** `/ship` gọi `policy enforce --scope ship.level`.
  Nguyên tắc: rule chỉ chọn giá trị ship; `lock`/`default` không cấp user authorization; nếu không có live exact choice
  thì vẫn phải confirm chính xác hành động high-impact đúng **một lần**. `forbid` ẩn mức bị cấm. Kết quả được carry
  thành `resolvedShipChoice`; không mở lại outcome/level ở skill downstream.
- **Đề xuất skill cục bộ:** khi từ 3 task đã ship gần đây có cùng `type(scope)` và file đổi trùng
  nhau, payload ship có thêm một dòng `skillProposal`. `skill-proposal check` xem ứng viên;
  `accept --slug <slug> --host <host>` chỉ trả preview. Skill đi qua task như mọi thay đổi: trong
  worktree của task, `--apply` thêm dòng trỏ vào `AGENTS.md` sau khi skill đã được duyệt và ghi, và
  từ chối chạy trên nhánh mặc định, `tmt/control` hoặc detached HEAD. `dismiss --slug <slug>` tắt hẳn ứng viên đó. Rule
  `ship.skillProposal=off` tắt toàn bộ.
- **Cấp độ ship (là các lựa chọn exact trực tiếp, không hỏi Finish rồi hỏi level lần hai):**
  - **L0** — bump version (nếu bật) + commit; **không** push, **không** tích hợp vào base.
  - **L1** — L0 + push nhánh task (mặc định).
  - **L2** — L1 + `merge --no-ff` vào `defaultBranch` + push.
  - **L3** — L1 + mở MR/PR vào `defaultBranch` (tool tự nhận diện theo remote: `glab`/`gh`), tự
    merge **nếu** platform cho phép; nếu không thì để MR/PR mở.
- **Approval:** resolve + authorize outcome/level/target **trước** commit, push, merge, MR/PR, ghi
  outcome hay mutation khác. Lựa chọn exact L2 chính là merge confirmation; lựa chọn exact L3 chính
  là MR/auto-merge confirmation; skill downstream không hỏi lại generic. Conflict, base mới dịch
  chuyển, hoặc xóa worktree dirty là tác động mới và phải confirm chính xác riêng.
- **Ngoại lệ duy nhất — `materialize-inline` chạy TRƯỚC authorization:** task chạy inline
  (`executionScope=default-branch`) được `ship materialize-inline` gom diff thành một commit trên
  nhánh task **trên checkout chính** ngay ở bước 2, trước khi bước 3 xin proposal. Lật
  `executionScope` sang `primary` (không tạo `.worktrees/TASK-NNN`). HEAD ở lại nhánh task đến hết
  create-MR; sau create-MR (và ship-commit nếu cần) engine trả HEAD về `project.defaultBranch`.
  Đây là hành động local thuần: không push, không merge, không đụng base, không gọi provider, và
  không giả định mức hay outcome nào. Bắt buộc phải đi trước vì proposal tính trên task inline chưa
  materialize là mù (`changedFiles` rỗng, `finalTaskHeadSha` bằng authorized base), mà `repoRoot`,
  `changedFiles` và `finalTaskHeadSha` đều đổi khi materialize — nên `proposalFingerprint` không
  bao giờ khớp cái `ship create-mr` tính lại sau đó. Bỏ qua materialize khi scope đã là `worktree`
  hoặc `primary`.
  Commit chỉ gồm `fileScope ∪ attachedPaths` (cộng các path chuỗi checkpoint đã mang), dựng bằng
  index riêng: file bẩn ngoài tập đó (việc của phiên khác) được để nguyên trong working tree, kể cả
  đang staged — không commit, không reset, không stash — và được liệt kê ở `leftDirty` (JSON) cùng
  một dòng cảnh báo. Task chưa có `fileScope` lẫn `attachedPaths` thì bị từ chối: attach file của
  task trước. Attach làm `fileScope` rộng ra nên evidence cũ stale: ghi lại review/verify và duyệt
  lại `userReadiness` ngay ở `step=ship` (không cần quay về review). Lưu ý `ship create-mr` vẫn đòi
  cây sạch, nên `leftDirty` phải được chủ của nó xử lý trước bước đó.
- **Nếu người dùng từ chối ở bước 3, "dừng" không có nghĩa là "y như cũ":** bước 2 đã commit diff
  lên nhánh task trên checkout chính và lật `executionScope` sang `primary` (không worktree). Không
  mất gì và không kẹt gì — chạy lại `/axon:ship TASK-NNN` khi nào sẵn sàng thì bước 2 tự bỏ qua.
  Muốn làm thêm trước đã thì phải đổi step **và** có lease: `/axon:execute` chặn ở
  `--steps ready,executing` còn task đang ở `step=ship` nên bị coi là `incompatible`. Đưa task về
  đúng thứ tự này: `transition TASK-NNN --to review`, rồi
  `lease TASK-NNN acquire --holder <session> --scope default-branch` (lease exclusive trên checkout
  chính; engine giữ `workspace.executionScope=primary`, không ghi đè về `default-branch`), rồi
  `transition TASK-NNN --to executing`, rồi `lease TASK-NNN release --holder <session>` để
  `/axon:execute` tự lấy lease của nó. Không cần `--force` ở bất kỳ chặng nào. Nếu một chặng lỗi và
  task kẹt ở `review` thì `transition TASK-NNN --to ship` đưa nó về đúng chỗ lúc từ chối. Tuyệt đối
  không dùng `mode switch --to inline` để quay lại: `materialize-inline` sau đó dừng ở
  `stale_evidence: userReadiness` (vì `enforce_ship_evidence` chạy trước bước kiểm branch); nếu nhánh
  task không gỡ được thì làm mới readiness xong, lần thử lại dừng tiếp ở `branch_already_exists`.
- **Artifacts:** cập nhật index (`status/result/prRef`), `summary.md`; chỉ `/axon:ship` được
  merge/PR/discard nhánh task; dọn worktree khi merge-local/discard.
- **Task-bound release effects:** run `policy check --when ship --task-id TASK-NNN` for generic ship effects, including L0/L2. The engine validates the execution checkout and uses it for payload `repoRoot` and process cwd; trusted executables remain sourced from the control repository.
- **L2 cleanup:** record `ship TASK-NNN --outcome merge-local` after merge/push and before removing the task worktree. Keep the checkout and branch intact until outcome validation succeeds.
- **Resume:** test đỏ hoặc ngắt → giữ `ship`, chạy lại được.
- **Failure:** test đỏ → chặn, liệt kê lỗi.
- **Example:** `/axon:ship TASK-001`

Với `open-pr` (hoặc L3 chưa merge được), task giữ `active/ship` và lưu `prRef`. Chạy lại
`/axon:ship` sẽ kiểm tra `prRef`: nếu MR/PR đã merge vào base thì ghi `pr-merged` →
`completed/done/merged`; nếu chưa thì tiếp tục hiển thị trạng thái chờ. `keep` (L0/L1, committed/
pushed nhưng chưa tích hợp vào base) luôn giữ `active/ship`.

**`ship reconcile-head TASK-NNN --after-rebase|--after-base-merge`** (TASK-183, TASK-431) — lệnh phục hồi hẹp cho đúng một
tình huống: sau khi `ship create-mr` đã ghi marker `shipGate` (`finalTaskHeadSha` cố định), MR bị
provider báo **conflict** (thường do một task khác cùng bump một dòng như version trong
`package.json` từ chung base), buộc phải rebase + force-push toàn bộ nhánh task trước khi merge lại
được — mọi SHA đổi, kể cả commit không conflict, vì cha đổi. `ship --outcome pr-merged` khi đó luôn
exit 4 `published-task-result-moved` vì head cục bộ khác `finalTaskHeadSha` cũ mãi mãi, dù code đã
merge thật.

`reconcile-head` **không** nới lỏng check SHA-exact mặc định (`require_current_published_task_result`
vẫn giữ nguyên cho mọi ship khác) — nó chỉ re-stamp marker sang head mới, và chỉ sau khi tự chứng
minh độc lập:
1. Provider (qua `prRef` đã ghi) xác nhận chính head cục bộ HIỆN TẠI (không phải SHA cũ) đã merge,
   khớp identity đã ghi trên marker, và merge commit đó thực sự nằm trên nhánh đích ở remote
   (containment check, không chỉ tin một commit resolve được cục bộ).
2. Commit merge của provider có đúng hình dạng 2-cha `[base mới, head hiện tại]` theo đúng THỨ TỰ
   (merge commit thật, không phải squash/fast-forward, không đảo ngược cha).
3. Với `--after-rebase`: toàn bộ khoảng `base mới..head hiện tại` **không chứa merge commit nào** —
   `--after-rebase` chỉ chấp nhận rebase tuyến tính thật; giải quyết conflict bằng cách merge `main` vào nhánh task rồi
   giấu file chưa review trong chính merge commit đó sẽ bị chặn ở đây.
4. Tập file thay đổi (`changedFiles ∪ effectPaths`, diff phẳng — KHÔNG lọc theo provenance/ancestry)
   không đổi, và nội dung (blob-map `changedExpectedTree` được `create-mr` chụp sẵn) khớp y hệt ở
   head mới — chứng minh "chỉ đổi base, không đổi nội dung" mà không cần commit head cũ còn tồn tại
   (có thể đã bị force-push xoá mất). Cố ý KHÔNG dùng diff lọc provenance (`authoredChangedFiles`):
   provenance dựa trên quan hệ tổ tiên, mà rebase phá vỡ đúng quan hệ đó — nếu dùng sẽ tự nhận nhầm
   commit bump do chính AXON tạo là nội dung mới và từ chối đúng ca mà lệnh này sinh ra để xử lý.

Bất kỳ điều nào trên sai đều fail-closed, không sửa gì. Marker được viết trước khi tính năng này
tồn tại (không có `changedExpectedTree`) thì **không phục hồi được** — đây là giới hạn có chủ đích,
không phải bug. Chỉ hỗ trợ merge commit 2-cha kinh điển, khoảng reconcile phải tuyến tính; squash/
fast-forward/merge lẫn vào khoảng đó đều nằm ngoài phạm vi.

**`--after-base-merge`** (TASK-431) — chế độ thứ hai, cho nhánh task đã giải quyết conflict bằng
cách merge base VÀO nhánh thay vì rebase. Kiểm tra 1–2 ở trên giữ nguyên; kiểm tra 3 được thay bằng
hình dạng head: head phải là **đúng một** merge commit ở đỉnh, cha thứ nhất = tip đã gate
(`finalTaskHeadSha` cũ), cha thứ hai (base side) là tổ tiên của (hoặc bằng) base mới và chứa
`authorizedBaseSha` đã gate (base side cũ hơn sẽ khiến merge của provider revert thay đổi trên nhánh
đích). Sai hình dạng → exit 4 `reconcile-head-base-merge-shape-unexpected` (kèm `parents`,
`expectedFirstParent`, `newBase`, `authorizedBaseSha`). Path đã gate thành symlink/thư mục ở head
mới được tính là drift (`reconcile-head-content-changed`). Kiểm tra 4 neo vào base side thay vì base mới: `diff(base side, head) ∪ effectPaths`
phải bằng đúng tập khoá của `changedExpectedTree`, rồi so byte từng blob. Nhiều vòng merge, commit
sau merge, hay merge có cha thứ nhất không phải tip đã gate đều bị từ chối. Nội dung giấu trong
chính merge commit sẽ rơi vào `reconcile-head-file-set-changed` hoặc `reconcile-head-content-changed`.
`reconcileHistory` ghi thêm `mode` (`after-rebase`/`after-base-merge`) và, với chế độ này,
`baseMergeParentSha`.

Ngoại lệ hẹp (TASK-453, mở rộng cho `--after-rebase` ở TASK-543): anchor bị gate từ trước khi file
của task khác vào base có thể chứa path base sở hữu, nên path đó vắng khỏi diff sau merge/rebase. Path
vắng như vậy chỉ được nhận khi entry mode/blob đã lưu bằng đúng entry ở base side (chỉ
`--after-base-merge`), base mới và head hiện tại (so theo thứ tự đó); lệch ở đâu → exit 4
`reconcile-head-inherited-path-mismatch` kèm `path` và `differsAt` (`base_side`/`new_base`/`current_head`;
path chỉ có trong anchor thì head trùng base side hoặc base mới, nên lệch thường báo `base_side` với
`--after-base-merge` và `new_base` với `--after-rebase` — nhánh `current_head` chỉ để phòng thủ). Path có
trong diff mà anchor không có vẫn ra `reconcile-head-file-set-changed`, kèm `unexpected`. `effectPaths`
luôn nằm trong tập diff nên không bao giờ được coi là thừa kế. Không có cờ xác nhận tay nào: chỉ nội
dung khớp mới qua. `authorizationEnvelope.changedFiles` mới chỉ giữ path của task + effect;
`changedExpectedTree` gốc không đổi; `reconcileHistory[-1].inheritedAnchorPaths` ghi các path đã nhận
(luôn có với `--after-base-merge`, với `--after-rebase` chỉ khi có path được nhận).

Phải truyền **đúng một** trong hai cờ; thiếu cả hai hoặc truyền cả hai đều bị từ chối như lỗi người
gọi (`usage.argument`). Cả hai chế độ đọc blob từ commit head, không từ working tree. Với scope
`primary` (sau `create-mr`, HEAD đã về default branch), kiểm tra workspace chỉ bỏ qua đúng issue
`primary_gated_tip_mismatch`; mọi issue khác vẫn exit 3 `invalid_task_workspace`.

---

## C. Lệnh tiện ích

### `/axon:do`
- **Purpose:** lối tắt fast-track — tạo task rồi thực thi ngay.
- **Syntax:** `/axon:do "<work-description>"`
- **Preconditions:** mô tả đủ cụ thể; nếu mơ hồ → yêu cầu làm rõ.
- **State transition:** tạo task bằng CLI `create --preset fast-track`, ghi scope approval rồi
  giao trực tiếp cho skill `executing-tasks` tới `review`. `/do` không gọi nested
  `/axon:execute`; task vẫn được **theo dõi đầy đủ** trong `state.json`.
- **Approval:** đọc `defaultApprovalMode` trước khi tạo. Autonomous coi invocation là ủy quyền
  scope. Với manual/checkpoints, strategy đã chốt thì lời gọi `/do` ủy quyền scope rõ và preview chỉ để minh bạch;
  strategy chưa chốt thì scope + strategy gộp vào một lựa chọn có tác dụng ủy quyền. Sau đó không
  hỏi lại `beforeExecute`; checkpoint mới vẫn theo mode.
- **Artifacts:** như tạo task + thực thi: hồ sơ task, progress, summary, events và mã nguồn
  trong worktree task.
- **Resume:** như một task bình thường (qua `/axon:task status`, `/axon:task resume`).
- **Failure:** scope phình ra khi đang làm → `executing-tasks` block task cũ và cleanup lease;
  sau đó `/do` preview scope full rộng hơn + liên kết + route và hỏi exact approval **trước**
  khi tạo. Lựa chọn trả về ủy quyền create + route một lần; từ chối thì task cũ vẫn blocked,
  không tạo task mới. Khi đồng ý mới route bằng ID mới sang `/axon:discuss <new-id>`. Không đổi
  preset task đang thực thi.
- **Example:** `/axon:do "Sửa định dạng ngày trong hóa đơn"`

### `/axon:work`
- **Purpose:** làm rõ/scope ngắn rồi sửa trực tiếp trong working tree hiện tại, **không tạo task**.
- **Syntax:** `/axon:work "<request>"`
- **Preconditions:** yêu cầu có thể hoàn tất trong một lượt làm việc hiện tại; không cần workflow
  ship, không cần resume nhiều phiên, không cần subagent coordination hoặc spec/plan chính thức.
- **State transition:** không tạo/select/pause/resume task và không sửa `state.json`. Nếu
  `.planning` đã init thì chỉ ghi **project journal** không gắn task (`journal add --command work`);
  nếu chưa init thì vẫn làm untracked và không hỏi init. Ngoại lệ duy nhất: khi người dùng yêu cầu
  ship, `ship work adopt --dry-run` liệt kê commit local default đi trước remote, người dùng xác
  nhận, rồi `ship work adopt --yes --head <sha>` tạo task `type=work` (preset `fast-track`), chuyển
  commit sang task branch, đưa local default về `origin/<default>` và đặt task ở `review`
  (`executionScope=primary`). Sau đó là `/axon:ship TASK-NNN` như mọi task. Chế độ
  `/work TASK-NNN …` làm từng task có sẵn: mỗi task chạy cổng Cloud của bước 4 rồi bước 6, 7 (bỏ kiểm target của bước 5),
  nhưng **không** commit trên default. Theo `placement` của `execution-guard`: cây sạch thì code
  inline ở checkout chính, để thay đổi chưa commit, ghi `progress` sau lần sửa cuối, `/axon:ship`
  mới tạo nhánh task qua `ship materialize-inline`; cây bẩn hoặc chạy nhiều task thì dùng worktree
  trên `workspace.branch`, commit trên nhánh đó. Sau đó `transition --to review` (giữ id), rồi
  `/axon:review TASK-NNN`, PASS thì `/axon:ship TASK-NNN`. Chỉ task đã merge / fix đã có trên default mới bị `cancel`. Commit lỡ
  nằm trên local default thì cứu bằng `ship work adopt --dry-run --task TASK-NNN` rồi
  `ship work adopt --yes --head <sha> --task TASK-NNN` (nhận vào chính task đó). Task đang ở
  `plan` mà đã có `plan.md` chưa duyệt, người dùng chọn quay về flow `/work`:
  `transition TASK-NNN --to executing --drop-plan` lưu `plan.md` thành
  `plan.dropped-<thời điểm>.md` rồi vào `executing` (TASK-505). Plan đã duyệt hoặc project khoá
  `plan.review` thì vẫn bị từ chối.
  `/axon:tasks` và `/axon:task resume` gợi ý `/axon:work TASK-NNN` trước `nextCommand` khi task
  chưa có code, bất kể lớn nhỏ (routing-taxonomy § Open tracked task).
- **Approval:** lời gọi `/axon:work` cùng clarification ủy quyền đúng Work Summary routine;
  preview chỉ để minh bạch, không hỏi confirm chung. Chỉ hỏi khi scope mở rộng hoặc còn quyết định
  outcome/high-impact thật sự.
- **Artifacts:** mã nguồn trong working tree hiện tại; project journal cấp repo nếu có `.planning`.
- **Resume:** không có state riêng để resume; muốn persistent thì dùng `/axon:do` hoặc
  `/axon:task new`. Task đã adopt resume như task `primary`: vòng sửa review dùng
  `lease … --scope default-branch` (lease không nhận `primary`) rồi `transition --to executing`.
- **Failure:** dirty files overlap ngoài scope → dừng và hỏi người dùng; root cause chưa rõ →
  `/axon:debug`; scope cần task → `/axon:do` hoặc `/axon:task new`. `ship work adopt` từ chối
  (exit 2, lý do `work.adopt`, không đẻ task improve) khi thiếu default branch, HEAD không ở
  default, tree bẩn, fetch/remote-tracking ref hỏng, không có commit để adopt, default đã lệch
  remote, HEAD đổi sau dry run, hoặc có một lần adopt bị ngắt chưa dọn. Repo chưa có commit nào
  (HEAD unborn): `ship work target` trả `unborn: true` và lỗi thiếu default branch gợi ý
  `default-branch set --branch <tên unborn>`; `git commit` ở bước commit tạo root commit.
  Project khoá `plan.review`: `ship work target` có thêm `shipBlocked` (TASK-475) để `/work` báo
  trước khi sửa rằng adopt sẽ từ chối, và `ship work adopt --dry-run` từ chối luôn với cùng mã lỗi
  mà `--yes` trả (`plan_review_missing`, hoặc `plan_review_stale` / `plan_review_changes_required`
  khi dùng `--task`), thay vì đưa ra `nextCommand` chắc chắn hỏng.
- **Example:** `/axon:work "Thêm helper nhỏ cho command menu và cập nhật docs liên quan"`

### `/axon:orchestrate`

Preflight kèm `documentation`: đọc `requiredDocs` trước duyệt spec/plan, thêm tài liệu vào
kế hoạch và verification. Nếu task vừa tạo thì đọc lại khối sau `create`. Scope chưa rõ
(`unknownScope=true`: rỗng, sai, thư mục hoặc glob) trả mọi cặp `docs-in-sync` đang bật;
báo rõ lỗi cặp. Preview không chạy effect; ship vẫn kiểm theo file thực sự đổi.
- **Purpose:** điều phối **một** task `full` chạy trọn create→spec→plan→execute→verify→review→ship,
  dừng đúng ở điểm `--until` gọi tên — không hỏi lại ở từng cổng. Là lệnh **điều phối** (khác
  `autonomous` là execution mode).
- **Syntax:** `/axon:orchestrate "<work-description>" | TASK-NNN [--autonomous] [--until spec|plan|execute|review|ship] [--max-attempts N] [--timeout 90m] [--budget economy|balanced|quality]`
- **Preconditions:** nếu chưa có `.planning/`, hỏi người dùng có muốn init. Với `TASK-NNN`:
  task tồn tại, chưa terminal, không bị session/orchestrator khác giữ lease.
- **`--until` đặt tên theo VIỆC LÀM XONG, không theo ô task đỗ vào.** Mỗi giá trị nghĩa là *việc đó
  đã hoàn thành*; task khi đó nằm ở step **kế tiếp**.

  | `--until` | xong khi | đỗ ở `step` | tên cũ |
  | --- | --- | --- | --- |
  | `spec` | `spec.md` viết xong, ghi gate `spec` | `plan` | `plan` |
  | `plan` | `plan.md` viết xong, ghi gate `plan` | `ready` | `ready` |
  | `execute` | code xong, verify evidence PASS | `review` | `review` |
  | `review` | review evidence PASS **và** `userReadiness` approved | `ship` | — |
  | `ship` | task `status=completed` | `done` | — |

  Mặc định **`review`** — review toàn nhánh vốn đã chạy trong execute, dừng trước khi ghi nhận là phí.
  Ba tên cũ `plan`/`ready`/`review` vẫn nhận được (alias → `spec`/`plan`/`execute`), nhưng vì `plan`
  và `review` tồn tại ở **cả hai** cách gọi mà lệch nhau một bậc, lệnh **bắt buộc in một dòng** nói rõ
  nó hiểu theo nghĩa nào — không bao giờ ánh xạ ngầm.
- **State transition:** mô tả → CLI `create --preset full` (`draft`); TASK-NNN → resume (mặc định;
  `--resume` chỉ là alias; yêu cầu `preset=full`, xử lý `paused/blocked/failed` qua CLI `resume`).
  Sau đó tự đi qua các **cổng thật** `draft→discuss` (scope) → `discuss→plan` (design+spec) →
  `plan→ready` (plan, kèm rule `plan.review` — xem ngay dưới) → `executing→review` →
  `review→ship` → `done`, dừng tại `--until`.
- **Cloud (`only`, TASK-375):** `spec.md` do giai đoạn `spec-check` và `plan.md` do giai đoạn `plan-author` viết trên cloud; mỗi lần sửa sau `CHANGES` là một phiên `plan-author` mới, vòng 4 bị `cloud brief` từ chối nên `block`.
- **Vòng review kế hoạch (`plan.review`):** trước khi dispatch `plan-reviewer`, orchestrate chạy
  `policy check --when plan.before:approve`; bị `block` thì tự sửa plan một lần rồi chạy lại, vẫn bị
  chặn thì `block` + dừng. Trước khi ghi gate `plan`, lệnh hỏi rule `plan.review`
  (preset `full` mặc định `required`) và, nếu bắt buộc, dispatch agent `plan-reviewer` đọc
  `spec.md`+`plan.md`. Verdict `CHANGES` (có Critical) → orchestrate tự sửa `plan.md` theo
  finding rồi dispatch lại `plan-reviewer`, không hỏi; tới vòng `CHANGES` thứ ba (đếm
  `plan_review_recorded` như `/axon:plan`) mới `block` + dừng. Block sớm hơn chỉ khi sửa phải mở
  rộng scope hoặc cần quyết định spec chưa chốt; vòng sửa plan không tốn `run attempt`. Orchestrate
  **không** tự ghi `SKIPPED` (giá trị đó chỉ hợp lệ khi `--by user`, mà đường tự động này không
  có người xác nhận). Cổng thật nằm ở engine (`approval --gate plan`), fail-closed, nên
  `--until spec|plan|plan cũ` đều đi qua đúng cổng này.
- **Approval:** **chạy thẳng, không hỏi.** `/orchestrate` mặc định **ủy quyền bằng chính lệnh gọi**
  — không có prompt xác nhận scope; chỉ in preview cho minh bạch rồi đi tiếp. Scope ghi
  `by=user`; `--autonomous` là từ đồng nghĩa của mặc định (cùng hành vi no-prompt). design/spec/plan
  auto-pass ghi `by=orchestrate, note="Machine-approved within user-approved scope"`. An toàn vẫn giữ:
  read-only guard từ chối ngay từ đầu, và nếu spec/plan **mơ hồ hay mở rộng scope** → `block` + lý do
  (dừng và báo, **không** đoán, **không** auto-approve). Muốn dừng sớm để xem thì dùng `--until spec|plan`.
  **Ngoại lệ hỏi duy nhất:** gate `userReadiness`, và chỉ khi `--until` chạm `review`/`ship` ở repo
  chưa bật rule `execution.autoReadiness`. Bật rule đó là một lần duyệt high-impact riêng; bật rồi thì
  `--until ship` đi thẳng tới `done` không hỏi, qua đúng đường `autonomous-permitted` của `/axon:ship`
  (vẫn fail-closed: `canMerge:false`, base nhích, conflict, evidence cũ đều rơi về hỏi hoặc dừng).
- **Artifacts:** spec/plan do skill `orchestrated-authoring` viết tự động (KHÔNG gọi
  brainstorming/writing-plans vì chúng có hard-gate hỏi người dùng); phần execute do skill
  `executing-tasks` đảm nhiệm (lease, bounded run, worktree, dispatch, verify, progress, cleanup).
- **Resume:** idempotent — step đã có artifact + đã duyệt thì **skip**; tiếp ở step hiện tại qua
  `progress.json` + events. Chạy lại `/axon:orchestrate TASK-NNN` để tiếp tục.
- **Failure:** mơ hồ (không viết được spec/plan tự tin), blocker, vượt scope, timeout, hết
  attempts, verify hỏng lặp lại → `block`/`fail` + lý do và **dừng** thay vì đoán.
- **Behavior:** `--budget economy|balanced|quality` được forward sang `executing-tasks`; preset
  điều chỉnh kiểm tra ở cả hai luồng như `/execute`; orchestration sở hữu review độc lập cuối task
  khi inline, helper không tự chuyển mode hoặc chạy finishing/ship.
- **Example:**

  ```text
  /axon:orchestrate "Build invoice export" --until review --max-attempts 3 --timeout 90m --budget balanced
  /axon:orchestrate "Bump the changelog date" --until ship
  /axon:orchestrate TASK-001 --until execute
  /axon:orchestrate TASK-001
  ```

### `/axon:quick`
- **Purpose:** sửa cực nhỏ, biết rõ nguyên nhân/vị trí, không quản lý task.
- **Syntax:** `/axon:quick "<change>"`
- **State transition:** không tạo task và không đổi active task; **không hỏi init**.
- **Approval:** lời gọi `/axon:quick` là ủy quyền cho đúng thay đổi nhỏ/rõ; preview chỉ để minh bạch,
  không hỏi confirm chung. Mơ hồ, vượt scope hoặc hành động phá huỷ phải dừng/route sang flow phù hợp.
- **Journal:** chỉ khi `.planning` đã init — `journal add --command quick --phase proposed` trước,
  `--phase applied` sau khi sửa; nếu chưa init thì sửa untracked, không tạo `.planning`.
- **Giới hạn cứng:** 3 phút, tối đa 3 tệp. Đây là ngưỡng **từ chối**, không phải mục tiêu — việc
  vượt ngưỡng thì rời `/axon:quick`, không cắt bớt cho vừa.
- **Không dùng cho:** schema/migration, API contract, security, dependency, architecture,
  refactor rộng hoặc bug chưa rõ root cause.
- **Failure:** vượt giới hạn → chuyển `/axon:work` hoặc tạo task theo dõi (`/axon:do`); chưa rõ
  nguyên nhân → chuyển `/debug`.
- **Example:** `/axon:quick "Fix typo in login error message"`

### `/axon:debug`
- **Purpose:** gỡ lỗi có hệ thống, gắn vào một task để audit/resume.
- **Syntax:** `/axon:debug [task-id] "<symptom>"`
- **Preconditions:** task chưa terminal và `step ∈ {ready, executing}`. Không có ID thì phải
  hỏi bug có thuộc active task không; bug độc lập tạo task `type=bugfix, preset=debug`.
- **State transition:** có task-id thì dùng task đó. Nếu thiếu ID, phải hỏi bug có thuộc active
  task không; nếu độc lập thì tạo `type=bugfix, preset=debug`. Task `ready` được chuyển
  `ready→executing`; task đã ở `executing` resume tại chỗ, không transition lần hai. Task
  `paused|blocked|failed` tại `ready|executing` hiện blocker rồi non-force `resume` theo lời gọi hoặc lựa chọn task
  rõ; chỉ hỏi nếu còn lựa chọn làm đổi kết quả. Sau đó về `status=active`. Fix + regression test
  đạt → `executing→review`.
- **Approval:** lời gọi hoặc lựa chọn task ủy quyền scope debug không đổi; ghi cổng **scope** rồi
  carry authorization đó sang **beforeExecute**, không hỏi lần hai. Scope mở rộng phải hỏi riêng.
- **Artifacts:** `debug.md` chứa reproduction, evidence, hypotheses, experiments, root cause,
  regression test và fix; đồng thời cập nhật events/summary. Lệnh tự quản lý lease,
  heartbeat và release trên mọi đường thoát.
- **Resume:** tiếp tục theo task gắn kèm; khôi phục status active nếu cần, acquire lại lease,
  và nếu đã `step=executing` thì giữ nguyên step, không transition lại.
- **Failure:** không dựng được repro → dừng; ba giả thuyết fix thất bại → block task và yêu cầu
  xem lại kiến trúc.
- **Example:** `/axon:debug TASK-001 "test updateProfile fail ở validate email"`

### `/axon:about`
- **Purpose:** cho biết AXON là gì (**Agent eXecution & Orchestration Node**), ai làm (TMT
  Electronic, kèm website/Facebook/Zalo/hotline), và metadata của bản đang cài: version, release
  channel, host hiện tại (chỉ khi biết chắc), plugin root đang chạy.
- **Syntax:** `/axon:about`
- **Preconditions:** không cần `.planning`; không chạy state preflight.
- **State transition:** không — đọc thuần, không mutate state, không gọi mạng.
- **Behavior:** version đọc **chỉ** từ manifest trong plugin root đang chạy. Codex thử
  `.codex-plugin/plugin.json` trước, Copilot thử `.copilot-plugin/plugin.json` trước, host khác thử
  `.claude-plugin/plugin.json` trước; manifest đầu thiếu/hỏng thì thử manifest thứ hai cùng root.
  Không bao giờ lấy version của app trong project hay source marketplace thay vào. Release channel
  suy từ SemVer: prerelease chứa `beta` → `beta`, prerelease khác → `prerelease`, không prerelease →
  `stable`. Không có version hợp lệ → in `Version: unavailable` và `Release channel: unavailable`.
  Không nhắc repository, Git remote/branch hay chi tiết source-control.
- **Approval:** không.
- **Artifacts:** không.
- **Resume / Failure:** chạy lại bất cứ lúc nào; thiếu manifest hợp lệ chỉ in `unavailable`, không đoán.
- **Example:** `/axon:about`

### `/axon:diff`
- **Purpose:** xem, "chiếu" tạm, hoặc dọn diff của nhánh task so với default branch.
- **Syntax:** `/axon:diff [TASK-NNN] [--project | --clean]`
- **Preconditions:** chạy trong `axon:task-state` + `axon:interaction-contract`. Default branch lấy từ
  `default-branch get` (rỗng thì đề xuất `default-branch candidate`, xác nhận rồi mới
  `default-branch set`); nhánh task lấy đúng `workspace.branch` trong task state, không đoán theo
  template.
- **State transition:** không — không đổi task state; không commit, không merge.
- **Behavior:**
  - **view (mặc định):** `git diff --stat <default>...<task-branch>` rồi hỏi có in diff đầy đủ không.
    Đọc thuần, không confirm.
  - **`--project`:** cây default checkout phải sạch (`git status --porcelain` rỗng, không thì dừng).
    Ghi patch bằng `git diff --output=.git/axon-diff-TASK-NNN.patch …` rồi `git apply` thường
    (không `--3way`) — áp được cả hoặc không gì cả. Chỉ là bản xem trước tạm, không commit.
  - **`--clean`:** có patch thì `git apply -R` (nghịch đảo chính xác) rồi xoá patch. Thiếu patch thì
    **không** tự xoá thay đổi: cảnh báo và chỉ chạy `git restore --worktree --staged .` sau một xác
    nhận bắt buộc, vì lệnh đó bỏ toàn bộ thay đổi trong default checkout.
- **Approval:** view và `--project` do lời gọi tự cho phép; nhánh dự phòng của `--clean` (thiếu
  patch) là thao tác phá huỷ, luôn hỏi.
- **Artifacts:** `.git/axon-diff-TASK-NNN.patch` (tạm, xoá ở `--clean`).
- **Failure:** `git apply` lỗi → báo và dừng, không áp một phần; `git apply -R` lỗi (cây đã sửa tay
  sau khi chiếu) → báo, gợi ý `git stash` làm lối thoát thủ công.
- **Example:** `/axon:diff TASK-042` · `/axon:diff TASK-042 --project` · `/axon:diff TASK-042 --clean`

### Verb CLI `source`

- **Purpose:** in ra nơi đặt **mã nguồn AXON** trên máy này, để từ một repo ứng dụng bất kỳ vẫn
  biết được bug của kit thuộc control root nào.
- **Syntax:** `<literal-axon-root>/scripts/axon-state.cmd --repo . source [--json]`
- **State transition:** không — chỉ đọc, và không phụ thuộc workspace (chạy được cả ở thư mục
  chưa init).
- **Behavior:** đọc `pluginSourceRoot` / `pluginSourcePackage` / `pluginSourceUrl` /
  `pluginSourceRecordedAt` trong `~/.axon/config.json`, kèm cờ `present` cho biết đường dẫn còn
  tồn tại không. Chưa ghi lần nào thì `--json` trả `{"pluginSource": null}` và bản text nói rõ
  cách ghi (chạy installer từ checkout nguồn). URL đã được bóc userinfo trước khi lưu, nên không
  bao giờ chứa credential.
- **Ghi ở đâu:** `install_registry.record_install()` (mọi installer đều đi qua đây) và
  `refresh_all.refresh_registered()` — cái sau cần thiết vì máy chỉ có Claude/Codex/Copilot không
  bao giờ chạm `record_install` trên đường refresh.
- **Tạo task vào repo nguồn:** dùng cờ toàn cục sẵn có `--repo <pluginSourceRoot>` với `create`,
  **không** đặt `--origin`. Xem `commands/task.md`.
- **Example:** `<literal-axon-root>/scripts/axon-state.cmd --repo . source --json`

---

## Preset task

`--preset` chọn hình dạng quy trình (khác `--type` là bản chất công việc):

| Preset | Bắt đầu `step` | Bỏ qua | `approvalMode` mặc định | Dùng khi |
| :-- | :-- | :-- | :-- | :-- |
| `full` | `draft` | — | `checkpoints` | Việc lớn, cần thiết kế |
| `fast-track` | `ready` | discuss, plan (bỏ spec/plan theo invariant) | `checkpoints` | Yêu cầu đã rõ, tự chứa |
| `debug` | `ready` | discuss, plan | `checkpoints` | Bug chưa rõ nguyên nhân |

`/axon:quick` không phải preset task; đây là lệnh untracked có giới hạn cứng.

## Chính sách phê duyệt (approval)

Ba mức trong `approvalMode`:

| Mode | Hành vi |
| :-- | :-- |
| `manual` | Dừng sau **mỗi** bước/subtask |
| `checkpoints` | Chỉ dừng tại cổng quan trọng (mặc định) |
| `autonomous` | Chạy liên tục trong phạm vi đã được duyệt |

**Cổng bắt buộc (không thể bỏ, kể cả autonomous):** việc **ghi nhận phạm vi/spec ban đầu**
— `full` phải qua **design + spec + plan** một lần; `fast-track`/`debug` ghi scope từ lời gọi hoặc
lựa chọn chính xác một lần, không thêm generic confirm. `autonomous` (execution mode) **không** tự duyệt spec/plan lần đầu; nó chỉ áp
dụng cho **giai đoạn thực thi sau khi scope/spec đã được duyệt**. (Không còn cổng `beforeShip`:
`review → ship` do evidence freshness kiểm soát — xem [11](11-evidence-and-default-branch.md).)

**Ngoại lệ ủy quyền — `/axon:orchestrate` (mặc định, không cần `--autonomous`):** gọi
`/orchestrate` là **tự ủy quyền scope** — chạy thẳng qua các cổng spec/plan lần đầu **không hỏi**.
Scope ghi `by=user` (`--autonomous` chỉ là từ đồng nghĩa, cùng hành vi); design/spec/plan ghi
`by=orchestrate, note="Machine-approved within user-approved scope"`. Nếu spec/plan mơ hồ hoặc mở
rộng scope ban đầu thì **block** (dừng + báo), không auto-approve. Mọi cổng vẫn để lại audit;
`/ship` không bao giờ tự chạy.

```json
{ "approvalMode": "checkpoints",
  "checkpoints": { "design": true, "spec": true, "plan": true,
                   "beforeExecute": true, "afterEachSubtask": false } }
```

**Override:** cờ `--approval <mode>` chỉ áp dụng **một lần chạy**. Muốn đổi lâu dài thì sửa
`approvalMode` của task (persist vào task record).

## Multi-task preview

`/axon:execute --ready --parallel N` (hoặc nhiều task-id) dùng đúng ID/flag hoặc tập task đã chọn làm
ủy quyền. Trước khi dispatch phải in preview minh bạch:

```text
Sẽ chạy song song (tối đa N worker):
  TASK-003  Cải thiện tìm kiếm        scope: src/search/**
  TASK-005  Thêm export CSV           scope: src/export/**
Thứ tự phụ thuộc: (không có)
Xung đột phạm vi tệp: không
Bỏ qua: TASK-004 (chờ TASK-002), TASK-006 (đang bị lease bởi session khác)
Execution mode: parallel · approval: checkpoints
Authorization: exact ID/flag/returned task set
```

Sau preview, áp dụng `approvalMode` và dispatch mà không hỏi confirm chung lần hai. Cơ chế lập lịch + cô lập + lease:
[07-parallel-and-team.md](07-parallel-and-team.md).

Kiểm tra scope phát hiện cả khai báo giống nhau và quan hệ prefix/glob lồng nhau, ví dụ
`src/**` xung đột với `src/payments/**`. Đây là cảnh báo lập lịch; worktree riêng vẫn bắt buộc.

<a id="execution-guard-placement"></a>

#### `execution-guard` — engine quyết chỗ chạy

Với một task đơn, `/axon:execute` hỏi engine chỗ chạy thay vì suy ra từ mode:

```text
plugins/axon/scripts/axon-state.cmd --repo . execution-guard --mode single --task TASK-NNN --json
```

Điều phối task peer từ session neo ở repo khác thì thêm provenance tuyệt đối:

```text
plugins/axon/scripts/axon-state.cmd --repo <peer-root> execution-guard --mode single --task TASK-NNN --coordinator-root <session-anchor-root> --json
```

Kết quả mang thêm `placement` (`default-branch` hoặc `worktree`), `reason`, `resuming`, `dirty`,
`dirtyTotal`, `overlap`, và phần tách sở hữu `owned`/`ownedTotal` (file bẩn đã attach vào task
qua `update --attach`) với `unowned`/`unownedTotal` (file bẩn chưa attach vào task này). Kèm theo
là `reasonCode` (tên bậc đã trả lời), và ở bậc 5 là ba nhóm chia `unowned`:
`attachable`/`attachableTotal` (`--attach` nhận được ngay), `foreignOwned`/`foreignOwnedTotal`
(path → task đang giữ) và `unattachable`/`unattachableTotal` (path → lý do, vd tên có `[` hoặc dấu
phẩy). Thang quyết định fail-closed, khớp đầu tiên thắng:

| # | Điều kiện | Kết quả |
|---|---|---|
| 0 | Task đã khởi động (`workspace.executionScope` đã có, lease của chính nó đang sống, hoặc worktree đã đăng ký trên branch của nó) | `placement` = đúng chỗ đó, `resuming=true`; peer inline từ coordinator khác phải mode-switch rõ ràng |
| 1 | File bẩn trong checkout chính đụng `fileScope` của task mà **chưa attach** vào task | `allowed=false` — dừng, `overlap` chỉ liệt kê các file chưa attach |
| 2 | `--coordinator-root` khác owner root, task chưa chạy | `placement=worktree` |
| 3 | Task khác đang giữ lease `default-branch` | `placement=worktree` |
| 4 | Có lease `worktree` của task khác đang sống | `placement=worktree` |
| 5 | Còn file bẩn chưa attach vào task này (`unowned`) | `placement=worktree`, `reasonCode=unowned-dirty`; lệnh gọi chạy bước đánh giá liên quan trước khi lấy lease |
| 6 | Còn lại (cây sạch, hoặc mọi file bẩn đã attach) | `placement=default-branch` |

Attach không thắng được các bậc lease (2-4): task vẫn đi worktree, và `reason` nhắc rằng file đã
attach còn nằm ở checkout chính nên phải copy sang worktree. Attach chỉ có tác dụng **trước** khi
task khởi động — sau `lease acquire --scope worktree`, bậc 0 luôn trả `worktree`, muốn đổi chỗ
phải dùng `mode switch`.

Bậc 0 đứng trước tất cả: chỗ chạy của một task đã khởi động không còn là câu hỏi mở. Đổi chỗ chạy
của nó là việc của `mode switch` — lệnh đó copy diff, `apply --check`, đòi cây sạch; đường
`lease acquire` không có guard nào trong số đó, nên không được để nó làm hộ. Bậc 0 cũng là thứ làm
placement `default-branch` dùng được: task chạy ở đó **chính là** một diff chưa commit nằm trong
`fileScope` của nó, nên nếu xét bẩn trước thì mọi lần resume đều tự chặn chính mình.

Task inline mà code đã nằm thành commit trên branch của nó trong worktree `.worktrees/TASK-N` có
sẵn thì dùng `mode switch TASK-N --to worktree --adopt-existing`: lệnh chỉ chuyển state, lease và
evidence sang worktree đó (không đụng checkout chính, nên cây bẩn không chặn), và từ chối khi
worktree chưa có, không đăng ký trên đúng branch, hoặc branch chưa có commit nào ngoài default
branch.

Cái giá: sau khi bậc 0 khớp, thang **không chặn trên bất cứ thứ gì nữa** — ở tầng đường dẫn không
tách được diff của task khỏi diff của luồng khác. Vì vậy bậc 0 vẫn đo cây và vẫn trả `dirty`,
`dirtyTotal`, `overlap`, `conflicting` THẬT; `reason` nói thêm một câu khi `overlap` không rỗng.
Command **phải hiện cảnh báo đó** — nó là thứ cuối cùng đứng giữa việc của luồng khác và diff của
task, vì `ship materialize-inline` commit mọi file bẩn nằm trong `fileScope ∪ attachedPaths`
lên branch task.

Bậc 1 **không** degrade được: hai luồng cùng ghi một file là chuyện worktree riêng không cứu được.
Bậc 3 trước đây là chặn cứng — nay rơi mềm sang worktree. Không hỏi được git (probe lỗi), gặp bản
ghi `git status` méo, hoặc có file lease không đọc nổi thì trả `allowed=false` không kèm
`placement`, chứ không đoán là "cây sạch" hay "không ai giữ".

Phép đo bẩn giữ **cả hai** path của một bản ghi rename/copy: path đích vừa xuất hiện, path nguồn
vừa biến mất khỏi cây — bỏ path nguồn đi là giấu mất xung đột ở đúng bậc 1. `dirty` trong payload
bị cắt còn 50 path cho dễ đọc, `dirtyTotal` luôn là tổng thật.

`.planning/` bị loại khỏi phép đo bẩn: đó là control plane AXON tự ghi ở mọi transition, tính nó
là bẩn thì placement không bao giờ ra `default-branch`.

Không truyền `--task` thì verb giữ nguyên hình dạng và hành vi cũ (chỉ trả lời `allowed` có/không).
`--task` không dùng được với `--mode multi` — nhiều task thì luôn là worktree, không có câu hỏi
placement nào ở đó.

## Phần nạp theo nhu cầu của skill lõi

Từ TASK-247, `task-state` và `interaction-contract` chỉ giữ luật chung. Phần theo bước nằm ở
`skills/task-state/references/` và `skills/interaction-contract/references/`; command nào cần thì
nêu tên đường dẫn ở đúng chỗ dùng. Ví dụ: `/plan` và `/execute` nạp `policy-enforcement.md`,
`/orchestrate` nạp `autonomous.md`, `/explore`, `/clarify`, `/axon`, `/quick` nạp
`routing-taxonomy.md`. Chi tiết cơ chế: [06-architecture.md](06-architecture.md).

Năm lệnh nhẹ `/tasks`, `/report`, `/rule`, `/cloud`, `/stop` đi một đường riêng (TASK-307): chúng chỉ nạp
skill `lean-core`, không nạp `task-state` hay `interaction-contract` đầy đủ, để mỗi lệnh tốn không
quá 20 KiB chỉ dẫn. Phần chi tiết của chúng (quy ước bảng và menu, focus theo phiên và claim/lease,
registry scope/event/effect cho `/rule`) nằm ở `skills/lean-core/references/`. Trong năm file lệnh
đó tên lệnh viết không kèm tiền tố host; agent tự thêm tiền tố của host khi hiển thị cho người dùng.
Sửa một bất biến của hai skill đầy đủ mà lệnh nhẹ có dùng thì phải sửa `lean-core` trong cùng thay đổi.

Các luồng sau tự đọc scope ngôn ngữ của mình trước khi ghi (TASK-328): `spec.md`/`plan.md`
đọc `lang.docs` — kể cả khi `/orchestrate` tự viết qua `orchestrated-authoring` và khi `/explore` tự
lưu spec; còn `/debug`, `/work`, `/quick` sửa code không qua `executing-tasks` nên tự đọc
`lang.comment` và `lang.content`. Note nghiên cứu vẫn được miễn `lang.docs`. Chưa nằm trong diện
này: vòng sửa của `/review`, file log `debug.md` của task, và skill `receiving-code-review`.

## Trần vòng review (TASK-248)

- `/axon:review`: trước mỗi vòng sửa mới, đọc `reviewIteration` từ `show TASK-NNN --json`. Từ 3
  trở lên thì không tự mở vòng thứ tư mà dừng hỏi người dùng (sửa thêm, nhận finding làm task
  follow-up, hay dừng). Trần tính xuyên các lần gọi lệnh, không chỉ trong một `--loop` (mặc định
  vẫn 3 vòng). Gõ tường minh `--loop N` với N > 3 là duyệt trước tới N vòng; khi đó trần
  đặt ở N, tính là N vòng *nữa* kể từ lúc gọi lệnh (vì `reviewIteration` đếm dồn qua mọi lần gọi).
- `/axon:plan`: đếm sự kiện `plan_review_recorded` có `status` = `CHANGES`; tới vòng `CHANGES` thứ
  ba thì dừng hỏi người dùng thay vì tự sửa rồi review tiếp.
- `/axon:orchestrate`: cùng cách đếm với `/axon:plan`, nhưng dưới vòng thứ ba thì tự sửa plan và
  review lại không hỏi; tới vòng `CHANGES` thứ ba thì `block` thay vì hỏi.
