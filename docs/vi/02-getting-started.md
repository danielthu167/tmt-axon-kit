# 02 · Bắt đầu nhanh

> **Phiên bản:** `1.185.14-beta`

Cài đặt, khởi tạo dự án, rồi đi hết một chu trình thực tế — kèm các thao tác quản lý task.

---

## 1. Cài đặt

### Cách nhanh nhất: chạy installer wizard

Từ thư mục `tmt-axon-kit` local, chạy một trong các launcher sau.

macOS/Linux:

```bash
./plugins/axon/scripts/install-axon.sh
```

Windows PowerShell:

```powershell
.\plugins\axon\scripts\install-axon.ps1
```

Windows Command Prompt hoặc double-click:

```bat
plugins\axon\scripts\install-axon.bat
```

Wizard hỏi muốn cài/refresh cho `all` hoặc một trong **sáu host riêng biệt**: `Claude Code`,
`OpenAI Codex`, `Cursor`, `Google Antigravity`, `Gemini CLI`, `GitHub Copilot`.

> **Cần host CLI trước.** AXON cài *vào* một trợ lý đã có, không tự cài trợ lý đó. Ba host
> marketplace-managed (Claude Code, OpenAI Codex, GitHub Copilot CLI) cần CLI nằm sẵn trên `PATH`
> **lúc cài** — wizard gọi `<host> plugin …`, thiếu CLI sẽ báo `Command not found: <host>`. Ba host
> thin-adapter (Cursor, Antigravity, Gemini CLI) chỉ ghi file adapter; cần tool để *dùng*, không
> phải để *cài*.

Với Cursor, Antigravity và Gemini CLI, wizard hỏi tiếp cài `global` cho user hay `project-local`
cho một Git repository cụ thể; chỉ khi chọn `project-local` mới cần nhập project root. Lựa chọn
mode này ủy quyền cho cài đặt thường lệ nên wizard không hỏi generic confirm lần hai.

Khi chọn `all`, wizard refresh runtime chung cho Cursor/Antigravity/Gemini CLI rồi reinstall plugin
Claude/Codex/Copilot nếu CLI tương ứng có sẵn. Với Codex và Copilot, chỉ sau khi plugin manager
thành công wizard mới mirror runtime sang path ổn định `~/.axon/codex/axon` và
`~/.axon/copilot/axon`. Nếu máy chưa có một CLI, wizard chỉ in lệnh manual đã quote đúng đường dẫn;
các lệnh được in không tự tạo stable runtime, nên hãy cài CLI rồi chạy lại wizard.

Ví dụ với GitHub Copilot CLI (đã xác thực) — cần Node.js 22 trở lên:

```bash
npm install -g @github/copilot
```

Sau đó kiểm CLI đã trên `PATH` bằng `copilot --version`.

> **Windows:** mở terminal **mới** sau khi cài để `PATH` cập nhật trước khi chạy lại wizard. Windows chỉ được hỗ trợ best-effort.

Với Claude Code và Codex, cài CLI tương ứng theo hướng dẫn chính thức của nhà cung cấp rồi kiểm
`claude --version` / `codex --version`.

Sau khi cài xong:

- Claude Code: mở session mới.
- OpenAI Codex: mở thread mới.
- Cursor: dùng **Developer: Reload Window** hoặc mở lại Cursor.
- Google Antigravity: reload workspace/session.
- Gemini CLI: mở session mới hoặc reload command discovery.
- GitHub Copilot: mở session CLI mới.

### Manual fallback

Nếu cần automation hoặc muốn tự chạy từng lệnh, vẫn có thể dùng các script cũ:

```bash
python3 plugins/axon/scripts/install_wizard.py --host all --mode global --yes
```

Cài/refresh riêng Codex bằng native plugin manager và tạo stable runtime:

```bash
python3 plugins/axon/scripts/install_wizard.py --host codex --mode global --yes
```

Cài/refresh riêng GitHub Copilot và tạo stable runtime:

```bash
python3 plugins/axon/scripts/install_wizard.py --host copilot --mode global --yes
```

> **Windows:** dùng `python` hoặc `py` thay cho `python3` (trên Windows `python3` thường là
> alias Microsoft Store, không chạy). Nếu Copilot báo `EPERM ... .extracting-*` hoặc
> `Access is denied (os error 5)` khi cài, đó là khoá file/quyền ghi trong thư mục gói của
> chính CLI copilot (`%LOCALAPPDATA%\copilot`), không phải plugin AXON: đóng mọi phiên copilot
> đang chạy, xoá thư mục tạm `%LOCALAPPDATA%\copilot\pkg\*\.extracting-*`, thêm ngoại lệ
> antivirus cho thư mục đó, chạy `copilot --version` để CLI tự giải nén xong, rồi chạy lại
> wizard. Wizard giờ in sẵn checklist này khi lệnh cài thất bại.

