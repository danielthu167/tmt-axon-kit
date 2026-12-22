# 09 · Luồng chi tiết của từng command

> **Phiên bản:** `1.185.14-beta`

Viết nội dung, ảnh, tài liệu sản phẩm/giải pháp, slide và đọc tài liệu đầu vào không thuộc AXON; AXON không có command cho các việc đó.

Khi dispatch cloud, coordinator vẫn giữ lease: heartbeat luôn truyền cùng `--holder` và `--context` như acquire, để tránh bị engine từ chối giữa run. Subagent chạy lâu làm coordinator không heartbeat được, nên trước khi phái thì heartbeat kèm `--ttl` dài hơn run dự kiến.

Tài liệu này mô tả hành vi tương tác thực tế của plugin: command kiểm tra `.planning` ra sao,
chọn task nào, hiển thị lease/run thế nào, lúc nào hỏi người dùng và command tiếp theo là gì.
Cú pháp và field contract đầy đủ vẫn nằm ở [05-commands.md](05-commands.md).

---

## 1. Sơ đồ khối tổng thể

Sơ đồ này là điểm đọc đầu tiên cho toàn bộ command. Hình thoi là điều kiện; nhánh có nhãn
`Có/Không` thể hiện quyết định của plugin hoặc lựa chọn của người dùng.

```mermaid
flowchart TD
    START([Gọi command]) --> STATE{Command có cần task state?}

    STATE -->|Không| DIRECT[clarify · quick · explore · verify --changed]
    DIRECT --> DIRECT_RESULT[Thực hiện độc lập hoặc hỏi init khi cần lưu]

    STATE -->|Có| INIT{Đã có .planning?}
    INIT -->|Không| ASK_INIT{Người dùng đồng ý init?}
    ASK_INIT -->|Không| STOP([Dừng, không ghi file])
    ASK_INIT -->|Có| SETUP[Khởi tạo tại workspace hiện tại]
    SETUP --> PREFLIGHT
    INIT -->|Có| PREFLIGHT[Preflight]

    PREFLIGHT --> PROJECT{Command cần task cụ thể?}
    PROJECT -->|Không| PROJECT_FLOW[project · report · task list]
    PROJECT -->|Có| RESOLVE{Xác định được một task?}

    RESOLVE -->|Không có task phù hợp| FALLBACK[Tạo task · explore · dừng]
    RESOLVE -->|Nhiều task| CHOOSE[Hiện bảng và yêu cầu chọn]
    CHOOSE --> TARGET
    RESOLVE -->|Task ID / active / task duy nhất| TARGET[Hiện task + status + step]

    TARGET --> BUSY{Foreign lease hoặc run?}
    BUSY -->|Có| BLOCKED[Hiện holder và yêu cầu chọn task khác hoặc dừng]
    BUSY -->|Không| STATUS{Task active?}

    STATUS -->|paused / blocked / failed| RESUME{Blocker đã được xử lý?}
    RESUME -->|Không| STOP
    RESUME -->|Có| ROUTE
    STATUS -->|Có| ROUTE{Route theo command và step}

    ROUTE --> WORKFLOW[discuss → work → review → ship]
    ROUTE --> SPECIAL[debug · do · orchestrate]
    ROUTE --> MANAGEMENT[select · update · pause · cancel · archive]

    WORKFLOW --> RESULT([Ghi state/artifact và hiện next command])
    SPECIAL --> RESULT
    MANAGEMENT --> RESULT
    PROJECT_FLOW --> RESULT
```

Thứ tự gợi ý của `clarify` / `explore` / `/axon` lấy từ thang kích thước mềm trong
`axon:interaction-contract` § *Soft size taxonomy (routing hint)* — gợi ý, không phải cổng chặn.
Phân vân giữa `small` và mức có task thì `/axon:work` đứng đầu.

### Cách đọc nhanh

```text
1. Command không cần state chạy độc lập.
2. Command cần state phải init và preflight.
3. Plugin xác định một task hoặc yêu cầu người dùng chọn.
4. Foreign lease/run chặn việc mutate.
5. Task bị pause/block/fail phải được xác nhận trước khi resume.
6. Cuối cùng route theo command/step và luôn hiện next command.
```

Các ngoại lệ quan trọng không nhét vào sơ đồ:

- Có `TASK-NNN` tường minh: không được tự thay bằng task khác.
- `/debug` không có ID: luôn hiện active task và hỏi dùng task nào hoặc tạo task mới.
- Chọn task không đồng nghĩa với tự chạy bước kế tiếp.
- `/ship` là command duy nhất được merge, mở PR hoặc discard task branch.

---

## 2. Preflight chung

Mọi command đọc hoặc thay đổi task đều gọi state CLI `preflight` trước:

```text
Command được gọi
  ↓
Xác định workspace + control root + <control-root>/.planning
  ↓
state.json tồn tại?
  ├─ Không
  │   → Hiện chính xác đường dẫn chưa được khởi tạo
  │   → Nếu không phải Git repo: báo project init yêu cầu Git và dừng
  │   → Hỏi: "Initialize AXON Kit in this workspace now?"
  │      ├─ Yes → chạy setup → chạy lại preflight → tiếp tục command ban đầu
  │      └─ No  → dừng, không tạo file
  └─ Có
      → Đọc index nhỏ
      → Hiện active task (nếu có)
      → Lọc task theo guard của command
      → Hiện lease + run đang hoạt động
      → Resolve/chọn task
      → Chạy command
```

Preflight là dữ liệu nội bộ của coordinator. Với command có `--json`, output cuối chỉ chứa JSON
của command đó, không nối thêm JSON preflight.

Mọi nhánh preflight (cả khi chưa có task) trả trường `chatLanguage: {value, tier}` — `lang.chat` đã
phân giải, `null` nếu resolver lỗi (TASK-246). Đó là kênh dự phòng cho khối `<AXON-CHAT-LANGUAGE>` mà
hook SessionStart chèn; xem bước 0b.

**Payload coordinator (`--include`, TASK-194).** Command lifecycle gọi preflight **một lần** kèm
`--include` với đúng những khối nó dùng, thay cho các lệnh đọc riêng (`show`, `status`,
`evidence … status`, `policy enforce --scope plan.review`) trước mutation đầu tiên:

| Command | `--include` |
| --- | --- |
| `/axon:discuss` | `requirements` |
| `/axon:plan` | `planReview,requirements` |
| `/axon:execute` | `crossRepo` |
| `/axon:review`, `/axon:verify`, `/axon:ship` | `evidence` |
| `/axon:orchestrate` | `evidence,planReview,documentation` |
| `/axon:do` | không có — task chưa tồn tại lúc preflight, mọi khối sẽ là `null` |

- `evidence.review` / `evidence.verify`: `{status, fresh, reason, headSha, baseSha, bindingHash}`.
  `fresh=false` khi chính kind đó stale, base trôi, workspace hỏng, hoặc `binding stale`.
- `planReview.requirement` (`required|skip`, rule LOCK `plan.review` thắng preset);
  `requirements` = `{planReview, research, review, verify}` → `required|optional|skip`.
- `crossRepo` = `{blockers, affected, changedFilesConsidered: false}`.
- `documentation`: rule `docs-in-sync` đang bật, các cặp code/docs đã chuẩn hoá và
  `requiredDocs`. Trước duyệt spec/plan, đưa các tài liệu vào kế hoạch và verification;
  đường tạo task đọc lại khối này sau `create`. Scope rỗng, sai, thư mục hoặc glob trả
  `unknownScope=true` cùng toàn bộ cặp; lỗi cặp được báo ở `rules[].error`.

