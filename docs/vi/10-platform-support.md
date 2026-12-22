# 10 · Hỗ trợ sáu nền tảng/host AI

AXON Kit dùng chung một state engine, command contract và bộ skills trên sáu nền tảng AI:
Claude Code, OpenAI Codex, GitHub Copilot, Google Antigravity, Cursor và Gemini CLI. Adapter
chỉ chịu trách nhiệm discovery/invocation; lifecycle, approval, journal và `.planning` không được
phép khác nhau theo nền tảng.

Khi có nhiều section/session, mọi host nên truyền task ID tường minh hoặc một context ID ổn định.
Host nào thực sự phát ra được token thì xem hàng **Session focus context** ở bảng bên dưới — đó là
lời khai chuẩn, đừng suy từ đoạn này. Host không cung cấp context vẫn fallback về `activeTaskId`
global cho luồng CLI một section; workflow Gemini/Antigravity và Cursor vì thế phải truyền task ID
tường minh thay vì dựa vào chat memory. Cơ chế này không phụ thuộc UI prefill ẩn.

## Focus theo phiên, focus global, và quyền thực thi — ba thứ khác nhau

- **Focus theo phiên** (`focusContexts`, chọn bằng `--context <id>`): chỉ là *định tuyến*. Nó trả
  lời câu "lệnh không kèm `TASK-NNN` trong phiên này thì nhắm vào task nào".
- **Focus global** (`activeTaskId`): cùng loại định tuyến, nhưng dùng chung cho cả checkout. Đây là
  đường fallback khi không có context — và cũng chính là chỗ hai phiên đâm nhau: phiên nào tạo hoặc
  chọn task sau cùng thì ghi đè con trỏ của phiên kia.
- **Quyền thực thi**: nằm ở lease và run, **không** nằm ở focus. Focus không cấp quyền chạy, không
  đổi branch, không đổi worktree.

Trên host tự đặt tên phiên của chính nó, payload session-start mang sẵn một token đục trong cặp thẻ
`<AXON-SESSION-CONTEXT>`; agent chép nguyên văn làm `--context <id>`. Token là hash của session id
do host cấp — không suy ra từ đường dẫn checkout, thư mục hiện tại, PID hay TTY, vì mấy thứ đó
KHÔNG phân biệt được hai cửa sổ mở trên cùng một repo. Hai phiên có token khác nhau thì
**không cướp focus của nhau**, kể cả khi cùng checkout.

Host không cấp session id thì **không có token nào được phát ra** — cố tình như vậy. Khi đó agent bỏ
hẳn `--context`, và hành vi đúng bằng đường `activeTaskId` global như trước, không đổi gì. Đừng nói
với người dùng rằng các phiên đã cách ly trong trường hợp này; đúng là chúng vẫn dùng chung một con
trỏ focus. Gọi CLI trực tiếp (không qua host) cũng nằm ở đường này.

Context ID được engine chặn ngay ở cổng, vì nó là key trong sổ focus và bị in ra output CLI: tối đa 128 ký
tự, chỉ ASCII `A-Z a-z 0-9` cùng `. _ : @ / -`, phải bắt đầu bằng chữ hoặc số. **Không dấu cách,
không tiếng Việt có dấu** — `--context "phiên 1"` sẽ bị từ chối ngay với thông báo nêu rõ khuôn.

Với ID *đến từ đĩa* thì engine khoan dung chứ không đập bàn, và đây là chủ ý. Focus nằm ở
`.planning/runtime/focus.json` — file của riêng máy này, không commit — nhưng nội dung nó vẫn có thể
do một phiên bản AXON khác ghi, hoặc là focus cũ được mang sang từ hồi còn nằm trong `state.json`.
Ngoài khuôn key, còn một ca thường gặp hơn nhiều: `state.json` thì pull về mà focus thì của máy này,
nên chỉ cần một peer archive task là entry của bạn trỏ vào một id checkout này không còn. Cả hai ca
đều được xử như nhau:

- **bị bỏ qua khi định tuyến** — nó không đưa lệnh đi đâu cả, context đó rơi về focus global;
- **không làm hỏng lệnh ghi** — `validate` cố tình không fail, vì `validate` chạy bên trong mọi lệnh
  mutating, fail ở đây là brick cả CLI của người vừa `git pull`. Điều này áp cho **cả**
  `activeTaskId` lẫn `focusContexts`;