Refresh mọi global adapter đã cài:

```bash
python3 plugins/axon/scripts/refresh_all.py --global --yes
```

Cài Cursor vào một project:

```bash
python3 plugins/axon/scripts/install_cursor.py --target <project> --yes
```

Cài Antigravity vào một project:

```bash
python3 plugins/axon/scripts/install_antigravity.py --target <project> --yes
```

Cài Gemini CLI vào một project:

```bash
python3 plugins/axon/scripts/install_gemini.py --target <project> --yes
```

Chi tiết từng nền tảng, khác biệt giữa `global` và `project-local`, cùng các lệnh plugin manager
cho Claude/Codex nằm ở [10-platform-support.md](10-platform-support.md).

### Cập nhật AXON

Nếu bạn cài từ một clone của repo, installer đã ghi lại đường dẫn clone đó. Khi có bản mới trên
`origin`, đầu phiên sẽ hiện một dòng `AXON <cũ> → <mới> available`. Thông báo này chỉ có trên các
host chạy hook SessionStart (đã kiểm chứng trên Claude Code). Việc kiểm tra chạy nền tối đa một
lần mỗi ngày, nên bản mới hiện ở phiên kế tiếp. Để cập nhật, trên bất kỳ AI nào:

```text
/axon:project update
```

Lệnh hỏi xác nhận một lần, sau đó `git pull --ff-only` clone và refresh mọi bản cài. Nếu clone có
thay đổi chưa commit, có file untracked, không ở nhánh phát hành hoặc bị lệch nhánh, lệnh từ chối
và để bạn tự xử lý. Muốn tắt thông báo trên máy này (bật lại bằng `on`):

```text
<clone>/plugins/axon/scripts/axon-state.cmd --repo . self-update off
```

## 2. Khởi tạo dự án

```text
Claude Code: /axon:project init
Codex:       $project init
Codex App:   /project init
Antigravity: /axon-project init
Cursor:      axon-project init
Gemini CLI:  /axon-project init
Copilot:     /project init
```

Với Codex, cùng một command có thể xuất hiện theo host UI:

```text
Codex App: /discuss
           @discuss
Codex CLI: $discuss TASK-1
```

Trong slash menu, Codex App hiển thị namespace kiểu `AXON Kit: Discuss`; Codex CLI dùng dispatcher
ngắn `$...`.

Transport lựa chọn cũng tách đúng sáu host: Claude Code = `AskUserQuestion`; Codex =
`request_user_input`; Cursor = `AskQuestion`; Antigravity = `ask_question`; Gemini CLI =
`ask_user`; GitHub Copilot = text fallback. Antigravity và Gemini CLI không phải cùng một host dù
cả hai có thể dùng `GEMINI.md`.

Mặc định lệnh này tạo `.planning/` **ngay tại workspace Git đang chạy lệnh**. An toàn khi chạy
lại (idempotent). Nếu chủ động muốn tách state sang control worktree riêng:

```text
/axon:project init --control-path ../.tmt-worktrees/my-project-control
```

Kiểm tra chính xác state đang nằm đâu:

```text
/axon:project info
```

Nếu gọi một command cần task trước khi init, plugin hiện chính xác nơi `.planning` sẽ được tạo và
hỏi có muốn khởi tạo không. Chỉ khi trả lời đồng ý, plugin mới chạy setup rồi tiếp tục command ban
đầu. Phần thảo luận của `/explore`, `/verify --changed`, và `/quick` không hỏi init. `/quick` chỉ
ghi **project journal** khi `.planning` **đã** init; nếu chưa, nó sửa untracked và không tạo
`.planning`.

**Profile cá nhân (hỏi một lần).** Lần đầu bạn tạo/đổi task mà chưa có profile, AXON hỏi thân thiện
**nickname/account công ty** của bạn (vd `minh` hoặc `tmtelectronic`) và lưu **global** ở
`~/.axon/profile.json` — **ngoài** workspace, **không** commit. Nickname này:

- mặc định trở thành `owner` (người chịu trách nhiệm) của task mới bạn tạo;
- được ghi làm `actor` trong event audit mỗi khi bạn thao tác.

Chỉ **nickname đã xác nhận** (và `name`/`addressing`/`language`) được lưu; AXON **không** thu thập
email/token/credential. Đặt/đổi thủ công: `profile set --nickname <handle>`. Ở chế độ `--json`, engine
**không hỏi** — phải truyền sẵn hoặc đã có profile.