Payload chỉ để **tư vấn**, không phải nguồn quyền: mọi mutation vẫn kiểm lại trong engine và
fail-closed. Luật tái dùng dựa trên nó: `/review` và `/orchestrate` không dispatch reviewer lần hai
khi `evidence.review.fresh=true`; `/verify` không chạy lại suite khi `evidence.verify.fresh=true`
(cùng `bindingHash`); còn lại giữ luật độ sâu cũ — base stale thì `all`, vòng sửa trên cùng base
đã có PASS thì `affected`; `/plan` chỉ dùng lại research khi file tài liệu
trong ledger tồn tại và hợp lệ — dòng log trơn tính là miss.

**Handoff qua Checkpoint bền vững trước prompt người dùng.** Mọi command tracked (`task`, `do`, `debug`, `verify`, `discuss`, `plan`, `execute`, `review`, `orchestrate`, `ship`) trước khi hiển thị prompt xin ý kiến/quyết định của người dùng hoặc dừng bước đều phải tạo checkpoint bền vững (`checkpoint TASK-NNN --kind <kind> [--artifacts <paths>] [--pending-decision <json>]`). Các artifact bàn giao (`summary.md`, `spec.md`, `plan.md`, v.v.) được commit bền vững ngay tại checkpoint thay vì để rơi vào trạng thái residue uncommitted. Khi người dùng đưa ra lựa chọn, quyết định được phân giải bằng `checkpoint TASK-NNN resolve` hoặc `approval TASK-NNN`.

Preflight còn trả trường `planningResidue` = `{dirty, count, paths, truncated}`: file control-plane đang chưa commit trong `.planning` do lỗi gián đoạn hoặc các tác vụ ghi legacy ngoài checkpoint. Đây là lưới an toàn phụ: mutation kế tiếp sẽ dọn và commit riêng phần đó dưới `[planning] residue: …`. `paths` bị cắt bớt cho gọn payload, `count` luôn là tổng thật. Muốn commit ngay thì `sync --manual`; `project doctor` báo cùng tình trạng này bằng warning `planning_tree_dirty`.

Khi `planning.sync=remote` và một commit `.planning` trước đó chưa push được, preflight có thêm
trường `pendingPush` = `{commit, recovery, message}` (TASK-515). `recovery` là
`sync --retry-push` khi HEAD còn đúng commit đó, `sync --resume-after-rebase` khi HEAD đã dịch
hoặc đang rebase, và `project doctor` khi record hỏng (preflight không quarantine record, để cổng
mutation vẫn chặn). Chạy lệnh đó trước, vì mutation kế tiếp sẽ bị từ chối với `pending_push`.
Hết pending thì trường này biến mất.

Nếu commit planning chưa push được (`pending_push`), lệnh khôi phục là `sync --retry-push` (HEAD chưa đổi) hoặc `sync --resume-after-rebase`.

Ba command ngoại lệ:

| Command | Khi chưa có `.planning` |
| :-- | :-- |
| `/axon:explore` | Có thể thảo luận; chỉ hỏi init khi cần lưu/create/attach |
| `/axon:verify --changed` | Verify Git diff hiện tại, không cần task state |
| `/axon:quick` | **Không hỏi init**; chỉ ghi project journal khi đã init, nếu chưa thì sửa untracked |

`/axon:project init` là command tạo state nên không hỏi init lần nữa.

### Bước 0 — phân giải ngôn ngữ trước khi viết

Cùng tính chất với bước 0: không đọc state task, không cần lease, chạy được cả khi `.planning` chưa
init.

| Lúc nào | Scope gọi | Ai gọi |
| --- | --- | --- |
| Mỗi command, trước khi soạn câu trả lời | `lang.chat` | `axon:interaction-contract` |
| Trước khi viết `spec.md` / `plan.md` / `reason` của rule | `lang.docs` | `axon:brainstorming`, `axon:writing-plans`, `axon:orchestrated-authoring`, `/axon:explore` (khi tự lưu spec), `/axon:rule` |
| Trước khi viết hoặc sửa code | `lang.comment` **và** `lang.content`, tách riêng | `axon:executing-tasks`, `axon:executing-plans`, `axon:subagent-driven-development`, `/axon:debug`, `/axon:work`, `/axon:quick` |
| Trước khi viết commit bump, title và mô tả MR/PR | `lang.git` | `axon:finishing-a-development-branch` |

Giá trị trả về được **áp dụng bất kể `tier` nào** — repo chưa cấu hình gì vẫn nhận một câu trả lời
thật (builtin `en` cho comment và doc), chứ không phải một khoảng trống để agent tự quyết theo thói
quen. Hai ngoại lệ:

- Giá trị `auto` của `lang.content` nghĩa là "không ràng buộc" — bám theo string đã có trong file.
- `lang.chat` ở `tier=builtin` (chưa có rule **và** chưa khai `profile.language`): bám theo ngôn ngữ
  dev đang dùng thay vì ép `en`. Hội thoại là trục duy nhất mà người ta tự thể hiện câu trả lời ngay
  trong câu hỏi; văn bản ghi ra đĩa không có tín hiệu đó nên `en` vẫn là sàn.

Với `lang.chat`, `axon:interaction-contract` không tự gọi policy trước: nó đọc khối
`<AXON-CHAT-LANGUAGE>` hook SessionStart đã chèn, rồi trường `chatLanguage` của preflight, và chỉ chạy
`policy enforce --scope lang.chat` trên host không có cả hai. Giá trị lấy khi `tier` là `own_rule`,
`lang.default` hoặc `global_profile`; `tier=builtin` thì hook không chèn gì và agent bám theo ngôn
ngữ dev.

`profile.language` chỉ tới được `lang.chat`. Hai trục comment/content phải hỏi **hai** lần, không
gộp: comment là dev đọc, content là khách hàng đọc, và hai thứ đó thường khác ngôn ngữ nhau trong
cùng một file. Bảng mặc định đầy đủ: [12-rules-engine.md](12-rules-engine.md).

## 3. Cách gọi lệnh shell (áp cho MỌI lệnh, không riêng state CLI)

Mỗi tool call chỉ chạy **một lệnh trần**. Không nối `&&` / `;`, không pipe, không redirect,
không biến shell hay vòng `for`, không nhét code interpreter nhiều dòng vào dòng lệnh.

Lý do là có hai lớp kiểm tra độc lập, và chỉ lớp thứ hai đọc allow-rule đã lưu:

1. **Host có thể phân tích chuỗi lệnh trước.** Trên Claude Code, `$VAR` / `$(…)` / dấu `{` kèm
   nháy bị coi là cố tình che giấu ý đồ (`simple_expansion`, `expansion obfuscation`) và host hỏi **bất kể
   allow-rule nào**. Đây là hành vi riêng của Claude Code, không phải hook của AXON, và năm host
   còn lại chưa quan sát thấy làm vậy.
2. **Sau đó lệnh mới được khớp với allow-rule đã lưu.** Phần này áp cho cả sáu host. Chuỗi nối
   đòi **mọi** segment đều khớp, còn nút "don't ask again" chỉ lưu đúng segment được đề nghị —
   nên sổ rule phình ra mà prompt vẫn còn.