- **không bị xoá lén** — phiên khác ghi focus của mình vẫn giữ nguyên entry lạ đó;
- **được `doctor` báo** ở mức `warning` — `unroutable_focus_context` cho key sai khuôn,
  `foreign_focus_context` cho entry trỏ id không có ở workspace này, `terminal_focus_context` cho
  entry trỏ task đã đóng — và `doctor --fix` dọn, có
  in ra đã dọn những key nào.

Một ngoại lệ có chủ ý: entry trỏ task **terminal** (đã completed/cancelled) vẫn được định tuyến,
để chính lệnh đó báo lỗi ồn ào ("cannot continue a terminal task"). Bỏ qua nó thì phiên của bạn bị
đẩy sang task của phiên khác mà không một dòng cảnh báo — đúng thứ tính năng này sinh ra để diệt.
Giới hạn: ngoại lệ chỉ áp cho entry engine **không** tự xoá. Khi chính workspace này đóng task bằng
`cancel`, `archive`, `ship`, hoặc `transition --to done`, mọi tham chiếu focus tới nó bị dọn theo
spec, và phiên đó rơi về con trỏ global — lúc ấy nhãn in ra là `Active (global fallback)`.
`transition --status cancelled` (không qua `--to done`) thì không dọn, nên vẫn rơi vào ngoại lệ.

## Ma trận hỗ trợ

| Khả năng | Claude Code | OpenAI Codex | GitHub Copilot | Google Antigravity | Cursor | Gemini CLI |
| --- | --- | --- | --- | --- | --- | --- |
| Cài đặt | Plugin native | Plugin native | Plugin native | Thin adapter global/project | Thin adapter global/project | Thin adapter global/project |
| Shared skills | Có | Có | Có | Qua common bundle | Qua common bundle | Qua common bundle |
| Command entrypoint | `/axon:*` | App: `/<command>` / `@<command>` · CLI: `$<command>` | `/<command>` | `/axon[-<command>]` | `/axon-*` | `/axon-*` |
| Session orientation | SessionStart hook | Skill router | Skill router | `GEMINI.md` block Antigravity | `.cursor/rules/axon.mdc` | `GEMINI.md` block Gemini CLI |
| Lựa chọn tương tác | `AskUserQuestion` | `request_user_input` khi callable | Text fallback | `ask_question` | `AskQuestion` ở Plan mode | `ask_user` |
| Permission behavior | native-hook + host approval | static allow-rules + host approval | runtime-dependent host approval | runtime-dependent host approval | beforeShellExecution + shared classifier | runtime-dependent host approval |
| Evidence level | verified | conditional | conditional | conditional | conditional | conditional |
| State engine | Dùng chung | Dùng chung | Dùng chung | Dùng chung | Dùng chung | Dùng chung |
| Session focus context | Có — đã nghiệm thu | Không | Chưa xác minh | Có — qua Conversation ID | Chưa xác minh | Không |

Hàng cuối đọc như sau. **Có — đã nghiệm thu** nghĩa là host chạy `hooks/session-start` *và* đưa
session id vào payload, đã kiểm trên máy thật (Claude Code). **Có — qua Conversation ID** nghĩa là
host expose Conversation ID trong system context block (`<user_information>`) thay vì qua hook — agent
tự đọc, prefix thành `antigravity:<uuid>` và forward làm `--context`; đã verify live trên Antigravity.
**Chưa xác minh** nghĩa là adapter có nhánh xử lý sẵn (`hooks/session-start` và `session_context.py`
nhận cả `conversation_id`), nhưng chưa ai xác nhận host đó thật sự chạy hook và gửi id — nên đừng
coi là đã cách ly. **Không** nghĩa là host không có SessionStart hook và không expose session id theo
cách agent đọc được — dùng chung `activeTaskId` global. Ở hai trường hợp sau, mọi thứ vẫn chạy đúng
như trước; thứ duy nhất thiếu là sự cách ly giữa các phiên.

## UI lựa chọn trực tiếp

Interaction contract ưu tiên capability thay vì đoán theo tên nền tảng. Nếu runtime hiện tại expose
native structured-choice, AXON hiển thị các lựa chọn để click/chọn trực tiếp. Nếu không có tool đó
(ví dụ một số CLI hoặc phiên bản host), cùng lựa chọn được render bằng menu text fallback.

- Option gợi ý luôn đứng đầu.
- Tập có hơn 3 lựa chọn dùng text fallback, trừ khi host có picker native hỗ trợ search/phân trang
  và hiển thị đầy đủ mọi lựa chọn.