Khai báo context, tiêu chuẩn và policy dùng chung:

```text
/axon:project configure
/axon:project doctor
```

> **Commit control plane, không commit runtime.** `.planning/state.json`, `tasks/`,
> `archive/`, `codebase/` được coordinator commit vào git repo riêng nằm trong `.planning/`
> (không bao giờ vào repo workspace, kể cả khi dùng control worktree); riêng
> `.planning/runtime/` phải nằm trong `.gitignore`. Worker worktree không tự sửa `.planning/`.
> Chi tiết: [06-architecture.md](06-architecture.md#4-topology-trạng-thái--git).

## 3. Một chu trình end-to-end

```text
/axon:task new "Xuất hóa đơn ra PDF"   # tạo task → TASK-1, đặt làm task đang chọn
/axon:discuss TASK-1              # làm rõ thiết kế → chốt spec
/axon:plan TASK-1                 # nghiên cứu tùy chọn → kế hoạch từng bước
/axon:execute TASK-1              # tạo worktree, thực thi và rà soát
/axon:review TASK-1               # rà soát toàn nhánh
/axon:ship TASK-1                 # test → merge / mở PR / giữ / hủy
```

Các bước task đi qua: `draft → discuss → plan → ready → executing → review → ship → done`. Đầy
đủ vòng đời và ý nghĩa từng trạng thái: [04-task-management.md](04-task-management.md).

## 4. Làm việc với nhiều task

Một dự án có thể có nhiều task cùng tồn tại. Các thao tác quản lý:

```text
/axon:tasks                     # không nhớ task: list task chưa xong + hỏi chọn task tiếp tục
/axon:report                    # dashboard chỉ đọc của toàn bộ task chưa hoàn thành
/axon:report --health           # task stale, blocked, unassigned, chờ review
/axon:task list --open          # chỉ list các task chưa hoàn thành
/axon:task show TASK-2     # xem chi tiết một task
/axon:task history TASK-2  # xem lịch sử tổng hợp của task
/axon:task select TASK-2   # đặt task đang chọn (các lệnh sau mặc định áp cho task này)
/axon:task next                 # gợi ý task 'ready' nên làm tiếp
/axon:task continue TASK-2 # chọn + khôi phục summary + gợi ý lệnh kế tiếp
/axon:task pause TASK-1       # tạm dừng
/axon:task resume TASK-1      # tiếp tục đúng chỗ đã dừng
```

Nếu không nhớ ID hoặc đang làm task nào, chỉ cần gõ `/axon:tasks`. Bộ chọn hiển thị các task
`active|paused|blocked|failed`, đánh dấu task được đề xuất, rồi hỏi:

```text
Chọn task để tiếp tục [1-3 hoặc task-id], n = tạo mới, q = thoát:
```

Sau khi chọn, plugin khôi phục `summary.md` và in lệnh nên chạy tiếp; nó không tự execute.

Nếu chỉ muốn xem tổng quan mà không chọn hay thay đổi task, dùng `/axon:report`.

Ví dụ kết quả `/axon:task list`:

```text
ID           STATUS    STEP       OWNER     TITLE
TASK-1  paused    executing  minh      Xuất hóa đơn ra PDF
TASK-2  active    plan       lan       Thêm retry cho thanh toán
TASK-3  active    ready      —         Cải thiện tìm kiếm

Đang chọn: TASK-2 · Gợi ý tiếp theo: TASK-3
```

> `OWNER` là **người chịu trách nhiệm** (nickname/account công ty), không phải AI/session executor.
> Người thực hiện từng thay đổi được ghi riêng là `actor` trong `events.jsonl`.

## 5. Tiếp tục sau gián đoạn

Vì trạng thái nằm trên đĩa, bạn luôn có thể quay lại:

```text
/axon:task status            # task đang chọn đang ở đâu, nên chạy gì tiếp
/axon:task status --all      # tổng quan mọi task trong dự án
/axon:task resume TASK-1
```

Khi tiếp tục, trợ lý đọc trạng thái + tóm tắt của task (không dựa vào trí nhớ hội thoại) để
khôi phục ngữ cảnh — xem [08-context-and-token.md](08-context-and-token.md).

## 6. Lối tắt khi yêu cầu đã rõ

Khi một thay đổi đã rõ ràng và tự chứa, không cần đi hết quy trình:

```text
/axon:do "Sửa định dạng ngày trong hóa đơn"            # tạo task fast-track rồi thực thi
/axon:quick "Sửa lỗi chính tả ở thông báo lỗi"          # sửa cực nhỏ, không tạo task
```

`do` vẫn tạo task để audit/resume nhưng bỏ qua trao đổi/kế hoạch. `quick` không tạo task,
không đổi active task và chỉ dành cho thay đổi cực nhỏ. Xem [03-workflows.md](03-workflows.md).

## 7. Khám phá một vấn đề mới

Khi ý tưởng chưa liên quan đến task đang làm:

```text
/axon:explore "Should we replace REST with GraphQL?"
```

`explore` không thay đổi active task. Sau khi chốt hướng, bạn quyết định tạo task mới, gắn
vào task có sẵn, lưu project note hoặc bỏ kết quả.

## 8. Liên kết đa repo (multi-repo linking)

Dự án thực tế thường trải trên nhiều repo — FE, BE, ESP firmware... Một task hay phải chạm
tới nhiều repo cùng lúc. AXON hỗ trợ việc này qua một **nhóm repo liên kết** (gateway):
khai báo một lần, sau đó mọi task tạo mới đều được hỏi có đụng tới repo liên kết nào không.

**Khái niệm cốt lõi:**

- **`.planning/links.json`** — file manifest mà *mỗi repo thành viên tự giữ*, liệt kê các
  peer đã liên kết (`role`, `path`, `name`, `order`). Không có repo trung tâm nào giữ danh
  sách chung; mỗi repo biết về các peer của chính nó.
- **Gateway có-điều-kiện** — repo **chưa link ai** (không có `links.json`, hoặc rỗng) thì
  hành xử **y hệt trước giờ**: `task new`/`do` không hỏi thêm gì cả. Chỉ khi repo đã có ít
  nhất một peer, bước hỏi "task này có đụng repo liên kết nào không" mới xuất hiện.
- **Task xuất phát từ bất kỳ repo nào** — mỗi repo giữ id-space riêng (`TASK-1`, `TASK-2`,
  ...). Task "chính" (đầy đủ spec/plan/state) nằm ở repo nơi nó được tạo ra; repo peer chỉ
  giữ một **stub** trỏ ngược về task chính, kèm back-ref 2 chiều.
- **Read-back** — chạy AXON ở repo phụ (nơi giữ stub), engine đọc ngược (`link show`) qua
  manifest để lấy trạng thái/đường dẫn spec của task chính ở repo kia. An toàn khi offline:
  peer không tồn tại hoặc chưa init thì chỉ báo "unavailable", không văng lỗi.
- **Thứ tự ưu tiên N-repo (`order`)** — khai `--order` khi link để định hạng làm-trước/sau
  giữa nhiều repo (số nhỏ hơn = làm trước). Không khai thì theo convention: backend/esp làm
  trước frontend. Thứ tự này chỉ để **nhắc**, không **khóa** — vẫn có thể làm trái thứ tự.

**Ví dụ: liên kết FE + BE, rồi tạo task đụng cả hai repo.**

Đứng ở repo BE (`shop-api`), link sang repo FE (`shop-web`):

```text
/axon:project link add --peer ../shop-web --role frontend --name "FE Next.js" --self-role backend --self-name "BE NestJS"
```

Lệnh này ghi peer vào **cả hai** phía — `links.json` của BE biết về FE, và ngược lại — nên
chỉ cần chạy một lần, đứng ở một trong hai repo. Kiểm tra lại:

```text
/axon:project link list
```

Giờ tạo một task ở BE như bình thường:

```text
/axon:task new "Thêm endpoint đổi mật khẩu"
```

Vì BE đã có peer trong `links.json`, sau khi task được tạo AXON sẽ hỏi (native
structured-choice, hoặc text fallback nếu host không hỗ trợ): *"Task này có cần việc gì bên
FE (shop-web) không?"* Chọn có → AXON tạo một task **stub** bên repo FE, trỏ ngược về
task BE vừa tạo, và ghi back-ref chiều ngược lại trên task BE — cả hai phía đều biết nhau,
`link show TASK-NNN` xem lại được bất cứ lúc nào. Chọn không → không có gì thay đổi, task BE
tiếp tục như một task đơn-repo bình thường.

## 9. Bước tiếp theo

- Chọn đúng luồng cho từng tình huống: [03-workflows.md](03-workflows.md).
- Hiểu mô hình trạng thái task: [04-task-management.md](04-task-management.md).
- Tra cứu đầy đủ từng lệnh: [05-commands.md](05-commands.md).
- Xem sơ đồ từng nhánh command: [09-command-flows.md](09-command-flows.md).