Trên Claude Code, hook của AXON đã tự duyệt sẵn một nhóm khi lệnh **để trần**: git chỉ-đọc
(`status`, `log`, `diff`, `branch`, `rev-parse`, `show`, `remote`), lệnh đọc file
(`ls`, `cat`, `head`, `tail`, `grep`, `rg`, `find`, `wc`) khi mọi đường dẫn nằm trong repo **hoặc
trong khu cài AXON** (thư mục plugin đang chạy, các bản version cạnh nó dưới plugin cache, và các
thư mục bundle từng host dưới `~/.axon` — **không** phải bản thân `~/.axon`, nơi đặt
`profile.json`/`config.json`), verb thường của state CLI, và
`run_tests.py fast|slow|all|affected`. Chỉ cần thêm
`&&`, `;`, `|`, redirect, `$` hay glob chưa quote (`*.md`) là hook buông — nối lệnh làm **mất một
đảm bảo đang có**, chứ không chỉ trượt một rule.

Có một ngoại lệ cố ý: nếu thứ duy nhất bạn nối thêm chỉ để **cắt bớt output** (`| head -5`,
`| wc -l`) vào một lệnh vốn đã được tự duyệt, hook **từ chối kèm lý do** thay vì im lặng đẩy cho
host hỏi — vì bản trần vốn miễn phí, để host hỏi là mất một lần làm phiền không đổi lấy gì. Đuôi
là lệnh thật (`| grep`, `| jq`, `; make`) hoặc redirect ra file thì vẫn đẩy cho host, vì bỏ đuôi
đi là đổi luôn thứ bạn yêu cầu.

Hệ quả thực tế: **gộp lệnh không tiết kiệm lượt**. Chuỗi nối không bao giờ lưu được thành rule;
lệnh trần thì lưu được và về dần mức không hỏi, lại chạy song song được. Binary ngoài nhóm trên
(`node`, `npm`, `du`, `echo`) lần đầu vẫn hỏi dù tách hay gộp — khác biệt là tách thì chỉ trả giá
một lần.

Một lưu ý về chính `run_tests.py`: bốn tier trần nằm trong nhóm tự duyệt, nhưng cờ
`--require-clean` (thêm ở TASK-148, bắt cây phải sạch trước khi chạy để kết quả làm bằng chứng
được) **không** nằm trong bộ phân loại của hook, nên lệnh mang cờ đó rơi về đường hỏi bình thường
của host. Đây là đánh đổi có chủ ý: cờ này hiếm dùng, và nới allowlist của hook cho nó là việc
riêng, không gộp vào task thêm cờ.

**Cursor (TASK-215):** cùng classifier qua `beforeShellExecution` → `hooks/cursor-before-shell`
(wrap `pre-tool-use`). Install/refresh Cursor merge `~/.cursor/hooks.json`; reload Cursor để
có hiệu lực. Codex / Antigravity / Gemini / Copilot vẫn không có shell auto-approve tương đương.

**Bootstrap Gemini/Antigravity:** entrypoint đọc `using-axon/SKILL.md` và
`interaction-contract/SKILL.md` trước `commands/<command>.md`. Menu Antigravity nạp hai skill
trước khi định tuyến lựa chọn. Chỉ chọn tool khi callable; thiếu tool giao việc thì chạy inline
và giữ các gate workflow. Gemini CLI gọi command theo dạng `/axon-<command>`.

**Bootstrap SessionStart (TASK-383):** hook tiêm `skills/using-axon/session-bootstrap.md`
(≤ 2.500 B) thay cho toàn bộ `using-axon/SKILL.md`; phần còn lại nạp theo nhu cầu bằng tool
Skill. Dạng dài của hygiene chỉ được dựng khi `AXON_SESSION_CONTEXT_MAX_BYTES` được đặt tường
minh (digest vẫn đứng đầu). Thiếu hoặc rỗng bootstrap thì hook quay về `SKILL.md` đầy đủ; host
không có hook (Codex, Gemini, Antigravity, Cursor rule) vẫn đọc skill đầy đủ.

**Cursor sandbox path-exec (TASK-317):** hook auto-allow không thay sandbox chặn direct exec shim
ngoài workspace (exit 126). SessionStart tiêm `<AXON-CURSOR-STATE-INVOKE>` —
`bash ~/.axon/cursor/axon/scripts/axon-state.cmd --repo . <verb> …` — khi bundle tồn tại; thử
bash-wrap trước `required_permissions: all`. Chi tiết:
`platforms/cursor/sandbox-behavior.md` và `skills/task-state/references/invocation-hygiene.md`.

Cần cắt output thì dùng cờ của chính lệnh (`--json`, `--limit`, `-n`), đừng `| head`. Cần đọc file
thì dùng khả năng đọc file của agent thay vì `cat`. Cần logic hoặc commit message nhiều dòng thì
ghi ra file rồi chạy `python3 <path>` / `git commit -F <path>` trần. Gọi binary **thường** bằng tên
trần (`python3`), không bằng đường dẫn tuyệt đối — hook chỉ duyệt token chương trình dạng trần.
Riêng state CLI là ngoại lệ: shim được đối chiếu bằng realpath, nên đường dẫn tuyệt đối theo quy
tắc gọi lệnh state vẫn đúng.

Ba hình dạng bị hook **từ chối kèm cách sửa**, vì chúng tốn một lần hỏi mà không allow-rule nào cứu
được: heredoc chứa `{` kèm dấu nháy, `cd X && lenh` (và cả `cd X; lenh`), và `bash -c "..."` ở mọi
cách viết cờ. Từ chối chứ không im lặng, vì cả ba đều có cách viết lại máy móc — agent sửa ngay
trong lượt, thay vì đẩy giá sang bạn. Bảng đối chiếu hình dạng ↔ cách sửa nằm ở
[12-rules-engine.md](12-rules-engine.md) mục "Lớp cưỡng chế thứ hai".

Chi tiết đầy đủ nằm ở mục "Command hygiene" trong `skills/task-state/SKILL.md`. Bản rút gọn của mục
đó được chép nguyên văn vào mọi định nghĩa subagent, nên worker và reviewer có luật ngay khi được
dispatch — không phải mở file mới thấy.

## 4. Quy tắc chọn task

### Command có task ID

```text
TASK-NNN được truyền
  ├─ Không tồn tại → báo invalid, không chọn task khác
  ├─ Sai status/step → hiện status/step thật + guard command yêu cầu
  └─ Hợp lệ → hiện task + lease/run → tiếp tục
```

### Command không có task ID

```text
Phiên này có focus riêng?
  ├─ Có, và tương thích → dùng task của section/session hiện tại
  ├─ Có, nhưng KHÔNG tương thích → báo incompatible kèm status/step thật, DỪNG
  │     (không rơi về global: đó là task phiên khác vừa chạm)
  └─ Không có → có activeTaskId global tương thích?
      ├─ Có → dùng task global
      └─ Không
          ├─ 1 task tương thích → hiện và dùng trực tiếp; lời gọi command đã ủy quyền đúng target
          ├─ >1 task tương thích → hiện bảng đánh số → bắt buộc chọn
          └─ 0 task tương thích → chạy nhánh fallback riêng của command
```

Chọn task với context chỉ thay đổi focus context đó; không có context mới thay đổi
`activeTaskId`. Việc chọn chỉ nạp `summary.md`/`progress.json`, không tự chạy command workflow kế
tiếp.

### Lease và run

Trước command có thể sửa code/state, plugin phải hiện:

```text
TASK-003 · active/executing · Fix payment retry
Lease: session-ci on build-host · expires 10:35
Run: running · attempt 2/3 · until review
```

- Lease của session hiện tại → resume cùng holder.
- Lease còn hiệu lực của session khác → không được chiếm; chọn task khác hoặc dừng.
- Read-only command (`report`, `show`, `status`, `log`, `verify`) chỉ hiển thị, không sửa lease.