- Fallback giữ `Enter = option 1`, `b = quay lại`, `q = dừng` và nhận `TASK-NNN`.
- Routine/reversible mutation dùng authorization từ lời gọi/lựa chọn và không hỏi generic lần hai.
  Chỉ high-impact thật sự (scope expansion, destructive, credential/external write,
  default/release/protected/cross-task/user-branch rebase/merge, conflict, ship/push/MR/PR) mới
  preview + confirm chính xác.
- `--json` luôn không tương tác.

Mapping canonical: Claude Code = `AskUserQuestion`; Codex = `request_user_input`; Cursor =
`AskQuestion`; Antigravity = `ask_question`; Gemini CLI = `ask_user` (khi callable); GitHub Copilot = text
fallback. Antigravity và Gemini CLI là hai host riêng, không dùng lẫn transport.

## Installer wizard

`plugins/axon/scripts/install_wizard.py` là entrypoint cài đặt/refresh chung. Các launcher
`install-axon.sh`, `install-axon.ps1`, và `install-axon.bat` chỉ tìm Python rồi gọi wizard; logic
cài thật vẫn nằm trong các installer Python hiện có.

- Claude Code, OpenAI Codex và GitHub Copilot: dùng plugin manager của host, cài/refresh ở mức
  user/global.
- Cursor, Google Antigravity và Gemini CLI: hỗ trợ `global` user-level entrypoints hoặc
  `project-local` thin adapter trong một Git repository.
- Manual installers `refresh_all.py`, `install_cursor.py`, `install_antigravity.py`, và
  `install_gemini.py` vẫn giữ nguyên cho automation.

Chọn `all` sẽ refresh common runtime/entrypoint cho Cursor, Antigravity và Gemini CLI, sau đó reinstall
Claude/Codex/Copilot bằng CLI tương ứng. CLI nào chưa có thì wizard chỉ in lệnh manual cho host đó.
Khi chạy tương tác với `all`, Cursor, Antigravity hoặc Gemini CLI, wizard hỏi đúng một lựa chọn
`global`/`project-local`; lựa chọn này ủy quyền cho cài đặt thường lệ nên không có generic confirm
lần hai. Chỉ `project-local` mới hỏi target. Chọn `q` ở menu mode hoặc gặp EOF sẽ dừng mà không chạy
lệnh nào.

Chạy nhanh từ marketplace checkout:

```bash
./plugins/axon/scripts/install-axon.sh
```

Windows:

```powershell
.\plugins\axon\scripts\install-axon.ps1
```

hoặc:

```bat
plugins\axon\scripts\install-axon.bat
```

## Claude Code

```text
/plugin marketplace add <absolute-path>/tmt-axon-kit
```

Sau đó cài plugin:

```text
/plugin install axon@tmt-plugins-official
```

Mở session mới và gọi `/axon:tasks`.

## OpenAI Codex

Cài/refresh bằng wizard canonical từ marketplace checkout:

```bash
python3 plugins/axon/scripts/install_wizard.py --host codex --mode global --yes
```

Wizard gọi plugin manager native (`codex plugin marketplace add` rồi `codex plugin add`) và chỉ
sau khi các lệnh đó thành công mới mirror runtime sang path ổn định `~/.axon/codex/axon`. Nếu chưa
có Codex CLI, wizard chỉ in lệnh manual và không tạo bundle; cài CLI rồi chạy lại cùng lệnh wizard.

Mở thread mới:

```text
$project init
$task new "Thêm xuất PDF"
$discuss TASK-1
$plan TASK-1
$execute TASK-1
```

Codex không coi thư mục `commands/` của Claude là slash command native. Router đọc command source
tương ứng và nạp skill được tham chiếu, nên không có bản contract thứ hai.

Codex tự thêm tên plugin ở UI, nên dispatcher dùng tên command ngắn:

```text
Codex app: /discuss
           @discuss
Codex CLI: $discuss TASK-1
           $plan TASK-1
           $execute TASK-1
```

Codex App hiện cho phép tìm skill/plugin command trong slash menu; UI hiển thị namespace như
`AXON Kit: Discuss`. Codex CLI dùng dispatcher `$...`.

Khi path ổn định `~/.axon/codex/axon` tồn tại, state command dùng literal
`~/.axon/codex/axon/scripts/axon-state.cmd --repo .`; cache plugin có version
chỉ là nguồn discovery, không phải prefix thực thi đã lưu.

