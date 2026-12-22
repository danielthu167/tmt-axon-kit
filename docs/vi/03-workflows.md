# 03 · Quy trình làm việc

> **Phiên bản:** `1.185.14-beta`

## Tài liệu và nội dung

Viết nội dung, tài liệu sản phẩm/giải pháp, slide và đọc tài liệu đầu vào không thuộc AXON; AXON chỉ giữ phần lõi.

Heartbeat của lease trong lúc chờ cloud phải giữ nguyên `--holder` và `--context` đã dùng khi acquire; không tự đặt `--host` khác. Điều này giữ đúng danh tính phiên khi run kéo dài.

Chọn đúng luồng cho từng tình huống. Hầu hết các luồng thao tác trên một **task** (xem
[04-task-management.md](04-task-management.md)); ngoại lệ là `/axon:clarify` (chỉ hỏi/làm rõ),
`/axon:work` (làm rõ ngắn rồi sửa untracked), `/axon:quick` (không tạo task) và `/axon:explore`
(không đụng task cho tới khi bạn chọn kết quả).

Trong luồng orchestrate, preflight `--include documentation` báo sớm tài liệu do rule
`docs-in-sync` yêu cầu. Authoring dùng `requiredDocs` trước duyệt spec/plan và đưa đường
dẫn vào bước sửa lẫn verification. Scope chưa rõ trả mọi cặp (`unknownScope=true`), cặp
sai được báo riêng; đọc lại sau tạo task hoặc đổi scope/rule. Đây chỉ là tư vấn không
chạy effect, không tạo debt hay quyền mới; ship vẫn là cổng kiểm cuối.

---

## 1. Bảng chọn nhanh

| Tình huống | Luồng | Lệnh khởi đầu |
| :-- | :-- | :-- |
| Chỉ có một câu ý tưởng, cần hỏi thêm rồi tổng hợp prompt | **Clarify** | `/axon:clarify "<request>"` |
| Ý tưởng/vấn đề mới, chưa thuộc task nào | **Explore** | `/axon:explore "<topic>"` |
| Tính năng/việc lớn, cần thiết kế | **Full feature** | `/axon:task new "<work-description>"` → `/axon:discuss` |
| Yêu cầu đã rõ, tự chứa | **Fast-track** | `/axon:do "<work-description>"` |
| Cần hỏi/scope ngắn rồi sửa trực tiếp, không tạo task | **Work** | `/axon:work "<request>"` |
| Sửa vặt, biết rõ vị trí/nguyên nhân | **Quick fix** | `/axon:quick "<change>"` |
| Có bug / test hỏng | **Debug** | `/axon:debug "<symptom>"` |
| Chỉ cần kiểm chứng thay đổi | **Verify** | `/axon:verify` |
| Vào mã nguồn lạ | **Codebase mapping** | `/axon:project map` |
| Thiết lập quy tắc dự án/team | **Project policy** | `/axon:project configure` |
| Kiểm tra state/worktree/artifact | **Project health** | `/axon:project doctor` |
| Không nhớ task đang làm | **Task chooser** | `/axon:tasks` |
| Xem tổng quan tiến độ dự án | **Report** | `/axon:report` |
| Quay lại việc đang dở | **Resume** | `/axon:tasks` hoặc `/axon:task continue TASK-xxx` |
| Nhiều việc cùng lúc | **Multiple tasks** | `/axon:task list --open` → `/axon:task select` |
| Chạy nhiều việc song song | **Parallel** | `/axon:execute --ready --parallel N` |
| Full feature nhưng chạy trọn 1 lệnh | **Orchestrate** | `/axon:orchestrate "<work-description>"` |

#### Thang kích thước mềm (gợi ý định tuyến)

| Mức | Hình dạng công việc | Lệnh |
| --- | --- | --- |
| `tiny` | Đã rõ nguyên nhân + đích, một sửa đổi hiển nhiên | `/axon:quick` |
| `small` | Làm gọn trong phiên, cần trao đổi ngắn, không cần task theo dõi | `/axon:work` |
| `medium` | Nhiều bước, đáng resume, cần giữ lịch sử task hoặc cổng review | `/axon:do` hoặc `/axon:task new` |
| `large` | Nhiều bề mặt, cần spec + review + ship | `/axon:task new` rồi `/axon:work TASK-NNN` |

Khi phân vân giữa `small` và một mức có task, AXON gợi ý `/axon:work` trước: nó vẫn verify
trước khi commit, còn task state tốn token ở mọi lệnh sau. Mức có task chỉ lên đầu khi việc cần
resume qua nhiều phiên, cần giữ lịch sử task, hoặc cần cổng spec/review/ship. `/axon:plan` luôn
nằm cuối menu; `/axon:orchestrate` chỉ chạy khi người dùng gọi đích danh.

Thang này chỉ để **gợi ý và sắp thứ tự**, không chặn lựa chọn của người dùng. Giới hạn cứng duy
nhất vẫn là của `/axon:quick` (3 phút / 3 file). Nguồn chuẩn: `axon:interaction-contract`
§ *Soft size taxonomy (routing hint)*.

---

## 2. Clarify

Làm rõ một yêu cầu thô mà không tạo task, không viết spec:

```text
/axon:clarify "<request>"
```

Clarify hỏi từng câu theo các góc cạnh còn thiếu: người dùng, mục tiêu, bối cảnh hiện tại,
kết quả mong muốn, phạm vi, non-goals, ràng buộc và acceptance checks. Khi đủ rõ, lệnh tổng hợp
thành **Clarified Brief** kèm reusable prompt để dùng lại cho `/axon:explore`, `/axon:task new`,
`/axon:discuss` hoặc ticket ngoài.

## 3. Explore

Thảo luận một ý tưởng mới mà không làm thay đổi active task:

```text
/axon:explore "<topic>"
```

Explore sử dụng quy trình brainstorming để làm rõ mục tiêu, ràng buộc, phương án, trade-off,
rủi ro và hướng đề xuất. Khi kết thúc, người dùng chọn một trong bảy kết quả:

1. Tạo task `full` mới.
2. Gắn vào một task `draft|discuss` đang có.
3. Lưu project note tại `.planning/research/explorations/`.
4. Tạo nhiều task cùng lúc, kèm một note chung + `spec.md` riêng cho từng task.
5. Giao cho `/axon:work` làm luôn — không tạo task, không ghi `spec.md`.
6. Giao cho `/axon:quick` khi việc thuộc mức `tiny` (≤ 3 file / 3 phút); không vừa thì outcome này
   không được đưa ra.