## 5. Project commands

### `/axon:project init`

```text
Xác định Git workspace
  ↓
Có --sync?
  ├─ Có    → resolve resolvedSyncMode từ flag, không hỏi mode
  └─ Không → hỏi local/remote đúng một lần
  ↓
Có --control-path?
  ├─ Không → tạo/repair <workspace>/.planning
  └─ Có    → dùng đúng control worktree được chỉ định
  ↓
Setup consume resolvedSyncMode, không hỏi lại
  ↓
Migrate legacy nếu có → validate
  ↓
Hiện workspace/control root/state path
  ↓
Có task open?
  ├─ Không → gợi ý /task new
  └─ Có    → gợi ý /tasks
```

### `/axon:project info`

```text
Preflight
  ├─ Chưa init → hiện path + "not initialized" → hỏi có init không
  └─ Đã init   → hiện workspace/control/planning/state/storage mode/active task
```

### `/axon:project configure`

```text
Preflight → init nếu người dùng đồng ý
  ↓
Host project-guide discovery (AGENTS.md + guide của host) → đọc README/scripts/CI/docs
  ↓
Đề xuất context/architecture/standards/policy
  ↓
Người dùng duyệt
  ↓
Tạo phần còn thiếu, không ghi đè nội dung hiện có
```

### `/axon:project doctor [--fix]`

```text
Preflight
  ├─ Chưa init → báo không có state để kiểm tra → hỏi init
  └─ Đã init
      → kiểm schema/policy/artifact/activeTaskId/lease/worktree
      → không --fix: chỉ báo cáo
      → --fix: chỉ repair xác định, không xóa branch/worktree
```

### `/axon:project map [--focus ...]`

```text
Preflight → init nếu được duyệt
  ↓
--focus? → 1 mapper : không → 4 mapper song song
  ↓
Ghi .planning/codebase/*
  ↓
CONCERNS.md ## Security có Critical/High? → in lên đầu (path:line + loại, không chép secret) + gợi ý tạo task
  ↓
Báo phần đạt/thiếu → gợi ý task command phù hợp
```

## 6. Task discovery và reporting

### `/axon:tasks`

```text
Preflight → init nếu được duyệt
  ↓
List task open; đánh dấu active / suggested / leased / running
  ├─ Không có task → chọn n=create hoặc q=quit → **kết thúc lượt**
  └─ Có task (kể cả đúng 1 task) → hiện chooser → **kết thúc lượt**
      (không select, không load lệnh bước trong lượt này)
  ↓  (lượt sau — người dùng chọn TASK-NNN / số / native)
    select TASK-NNN
      ↓
    heldBy khác null? (task đang bị phiên khác giữ)
      ├─ Có, heldBy.kind == "claim" → hiện ai giữ/từ lúc nào → hỏi: chọn task khác / chờ / tiếp quản
      │   (lease TASK-NNN unclaim --holder <session> --context <session> --force)
      ├─ Có, heldBy.kind == "lease" → BLOCKER thật (phiên khác đang thực thi) → dừng, không load lệnh bước;
      │   tiếp quản chỉ khi người dùng chủ động khẳng định, bằng
      │   lease TASK-NNN release --holder <session> --force (hành động mạnh, có thể cướp lease của
      │   tiến trình đang chạy)
      └─ Không
      ↓
    paused|blocked|failed?
      ├─ Có → hiện reason → hỏi resume sau khi blocker được xử lý
      │     After resume succeeds → re-read the task projection → tiếp tục heldBy / fail-closed /
      │     select-to-dispatch bên dưới (chưa load step). nextCommand thiếu/invalid → fail closed;
      │     lifecycle → load step ngay; không phải lifecycle → next-action menu
      └─ Không
      ↓
    Nạp summary/progress → nextCommand là lệnh bước (discuss/plan/work/execute/verify/review/ship/debug)?
      ├─ Có → việc chọn task CHÍNH LÀ lời đồng ý: load lệnh bước và chạy tiếp ngay (giữ nguyên
      │   mọi guard của lệnh đó), không hỏi xác nhận lần hai
      └─ Không (vd `/axon:task show` khi waitingOn=scope-approval) → hiện next-action menu → **kết thúc lượt**
```

### `/axon:report [--all] [--health] [--json]`

```text
Preflight → init nếu được duyệt
  ↓
Đọc state/progress/dependency/lease
  ↓
In dashboard hoặc JSON
  ↓
Không select, resume hoặc execute
```

### `/axon:task list|show|status|log`

- `list`: lọc và hiển thị task; `--interactive` chuyển sang flow `/tasks`.
- `show TASK-NNN`: hiện task record + summary/progress, kể cả task không active.
- `status [TASK-NNN]`: thiếu ID thì hiện active task; không có active thì mở chooser.
- `log TASK-NNN`: đọc timeline `events.jsonl`, không đổi state.
- `history TASK-NNN [--full] [--json]`: tổng hợp timeline từ mọi nguồn task, không đổi state.

## 7. Task management commands

### `/axon:task new "..."`

```text
Preflight → init nếu được duyệt
  ↓
Có active/running task?
  ├─ Có → báo task mới sẽ thành activeTaskId; task cũ không bị pause
  └─ Không
  ↓
Validate metadata/dependency/scope
  ↓
Create TASK-NNN + artifacts → activeTaskId=TASK-NNN
  ↓
preset full? → next /discuss
fast-track/debug? → next /execute hoặc /debug
```

### `/axon:task select|next|continue`

- `select TASK-NNN`: chọn task chưa terminal; không chạy workflow.
- `next`: chỉ đề xuất task ready theo dependency/priority/lease; `--select` mới chọn.
- `continue [TASK-NNN]`: chọn, nạp summary/progress và hiện next command.
  `paused|blocked|failed` chỉ resume khi có `--resume` và blocker đã được xác nhận xử lý.

### `/axon:task update`

```text
Preflight TASK-NNN → hiện lease/run
  ↓
Validate metadata/dependency cycle
  ↓
Đổi preset?
  ├─ step draft|ready → cho phép
  └─ step khác → từ chối; tạo task mới nếu scope/workflow đã đổi
  ↓
Update state + event
```

### `/axon:task pause|block|resume`

- `pause`: `active→paused`, giữ nguyên step.
- `block`: ghi reason, `→blocked`, giữ nguyên step.
- `resume`: hiện reason/dependency/lease; chỉ `→active` khi điều kiện tiếp tục đã được xác nhận.
  After resume succeeds: thiếu/invalid `nextCommand` → fail closed; lifecycle → load step ngay
  (không next-action menu lần hai); không phải lifecycle → next-action choice.

### `/axon:task end`

- Không tham số id: cần `--context <session>`; engine gom mọi task context đang giữ lease/claim.
- Mỗi task giữ được: stop run đang chạy → ghi Handoff + checkpoint `handoff` → `pause` →
  release lease → release claim, đúng thứ tự. Task không active (paused/blocked/failed): giữ
  nguyên status, không pause, vẫn release lease/claim của chính context này.
- Task bị context khác giữ, hoặc lease đọc lỗi, → skip, giữ nguyên. `--dry-run` chỉ liệt kê
  hành động, không mutate.

### `/axon:task note|cancel|archive`

- `note`: append audit event, không đổi lifecycle.
- `cancel`: cancel luôn phải confirm sau preview task/branch/commit/lease.
- `archive`: archive và `--force` luôn phải confirm; chỉ task terminal, từ chối khi task open còn
  phụ thuộc nếu không có exact force authorization.