**Shim trong cache bị chặn exec (TASK-315).** Sandbox Codex từ chối chạy
`scripts/axon-state.cmd` nằm trong cache plugin có version (`permission denied` dù file đã `0755`).
Ma trận phía trên ghi Codex định hướng phiên bằng skill router; một số runtime Codex vẫn chạy hook
SessionStart của plugin (chưa nghiệm thu đủ để đổi ô ma trận). Khi runtime Codex có chạy hook đó,
dòng `<AXON-STATE-CLI>` trả về shim của
bundle ổn định `~/.axon/codex/axon` nếu bundle tồn tại và chạy được; không thì giữ path trong
cache. Gặp exit 126 ở state shim trên bất kỳ host nào: không xin quyền rộng hơn trước, thử lại một
lần bằng path bundle ổn định, không có thì `bash <shim> …` — chi tiết ở
`skills/task-state/references/sandbox-errors.md`.

### Bootstrap kế thừa quy ước đa AI qua `AGENTS.md`

`AGENTS.md` là guide dùng chung: mọi host AXON (Claude, Cursor, Codex, Antigravity, Gemini CLI, Copilot) đọc `AGENTS.md` ở root và `AGENTS.md` lồng nhau dọc đường dẫn file đang sửa, cộng file riêng của host. Để tránh phải duy trì lặp lại các quy ước dự án đã được viết cho Claude (`CLAUDE.md`), Gemini/Antigravity (`GEMINI.md`), Cursor (`.cursorrules`) hay Copilot, file `AGENTS.md` tại root đóng vai trò bootstrap:
- Hướng dẫn Codex phát hiện có chọn lọc (chỉ đọc file tồn tại và liên quan đến task hiện tại).
- Phân định thứ tự ưu tiên (Precedence): User prompt > Platform constraints > Closest nested `AGENTS.md` > Root `AGENTS.md` > Reference guides (`GEMINI.md`, `CLAUDE.md`, Cursor/Copilot rules).
- Tuyệt đối không sao chép hay đồng bộ nội dung thủ công giữa các file hướng dẫn của từng host.
- File của host import guide dùng chung một chiều bằng một dòng `@AGENTS.md` (như `CLAUDE.md`) là được phép, không tính là sao chép.

**Host project-guide discovery (mọi host AXON):** các lệnh/skill lifecycle (`discuss` / `plan` /
`execute` / `do` / `orchestrate`, cộng `using-axon`, `executing-tasks`, `brainstorming`) và mọi
lệnh đọc hay sửa source (`explore`, `work`, `quick`, `debug`, `review`, `verify`, `ship`,
`clarify`, `project`; lệnh nhẹ được miễn nằm trong danh sách EXEMPT của
`test_contract_host_guide_discovery.py`) yêu cầu
cùng inventory exist-only trên Claude, Cursor, Codex, Antigravity, Gemini CLI và Copilot — không
chỉ Codex. Có file thì đọc; không có thì bỏ; không có file nào thì tiếp tục im lặng (không warn,
không chặn). Chi tiết canonical: `using-axon` § Host project-guide discovery.


## GitHub Copilot

Cài/refresh bằng wizard canonical từ marketplace checkout:

```bash
python3 plugins/axon/scripts/install_wizard.py --host copilot --mode global --yes
```

Wizard gọi plugin manager native (`copilot plugin marketplace add` rồi `copilot plugin install`) và
chỉ sau khi thành công mới mirror runtime sang `~/.axon/copilot/axon`. Nếu chưa có Copilot CLI,
wizard chỉ in lệnh manual và không tạo bundle; cài CLI rồi chạy lại cùng lệnh wizard.

Bắt đầu một session mới:

```text
/discuss TASK-1
/plan TASK-1
/execute TASK-1
```

Copilot CLI có plugin system native (marketplace + `plugin.json` manifest + `skills/`/`commands/`/
`agents/` directories), giống mô hình Codex hơn là thin-adapter của Cursor/Antigravity. Cài đặt là
per-developer (mỗi máy tự `plugin install`), không cần adapter repo-local.

Manifest riêng cho Copilot nằm ở `plugins/axon/.copilot-plugin/plugin.json`, mirror
`.codex-plugin/plugin.json` với field `skills`/`commands`/`agents` trỏ vào cùng thư mục nguồn
dùng chung của plugin — không có bản contract thứ hai.

Runtime thực thi được mirror sang `~/.axon/copilot/axon` để state shim có một literal path dùng
lại qua release. Bundle đã cài không chứa test suite. Chỉ chạy test từ một source checkout, tại
repository root:

```text
python3 plugins/axon/scripts/run_tests.py fast
```

Chỉ lưu prefix hẹp khi runtime thật sự hỗ trợ; không trust bare Git, Python, `gh` hoặc `glab`.

**Trạng thái hỗ trợ và ghi nhận kỹ thuật (TASK-208):**
- **Session orientation & Hooks:** Script `hooks/session-start` đã hỗ trợ xuất payload `additionalContext` (chuẩn SDK cho Copilot CLI v1.0.11+) và nhận diện `COPILOT_CLI=1` để trích xuất token session context. Trạng thái `session_context_verified` được giữ trung thực là `False` cho đến khi kiểm thử trên live binary.
- **Lựa chọn tương tác (Choice Mode):** Mặc định sử dụng text fallback (`choice_mode="text"`), in menu số rõ ràng. Điều này hoàn toàn tuân thủ interaction contract của AXON và an toàn nhất cho Copilot CLI.
- **Marketplace & Distribution:** Lệnh cài đặt đăng ký marketplace nguồn từ gốc repo và manifest `plugins/axon/.copilot-plugin/plugin.json`, tự động đồng bộ runtime sang bundle ổn định `~/.axon/copilot/axon`.
- **Permission Seeding:** `permission_seed.py` được bảo vệ theo nguyên tắc chỉ kế thừa các rule người dùng đã duyệt từ checkout chính sang worktree, tích hợp tự động qua hook session-start và install flow.

## VS Code Copilot Chat (tùy chọn)

Cài toàn bộ prompt lệnh AXON trong danh mục hiện tại ở cấp người dùng cho **profile mặc định**
của VS Code từ marketplace checkout:

```bash
python3 plugins/axon/scripts/install_wizard.py --host vscode-chat --yes
```

Đây là prompt adapter tùy chọn, **không phải host canonical thứ bảy**, tách biệt với tích hợp
Copilot CLI và không được bao gồm trong `--host all`. Tính năng này không yêu cầu cài `copilot` CLI.
Prompt tổng `/axon` vẫn có cùng các prompt riêng như `/axon-execute`, `/axon-plan`,
`/axon-tasks`. Chạy lại lệnh để refresh; nếu lệnh chưa xuất hiện, hãy reload cửa sổ VS Code.
Trong VS Code Chat, hãy chọn harness **Local**; các prompt chỉ khả dụng khi đã chọn Local.

## Google Antigravity

Google mô tả Antigravity là nền tảng agent-first có Editor, Manager, terminal, browser và
Artifacts. AXON Kit dùng entrypoint repo-local mỏng để Antigravity discovery được workflow, còn
command/skill/engine chung nằm trong common bundle của user trên máy.

### Cài đặt

```bash
python3 <literal-marketplace>/plugins/axon/scripts/install_antigravity.py --target <literal-project>
```

Installer tự nhận current directory và hỏi:

```text
AXON Kit will be installed into:
  /path/to/project

1. Install here
q. Cancel
```

Chỉ sau khi chọn `1`, installer mới thay đổi file. Dùng `--target <project>` khi chạy từ thư mục
khác; dùng thêm `--yes` chỉ cho automation đã được người dùng ủy quyền trước.

### Không đưa adapter vào commit chính

Installer quản lý một block trong `.git/info/exclude` của local clone:

```text
# axon:antigravity:start
/.agent/
/GEMINI.md
# axon:antigravity:end
```

`/.agent/` luôn được exclude vì đây là generated adapter. `/GEMINI.md` chỉ được thêm khi installer
tạo file mới; nếu dự án đã có hoặc đã track `GEMINI.md`, installer không thay đổi policy Git của
file đó. `.git/info/exclude` không được commit và không làm bẩn `.gitignore` dùng chung.

Không tạo nested `.agent/.git`: embedded repository vẫn có thể xuất hiện trong Git cha và làm luồng
update phức tạp không cần thiết.

Kết quả:

```text
<project>/
├── GEMINI.md
└── .agent/
    └── workflows/axon*.md

<user-home>/.axon/antigravity/axon/
├── commands/
├── skills/
├── scripts/
└── agents/
```

Các workflow chính:

```text
/axon
/axon-project init
/axon-task new "Thêm xuất PDF"
/axon-discuss TASK-1
/axon-plan TASK-1
/axon-execute TASK-1
/axon-review TASK-1
/axon-ship TASK-1
```