7. Bỏ kết quả.

Khi `brainstorming` được gọi từ `/axon:explore`, nó **dừng ở bản tóm tắt đã duyệt** và trả quyền
cho lệnh để hiện menu outcome — không tự gọi `writing-plans`, không ghi `spec.md`, không tạo task.

Visual companion của `brainstorming` khởi động bằng `<literal-axon-root>/skills/brainstorming/scripts/start-server.sh`
(dừng bằng `stop-server.sh` cùng thư mục); `<literal-axon-root>` là plugin root đã resolve.

## 3. Full feature

Luồng mặc định cho task có spec: không chạy plan, không chạy `/axon:execute`.

```text
/axon:task new "<work-description>"   →  draft
/axon:discuss TASK-xxx      →  cổng: duyệt thiết kế → duyệt spec        (step: giữ ở discuss)
/axon:work TASK-xxx         →  code inline, thấy ngay trong git change  (step: discuss → executing → review)
/axon:review TASK-xxx       →  rà soát toàn nhánh
/axon:ship TASK-xxx         →  toàn bộ test → merge / PR                (step: ship → done)
```

`/axon:explore` tạo hoặc gắn task thì task cũng dừng ở `discuss`. Bước plan luôn là lựa chọn
cuối của menu, không tự chạy; task cực phức tạp chỉ được ghi thêm một dòng lý do. Muốn dùng thì
chọn luồng có plan:

```text
/axon:task new "<work-description>"   →  draft
/axon:discuss TASK-xxx      →  cổng: duyệt thiết kế → duyệt spec        (step: discuss)
/axon:plan TASK-xxx         →  reuse research mới / hỏi khi hết hạn → viết plan
                            →  preset full: review kế hoạch độc lập (rule plan.review) trước gate
                                                                    (step: plan → ready)
/axon:execute TASK-xxx      →  làm từng bước + rà soát hai tầng         (step: executing → review)
/axon:review TASK-xxx       →  rà soát toàn nhánh
/axon:ship TASK-xxx         →  toàn bộ test → merge / PR                (step: ship → done)
```

Review độc lập dùng subagent mới cho từng góc nhìn, không kế thừa kết luận của người implement:

```text
/axon:review TASK-xxx --independent --perspective code
/axon:review TASK-xxx --independent --all
```

Năm perspective gồm `code`, `qa`, `workflow`, `ux`, `product`. Mặc định luồng này chỉ đọc. Lựa
chọn lưu report hoặc tạo follow-up task ủy quyền đúng routine mutation đó; preview chỉ để minh
bạch và không hỏi confirm chung lần hai.

Cùng bộ perspective ấy rà soát được **MR đang mở trên server** — thường là MR của đồng nghiệp, nên
không có task ở máy mình và luồng này không tạo task, không ghi evidence, không đổi state:

```text
/axon:review --mr 42
```

Nó chạy hai tầng: đọc diff trước, và **chỉ khi** diff sạch Critical mới dựng worktree tạm, merge
nhánh đích vào để chạy test trên bản đã gộp, rồi dọn worktree. Kết quả trả về MR bằng comment inline
theo `file:line` cộng một comment tổng kết, sau khi preview toàn bộ và xác nhận một lần. AXON không
tự approve, không merge — chữ ký đó là của người dùng. Chi tiết ở
[05 — Commands](05-commands.md).