### `/axon:stop [--note "<text>"] [--dry-run]`

Lệnh nhẹ (chỉ nạp `axon:lean-core`), không confirm: lệnh gọi đã ủy quyền mọi bước một lần; một
`/axon:ship` mà nó gọi vẫn giữ cổng riêng. Không ghi memory của host, task là nơi lưu.

```text
1. preflight --context <session>
  ↓
2. Việc đang chạy của phiên (subagent, lệnh nền, workflow, monitor, run cloud):
   đọc trạng thái cuối TRƯỚC, rồi mới dừng; cái không dừng được ghi là "đang chạy";
   run AXON dừng ở bước 8 bằng end; đóng tab trình duyệt phiên đã mở
  ↓
3. Kiểm kê: repo đã ghi, path đã đổi, path lẫn hunk của phiên khác, việc dở
  ↓
4. Task: đang giữ (lease/claim/focus) → note; không giữ mà còn việc dở → create MỘT task;
   không giữ, không còn việc dở → không task, nói rõ trong tóm tắt
  ↓
5. Lưu file từng repo:
   ├─ review + verify fresh → /axon:ship TASK-NNN
   ├─ chưa xong → wip push TASK-NNN --path … [--patch <file>]
   │    commit lên wip/<nhánh task>, không MR, không merge, không --force
   └─ task worktree → commit trong worktree + git push nhánh của nó
  ↓
6. Bài học theo luật của repo
  ↓
7. Handoff: Done (đã xong) · Waiting on (đang chờ ai) · Next steps (bước tiếp)
   · Assumptions (giả định) · Running work (việc đang chạy) · Files
  ↓
8. end --context <session> --note "<handoff>" → tóm tắt + /axon:task resume TASK-NNN
```

`--dry-run`: bước 1-3 chỉ đọc (bước 2 không dừng gì), in việc bước 4-8 sẽ làm rồi dừng. Một
`wip push` bị từ chối thì để file ở local và ghi lý do vào handoff.

## 8. Full workflow

### `/axon:discuss [TASK-NNN]`

Guard: `status=active`, `step=draft|discuss`.

```text
Preflight
  ↓
Resolve active / use sole directly / choose among multiple
  ↓
draft? → approve scope → draft→discuss
discuss? → resume tại chỗ
  ↓
Brainstorm → người dùng duyệt design/spec
  ↓
Ghi spec.md + summary + approvals
  ↓
giữ discuss → next /work TASK-NNN (/plan khi có lock plan.review, hoặc người dùng chọn ở cuối menu)
```

Không có task phù hợp → gợi ý `/explore "<topic>"`; `/discuss` không tự tạo task.

### `/axon:plan [TASK-NNN]`

Guard: `status=active`, `step=discuss|plan`, có `spec.md`; ở `discuss` lệnh tự chuyển sang `plan`.

```text
Preflight → resolve/chọn task
  ↓
research recall --topic <slug>   (R0 của skill tra cứu chung)
  ↓
Research fresh? → reuse tự động
Research expired? → hỏi Reuse/Refresh một lần
--skip-research / --refresh-research? → dùng flag, không hỏi
  ↓
Lời gọi/task selection ủy quyền routine plan authoring + approval
  ↓
Viết plan.md → preview minh bạch, không confirm plan chung
  ↓
policy check plan.before:approve → block? sửa plan.md, chạy lại (chưa tốn vòng review)
  ↓
Rule plan.review: full→required, fast-track/debug→skip (lock đè lên được)
required? → dispatch plan-reviewer (đọc spec.md+plan.md, chạy thử mọi lệnh nhúng)
  ├─ Critical → dừng, không ghi gate, hỏi sửa hay bỏ qua
  └─ PASS → tiếp
--skip-plan-review / host không dựng được subagent → hỏi người dùng, ghi SKIPPED --by user
  ↓
Ghi approval plan (engine fail-closed lại một lần nữa theo planReview và plan.before:approve) → plan→ready
  ↓
Next /execute TASK-NNN
```

### `/axon:execute [TASK-NNN ...]`

Guard: `status=active`, `step=ready|executing`.

```text
Preflight → hiện dependency + lease + run
  ↓
Nhiều task/--ready?
  ├─ Có → chọn đúng tập task → preview scope/conflict/workers
  └─ Không → resolve task đơn
  ↓
Lời gọi/flag/tập task đã chọn = một lần ủy quyền cho dispatch chính xác
  ↓
Mode tự quyết (mặc định inline) → execution-guard --task trả placement
→ helper giữ mode, áp budget cho kiểm tra spec/chất lượng → verify → trả về caller ở review
→ review độc lập cuối task (inline: caller/orchestration); không bỏ qua vì budget hay thiếu model override
  → nếu task thuộc repo peer và session neo repo khác: truyền --coordinator-root
  → peer task mới luôn placement=worktree
  ↓
Preview minh bạch → không hỏi confirm chung lần hai
  ↓
Scope approval tồn tại?
  ├─ Không → dừng
  └─ Có
  ↓
Acquire lease → beforeExecute gate → optional bounded run
  ↓
Worktree isolation → implement → progress → verify
  ↓
executing→review
  ↓
Cleanup run/lease → next /review
```

Lời gọi chính là **một lần ủy quyền**, và **mode và placement đều không hỏi** — trừ một trường hợp: còn file bẩn chưa
attach mà AI không xác định được là của task. Mode (`inline` mặc
định, leo lên `subagent` khi plan lớn) do command quyết và nói ra lý do; placement do
`execution-guard --mode single --task TASK-NNN` trả về. Preview xong chạy ngay. Các cổng mới có tác
động cao (vượt scope, phá huỷ, external write, ship/push/merge/PR) vẫn hỏi riêng.

Placement `worktree` là **degrade, không phải lỗi**: gặp task khác đang giữ default branch, worktree
khác đang chạy, hoặc còn file bẩn chưa attach vào task thì task tự đi worktree kèm một dòng lý do.
Chỉ khi file bẩn đụng đúng `fileScope` mà chưa attach thì mới dừng hẳn. Mọi file bẩn đã attach
(`update --attach`) thì task vẫn chạy inline. Trước khi rẽ sang worktree, AI đánh giá từng file
bẩn chưa attach: mọi file đều liên quan tới task thì tự attach hết và báo lại; chỉ cần một file
không liên quan hoặc không chắc thì không attach gì và hỏi người dùng một lần.

Task ở placement `default-branch` không đi qua bước "Worktree isolation" — checkout
chính đứng ngay trên default branch suốt run. Thay vào đó, mỗi lượt `progress` tự ghi một checkpoint
commit lên nhánh riêng của task; xem cơ chế đầy đủ ở [06-architecture.md](06-architecture.md).
Khi checkpoint không ghi được, `progress` in cảnh báo `[axon] inline checkpoint …` ra stderr (exit
code giữ nguyên 0) và skill execute nhắc lại cho người dùng ít nhất một lần mỗi run — hỏng lưới an
toàn không bao giờ chặn run.

Khi mode là `cloud`, bước "implement" diễn ra trong phiên đám mây và patch về qua
`teleport-patch` (hoặc `manual`):