Chạy `refresh_all.py --target <project>` hoặc chạy lại installer để cập nhật. Block TMT trong
`GEMINI.md` được thay thế theo marker; nội dung ngoài marker được giữ nguyên. Installer tự loại bỏ
đúng các workflow legacy `/tmt-project`, `/tmt-task`... do phiên bản cũ tạo. Runtime không còn được
copy vào `.agent/axon` theo đường mặc định; các workflow chỉ trỏ tới common bundle của user.

## Gemini CLI

Gemini CLI là host riêng, không phải alias của Antigravity. Cả hai đọc được `GEMINI.md`, nhưng
installer dùng marker riêng và Gemini CLI discovery command tại `.gemini/commands/axon-*.toml`.

Danh sách verb "đọc hoặc dịch chuyển focus task" trong block `GEMINI.md` của cả hai host (Gemini
CLI và Antigravity) đã có `end` cạnh `select`/`pause`/`resume` — verb này cũng chỉ đọc/dịch
lease-claim của context gọi nó, không tự ý đụng task khác.
Gemini CLI chỉ discovery custom command TOML; installer tự thay đúng các file AXON Markdown legacy
theo tên canonical và không đụng command do người dùng tạo.

Global:

```bash
python3 <literal-marketplace>/plugins/axon/scripts/install_gemini.py --global
```

Project-local:

```bash
python3 <literal-marketplace>/plugins/axon/scripts/install_gemini.py --target <literal-project>
```

Các entrypoint project-local được exclude qua `.git/info/exclude`; common runtime nằm trong bundle
user. Gemini CLI dùng native `ask_user` cho text/single-select/multi-select và chỉ fallback text khi
tool thật sự không callable. Ví dụ: `/axon-project init`, `/axon-task new "Thêm xuất PDF"`,
`/axon-execute TASK-1`.

Entry point Gemini CLI và workflow Antigravity đọc `using-axon/SKILL.md` cùng
`interaction-contract/SKILL.md` trước hướng dẫn command. Tool chọn và tool giao việc chỉ dùng
khi callable trong runtime hiện tại; thiếu tool giao việc thì thực thi inline với cùng gate
workflow và evidence. Test installer kiểm tra các tham chiếu bootstrap trong bundle đã cài.
Kiểm tra này xác nhận contract adapter; chất lượng model trong phiên thực tế chưa được benchmark.

Runtime dùng common bundle ổn định `~/.axon/gemini/axon`. State command dùng literal
`~/.axon/gemini/axon/scripts/axon-state.cmd --repo .`, mỗi tool call chỉ chứa một lệnh trần;
`CLAUDE_PLUGIN_ROOT` chỉ là alias compatibility, không phải shell command. Sau khi refresh, dùng
`/commands reload` (hoặc mở session mới) để Gemini CLI nạp lại command TOML.

## Cursor

Cursor dùng entrypoint repo-local mỏng, không fork command contract. Runtime đầy đủ nằm trong
common bundle của user:

```bash
python3 <literal-marketplace>/plugins/axon/scripts/install_cursor.py --target <literal-project>
```

Installer hỏi xác nhận trước khi thay đổi. Dùng `--target <project>` khi chạy từ nơi khác; `--yes`
chỉ dành cho automation đã được ủy quyền.

Kết quả:

```text
<project>/.cursor/
├── commands/axon.md             # gọi trực tiếp trợ lý AXON
├── commands/axon-*.md       # generated command entrypoints
└── rules/axon.mdc           # always-on AXON routing rule

<user-home>/.axon/cursor/axon/
├── commands/
├── skills/
├── scripts/
├── hooks/                   # gồm cursor-before-shell (wrap PreToolUse)
└── agents/
```

### Quyền sở hữu file sinh ra và prune entry cũ

Mọi file entrypoint AXON sinh ra cho Cursor và Antigravity đều mang marker `<!-- axon:generated -->`
ở dòng cuối (sau front matter, không bao giờ trước — đặt trên `---` sẽ làm host đọc hỏng
`description`). Mỗi lần install/refresh, adapter **prune** những file generated có tên không còn
trong `COMMANDS`: đó là các entry của command đã đổi tên ở bản cũ (`axon-make-doc.md`,
`axon-make-listing.md`, `axon-marketplace.md`, `axon-axon.md`) vẫn nằm lại trong slash picker và
trỏ tới đường dẫn bundle không còn tồn tại.