Mức độ dừng-để-duyệt do `approvalMode` của task quyết định (mục
[Phê duyệt](05-commands.md#chính-sách-phê-duyệt-approval)).

`/axon:discuss` chỉ làm việc với task đã tồn tại. Không dùng `discuss` cho ý tưởng độc lập.

**Chạy trọn 1 lệnh:** `/axon:orchestrate "<work-description>"` đi qua đúng các bước trên tới
`--until` (mặc định `review`) mà không hỏi lại từng cổng: lời gọi plain `/axon:orchestrate` tự ủy
quyền scope rõ và bounded, preview chỉ để minh bạch, không có scope prompt; `--autonomous` là từ
đồng nghĩa. Lệnh tự viết spec/plan trong phạm vi đó rồi execute. Mơ hồ/blocker/vượt scope →
`block` và dừng. Tiếp tục dở dang bằng `/axon:orchestrate TASK-xxx`.

`--until` gọi tên **việc đã làm xong**, không phải ô task đỗ vào: `spec|plan|execute|review|ship`.
Nên `--until review` nghĩa là review **đã chạy và đã chốt** (evidence + `userReadiness`), chứ không
phải "task nằm ở ô review mà chưa review". `--until ship` đi tới `done` — đó là đường duy nhất
`/orchestrate` chạm tới ship, và mặc định vẫn dừng hỏi một câu `userReadiness` cho tới khi repo bật
rule `execution.autoReadiness`. Ba tên cũ `plan`/`ready`/`review` vẫn nhận, nhưng lệch một bậc nên
lệnh phải in rõ nó hiểu theo nghĩa nào. Chi tiết: [05 §C](05-commands.md).

## 4. Fast-track

Cho thay đổi đã rõ ràng, tự chứa, không có quyết định kiến trúc mở:

```text
/axon:do "<work-description>"
```

Hành vi: tạo một task kiểu `fast-track` (được theo dõi trong trạng thái), bỏ qua trao đổi/kế
hoạch, nhưng **vẫn giữ** TDD → kiểm chứng → rà soát → bàn giao. Nếu phạm vi phình ra trong lúc
làm, task fast-track hiện tại bị block và giải phóng lease. Sau đó `/do` preview scope full rộng
hơn + liên kết/route dự kiến và hỏi đúng một lần **trước khi** tạo task mới; lựa chọn trả về ủy
quyền cả create + route, không hỏi lại. Từ chối thì task cũ vẫn blocked và không có task mới.
Engine không đổi preset của task đang thực thi.

Luồng này dùng **một lần ủy quyền**: ở chế độ autonomous, lời gọi `/do` là ủy quyền scope; ở
manual/checkpoints, strategy đã chốt thì lời gọi `/do` ủy quyền scope rõ và preview chỉ để minh bạch,
còn scope + test strategy chưa chốt được gộp vào một lựa chọn. Với `/execute`, lời gọi ủy quyền
đúng lần dispatch đó và **không hỏi confirm chung lần hai** sau preview.

**Với `/execute`, mode và placement đều không hỏi — trừ một trường hợp: còn file bẩn chưa attach
mà AI không xác định được là của task.** Hai thứ đó là hai trục khác nhau. *Mode*
là **ai viết** — mặc định `inline` (chính phiên hiện tại), tự leo lên `subagent` khi plan đủ lớn và
nói ra lý do. *Placement* là **code nằm ở đâu** — engine quyết qua
`execution-guard --mode single --task TASK-NNN`: mặc định chạy thẳng trên default branch để bạn
thấy diff ngay bằng `git diff`, và tự rơi về worktree khi task khác đang giữ default branch, khi có
worktree khác đang chạy, hoặc khi còn file bẩn chưa attach vào task. Bẩn **trong** `fileScope` mà
chưa attach thì dừng hẳn — hai luồng cùng ghi một file không phải chuyện worktree cứu được. File
bẩn là việc của chính task (vd PDF cần ship cùng) thì khai báo bằng `update TASK-NNN --attach
<path>` trước khi execute: mọi file bẩn đã attach thì task vẫn chạy inline. Trước khi rẽ sang
worktree, AI đánh giá từng file bẩn chưa attach: mọi file đều liên quan tới task thì tự attach hết
và báo lại; chỉ cần một file không liên quan hoặc không chắc thì không attach gì và hỏi người dùng
một lần. Vì hai trục tách rời,
`inline` + worktree là tổ hợp hợp lệ: bạn vẫn tự viết, chỉ là viết trong worktree của task.
Helper giữ mode caller đã chọn dù có tool subagent. Cả hai luồng áp dụng budget theo mục 6 của
[Ngữ cảnh & token](08-context-and-token.md), giữ verify và review độc lập cuối task.
Inline tự kiểm tuần tự; caller/orchestration sở hữu review độc lập, thiếu capability thì báo blocker.
Helper trả về ở review; finishing/ship do caller điều phối. Tier model là chỉ dẫn, chưa chứng minh parity.

Khi một session đang neo ở repo A nhưng điều phối task liên kết thuộc repo B, coordinator truyền
gốc repo A bằng `--coordinator-root`. Task peer chưa chạy luôn vào worktree riêng ở repo B; việc
đổi thư mục terminal không làm mất provenance này. Writer cũng nhận contract placement rõ ràng:
worktree thì chỉ commit lên nhánh task, còn default branch thì để diff chưa commit.

**Task chạy trên default branch được checkpoint mỗi lượt tiến độ.** Placement `default-branch`
không có worktree riêng — diff nằm ngay trên working tree của default branch, nhưng không còn treo
suốt run trong một khối uncommitted duy nhất: mỗi lần `progress record`, engine tự thử ghi trạng
thái hiện tại thành commit lên nhánh riêng của task, không đụng HEAD hay checkout chính. Checkout
chính vẫn đứng nguyên ở default branch và **vẫn dirty** trong suốt lúc chạy — checkpoint chỉ bảo vệ
nội dung trên nhánh task, nó không tạo commit nào trên default branch.

**Checkpoint hỏng thì bạn phải nghe thấy.** Có những nguyên nhân hỏng suốt cả run (git không tự nhận
ra identity để commit, config repo bị chặn), lúc đó lưới an toàn tắt hẳn mà nhìn bề ngoài y hệt
"không có gì để checkpoint". Nên `progress` in một dòng cảnh báo `[axon] inline checkpoint …` ra
stderr và **không** đổi exit code; skill execute có trách nhiệm nhắc lại cảnh báo đó cho bạn ít nhất
một lần mỗi run rồi chạy tiếp. Đây là thông báo, không phải điều kiện dừng.

**Tuyệt đối không commit code lên default branch giữa lúc task chạy.** Chạy ở placement
`default-branch` nghĩa là cả task là một diff chưa commit trong checkout chính cho tới lúc ship.
Một commit chạm file ngoài `.planning/` rơi vào default branch giữa chừng làm workspace vô hiệu
(`default_branch_code_commit_detected`), kéo theo mọi evidence thành stale và chặn ship; thông điệp
lỗi nêu thẳng đường ra là `mode switch --to worktree`.
Baseline `preExecuteHeadSha` chỉ được lập trước lúc execution bắt đầu; lease hết hạn hoặc được lấy
lại giữa run không được phép dời baseline để “hợp thức hóa” commit. `progress` kiểm tra loại commit
này trước khi ghi ledger hoặc checkpoint, nên lượt tiến độ bị từ chối nguyên tử.

`/axon:ship` vẫn là chỗ **duy nhất** kết thúc chuỗi đó. `ship materialize-inline` gom phần diff hiện
tại thành một commit trên nhánh task ở bước 2, **trước** khi xin proposal ở bước 3 — vì proposal
tính trên task chưa materialize là mù và fingerprint của nó không bao giờ khớp cái `ship create-mr`
tính lại sau đó. Đây là ngoại lệ duy nhất đi trước authorization: local thuần, không
push/merge/gọi provider. Mọi hành động hướng ra ngoài vẫn nằm sau cổng.

**Cửa sổ ship-commit siết chặt (TASK-180).** Sau commit bump/effect, `evidence ship-commit`
re-propose và so với snapshot của `ship create-mr`. Phiên song song đổi policy effect giữa hai mốc
đó thì engine báo đúng rule nào lệch (`driftedRules`) và tự xử theo một trong hai đường:

- **Exit 3, `rolled-back`** — commit bump chưa lên remote nào: engine `git reset --hard` bỏ nó và
  đưa task `ship → review`. Không dọn tay gì; chạy lại từ `policy propose` (fingerprint mới) rồi
  `ship create-mr`.
- **Exit 2, `effect-drift-unrecoverable`** — commit đã lên remote, không xác nhận được, hoặc marker
  hỏng: DỪNG, báo `driftedRules` và `reason` cho dev; không tự `git reset` theo phỏng đoán.

**MR bị rebase hoặc merge base sau `create-mr` (TASK-431).** Dùng `ship reconcile-head TASK-NNN
--after-rebase|--after-base-merge` (đúng một cờ) trước `--outcome pr-merged`; `--after-base-merge` chỉ nhận
đúng một merge commit ở đỉnh (parent đầu = tip đã gate) và đọc nội dung từ commit, không từ working tree.

**Đề xuất skill cục bộ sau khi ship (TASK-415).** Khi từ 3 task đã ship gần đây lặp cùng `type(scope)`
và file đổi trùng nhau, payload ship có thêm dòng `skillProposal`. Agent chỉ đề xuất; skill được viết
trong một task riêng sau khi người dùng duyệt, rồi `skill-proposal accept --apply` thêm dòng trỏ vào
`AGENTS.md`. Không có ứng viên thì không in gì.

**L2 workspace lifetime.** After local merge and push, record and validate `ship TASK-NNN --outcome merge-local` before worktree cleanup. A missing task checkout cannot be used as successful integration evidence; retain it when validation fails.

**Task có liên kết xuyên repo được nhắc lại trước khi ship.** Nếu task đang ship có `links[]`
không rỗng, bước đọc-chỉ-đọc đầu tiên của `finishing-a-development-branch` chạy `link show
--json` và đưa mọi cờ `peerOpen`/`scopeStale` vào bản xem trước — thuần thông tin, không thêm
xác nhận, không chặn ship. Task không có link nào thì bước này im lặng như trước.

## 5. Work

Cho thay đổi untracked cần trao đổi/scope ngắn trước khi sửa, nhưng không cần task persistent:

```text
/axon:work "<request>"
```

`work` không tạo task, không đổi active task và không ghi vào `state.json`. Nếu `.planning` đã init,
lệnh ghi project journal cấp repo (`proposed` / `applied` / `cancelled`), không gắn vào task nào.
Phù hợp khi yêu cầu lớn hơn `/quick` hoặc còn cần hỏi 1-2 câu, nhưng chưa đáng dùng `/do` hoặc
`/orchestrate`. Nếu việc cần resume nhiều phiên, subagent coordination hoặc spec/plan
chính thức thì chuyển sang `/axon:do` hoặc `/axon:task new`; muốn ship commit `/work` đã tạo
thì dùng `ship work adopt` để nhận chúng vào một task rồi `/axon:ship` như thường.

Luồng cho task đã tạo sẵn, giữ **một** task id từ đầu tới cuối: tạo task → `/axon:work TASK-NNN`
(code inline ở checkout chính, chưa commit; chạy nhiều task thì dùng worktree; task vào `review`;
`/axon:ship` mới tạo nhánh task qua `ship materialize-inline`) →
`/axon:review TASK-NNN` PASS → `/axon:ship TASK-NNN`. Commit lỡ nằm trên local default thì
`ship work adopt --task TASK-NNN` nhận nó vào đúng task đó. Khi chọn task từ `/axon:tasks`
hoặc resume, task chưa có code (`nextCommand` là discuss/plan/execute), không có yêu cầu riêng
(spec, plan, orchestrate, lock `plan.review`) thì menu đặt `/axon:work TASK-NNN` lên đầu,
`nextCommand` thứ hai, bất kể task lớn nhỏ; còn lại dispatch `nextCommand` như cũ.
Lời gọi `/axon:work` cùng câu trả lời làm rõ ủy quyền đúng Work Summary routine; preview chỉ để
minh bạch, không có confirm chung. Chỉ hỏi lại khi scope thật sự mở rộng, destructive/external
write, credential, hoặc một lựa chọn làm đổi kết quả vẫn còn mở.

## 6. Quick fix

Trường hợp con của fast-track, cho sửa vặt:

```text
/axon:quick "<change>"
```

`quick` không tạo task và không đổi active task; **không hỏi init**. Chỉ ghi một mục **project
journal** khi `.planning` đã init, nếu chưa thì sửa untracked (không tạo `.planning`). Khi cause và
target đã rõ, lời gọi `/axon:quick` ủy quyền đúng routine fix đó; preview chỉ để minh bạch và không
hỏi confirm chung. Mặc định timebox 3 phút, tối đa 3 tệp. Không dùng cho schema/migration, API
contract, security, dependency hoặc kiến trúc. Mơ hồ, vượt scope, destructive/external write hoặc
cần credential vẫn hỏi đúng cổng tương ứng. Vượt giới hạn thì chuyển `/axon:do`; chưa rõ root
cause thì chuyển `/axon:debug`.

## 7. Debug

```text
/axon:debug [TASK-xxx] "<symptom>"
```

Nếu không truyền task ID, lệnh hiển thị active task và hỏi bug có thuộc task đó không; không tự
gắn bug vào active task. Nếu độc lập, lệnh tạo task `bugfix` preset `debug`. Sáu giai đoạn:
dựng vòng phản hồi (có repro) → tái hiện ổn định → 3–5 giả thuyết xếp hạng →
thu thập bằng chứng (gắn nhãn log tạm) → sửa tận gốc + test hồi quy → dọn dẹp. Nếu không dựng
được vòng phản hồi, luồng dừng thay vì gỡ lỗi mù.

## 7. Verify

```text
/axon:verify [TASK-xxx]      # kiểm chứng phạm vi thay đổi của task
/axon:verify --changed       # kiểm chứng theo phần đã thay đổi (git diff)
```

Chạy lại test/lint/build **tươi**, đọc toàn bộ kết quả, báo đạt/không kèm bằng chứng. Không
tuyên bố thành công nếu chưa chạy.

**Không phải một ngã rẽ sau execute.** Engine không có bước `verify` trong vòng đời — chuỗi thật
là `executing → review → ship`. `/axon:review` tự chạy verification hộ trên đường sạch và ghi cả
hai evidence, nên đường đi ship thường không cần gọi `/axon:verify` tay; lệnh này chỉ còn hai vai:
kiểm sớm lúc đang code, hoặc vá khi evidence hoá đá.

### Đóng băng cây trong lúc suite chạy

Sửa file khi suite đang chạy không làm kết quả *yếu đi* mà làm nó **vô nghĩa**: test đọc file từ
đĩa tại thời điểm chạy, còn module import một lần lúc khởi động, nên không assertion nào quy được
về một revision. Nguy ở chỗ hỏng kiểu này **im lặng** — suite vẫn in `OK`.

Luật: commit trước khi launch; từ lúc launch tới lúc runner trả về thì cây là **read-only**; cần
sửa gấp thì kill rồi chạy lại; ghi SHA vào chuỗi `--checks` của evidence.

`plugins/axon/scripts/run_tests.py` tự cưỡng chế phần này: nó lấy dấu vân tay cây (HEAD của repo +
trạng thái bẩn của vùng nó đọc — **cả repo trừ `.planning`**, cộng thêm `.planning/effects`) lúc
launch và lúc exit.
Lệch nhau thì in `VERIFICATION VOID` và trả exit khác 0 **kể cả khi mọi test đều pass** — một lượt
vô nghĩa không phải một lượt hỏng, và cách sửa duy nhất là chạy lại. Guard là **exit-time**: nó
làm cho lỗi ồn lên chứ không ngăn được, nên kỷ luật ở trên vẫn là phần làm việc chính.

Khi output sắp trở thành bằng chứng, thêm `--require-clean` để tiền đề được máy kiểm thay vì được
nhớ — cờ này từ chối chạy khi vùng đọc đang bẩn, **trước khi nạp bất kỳ test nào**:

```text
python3 plugins/axon/scripts/run_tests.py all --require-clean
```

Máy không có `git` thì runner báo provenance là `unknown` và vẫn chạy; `unknown` **không** đồng
nghĩa với sạch, và `--require-clean` từ chối thẳng chứ không cho qua một tiền đề nó không kiểm được.

## 8. Codebase mapping

```text
/axon:project map                              # 4 tác nhân song song → 7 tài liệu tham chiếu
/axon:project map --focus architecture         # một tác nhân, một mảng trọng tâm
```

Kết quả ghi vào `.planning/codebase/`, được các luồng sau (`/axon:plan`, nghiên cứu) đọc lại.
Nếu mục `## Security` trong `CONCERNS.md` có lỗi mức Critical/High, chẳng hạn secret hardcode hay
credential nằm trong git, thì cảnh báo được in ở đầu kết quả của map, review và ship, kèm gợi ý tạo
task để sửa. Cảnh báo chỉ ghi `path:line` và loại lỗi, không bao giờ chép giá trị secret.

## 9. Resume & report

```text
/axon:tasks              # không nhớ: list task chưa xong, hỏi chọn task
/axon:task status           # task đang chọn ở đâu
/axon:task status --all     # tổng quan mọi task
/axon:task history TASK-1   # timeline tổng hợp của một task
/axon:task continue TASK-xxx
/axon:report                  # dashboard read-only, không chọn task
/axon:report --all            # gồm cả task terminal và archived
/axon:report --health         # stale, blocked, unassigned, waiting review
```

Khôi phục dựa trên trạng thái + tóm tắt task, không dựa vào trí nhớ hội thoại.

Đóng xong task cuối mà `.planning` vẫn còn thay đổi chưa commit là **bình thường**, không phải state
hỏng: bản tóm tắt hand-off được ghi sau verb mutating cuối cùng nên chưa kịp đi ké commit nào. Command
kế tiếp sẽ commit riêng phần đó dưới `[planning] residue: …`; muốn dọn ngay thì `sync --manual`.
`project doctor` gọi tên tình trạng này là warning `planning_tree_dirty`.
Commit planning chưa push được (`pending_push`) thì khôi phục bằng `sync --retry-push`; mọi gợi ý của
engine đều chỉ lệnh này, `planning-git` không có action `sync`.


## 10. Multiple tasks & Parallel

Nhiều task cùng tồn tại; chọn task để thao tác:

```text
/axon:task list --ready
/axon:task select TASK-003
```

Chạy nhiều task độc lập song song (mỗi task một nhánh + worktree, tích hợp tuần tự theo phụ
thuộc):

```text
/axon:execute --ready --parallel 3          # lấy các task 'ready' chạy theo đợt, tối đa 3 song song
/axon:execute TASK-001 TASK-003 --parallel 2
/axon:execute --ready --parallel 3 --autonomous --until review
```

Phân biệt **song song subtask trong một task** và **song song nhiều task trong dự án**, cùng
quy tắc lập lịch và lease: [07-parallel-and-team.md](07-parallel-and-team.md).

Song song nhiều task khác với **hai phiên vô tình cùng mở một task**. Mở hai cửa sổ agent trên
cùng một checkout rồi cả hai cùng chọn/tạo một task, phiên thứ hai sẽ thấy task đó `heldBy` phiên
đầu (dấu chiếm hoặc lease — đọc `heldBy.kind` để biết là loại nào) và bị hỏi thay vì được dispatch
thẳng vào bước kế tiếp: `/axon:tasks` hiện ai đang giữ, trên máy nào, từ lúc nào. Hai loại khác hẳn
nhau, không dùng chung một lệnh:

- `heldBy.kind == "claim"` (dấu chiếm mềm) — đưa lựa chọn chọn task khác / chờ / tiếp quản. Tiếp
  quản dùng `lease TASK-NNN unclaim --holder <session> --context <session> --force`, an toàn khi
  biết chắc phiên kia đã đóng hoặc đứng yên (advisory, chi phí thấp khi tiếp quản sai).
- `heldBy.kind == "lease"` (execution lease) — đây là BLOCKER thật: một phiên khác có thể đang thực
  sự chạy code trên task này. Dừng lại, không đưa "tiếp quản" ngang hàng với "chờ". Chỉ khi chủ động
  khẳng định muốn cướp mới dùng `lease TASK-NNN release --holder <session> --force` — hành động
  MẠNH HƠN NHIỀU so với unclaim, có thể cướp lease của một tiến trình đang chạy dở. `unclaim` không
  đụng gì tới lease nên gọi nhầm ở đây sẽ thành công mà không giải quyết gì.

Cơ chế này chỉ nhìn được trong cùng một máy và cùng một control root; hai người trên hai máy khác
nhau không được cơ chế này bảo vệ.

### Lấy patch về từ một lần chạy cloud (`teleport-patch`)

Khi `/axon:execute` chạy ở chế độ cloud, code được viết trong một phiên Claude Code trên đám mây và
patch phải về lại máy. Đường `teleport-patch` đi như sau; mọi bước nằm trong skill `executing-tasks`:

1. Tìm cửa sổ Terminal theo **tên** (`axon-cloud`, rồi `<session_id>` sau khi teleport), không theo vị
   trí vì thứ tự cửa sổ đổi trong lúc làm việc.
2. Chạy `claude --teleport <session_id>` trong tab đó. Từ lúc này tab là một phiên Claude Code sống:
   **chỉ đọc, không gửi thêm chữ nào**. Đặt tab 400 cột × 200 hàng rồi đọc bằng
   `get contents of selected tab` (không dùng `history`, vì đó chỉ là scrollback của shell).
3. Lưu chữ đọc được ra file tạm ngoài repo (nó chứa cả cuộc trò chuyện cloud), chạy
   `cloud_launch.py extract-patch`. Exit 2 nghĩa là văn bản bị ngắt dòng hoặc cụt: nới tab và đọc lại,
   tối đa hai lần; exit 4 nghĩa là không phải patch. Hai lần hỏng hoặc exit 4 thì rơi về đường `manual`
   (người dùng chép patch từ claude.ai/code). Không bao giờ áp một patch đã sửa tay.
4. Đưa file của patch (`git apply --numstat`) qua `scope_violations`; có vi phạm là dừng, không áp.
   Sau đó `git apply --check` trước khi áp, rồi `cloud_launch.py verify-applied --patch <file>` sau khi áp.
   Lệch hash nghĩa là file trên đĩa khác file của cloud (ví dụ mất khoảng trắng cuối dòng): hoàn tác
   bằng `git apply -R` và dùng `manual`. Nếu chỉ lệch vì rebase đã sửa dòng khác của cùng file,
   `verify-applied` vẫn cho qua khi patch dựng lại đúng blob post-image từ blob gốc và
   `git apply -R --check` thành công trên đĩa.
5. Xoá file tạm và nhắc người dùng đóng cửa sổ teleport.

**Cổng cloud (TASK-371).** Lệnh đụng source gọi `cloud get --host <id> --gate --json` trước: `cloud` thì dispatch, `local` thì chạy local, `stop` thì in lý do và dừng. `clarify` chỉ chạy cổng và bỏ bước neo code khi mode `only`.

**Backend API (TASK-367).** Bên cạnh backend `session` (dùng Terminal và phiên claude.ai), AXON hỗ trợ backend `api`: chạy `claude --bare --print` trong một bản clone cách ly tạm thời với API key (`ANTHROPIC_API_KEY` hoặc `env:NAME`). Không cần Terminal hay trình duyệt. Các stage `write` áp patch đã được kiểm tra (scope, secrets, `git apply --check`, `verify-applied`); stage `explore` trả báo cáo kết quả và được dùng WebSearch/WebFetch (TASK-410). Toàn bộ phê duyệt, git push, ship vẫn do coordinator làm chủ trên máy chính.

**Cổng review/verify cloud (TASK-361).** Dưới mode `only`, plan-review, review và verify chạy thành phiên cloud `explore` mới qua `cloud brief --purpose`; `accept --purpose` kiểm tra verdict, và phiên cloud `verify` thay cho lần chạy lại verify ở local (kết quả ghi là cloud-claimed). `prefer` và `off` vẫn chạy lại ở local.

**Brief theo host và stage launch (TASK-449, TASK-439).** Backend gắn theo host, nên mọi lần dựng brief đều truyền `cloud brief TASK-NNN --host <id>`; backend `api` nâng trần độ dài brief của `session`. Launch thoát 2 với `stage=start` thì dựng lại brief rồi launch lại; `stage=banner` thì có thể đã có phiên, đọc terminal trước, không launch lại.

**Thang kênh đọc (TASK-365).** Thứ tự kiểm tra một lần chạy cloud và lấy kết quả nằm ở
`skills/cloud-dispatch/references/channel-ladder.md`. Thời gian chờ có hạn, tính từ danh sách verify
của brief, đứng trước mọi lần đọc. Patch của phiên `write` lưu với đuôi `.patch` (ở `only` `git apply` không nhận tên khác, TASK-464). Với phiên `write`, trang claude.ai đọc chỉ-đọc bằng Chrome là cổng:
chỉ khi trang cho thấy đã xong thì lần đọc headless (`claude -p "<ask>" --teleport <session>` từ
worktree tạm sạch) mới được lấy patch; nếu còn `running` thì chờ tiếp trong hạn của bên gọi, và đến hạn
thì dừng và in URL phiên. Phiên `explore` không giữ sửa đổi chưa commit nên được đọc headless sau thời
gian chờ. Cửa sổ Terminal chỉ là đường dự phòng; Chrome không bao giờ là kênh lấy patch vì văn bản
trang không có khối patch. Giới hạn đã đo (2026-10-14): không có lệnh `claude` nào báo trạng thái
cloud; P13: đọc headless một phiên write đang chạy đã phá mất công việc cloud chưa commit và không lấy
lại được patch; một lần chạy `sleep` còn sống sau lần đọc (P4/P5) không khái quát được.

Vòng lặp chạy trọn trong package, không hỏi người dùng giữa các bước: `cloud_launch.py wait` (chờ có hạn, heartbeat cùng `--ttl`), `check --page-file` (đọc trang bằng Chrome rồi phân loại done/running/unknown, fail-closed), `fetch-result` (cổng `done` nằm trong lệnh; worktree tạm dưới `.claude/worktrees`; output lớn hơn khoảng 50 KB được chép ra trước khi xoá worktree), `followup` cho đúng phiên cũ khi report không có patch. Patch dạng `-U0` được áp bằng `git apply --unidiff-zero`; `affected` chỉ chạy local. Công thức patch lớn nằm trong `channel-ladder.md`. `check` nhận `--nonce` (tín hiệu `ROUND` xuất hiện từ 2 lần), heartbeat chạy `task_state.py` bằng `sys.executable`, `accept` chấp nhận ghi chú cuối dòng RESULT dưới dạng cảnh báo.

Giới hạn patch (TASK-373): brief `write` bắt chép nguyên văn kết quả `git format-patch -1 -U0 --stdout` vào một khối code, không gõ lại; tối đa 40000 byte. Việc lớn hơn thì làm phần đầu trong một commit và kết thúc vòng bằng dòng `SPLIT: <xong>/<tổng> parts`; phần sau đi theo vòng follow-up (`followup --kind patch|reprint --nonce <n2>` dựng sẵn tin nhắn). Vòng bị cờ an toàn của cloud chặn thì dừng, báo người dùng, không diễn đạt lại; mở phiên mới cùng brief, yêu cầu trả lời gọn.

Heartbeat trong lúc chờ phải lặp lại đúng `--ttl` đã dùng khi acquire; thiếu thì hạn lease rơi về mặc
định 30 phút. Coordinator đang chờ subagent thì không heartbeat được, nên trước khi phái một run có thể
dài hơn hạn lease, gọi `lease TASK-NNN heartbeat` kèm `--ttl` dài hơn thời gian dự kiến (mặc định 1800
giây giữ nguyên). Kết quả kiểm chứng trên repo thật và phần chưa kiểm chứng: xem
[12-rules-engine.md](12-rules-engine.md).

## 10a. Chốt phiên (`/axon:task end`)

Trước khi rời phiên, `/axon:task end [--context <session>]` gói lại một lượt mọi task mà context
này đang giữ lease/claim: dừng run đang chạy, ghi `## Handoff` vào `summary.md`, `pause` task, rồi
nhả lease/claim. Task không active (paused/blocked/failed) giữ nguyên status nhưng vẫn được nhả
lease/claim của context này. Task bị phiên khác giữ (hoặc lease hỏng) bị bỏ qua, không đụng tới. Đây là light
action, không cần confirm vì `resume` đảo ngược được.


## 10b. Kết thúc cả phiên (`/axon:stop`)

`/axon:stop [--note "<text>"] [--dry-run]` làm trọn việc rời phiên trong một lệnh (TASK-503): dừng
mọi việc phiên đang chạy, ghi việc dở vào task (chưa có task mà còn việc dở thì tạo **một** task),
lưu file của phiên, ghi handoff rồi gọi `end`. Task đã qua đủ cổng thì đi `/axon:ship`; chưa xong
thì `wip push` đẩy đúng file của phiên lên nhánh `wip/<nhánh task>` (không MR, không merge, không
force). `wip push` bị từ chối thì file ở lại local và lý do nằm trong handoff. Phiên sau tiếp tục
bằng `/axon:task resume TASK-NNN`. Chi tiết từng bước: [05-commands.md](05-commands.md),
[09-command-flows.md](09-command-flows.md).


## 11. Ngôn ngữ

Cũng là một lớp phủ lên mọi workflow, và nó **không** hỏi. Repo chưa khai rule ngôn ngữ nào thì
AXON vẫn có câu trả lời sẵn, không phải im lặng thả nổi:

- Comment trong code và `spec.md`/`plan.md`: **tiếng Anh**.
- String người dùng cuối đọc: **không ràng buộc** — bám theo string đã có trong file, để sản phẩm
  UI tiếng Việt không bị chèn nhãn tiếng Anh.
- Hội thoại với bạn: theo `language` trong `~/.axon/profile.json`; chưa khai thì bám theo ngôn ngữ
  bạn đang dùng, **không** ép tiếng Anh — câu hỏi của bạn đã tự nói ra câu trả lời rồi.

Chỉ trục cuối cùng nghe theo profile máy; ba trục trên là chính sách của repo. Muốn đổi thì đặt rule
cho repo đó — xem `12-rules-engine.md`. Xem nhanh cái đang có hiệu lực bằng `/axon:rule` →
**Show language**.

Ngôn ngữ chat được giao sẵn, không để agent tự nhớ (TASK-246): hook SessionStart chèn khối
`<AXON-CHAT-LANGUAGE>` vào đầu phiên, và mọi preflight trả thêm trường `chatLanguage`
(`{value, tier}`) cho host không có hook hoặc phiên đã bị nén. Ngôn ngữ đó giữ suốt phiên, kể cả câu
hỏi lựa chọn; báo cáo subagent hay file đọc bằng tiếng khác không đổi được nó.

Tên biến, tên hàm, tên class **luôn** tiếng Anh, không scope nào đổi được.

## 12. Cách gọi lệnh shell

Không phải workflow riêng, mà là lớp phủ lên mọi workflow ở trên: mỗi tool call chỉ chạy **một
lệnh trần**. Không nối `&&` / `;`, không pipe, không redirect, không biến shell hay vòng `for`,
không nhét code interpreter nhiều dòng vào dòng lệnh.

Điều này trước đây chỉ bắt buộc với state CLI, nay áp cho mọi lệnh. Lý do: host kiểm tra hai lớp
độc lập — lớp phân tích chuỗi lệnh (riêng Claude Code) hỏi bất kể allow-rule, còn lớp khớp
allow-rule (cả sáu host) đòi mọi segment của chuỗi nối đều khớp. Vì thế **gộp lệnh không tiết
kiệm lượt**: chuỗi nối không bao giờ được lưu thành rule, còn lệnh trần thì lưu được và về dần
mức không hỏi. Lệnh nào chưa từng được lưu thì lần đầu vẫn hỏi, tách hay gộp cũng vậy.

**Việc của bạn:** khi host hỏi và mời "don't ask again", chọn dạng **hẹp theo verb**
(`git status:*`) chứ đừng chọn dạng trần (`git *`) — dạng trần mở luôn cả `git push` và
`git reset --hard`. Với chuỗi nối, nút đó chỉ lưu đúng một segment nên bấm bao nhiêu lần
prompt vẫn còn; cách thoát là để agent gọi lệnh trần, không phải mở rộng quyền.

Luật này được **giao tận nơi**, và "giao" ở đây là chuyện đã phải sửa hai lần:

- **Bơm vào đầu context, không phải cuối.** Trên host chạy hook SessionStart (Claude Code, Cursor,
  Copilot CLI), bản rút gọn của "Command hygiene" đứng **trước cả phần giới thiệu plugin**. Payload
  session-start có lúc vượt ngưỡng host chịu nội tuyến, khi đó host chỉ đưa vào context vài KB đầu
  rồi lưu phần còn lại ra file — nên thứ nằm cuối là thứ bị vứt. Đặt luật lên đầu là biện pháp không
  phụ thuộc ngưỡng cắt của từng host. Toàn văn vẫn đi kèm phía sau cho host nào nhận trọn.
  Trên Cursor, cùng SessionStart còn có thể tiêm `<AXON-CURSOR-STATE-INVOKE>` (bash-wrap shim
  common bundle) để tránh hộp sandbox `all` khi bare exec exit 126 — xem
  [10-platform-support.md](10-platform-support.md) mục Cursor và
  `skills/task-state/references/invocation-hygiene.md`.
- **Chép vào định nghĩa subagent, không trỏ đường.** Subagent được dispatch bằng định nghĩa và
  prompt của riêng nó, không thấy output của hook. Trước đây các file đó chỉ ghi "theo luật trong
  `skills/task-state/SKILL.md`" — subagent không mở file ấy trước khi gõ lệnh, và reviewer agent đã
  sinh ra đúng những lệnh mà luật cấm. Nay bản rút gọn được chép **nguyên văn** vào mọi surface
  dispatch, một script sinh ra và một test so từng byte để chín bản không lệch nhau.

Ba host còn lại (Codex, Antigravity, Gemini CLI) đọc con trỏ trong `using-axon` rồi mở
`task-state`.

Gemini CLI dùng `/axon-<command>` từ các entrypoint TOML. Các entrypoint Gemini và workflow
Antigravity nạp `using-axon` rồi `interaction-contract` trước command; khi không có tool giao
việc callable, agent tiếp tục inline và giữ nguyên các gate kiểm thử, review và approval.

**Quyền trong worktree task cũng được kế thừa tự động.** Phiên mở trong worktree bắt đầu với
allow-list rỗng vì host đọc file permission từ gốc checkout. Hook SessionStart chép sang các rule
bạn đã duyệt cho chính project này (giữ nguyên cả `deny`/`ask`, không kế thừa quyền phá hoại hay đi
ra ngoài), nên bạn không phải duyệt lại từ đầu ở mỗi task. Không cần chạy lệnh gì; worktree dựng từ
trước cơ chế này thì sửa bằng `worktree seed` — xem [06-architecture.md](06-architecture.md).

Chi tiết hai lớp: [09-command-flows.md](09-command-flows.md) mục 3.

## 13. Tài liệu sản phẩm và giải pháp

Viết nội dung, tài liệu sản phẩm/giải pháp, slide và đọc tài liệu đầu vào không thuộc AXON; AXON chỉ giữ phần lõi.

## 15. Tra cứu web

Mọi việc lấy dữ kiện từ ngoài repo — giá vật tư, version pin, ngày EOL, thông số datasheet,
API hiện tại của một thư viện — đi qua một đường duy nhất:
`plugins/axon/skills/researching-the-web/SKILL.md`. Không có lệnh riêng: đây là skill, các
lệnh sẵn có gọi tới khi cần.

**Thang 5 bậc, lấy bậc cao nhất host với tới:**

| Bậc | Việc |
| :---: | --- |
| **R0** | `research recall` — hỏi sổ trước. Cùng topic còn hạn thì dùng lại, không tốn lượt tra |
| **R1** | Web search của host |
| **R2** | Fetch thẳng URL |
| **R3** | Trình duyệt, khi host điều khiển được |
| **R4** | Hết đường → in danh sách còn thiếu + từ khoá gợi ý và hỏi người dùng. **Không đoán** |

Bậc khai theo **khả năng host**, không theo tên host. Host nào không với tới thì rơi xuống R4
và **nói ra** — không im lặng thay thế bằng phỏng đoán.

**Leo thang tự động, không hỏi:** fetch 4xx/5xx hoặc timeout · trả về rỗng hoặc chỉ khung JS ·
snippet không mang con số đang cần · giá trị chỉ hiện sau khi render · **hai nguồn đá nhau**.
Claim mang tính quyết định cần **≥2 nguồn độc lập**.

**Rào cứng khi mở trình duyệt:** chỉ trang công khai · không đăng nhập · không gửi form ·
không thêm giỏ hàng · không thao tác thanh toán · mở **tab riêng** và đóng ngay khi đọc xong ·
**tab người dùng đang mở thì không đụng**. Chạm rào là dừng và hỏi.

**Bốn bậc tin cậy:** `VERIFIED` · `CITED` (kèm URL + ngày đọc) · `INFERRED` · `UNKNOWN`.
Vòng tra giá giữ `A`/`B`/`C`/`D` làm bí danh miền tiền, ánh xạ 1-1. Bất biến:
`INFERRED`/`UNKNOWN` **không bao giờ lọt sang mặt gửi khách**.

**Cổng R3 có ba trạng thái**, không phải hai — cái ở giữa là cái hay bị bỏ sót: host **có**
khả năng nhưng **chưa nối được** (extension chưa cài, chưa bật, hoặc **site chưa được cấp
quyền** — Claude in Chrome cấp quyền theo từng site). Chưa nối được thì **xin một lần mỗi
run**, nói rõ mất gì bằng con số. Host không có khả năng thì đi thẳng R4, **không xin**. Từ
chối là **xuống thang**, không phải hỏng: những dòng cần R3 rơi xuống `UNKNOWN`, phải có mặt ở
mục còn-phải-xác-minh, và báo cáo cuối run nói thẳng. Lời từ chối **sống trong một run**,
không ghi xuống file nào, không đẻ rule — lần sau hỏi lại.

**Sổ — không có mã `RSCH-…` thì không được ghi kết quả web vào bất kỳ file nào.** Đây là chỗ
chữ "luôn" được giữ bằng cơ chế chứ không bằng lời nhắc. Chi tiết verb và hai chỗ ghi xem
[06-architecture.md](06-architecture.md) và [12-rules-engine.md](12-rules-engine.md).

Chỗ gọi: agent `agent-researcher` trước khi plan ·
`agent-browser` là tầng thi hành R3 · `/axon:plan` dùng chung R0 · `/axon:debug`,
`/axon:work`, `/axon:explore`, `/axon:verify` trỏ tới khi cần dữ kiện ngoài (không thêm bước
bắt buộc).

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
`finishing-a-development-branch` đọc `lang.git` (mặc định `en`, TASK-364) trước khi viết tên nhánh,
commit message và tiêu đề/mô tả MR/PR, kể cả khi không bump version; subject commit task/checkpoint
do engine viết thì không thuộc diện này.

## Kỷ luật review và kế hoạch (TASK-248)

- **Trần 3 vòng sửa** mỗi task trong `subagent-driven-development`, và 3 vòng cho đợt sửa cuối
  toàn nhánh; quá trần thì báo người dùng kèm finding còn mở, không lặp im lặng.
- **Finding về hành vi phải chạy thật.** Reviewer ghi lệnh đã chạy và kết quả; không chạy được thì
  gắn `UNVERIFIED`, và finding đó không được xếp Critical. Luật nằm ở cả `agents/*.md` (Claude) lẫn
  các prompt template trong `skills/` (năm host còn lại).
- **Ngân sách mềm 20 000 byte cho `plan.md`.** Vượt thì tách task, hoặc thêm mục
  `## Size justification`; plan-reviewer bắt thiếu mục này ở mức không chặn (High ở agent Claude, Important ở template), không bao giờ Critical.
- **Mỗi khối lệnh trong plan chỉ một lệnh** (TASK-215). Template bước commit của `writing-plans`
  tách `git add` và `git commit` thành hai fence riêng, để agent chạy từng lệnh trần — dạng mà hook
  tự duyệt lệnh (Claude `pre-tool-use`, Cursor `beforeShellExecution`) nhận ra được.