```text
Heartbeat chờ (lặp lại --ttl đã acquire) → fail ở deadline
  ↓
Đọc kết quả: claude --teleport <session_id> trong tab tìm theo tên → chỉ đọc, tab 400×200
  ↓
extract-patch ── exit 2 (ngắt/cụt) → nới tab, đọc lại ≤ 2 lần
              ├─ exit 4 (không phải patch) hoặc hỏng 2 lần → đường manual
  ↓
Báo cáo phải có khối CLOUD-PROOF (proof_of_cloud=true), thiếu thì dừng "không phải cloud run"
  ↓
scope_violations trên file của patch → có vi phạm: dừng, không áp
  ↓
Áp patch: git apply --check → áp → verify-applied (hash từng file; lệch sau rebase thì kiểm blob gốc + git apply -R --check)
  └─ lệch → git apply -R → đường manual
  ↓
verify local → review
```

**Cổng cloud (TASK-371).** `explore`, `discuss`, `plan`, `project map` dùng `kind explore`; `work`, `do`, `quick`, `debug` dùng `kind write`; `execute` và `orchestrate` tự gọi `cloud get` rồi `route`; `review`, `verify`, `ship` cố ý chạy local.

**Phân nhánh API backend (TASK-367).** Khi `cloud get --host <id>` trả `backend="api"`, luồng dispatch rẽ trực tiếp sang runner `cloud_api.py run`: không cần phiên registry, không dùng teleport hay Chrome. Runner tạo clone cách ly, chạy `claude --bare --print`, tự động kiểm định và áp patch cho `write` hoặc trả về báo cáo cho `explore`, rồi chuyển tiếp sang bước verify của coordinator. Run `explore` có WebSearch/WebFetch; run `write` không có mạng (TASK-410).

**Brief theo host và stage launch (TASK-449, TASK-439).** Mọi lệnh `cloud brief TASK-NNN` trong skill và command đều truyền `--host <id>`, vì backend gắn theo host; thiếu nó brief bị tính trần của `session`. `launch` thoát 2 với `stage=start` thì dựng lại brief (`--delete-brief` đã xoá) rồi launch lại; `stage=banner` thì đọc terminal trước, không launch lại.

**Thang kênh đọc (TASK-365).** Với bước đọc kết quả ở trên, thứ tự kiểm tra một lần chạy cloud và lấy kết quả nằm ở
`skills/cloud-dispatch/references/channel-ladder.md`. Thời gian chờ có hạn, tính từ danh sách verify
của brief, đứng trước mọi lần đọc. Patch của phiên `write` lưu với đuôi `.patch` (ở `only` `git apply` không nhận tên khác, TASK-464). Với phiên `write`, trang claude.ai đọc chỉ-đọc bằng Chrome là cổng:
chỉ khi trang cho thấy đã xong thì lần đọc headless (`claude -p "<ask>" --teleport <session>` từ
worktree tạm sạch) mới được lấy patch; nếu còn `running` thì chờ tiếp trong hạn của bên gọi, và đến hạn
thì dừng và in URL phiên. Phiên `explore` không giữ sửa đổi chưa commit nên được đọc headless sau thời
gian chờ. Cửa sổ Terminal chỉ là đường dự phòng; Chrome không bao giờ là kênh lấy patch vì văn bản
trang không có khối patch. Giới hạn đã đo (2026-10-14): không có lệnh `claude` nào báo trạng thái
cloud; P13: đọc headless một phiên write đang chạy đã phá mất công việc cloud chưa commit và không lấy
lại được patch; một lần chạy `sleep` còn sống sau lần đọc (P4/P5) không khái quát được.

Không patch nào được sửa tay trước khi áp. Chi tiết từng bước: [03-workflows.md](03-workflows.md).

### `/axon:review [TASK-NNN] [--mr <id|url>] [--independent --perspective … | --all]`

Guard: `status=active`, `step=review` — **chỉ** cho đích task. Đích MR không có guard vì không có
task; nó chỉ bật khi người dùng gọi tên (`--mr`, URL, hoặc nói rõ), không suy diễn theo ngữ cảnh.

**Cloud mode `only` (TASK-361).** `route --command review` trả `cloud` thì mỗi vòng review là một phiên cloud `explore` mới (`cloud brief --purpose review`, không follow-up); `accept --purpose review --head` kiểm `REVIEWED-HEAD` và verdict so với findings, ghi `findings-json` ra `--findings-out` cho `review save --findings-file`. Evidence `review` chỉ ghi khi head local vẫn bằng `headSha` của brief. Đường sạch thay verify inline bằng phiên cloud `--purpose verify`. Cờ `--all`, `--mr`, `--loop`, `--independent`, `--perspective`, `--test` dừng với lý do; không có fallback local. `plan-review` cũng chạy qua `--purpose plan-review` và ghi `--reviewed-sha`.

**Cloud mode `only` (TASK-375).** `route --command spec-check|plan-author` trả `cloud` thì spec và plan do phiên cloud `explore` mới viết (`cloud brief --purpose spec-check|plan-author`); `accept --doc-out` chỉ ghi file sau khi khối `SPEC-BEGIN/END` hay `PLAN-BEGIN/END`, `DOC-SHA256` và các mục bắt buộc (`DOC_SECTIONS`) đều đạt. Danh sách giai đoạn cloud nằm ở `CLOUD_STAGES` trong `cloud_brief.py`, CLAUDE.md theo danh sách đó. Luồng: `spec-check → plan-author → plan-review → (CHANGES → plan-author)×≤2 → write`; ba verdict `CHANGES` đầu tiên kết thúc vòng lặp, vòng 4 không bắt đầu.

```text
Chọn đích
  ├─ --mr  (MR trên server, KHÔNG đụng task state)
  │   → chọn provider theo host remote; host lạ hoặc sai repo → dừng, nói rõ
  │   → lấy metadata MR + fetch ref MR (không checkout)
  │   → tầng 1: review diff merge-base(đích, head)..head bằng code-reviewer
  │   → CỔNG: có Critical → dừng, KHÔNG worktree, KHÔNG test (--test mới ép chạy)
  │   → tầng 2: worktree tạm detached + merge nhánh đích → xác nhận lệnh test 1 lần → chạy
  │       ├─ xung đột merge → finding "chưa merge được", không phải lỗi công cụ
  │       └─ dọn worktree trên MỌI đường ra
  │   → preview toàn bộ comment → 1 xác nhận → comment inline (file:line) + tổng kết
  │   → KHÔNG approve / request-changes / merge; verdict nói rõ test đã chạy hay chưa
  └─ task (mặc định)
      ├─ --independent (read-only, không đổi state)
      │   → dispatch code-reviewer cho 1 góc (--perspective) hoặc cả 5 (--all)
      │   → findings + verdict → offer: follow-up task / lưu report
      │   → lựa chọn ủy quyền exact result; preview minh bạch, không confirm chung lần hai
      └─ whole-branch review
          ├─ Critical/Important → acquire lease → review→executing → fix/TDD/re-review → cleanup
          └─ Clean → chạy verify ngay lượt này (policy check verify.before:run) → record CẢ HAI
              evidence review+verify (PASS, cùng headSha) → review→ship → next /ship
```

### `/axon:ship [TASK-NNN]`

Guard: `status=active`, `step=ship`.