Prune cố ý hẹp — chỉ xóa khi đủ **cả bốn**: file nằm trong thư mục AXON quản lý, tên đúng dạng
adapter sinh ra (`axon<ext>` / `axon-*<ext>`), được nhận là AXON-generated, và command của nó không
còn trong `COMMANDS`. File của user (kể cả đặt tên `axon-mine.md`) được **giữ nguyên và báo ra
stderr**, không bao giờ bị xóa. File sinh trước khi có marker vẫn đòi lại được nhờ chữ ký nội dung
của template cũ, và chữ ký đó phải gọi đúng tên command của chính file.

Description command Cursor mang luôn slash id — `Run the AXON Kit about workflow (/axon-about)` —
để picker fuzzy không làm `about` trông như một lệnh trần `/about`.

**Codex và Copilot không đổi gì**: hai host này là native plugin, không sinh file per-command nên
không có gì để prune, và cách gõ lệnh trần `/<command>` của chúng được giữ nguyên có chủ đích.
Gemini CLI cũng không đổi: adapter đó đã có cơ chế ownership riêng (marker `# axon:generated` ở
dòng đầu của file `.toml`) mạnh tương đương.

Installer (project hoặc `--global`) **idempotent merge** entry `beforeShellExecution` vào
`~/.cursor/hooks.json` (user-global), trỏ absolute path tới
`~/.axon/cursor/axon/hooks/cursor-before-shell`, `failClosed: false`. Giữ hook của user; JSON hỏng
→ fail-closed (không ghi đè). Reload Cursor sau install/refresh.

Adapter đọc JSON Cursor (`command`), gọi sibling `hooks/pre-tool-use` (cùng allowlist Claude), map:

| Claude decision | Cursor `permission` |
| --- | --- |
| `allow` | `allow` |
| hygiene `deny` | `deny` (+ `agent_message`) |
| empty / lỗi | `ask` (fail-open) |

Chi tiết allow scope và hygiene: `platforms/cursor/sandbox-behavior.md` trong common bundle.

**Khi Cursor hỏi approval cho lệnh state thông thường**, kiểm theo thứ tự trong mục *Smoke note*
của file đó. Bước đầu tiên là mở `~/.cursor/hooks.json`: nếu `command` của `beforeShellExecution`
trỏ tới một đường dẫn không tồn tại (điển hình là một thư mục tạm), hook không hề chạy và với
`failClosed: false` Cursor hỏi cho mọi lệnh. Sửa bằng cách chạy lại installer rồi reload Cursor.
Không đăng ký `cursor-before-shell` dưới `preToolUse`: ở event đó Cursor nhận `"ask"` nhưng không
thực thi nó, nên verb high-impact sẽ chạy thẳng.

**SessionStart bash-wrap (TASK-317).** Khi Cursor set `CURSOR_PLUGIN_ROOT` và shim
`~/.axon/cursor/axon/scripts/axon-state.cmd` tồn tại, SessionStart tiêm
`<AXON-CURSOR-STATE-INVOKE>` với dòng copy-paste `bash <shim> --repo . <verb> …`. Direct bare exec
shim ngoài workspace thường exit **126** (sandbox path-exec, không phải thiếu `+x`); agent phải
thử bash-wrap trước khi xin `required_permissions: all`. `<AXON-STATE-CLI>` vẫn có cho hook
matcher; trên Cursor ưu tiên dòng bash-wrap. Chi tiết ladder: hook allow → 126 → bash → `all`
trong `platforms/cursor/sandbox-behavior.md`.

`rules/axon.mdc` (và mỗi global command entrypoint, khi cài `--global`) mang nguyên văn khối
`skills/task-state/command-hygiene-digest.md` — thay vào chỗ token `{{COMMAND_HYGIENE_DIGEST}}` lúc
install, giống cách `{{COMMON_BUNDLE}}` được thay. Claude Code có SessionStart hook tiêm digest này
vào mọi phiên; Cursor không có cơ chế tương đương nên rule always-on là nơi duy nhất mang nó liên
tục — thiếu digest nguồn thì `install_cursor.py` raise lỗi ngay, không âm thầm render rule mỏng hơn.

### Generated adapter luôn local

Installer chỉ quản lý các path AXON sở hữu và thêm chúng vào `.git/info/exclude`:

```text
# axon:cursor:start
/.cursor/commands/axon.md
/.cursor/commands/axon-*.md
/.cursor/rules/axon.mdc
# axon:cursor:end
```