```text
Preflight → refuse foreign live lease
  ↓
payload evidence (preflight --include evidence: review + verify fresh trên cùng commit + base?)
  ├─ Stale base → preview old/new base + exact rebase/merge → confirm trước mutation
  ├─ Stale khác → KHÔNG ship; route về verify/review (engine chặn cả --force)
  └─ Fresh → inline (executionScope=default-branch)? → ship materialize-inline
             (local thuần: commit diff lên nhánh task, không push/merge/provider)
              ↓
            read-only resolve config/rule/default target
              ↓
            links[] không rỗng? → link show --json → gộp peerOpen/scopeStale vào preview (chỉ
            thông tin, không chặn, không thêm confirm)
              ↓
            một exact resolvedShipChoice: L0/L1/L2/L3 / open-pr / keep / discard
              ↓
            authorize trước commit/push/merge/MR/ghi outcome
              ├─ L0  bump?(confirm) + commit
              ├─ L1  L0 + push branch
              ├─ L2  L1 + merge --no-ff vào defaultBranch + push
              └─ L3  L1 + mở MR/PR → auto-merge nếu được
              ↓
            ghi đúng outcome (merge-local / pr-merged / open-pr / keep / discard)
```

Outcome hoàn tất có thể kèm dòng `skillProposal` khi có việc lặp lại đủ ngưỡng; nó chỉ là đề xuất,
không ghi file nào cho tới khi người dùng duyệt.

Khi effect bump đã commit, `evidence ship-commit` re-propose và so snapshot (TASK-180). Lệch do phiên
song song đổi effect giữa `ship create-mr` và lúc này:

```text
evidence ship-commit → drift? ─ No → tiếp tục
                        └─ Yes → commit đã lên remote / không xác nhận được?
                                  ├─ No  → reset --hard commit bump, ship → review, exit 3 rolled-back
                                  │        → chạy lại từ policy propose + ship create-mr
                                  └─ Yes → exit 2 effect-drift-unrecoverable → DỪNG, báo driftedRules + reason
```

Lựa chọn exact L2/L3 chính là merge/MR confirmation; downstream không hỏi lại. Base mới dịch
chuyển, conflict hoặc xóa worktree dirty là impact mới nên phải confirm chính xác. Không command
nào khác được merge/open PR/discard task branch.

`materialize-inline` là ngoại lệ duy nhất chạy trước authorization, vì proposal tính trên task
inline chưa materialize là mù và `proposalFingerprint` của nó không bao giờ khớp cái `ship
create-mr` tính lại sau đó.

Tới lúc này, phần lớn diff của task inline thường đã nằm trên nhánh task rồi — mỗi `progress` trong
lúc `/axon:execute` chạy đã tự checkpoint lên đó. `materialize-inline` chỉ cần gom **phần còn lại**
(nếu working tree đổi thêm sau checkpoint cuối) thành commit cuối cùng; không còn gì mới thì commit
đó vẫn được tạo rỗng (`--allow-empty`) miễn tip nhánh mang đúng tên task, vì MR/review đọc theo
commit đó.

Nếu nhánh task đổi head **sau** `create-mr` để gỡ conflict, `ship reconcile-head TASK-NNN
--after-rebase|--after-base-merge` re-stamp marker sang head mới (phải chọn đúng một cờ).
`--after-rebase` chứng minh khoảng `base mới..head` tuyến tính và nội dung `changedExpectedTree` y
hệt; `--after-base-merge` chứng minh head là đúng một merge commit (cha 1 = tip đã gate, cha 2 nằm
trong base mới và chứa base đã gate) và `diff(cha 2, head)` chỉ chạm đúng tập file đã gate với blob y hệt.

## 9. Debug, fast-track và untracked work

### `/axon:debug [TASK-NNN] "<symptom>"`

Guard của task debug: `step=ready|executing`.

```text
Preflight
  ↓
Có TASK-NNN?
  ├─ Có → validate đúng task đó
  └─ Không
      → luôn hiện active task + lease/run
      → hiện mọi task tương thích
      → hỏi:
          1. Use active task
          2. Choose another compatible task
          3. Create a new bugfix/debug task
          4. Cancel
      → nếu có từ 2 task tương thích: bắt buộc chọn, không auto-attach
  ↓
Foreign lease?
  ├─ Có → chọn task khác hoặc dừng
  └─ Không
  ↓
status paused|blocked|failed?
  ├─ Có → hiện reason → non-force resume theo lời gọi/lựa chọn rõ
  └─ Không
  ↓
step=ready
  → lời gọi/lựa chọn task ủy quyền scope
  → execution-guard --mode single --task → allowed:false thì DỪNG
  → acquire lease --scope <placement> → carry sang beforeExecute → ready→executing
step=executing
  → require scope/beforeExecute cũ → execution-guard (trả resuming:true)
  → acquire lease --scope <placement> → không transition lại
  ↓
placement=default-branch → sửa ngay trong checkout chính (không commit lên default branch)
placement=worktree      → dựng/vào worktree riêng qua axon:using-git-worktrees rồi mới sửa
writer nhận placement/default branch/task branch/workdir/Git-result contract rõ ràng
  → default-branch trả UNCOMMITTED_DEFAULT_BRANCH; coordinator gọi progress
  ↓
Repro → hypotheses → evidence → root cause → regression test → fix → verify
  ↓
executing→review → release lease → next /review
```

Nếu tạo task mới, task đó trở thành `activeTaskId`; task cũ không tự pause.

### `/axon:do "<work-description>"`

```text
Preflight → init nếu cần → cảnh báo activeTaskId sẽ đổi
  ↓
Strategy đã chốt?
  ├─ Có → lời gọi /do ủy quyền scope → preview minh bạch → create
  └─ Không → chọn scope+strategy một lần → create
  ↓
executing-tasks: lease → implement → verify → review → cleanup
  ↓
Scope mở rộng?
  ├─ Không → next /review
  └─ Có → block task cũ → preview scope/link/route → exact approval
            ├─ Từ chối → giữ task cũ blocked, không tạo task
            └─ Đồng ý → create full task mới linked → route bằng ID mới, không hỏi lại
```

### `/axon:work "<request>"`

```text
Không cần state/init
  ↓
Restate request → hỏi tối thiểu nếu còn mơ hồ
  ↓
Work Summary: goal / scope / non-goals / files / verification / risks
  ↓
Lời gọi `/axon:work` ủy quyền đúng Work Summary do request + clarification xác định
  ↓
Preview minh bạch → không hỏi confirm chung
  ↓
Còn mơ hồ, vượt scope, destructive/external write hoặc cần credential?
  ├─ Có → hỏi đúng quyết định/cổng còn mở
  └─ Không → tiếp tục
  ↓
.planning đã init?
  ├─ Có → journal project: proposed
  └─ Không → không init, không journal
  ↓
Check dirty files overlap
  ├─ Có overlap ngoài scope → dừng, hỏi stash/commit/narrow
  └─ Không → sửa code
  ↓
Focused verify / lint / test phù hợp
  ↓
.planning đã init? → journal project: applied
  ↓
Tóm tắt kết quả; không tạo task, không đổi activeTaskId
```

`/axon:work TASK-NNN [TASK-NNN …]` — task có sẵn, giữ id:

```text
Mỗi task, lần lượt (xong task này mới sang task kế):
  đã merge / fix đã có trên default? → cancel, bỏ qua
  ↓
execution-guard --mode single → lease theo placement → transition --to executing
  ├─ default-branch (cây sạch) → code inline, chưa commit, progress sau lần sửa cuối;
  │    /axon:ship tạo nhánh task qua ship materialize-inline
  └─ worktree (cây bẩn hoặc nhiều task) → một commit trên nhánh task, message nêu id
  ↓
transition --to review → /axon:review TASK-NNN → PASS → /axon:ship TASK-NNN

Cứu commit lỡ nằm trên local default:
  ship work adopt --dry-run --task TASK-NNN → --yes --head <sha> --task TASK-NNN
  (task phải chưa execute, nhánh task chưa tồn tại; hỏng → task giữ nguyên, không bị huỷ)
```

`/axon:tasks` / `/axon:task resume`: task chưa có code, không có yêu cầu riêng, bất kể lớn nhỏ
(routing-taxonomy § Open tracked task) → menu `/axon:work TASK-NNN` trước, `nextCommand` sau, dừng
lượt; ngược lại dispatch `nextCommand` như cũ.

### `/axon:quick "<change>"`

```text
Không cần state/init
  ↓
Cause + target đã rõ và trong 3 phút/3 file?
  ├─ Có → sửa nhỏ nhất → focused verify → dừng
  └─ Không rõ root cause → /debug
     Rõ nhưng lớn hơn → /do
```

### `/axon:explore "<topic>"`

```text
Thảo luận độc lập, không đụng active task
  ↓
Người dùng duyệt kết luận
  ↓
Chọn outcome
  ├─ Create task → preflight/init nếu cần → tạo full task → spec, giữ discuss → /axon:work
  ├─ Attach task → preflight/init → list draft/discuss → chọn → merge/replace spec
  ├─ Save note → preflight/init → lưu research/explorations
  ├─ Create multiple tasks → xác nhận danh sách task → 1 note chung + N task, mỗi task
  │  spec riêng, giữ discuss cho từng task
  ├─ Implement with /axon:work → giao brief gọn → chạy tiếp trong commands/work.md (không tạo task)
  ├─ Tiny fix with /axon:quick → chỉ khi mức tiny (≤3 file / 3 phút) → commands/quick.md
  └─ Discard → không ghi gì
```

`brainstorming` dừng ở tóm tắt đã duyệt (ngoại lệ explore) — mọi ghi/tạo task chỉ xảy ra sau khi
người dùng chọn outcome.

Script visual companion (`start-server.sh`, `stop-server.sh`) nằm ở `skills/brainstorming/scripts/` tính từ plugin root.

Lựa chọn outcome ủy quyền đúng routine result local đó; preview chỉ để minh bạch và không hỏi
confirm chung lần hai. Merge/replace còn mở, ambiguity, scope expansion, destructive/external write
hoặc credential vẫn là quyết định riêng.

### `/axon:orchestrate "..."|TASK-NNN`

```text
Preflight → init nếu cần
  ↓
Description? → cảnh báo activeTaskId đổi → create full task
TASK-NNN?    → hiện state/lease/run → reconcile artifact + resume đúng step
  ↓
Acquire một lease cho toàn orchestration
  ↓
step=draft? → lời gọi plain `/axon:orchestrate` ủy quyền scope; `--autonomous` là synonym → discuss
step khác?  → giữ approval cũ, không ghi đè/transition lại
  ↓
Chỉ chạy phase hiện tại: discuss→spec, plan→plan, ready/executing→execute,
                         review→chốt verdict + readiness, ship→finish
  ↓
Dừng tại --until spec|plan|execute|review|ship  (tên = VIỆC XONG, không phải ô đỗ)
  ↓
review: verdict có sẵn thì tái dùng (đường subagent), đường inline thì phải review mới
        chỉ Critical mới chặn → fix + review lại trong --max-attempts; Major/Minor chỉ báo
  ↓
ship: chỉ khi --until ship; bump do engine propose; qua autonomous-permitted, không confirm thứ hai
  ↓
Luôn cleanup run + lease
```

## 10. Verification

**Hai vai, không phải bước vòng đời.** `LIFECYCLE_COMMANDS` không có `verify` — chuỗi thật là
`executing → review → ship`. Lệnh chạy lúc đang code để biết sớm cái gì vỡ, và làm bước vá khi
engine báo `waitingOn=stale-evidence`. `/axon:review` đã tự chạy verify hộ trên đường sạch.

### `/axon:verify --changed`

Không cần `.planning`; verify thay đổi trong Git diff hiện tại.

### `/axon:verify [TASK-NNN]`

```text
Preflight
  ↓
Resolve/chọn task; hiện lease/run chỉ để tham khảo
  ↓
Xác định task worktree/diff
  ↓
Chạy test/lint/type-check/build tươi
  ↓
Báo evidence; không đổi lifecycle
```

## 10b. Tra cứu web (route dùng chung, không phải command)

`axon:researching-the-web` không có slash command — nó là đường mọi lệnh đi qua khi cần một
dữ kiện ngoài repo. Route:

```text
Cần một dữ kiện ngoài repo
  ↓
R0  research recall --topic <slug>
      hit + còn hạn → dùng lại, DỪNG (không tốn lượt tra)
  ↓ miss / hết hạn
R1  web search của host
  ↓ tín hiệu leo thang (4xx/5xx · rỗng · chỉ khung JS · thiếu số · hai nguồn đá nhau)
R2  fetch thẳng URL
  ↓ vẫn không ra số
R3  trình duyệt  ── cổng ba trạng thái ──┐
      nối được          → chạy           │
      chưa nối được     → xin MỘT lần    │  từ chối → xuống thang
      host không có     → không xin      │
  ↓ ─────────────────────────────────────┘
R4  in danh sách còn thiếu + từ khoá, hỏi người dùng. KHÔNG đoán
  ↓
research log ... → mã RSCH-YYYYMMDD-NNNN
  ↓
CHỈ KHI CÓ MÃ mới được ghi kết quả vào file
```

Lệnh gọi tới: `/axon:plan` (R0 dùng chung index) ·
`/axon:debug`, `/axon:work`, `/axon:explore`, `/axon:verify` (trỏ tới, không bắt buộc).

## 11. Next command theo step

| Step | Command mặc định |
| :-- | :-- |
| `draft` | `/axon:discuss TASK-NNN` |
| `discuss` | `/axon:discuss TASK-NNN`; spec đã duyệt thì `/axon:work TASK-NNN` (`/axon:plan` khi có lock `plan.review`) |
| `plan` | `/axon:plan TASK-NNN`; chưa có `plan.md` và không có lock `plan.review` thì `/axon:work TASK-NNN` |
| `ready` | `/axon:execute TASK-NNN` |
| `executing` | `/axon:execute TASK-NNN` hoặc `/axon:debug TASK-NNN ...` theo preset |
| `review` | `/axon:review TASK-NNN` |
| `ship` | `/axon:ship TASK-NNN` |
| `done` | Không còn workflow command |

Status `paused|blocked|failed` luôn cần xử lý reason rồi `/axon:task resume TASK-NNN`
trước khi chạy tiếp.

Ranh giới tóm tắt: research còn mới được tái sử dụng tự động; không hỏi confirm chung cho `/work`
hoặc `/plan`. cancel luôn phải confirm; archive và `--force` luôn phải confirm.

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

## Kỷ luật review và kế hoạch (TASK-248)

- **Trần 3 vòng sửa** mỗi task trong `subagent-driven-development`, và 3 vòng cho đợt sửa cuối
  toàn nhánh; quá trần thì báo người dùng kèm finding còn mở, không lặp im lặng.
- **Finding về hành vi phải chạy thật.** Reviewer ghi lệnh đã chạy và kết quả; không chạy được thì
  gắn `UNVERIFIED`, và finding đó không được xếp Critical. Luật nằm ở cả `agents/*.md` (Claude) lẫn
  các prompt template trong `skills/` (năm host còn lại).
- **Ngân sách mềm 20 000 byte cho `plan.md`.** Vượt thì tách task, hoặc thêm mục
  `## Size justification`; plan-reviewer bắt thiếu mục này ở mức không chặn (High ở agent Claude, Important ở template), không bao giờ Critical.