Không thêm `/.cursor/` rộng, không sửa `.gitignore`, không xóa hoặc exclude rule/command Cursor
khác của user/team. File Cursor đã track vẫn được giữ nguyên. Chạy `refresh_all.py --target
<project>` hoặc chạy lại installer để update common bundle, sau đó reload Cursor.

## Biến môi trường tương thích

Engine hiện dùng `CLAUDE_PLUGIN_ROOT` để tìm script. Codex/Copilot router và
Cursor/Antigravity/Gemini CLI adapter đặt biến này về plugin bundle tương ứng trong cache/common
user workspace. Đây là tên compatibility legacy, không có nghĩa engine phụ thuộc Claude Code.

## Quy tắc không được lệch

- Command source of truth: `plugins/axon/commands/*.md`.
- Skill source of truth: `plugins/axon/skills/*/SKILL.md`.
- Mọi nền tảng dùng cùng `scripts/task_state.py`.
- `--json` luôn là JSON thuần.
- Routine mutation dùng invocation/selection authorization; high-impact thật sự mới cần exact
  preview/confirmation.
- Adapter không được tự sửa state, journal hoặc events.

## Cập nhật

- Claude Code: reinstall plugin và mở session mới.
- Codex: chạy `install_wizard.py --host codex --mode global --yes` rồi mở thread mới.
- GitHub Copilot: chạy `install_wizard.py --host copilot --mode global --yes` rồi mở session mới.
- Antigravity: pull marketplace mới, chạy `refresh_all.py --target <project>`, reload workspace.
- Cursor: pull marketplace mới, chạy `refresh_all.py --target <project>`, reload workspace.
- Gemini CLI: pull marketplace mới, refresh common bundle/adapter và mở session mới.

## Smoke diagnostics local

Sau khi cài hoặc refresh, có thể kiểm tra discovery CLI cục bộ mà không đăng nhập, gọi network hay
mở GUI:

```text
python3 plugins/axon/scripts/platform_smoke.py
```

Kết quả `PASS` nghĩa là binary host chạy được `--version`; `SKIP` nghĩa là host không có binary
trên máy hoặc không có standalone probe; `FAIL` chỉ ra binary local trả lỗi. Đây là diagnostics
cho adapter/discovery, không thay thế fixture contract hoặc live acceptance có credential.

## Sổ install target & auto-refresh sau ship

Mỗi lần cài (wizard hoặc `refresh_all.py`/`install_cursor.py`/`install_antigravity.py`/
`install_gemini.py`) đều ghi target vào một **sổ máy-local** `~/.axon/installs.json` (theo
`AXON_COMMON_HOME` nếu đặt). Sổ là per-máy có chủ đích: target khác nhau theo máy, sống sót qua
`/plugin update`, và không commit.

- `refresh_all.py --all-registered` đọc sổ và refresh **mọi** target đã ghi trên máy này:
  - Cursor / Antigravity / Gemini CLI (adapter copy-file): refresh **trọn vẹn** — chép lại bundle.
  - Claude / Codex / Copilot (marketplace-plugin): tự **kéo bản mới về cache** (`marketplace add` +
    `plugin install`). Codex/Copilot còn mirror common runtime ổn định. **Reload
    vẫn do người dùng**: restart Claude / mở thread Codex mới / mở session Copilot CLI mới.
- `refresh_all.py --prune` (hoặc `--all-registered --prune`) bỏ khỏi sổ những target project có path
  không còn tồn tại; entry global luôn được giữ.
- Effect ví dụ `plugins/axon/examples/effects/refresh-installs.py` gắn vào event `ship.l3`: sau khi
  MR/PR L3 merge vào default branch, nó gọi `refresh_all.py --all-registered --prune` để tự refresh
  các target trên máy vừa ship, và gộp reminder reload vào kết quả ship. Effect **fail-closed** về
  `warn` và **không chặn** ship. Để bật: copy sang `.planning/effects/refresh-installs.py` rồi thêm
  rule `when: ship.l3` qua `/axon:rule`. Máy khác tự refresh ở lần install/refresh kế tiếp (sổ là
  máy-local).

## Con trỏ sang phần nạp theo nhu cầu

Từ TASK-247, luật "Invocation hygiene" và "Sandbox / tool-not-available error handling" nằm ở
`skills/task-state/references/invocation-hygiene.md` và `skills/task-state/references/sandbox-errors.md`.
Adapter của Cursor, Gemini, Antigravity, Codex và Claude Code trỏ thẳng vào hai file này; bundle
chung chép nguyên thư mục skill nên mọi host đều đọc được.
