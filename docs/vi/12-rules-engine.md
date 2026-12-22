# 12 — Project Rules & Effect

Project Rules là lớp ràng buộc per-project lưu trong `.planning/project/policy.json` (`rules[]` +
`events[]`). Rule tạo/sửa qua `/axon:rule` (validate tại cửa tạo nên store không bao giờ chứa
rule sai); event project-local quản qua CLI `policy event` (xem cuối trang). Mỗi lần ghi
`policy.json` tự commit (và push nếu `planning.sync=remote`) như mọi verb khác, không còn chờ
thành commit `[planning] residue`. Đi qua chokepoint nghĩa là cũng đi qua preflight remote: repo
đặt `planning.sync=remote` mà không với tới origin thì chính lệnh ghi rule bị huỷ
(`planning_preflight_failed`), không ghi nửa vời. Nếu commit rule đã có mà push lỗi (`pending_push`),
gợi ý khôi phục của engine là `sync --retry-push` (không phải `planning-git sync`). Không có rule nào ⇒ hành vi mặc định không đổi.
Preflight đó fetch `--no-write-fetch-head` rồi rebase offline lên `origin/main` (không dùng `git pull`), nên fetch chạy đồng thời không làm hỏng lệnh ghi rule qua `FETCH_HEAD`.

Có **hai loại rule**, phân biệt bằng việc rule có khóa `effect` hay không.

Benchmark ngoại tuyến `model_bench.py` chỉ đánh giá JSON record/fixture, không tạo rule/effect,
không thay readiness/review/ship gate và không đổi coordinator model. Record live phải nêu
lifecycle/tool-contract quality với provenance và evidence; conformance JSON/AST hoặc path
evidence tồn tại không chứng minh engine gate đã chạy. Report giữ failed/unsupported và
missing usage trung thực; mọi parity claim cần live evidence riêng. Xem
[quy trình benchmark](../../plugins/axon/tests/bench/model/README.md).

Init/re-init seed một lần rule `ship-default-checkout-v1`: `ship.after:complete` → built-in
`axon-sync-default-checkout`, mode `auto`. Project cũ backfill bằng `policy seed-defaults`.
Rule tùy chỉnh/disabled được giữ; xóa rule là opt-out lâu dài vì migration marker vẫn còn.
Effect chỉ chạy sau handoff đã xác minh, không được đặt trước ship và không bật gate Arduino thử
nghiệm. Khi cleanup lỗi, đọc `completion.cleanupRetryable` rồi dùng
`ship complete TASK-NNN --ship-level <level-gốc> --json`; không tạo lại MR hoặc chạy release effects.
Lần gọi lại với cùng handoff trả receipt cũ (`reused: true`); muốn chạy lại một rule completion
(vd cài app khi thiết bị cắm sau ship) thì thêm `--rerun <rule-id>` — chỉ rule đó chạy lại, rule
khác giữ kết quả cũ; id không phải rule `ship.after:complete` bị từ chối `usage.argument`.
L3 dùng lại core sync; lỗi core/release vẫn phục hồi bằng `ship-l3-debt retry`.
`ship reconcile-head` thiếu cờ hoặc truyền cả hai cờ bị từ chối với `reason=usage.argument`; sai step
là `ship.state`, thiếu marker external-mr hay `prRef` là `ship.gate` (TASK-431), không mở task improve.
Path base sở hữu lẫn vào anchor chỉ qua được khi khớp ở mọi điểm so (`--after-base-merge`: base side,
base mới, head — TASK-453; `--after-rebase`: base mới, head — TASK-543);
lệch thì exit 4 `reconcile-head-inherited-path-mismatch` (`path`, `differsAt`), không có cờ override.

## 1. Rule decision — ràng một lựa chọn menu

`{ id, scope, op, value, reason?, createdBy }`

- `lock` — ghim `value`, bỏ qua menu.
- `forbid` — `value` là danh sách bị cấm, menu hiện phần còn lại.
- `default` — chỉ đổi lựa chọn ưu tiên, menu vẫn chọn được.

Được consult tại **decision-time** qua `policy enforce --scope <scope>`. Ví dụ ghim ship level:

```bash
/axon:rule          # chọn Add → scope ship.level, op lock, value L3
```

Tầng máy (`~/.axon/rules.json`) chỉ được đọc cho `lang.*` và `execute.cloud*` (`GLOBAL_FALLBACK_SCOPES`);
`ship.level` / `execute.mode` cố ý **không** nằm trong đó. Chỉnh opt-in qua `globalRuleScopes` trong
`~/.axon/config.json`.

## Ví dụ: rule decision `execute.mode` — mode mặc định của lease

Scope `execute.mode` chọn **ai viết code** khi `/axon:execute` chạy một task: `inline` (chính phiên
hiện tại) hay `subagent`/`parallel` (phái agent con). Nó **không** còn quyết định code nằm ở đâu —
chỗ chạy do `execution-guard --mode single --task TASK-NNN` trả về (xem
[05-commands.md](05-commands.md)), nên `inline` trong worktree là tổ hợp hợp lệ.

Khi rule ở scope này đang ở op `lock`, cùng giá trị đó vẫn quyết định `executionScope` **mặc định**
của `lease acquire` — đây là lối cũ còn giữ cho tương thích ngược. Đường đi đúng ngày nay là command
**luôn truyền `--scope` tường minh** lấy từ placement, nên nhánh này chỉ còn là lưới đỡ:

```bash
/axon:rule add --id inline-first --scope execute.mode --op lock --value inline
```

Bảng dịch `execute.mode` → `executionScope` chỉ có một chỗ trong engine: `inline` khoá thành
`default-branch`; `subagent`, `parallel` và `cloud` đều khoá thành `worktree`.
Trên repo chưa có commit nào (HEAD unborn), lease `default-branch` ghi `preExecuteBaseline: "unborn"`
thay cho SHA: guard soi mọi commit từ root và checkpoint inline tạo root commit.

Đổi chỗ chạy của task đã bắt đầu dùng `mode switch`, không dùng rule. `--to inline` chép diff sang
checkout chính, xoá nhánh task và detach worktree (worktree vẫn ở trên đĩa); head cũ giữ ở
`refs/axon/mode-switch/TASK-NNN/<sha>`.

### Mode `cloud` và công tắc `execute.cloud`

**Sidecar (TASK-371).** Repo git chưa init `.planning` có thể giữ `off` trong `<git-common-dir>/axon-cloud.json`; chỉ giá trị `off` hợp lệ, file hỏng đọc thành `off`. Rule của project thắng sidecar; sidecar thắng rule global.

`cloud` giao phần viết code của **một** task cho một session Claude Code chạy trên cloud
(`claude --cloud`), còn máy này giữ lease, state, review, ship và bump. Cấu hình nằm ở scope
`execute.cloud` với ba giá trị: `off` (mặc định), `prefer` (dùng cloud khi đủ điều kiện, không thì
chạy local và nói lý do) và `only` (chỉ cloud, lỗi thì dừng, không bao giờ rơi về local). Giá trị
cũ `disabled` đọc là `off`, `enabled` đọc là `only`. Chỉ rule `lock` mới có hiệu lực. Điều kiện
chạy được (có launcher cho host đó, có `claude`, đã đăng nhập claude.ai, mở được terminal) do
`python3 plugins/axon/scripts/cloud_launch.py route --host <id> ...` kiểm lúc chạy. Hôm nay chỉ
host `claude` có launcher; host khác dừng với "cloud mode is not available on this host" dưới
`only`, và chạy local kèm lý do dưới `prefer`.

**Theo host và theo tầng.** Mỗi host AI có thể có giá trị riêng ở scope `execute.cloud.<host>`
(`claude`, `codex`, `cursor`, `antigravity`, `gemini`, `copilot`, lấy từ `HOST_CAPABILITIES` nên
thêm host mới không phải sửa engine). Thứ tự, lock đầu tiên thắng: project theo host, project mặc
định, máy theo host, máy mặc định, built-in `off`. Các scope `execute.cloud*` thuộc nhóm cho phép
đặt ở cấp máy (`globalRuleScopes`), còn `execute.mode` thì không. Dùng `/axon:cloud` để xem và đặt
(`cloud get --host <id> --json` cho lệnh khác đọc; `cloud get --all-hosts` là ma trận chỉ đọc cho mọi host; công thức Claude `only`, host khác `prefer` = hai lệnh `cloud set`).

Lưu ý: dù tên là `execute.cloud*`, các scope này áp cho mọi command biết cloud (execute, orchestrate,
explore, discuss, plan, work, do, quick, debug) và cho guard `cloud-edit-guard` của host Claude; id không đổi. Ở `only`, guard này chặn cả Edit/Write vào file nguồn lẫn lệnh Bash có thể sửa workspace, chỉ cho qua lệnh chỉ đọc, script state và `git apply` của coordinator (TASK-407); file `.patch`/`.diff` không được Edit/Write tay ở bất kỳ đâu và `git apply` chỉ nhận file đuôi đó (TASK-464).

**Scope backend và apikey (TASK-367).** Cấu hình cloud hỗ trợ `execute.cloud.backend.<host>` (`session` hoặc `api`) và `execute.cloud.apikey.<host>` (tên biến môi trường `env:NAME`). Backend `api` cho phép mọi host đã cài Claude Code CLI và có API key hợp lệ chạy các stage cloud mà không cần mở Terminal hay đăng nhập claude.ai. Run `explore` có WebSearch/WebFetch, run `write` thì không (TASK-410).

**Repo khác máy thì hỏi (TASK-549).** Thứ tự tầng ở trên không đổi: project vẫn thắng. Nhưng khi cả tầng project lẫn tầng máy cùng đặt một trường runner (mode, backend, apikey) của một host với giá trị khác nhau và đường chạy đổi theo, engine không tự chọn repo nữa: gate trả `conflict` và dừng cho tới khi người dùng chọn bằng `cloud choose --host <id> --use repo|machine`. Chọn repo ghi lock `execute.cloud.ack.<host>` (chỉ ở tầng project, không bao giờ đọc từ máy) mang id runner của máy lúc chọn, nên máy đổi thì hỏi lại. Trường chỉ một tầng đặt, sidecar `off`, hay giá trị máy hỏng thì không tính là khác biệt.

Đặt `prefer` hoặc `only` là **đồng ý upload lịch sử repo lên hạ tầng Anthropic và tốn hạn mức tài
khoản**, nên `/axon:cloud` hỏi đúng một xác nhận trước khi ghi, và AXON không bao giờ tự bật. Engine
chấp nhận mọi giá trị `lock` của
`execute.mode`, vì vậy command phải chạy lại `route` mỗi khi mode đã resolve là `cloud` — kể cả
khi nó đến từ một rule `lock` chứ không phải cờ `--cloud`. Cloud chỉ thấy brief và một bản sao
code, không thấy `.planning`; kết quả (patch) về qua báo cáo cuối của session, local chạy lại
verify và kiểm file thay đổi so với `fileScope` trước khi đi tiếp. Repo ở GitLab chạy chế độ bundle,
session không push ngược được về remote.

**Đã kiểm chứng trên repo thật (2026-10-11, TASK-355).** Một lần chạy cloud với việc thêm một dòng tài
liệu cho thấy chuỗi launch → bằng chứng cloud (`hostname=vm`, `pwd=/home/user/repo`) → patch về →
kiểm scope → áp dụng → verify local chạy được từ đầu đến cuối. Không phải trả lời trust prompt nào,
vì thư mục đã được tin cậy từ trước và Terminal đã được cho phép điều khiển. Lệnh launch không bị từ
chối với `.git` 134 MB trên đĩa (gồm khoảng 55 MiB object rời); phần pack chỉ khoảng 60 MiB, nên giới hạn
bundle 100 MB **chưa được thử** bởi lần chạy này. Patch về qua `claude --teleport <session_id>` trong tab
Terminal, đọc bằng `get contents of selected tab` (không phải `history`); tab phải đặt 400 cột × 200
hàng, nếu không dòng dài bị ngắt và patch hỏng. Vì vậy `cloud_launch.py extract-patch` từ chối văn bản
bị ngắt, cụt, thiếu file (đối chiếu diffstat) hoặc có hunk mồ côi thay vì sửa tay, và
`cloud_launch.py verify-applied` so hash từng file sau khi áp với `index` của patch để bắt thay đổi mà
`git apply --check` không thấy (ví dụ mất khoảng trắng cuối dòng `+`); lệch sau rebase chỉ qua khi blob
gốc dựng lại đúng post-image và `git apply -R --check` thành công trên đĩa. **Chưa kiểm chứng:** quy trình
đọc lại này mới được chạy bằng tay và bằng dữ liệu mẫu chép từ màn hình thật; chưa chạy đầu-cuối bằng
chính `extract-patch` trên một phiên teleport sống. Một heartbeat phải lặp lại `--ttl` đã dùng lúc
acquire, nếu không hạn lease rơi về mặc định 30 phút. Teleport để lại một phiên Claude Code cục bộ trong
tab: người dùng đóng cửa sổ đó. Chi tiết và output nguyên văn: `.planning/tasks/TASK-355/e2e.md`.

Thứ tự kênh đọc kết quả (với phiên write: Chrome chỉ-đọc làm cổng, rồi đọc headless phiên đã xong, Terminal là dự phòng; phiên explore đọc headless sau thời gian chờ) nằm ở `skills/cloud-dispatch/references/channel-ladder.md`; đường Terminal ở trên là bước dự phòng, không phải kênh đầu tiên. Đo P13 (2026-10-14): đọc headless một phiên write đang chạy đã phá mất công việc cloud chưa commit.

**Chỉ `lock` có hiệu lực này.** Một `default` (điểm khởi đầu cho quyết định mode) hay một `forbid`
(decision `filter`, chỉ thu hẹp danh sách còn lại) là lời khuyên cho `/axon:execute`, không
phải mệnh lệnh cho engine — một `default` mà tự đổi scope của lease sau lưng người dùng sẽ biến gợi
ý thành ép buộc. Cả hai đều không đụng tới `lease acquire`.

**Bỏ `--scope` là một cái bẫy thật.** Sau khi resolve, `lease acquire` **ghi ngược** scope nó chọn
vào `task.workspace.executionScope`. Cấp lại lease mà quên `--scope` do đó có thể lật ngược một
`mode switch` vừa làm xong, im lặng. Truyền tường minh, rồi `worktree validate TASK-NNN --json` để
xác nhận.

Thứ tự ưu tiên đầy đủ mà `lease acquire` dùng để resolve `executionScope` khi không có `--scope`
tường minh: `--scope` truyền tay → scope của lease đang **sống** (re-acquire/re-scope) → scope đã
lưu sẵn trong `task.workspace.executionScope` → rule `execute.mode` đang **lock** (bảng dịch ở trên)
→ `worktree` (mặc định lịch sử, không đổi). Repo chưa đặt rule `execute.mode` nào ở op `lock` thì
hành vi giữ nguyên y hệt trước khi rule này tồn tại.

## Ví dụ: rule decision `execution.autoReadiness` — uỷ quyền trước gate readiness

`review → ship` bị chặn bởi một approval `userReadiness` **thủ công**. Engine cố ý **không** kiểm
`--by`: `approval --gate userReadiness` nhận bất kỳ actor nào, chỉ đòi `step=review` cộng review/verify
evidence tươi. Luật "phải người duyệt" vì thế là **hợp đồng, không phải hàng rào** — ghi bằng actor máy
để né câu hỏi là vi phạm, dù CLI vẫn cho qua.

Ngoại lệ được phép duy nhất là `/axon:orchestrate --until review|ship` ở repo đã bật:

```text
/axon:rule add --id auto-readiness --scope execution.autoReadiness --op lock --value on
```

Bật rule là **một lần** duyệt high-impact, và chính nó cấp standing authorization cho đúng gate đó —
không cấp cho merge, không cấp khi base nhích hay có conflict. Uỷ quyền này **tự hết hạn**: engine
đóng dấu `headSha`/`baseSha`/`executionScope` vào bản ghi approval, nên commit mới hay base di chuyển
đều làm nó vô hiệu. Thêm nữa, verdict phải sạch **Critical** mới được tự đóng; Major/Minor chỉ báo cáo
chứ không chặn — chặn theo mọi mức severity là cách làm một run không người trông không bao giờ kết
thúc trên codebase nào cũng có vài nitpick tồn đọng.

Không bật (mặc định) thì `--until review|ship` dừng lại hỏi đúng **một** câu. Đó cũng là prompt duy
nhất mà hai điểm dừng ấy được phép phát ra.

Scope này minh hoạ tính mở của registry: thêm một knob tốn gần như **không dòng engine** nào — một
hàng trong bảng Scope registry của `axon:interaction-contract` là đủ, vì `policy enforce` nhận scope
tuỳ ý và trả `none` cho scope chưa có rule.

`/axon:rule` là lệnh nhẹ nên không nạp `interaction-contract`; nó đọc cùng registry scope, event và
effect từ `skills/lean-core/references/policy-scopes.md` (TASK-307). Thêm hay đổi một scope thì cập
nhật cả hai nơi. File đó cũng ghi rõ khoá `execution.autoReadiness` sang `on` là thao tác high-impact
cần một lần xác nhận, không phải ghi rule thường.

## Ví dụ: rule decision `ship.skillProposal` — tắt đề xuất skill cục bộ

`ship.skillProposal=off` ở cấp project tắt dòng `skillProposal` trong payload ship và `skill-proposal
check` trả rỗng. Mặc định là bật; rule cấp máy chưa có tác dụng với scope này.

## Ví dụ: rule decision `plan.review` — bắt buộc hay bỏ qua review kế hoạch

Luồng mặc định `discuss → executing` không kiểm rule này ở engine (TASK-466), nhưng lock `required`
đổi `nextCommand` của spec đã duyệt sang `/axon:plan`, và engine từ chối `plan → executing`, kể cả
`--force`. Không đọc được policy thì coi như có lock.

`/axon:plan` dispatch một reviewer độc lập đọc `spec.md`+`plan.md` trước khi ghi `plan=approved`.
Mặc định (không có rule): preset `full` là `required`, `fast-track`/`debug` là `skip`. Muốn tắt hẳn
cho một repo nhỏ, ít rủi ro:

```text
/axon:rule add --id no-plan-review --scope plan.review --op lock --value skip
```

Hoặc bắt buộc kể cả `fast-track` cho một repo cần siết chặt hơn:

```text
/axon:rule add --id always-plan-review --scope plan.review --op lock --value required
```

Cổng thật nằm ở `approval --gate plan`, fail-closed, đọc rule này qua `enforce_decision_layered`
đúng cách `execute.mode`/`execution.autoReadiness` đã làm — không host nào bỏ qua được bằng cách
không đọc phần mô tả trong `/axon:plan`.

Rule này cũng chặn `ship work adopt` (kể cả `--task TASK-NNN`): commit adopt không có plan review,
nên một lock `required` làm adopt từ chối với `work.adopt` trước khi dời ref nào. Với `--task`,
task có sẵn giữ nguyên (không bị huỷ); với lock này, routing-taxonomy § Open tracked task cũng
không gợi ý `/axon:work TASK-NNN`.

## Ví dụ: sáu scope `lang.*` — ngôn ngữ nào cho việc gì

Ngôn ngữ không phải một câu hỏi mà là sáu, nên có sáu scope tách bạch:

| Scope | Quyết định điều gì | Chuỗi phân giải | Mặc định xuất xưởng |
| --- | --- | --- | --- |
| `lang.chat` | Ngôn ngữ nói chuyện với dev | own project → project `lang.default` → own global → global `lang.default` → `profile.language` → builtin | `en` (tới bậc builtin thì consumer bám theo ngôn ngữ dev thay vì ép `en`) |
| `lang.docs` | `spec.md`, `plan.md`, `reason` của rule | own project → project `lang.default` → own global → global `lang.default` → builtin | `en` |
| `lang.comment` | Comment trong code (docstring, `//`, `#`) | own project → project `lang.default` → own global → global `lang.default` → builtin | `en` |
| `lang.content` | String người dùng cuối đọc (label, toast, lỗi) | own project → project `lang.default` → own global → global `lang.default` → builtin | `auto` |
| `lang.git` | Commit bump, title và mô tả MR/PR (trailer `Co-Authored-By`/`Claude-Session` và prefix conventional-commit luôn tiếng Anh; slug nhánh và subject do engine ghi như `{task_id}: {title}` không bị chi phối; muốn giữ git tiếng Anh khi `lang.default=vi` thì khoá riêng `lang.git`) | own project → project `lang.default` → own global → global `lang.default` → builtin | `en` |
| `lang.default` | Bậc nền khi năm scope trên không có rule | own project → own global → builtin | `en` |

Với commit có conventional prefix như `chore(release):`, prefix vẫn giữ tiếng Anh còn phần mô tả
đọc bởi con người sau prefix phải theo `lang.git`; không được dùng một câu tiếng Anh cố định.

Hai điểm dễ hiểu nhầm.

**`profile.language` chỉ chạm tới `lang.chat`.** `~/.axon/profile.json` mô tả **người dev** — "tôi đọc
bằng tiếng gì" — chứ không mô tả repo. Để nó trả lời hộ cả năm scope kia là lấy một setting tầng máy
áp vào repo không liên quan, đúng thứ mà comment ở `GLOBAL_FALLBACK_SCOPES` nói engine từ chối làm.
Hệ quả thực tế: máy khai `language: "vi"` vẫn viết comment tiếng Anh ở repo chưa cấu hình gì, vì
`lang.comment` rơi thẳng xuống builtin `en` (trừ khi có global/project rule cho scope đó).

Rule tầng máy khai trong `~/.axon/rules.json` (CLI: `/axon:rule … --global`). Project `lang.default`
vẫn thắng mọi global child-scope rule.

**`lang.content` mặc định `auto`, không phải `en`.** String hiển thị thuộc về sản phẩm. Một mặc định
`en` sẽ khiến agent viết nhãn tiếng Anh vào sản phẩm có UI tiếng Việt — sửa một trục làm hỏng trục
khác. `auto` nghĩa là không ràng buộc: bám theo string đã có trong file. Đặt được `auto` bằng rule
như mọi giá trị khác.

**`lang.chat` được giao tận tay, không để agent tự tra (TASK-246).** Một dòng nhắc "nhớ phân giải
ngôn ngữ" không đủ — agent vẫn trôi về tiếng Anh. Nên hook `session-start` gọi `policy enforce
--scope lang.chat` và chèn khối `<AXON-CHAT-LANGUAGE>vi</AXON-CHAT-LANGUAGE>` vào phần mở phiên;
mọi preflight trả thêm trường `chatLanguage` (`{value, tier}`, `null` nếu resolver lỗi) cho host
không có SessionStart hoặc phiên đã bị nén mất phần mở. `axon:interaction-contract` đọc theo thứ
tự: khối hook → `chatLanguage` của preflight → tự gọi `policy enforce` chỉ khi không có cả hai.
`tier=builtin` thì hook không chèn gì và consumer bám theo ngôn ngữ dev.

Xem giá trị đang thực sự có hiệu lực:

```text
/axon:rule
```

Chọn **Show language**, hoặc gọi thẳng `policy lang status` — mỗi dòng in kèm `tier=` nên đọc được
ngay giá trị đến từ rule của repo, từ `lang.default` (project hoặc global), từ profile máy hay từ
mặc định xuất xưởng. `/axon:rule list` hiện cột `layer=` cho từng rule đã lưu; quyết định hiệu lực
theo scope vẫn là `policy enforce` / `policy lang status`.

Muốn một repo viết comment tiếng Việt:

```text
/axon:rule add --id lang-comment-vi --scope lang.comment --op lock --value vi
```

`lang.*` chỉ nhận `op` là `lock` hoặc `default`; `forbid` bị từ chối ngay ở validate vì "cấm một danh
sách ngôn ngữ" không phải quyết định mà consumer dùng được.

## 2. Rule generic — chạy effect tại một sự kiện

`{ id, when, effect, params?, match?, reason }` — `reason` **bắt buộc** để rule đọc-là-hiểu.

> **Engine đánh giá `match` trước khi chạy effect.** `match` là subset đệ quy chính xác của event
> context (`event`, `shipLevel`, `changedFiles`, `requestText`, `mergedToDefault`, ...). Rule không
> khớp bị skip trước khi mở project-local subprocess.
>
> Key riêng `match.changedPaths` là mảng glob đường dẫn (`**/` = 0+ thư mục, `**` = mọi thứ,
> `*`/`?` trong một segment). Rule chỉ khớp khi ít nhất một file trong `authoredChangedFiles`
> (file đã đổi trừ commit ship của AXON) khớp một glob — vd `{"changedPaths":["ixt-tool/**"]}`:
> không file nào dưới `ixt-tool/` đổi thì effect không chạy, script không phải tự lọc. Kết hợp AND
> với các key khác; mảng rỗng/không phải chuỗi bị từ chối khi thêm rule.

Mọi command khi tới một sự kiện gọi engine **một lần**:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy check --when <literal-event> --changed <literal-comma-separated-files> --ship-level <literal-level> --json
```

Mục trong `--changed` có `*`/`?` là glob (vd fileScope): engine mở rộng nó thành các file thật đã đổi
trong workspace (working tree + diff nhánh từ default branch) và vẫn giữ nguyên glob để khớp phía `code`.

Engine quét rule có `when` **và `match`** khớp, chạy effect, gộp kết quả
`ok < warn < needs-confirmation < block` (`block` chặn hành động, `warn` báo nhưng vẫn chạy;
`needs-confirmation` không chạy project script). Thêm rule = thêm dữ liệu, không sửa command.

### Sự kiện (`when`)

| Event | Bắn bởi | Khi nào |
| --- | --- | --- |
| `command:menu` | mọi command | sắp hiện menu có scope (rule decision) |
| `ship` | `/axon:ship` | bất kỳ hành động ship |
| `ship.step.before:create-mr` | `/axon:ship` | L3, **ngay trước khi** tạo MR/PR (pre-merge; `block` chặn được ship) |
| `ship.l3` | `/axon:ship` | **chỉ** sau khi MR/PR L3 đã merge vào default branch (advisory) |
| `*` | — | khớp mọi sự kiện |

Đây là **built-in**; danh sách đầy đủ + cách khai event project-local xem mục
[Event registry data-driven](#event-registry-data-driven) cuối trang.

> **Điểm bắn thực tế:** một event chỉ "sống" khi có command gọi `policy check --when <event>` tại
> đúng mốc. Hiện `/axon:ship` bắn **`ship.step.before:create-mr`** (trước **mọi** lần tạo MR/PR,
> không phụ thuộc level/option) và **`ship.l3`** (L3, sau merge). Event **`ship`** đang **chưa có điểm bắn** → rule gắn vào `ship`
> hiện không chạy. Mốc khác (vd trước merge L2, sau merge mọi level) chưa có event — thêm thì cần
> chèn điểm bắn trong skill ship (xem `axon:finishing-a-development-branch`).

### Auto-fire `ship.l3` và report hậu merge

Khi `/axon:ship` ghi nhận **authoritative L3 completion** — MR/PR đã merge vào
`project.defaultBranch` — engine tự gọi `policy check --when ship.l3`. Người dùng không cần nhớ
chạy event này bằng tay. Nếu aggregate trả `status: "ok"`, lệnh `ship` phát một success payload
JSON trên **stdout**:

```json
{
  "task": "TASK-NNN",
  "event": "ship.l3",
  "status": "ok",
  "report": {
    "when": "ship.l3",
    "status": "ok",
    "results": [
      {"ruleId": "...", "effect": "...", "mode": "...", "status": "ok", "message": "..."}
    ]
  }
}
```

`report.results` là kết quả từng rule/effect đã khớp, nên các trường effect-specific như
`appliedChanges` cũng có thể xuất hiện. Không khai rule vẫn là một lần chạy hợp lệ với
`results: []`; rule và effect là cấu hình per-project, không phải mọi project đều có chúng.
Chẳng hạn, nếu project đã cấu hình effect project-local `sync-default-branch`, việc đồng bộ
default branch và các kết quả mà effect trả về có thể được nhìn thấy ngay trong report stdout
của lần auto-fire thành công. Đây là khả năng quan sát theo cấu hình, không phải hành vi mặc định
được đảm bảo cho mọi project.

Mọi aggregate có status khác `ok` (`warn`, `needs-confirmation` hoặc `block`) đều đi theo nhánh
debt: engine ghi `ship.l3` debt kèm kết quả rule/effect nếu có, phát thông tin debt trên stderr, và
**không** phát success payload stdout. Nếu auto-fire gặp lỗi/exception trước khi có aggregate, nó
cũng đi theo nhánh debt nhưng không nên gọi đó là một aggregate status. Task đã completed không làm
cho effect hậu merge thất bại trở thành thành công; debt phải được retry hoặc resolve theo sổ
`ship-l3-debt`.

### Effect — hai tầng

`effect` được resolve theo thứ tự:

1. **Built-in** (ship kèm engine):

   | Effect | `params` | Kết quả |
   | --- | --- | --- |
   | `lock-decision` | (field decision) | decision-time; no-op khi event-time |
   | `require-files-together` | `files[]`, `mode` (`block`\|`warn`) | block/warn nếu đổi một phần nhóm mà thiếu phần còn lại |
   | `docs-in-sync` | `pairs[]` (`code[]` glob → `docs[]` path), `mode`, `debtMaxDays` | block/warn khi code khớp glob đổi mà doc chưa đổi (commit bump do AXON sinh không tính là doc đã đổi); nợ doc đang mở hạ xuống `warn` cho tới khi quá hạn |
   | `stamp-date` | `file`, `pattern` (dùng `<DATE>`) | warn nếu dòng chưa mang ngày **local** hôm nay |

2. **Project-local**: script tại `.planning/effects/<name>.py`.

Effect không resolve được ⇒ bị chặn ngay tại cửa tạo rule, không bao giờ chạy mù.

For a task-bound generic ship check, pass `--task-id TASK-NNN`. The engine validates the task workspace before executing effects, sets payload `repoRoot` and subprocess cwd to that checkout, and still loads trusted executable definitions from the control repository. Missing or invalid worktrees fail closed; an unbound check retains its caller repository routing.

### Project-local effect = code tin cậy

Engine chạy script project-local bằng **subprocess** với payload JSON trên stdin, kết quả JSON
trên stdout. **Đây là code tin cậy** (mức ngang git hook) — **không** sandbox. Engine **fail-closed
về `block`** nếu effect treo (timeout), thoát lỗi, hoặc trả JSON hỏng.

Vì vậy add/edit rule trỏ tới effect project-local là high-impact tại **thời điểm tạo**. `/axon:rule`
phải preview đúng một lần: đường dẫn `.planning/effects/<name>.py`, event, params, match và reason;
lựa chọn confirm trả về cấp **standing authorization** cho chính declaration đó. Những lần event
sau chạy đúng path/event/params đã khai thì không hỏi lại. Nếu path, event, params/match đổi hoặc
effect muốn tác động ngoài scope đã khai, engine/command phải dừng; sửa rule và confirm standing
authorization mới. Built-in decision rule vẫn là mutation local routine từ lời gọi/lựa chọn;
built-in effect theo risk matrix của impact đã khai và không chịu riêng cổng unsandboxed-script này.

Với `bump-version`/`bump-all` có `segment:"ask"`, gộp choice segment và preview standing
authorization vào cùng một lựa chọn; không hỏi segment rồi hỏi confirm effect lần hai.

Header `# axon-touches:` của effect được đọc từ đúng những byte đã được duyệt (cùng lần đọc tính
`effectSha256`), không đọc file lần hai.

**Nội dung effect đổi làm authorization cũ hết khớp.** `standingAuthorization` ghim theo
`effectSha256` của đúng nội dung file tại lúc duyệt. Sửa `.planning/effects/<name>.py` sau đó
(kể cả sửa hợp lệ, vô hại) làm hash lệch, và mọi gate dùng effect đó — kể cả
`spec.before:approve`/`plan.before:approve` qua rule kiểu `check-multi-ai-support` — trả về
`needs-confirmation` kèm `authorizationToken` mới và `message` ghi sẵn lệnh cấp lại, dừng hẳn thay vì âm thầm chạy code chưa được
duyệt lại (ngoại lệ duy nhất: soft-skip theo `axon-applies-paths` ở đoạn dưới — vẫn không chạy
code, chỉ không dừng). Cấp lại bằng đúng `policy rule replace <id> --effect ... --when ... --effect-authorization
<token-từ-lỗi>` (giữ nguyên `--reason`/`--mode`); không có đường tắt "duyệt lại nhanh" nào khác.
`rule replace` không truyền `--mode` thì giữ mode cũ; `timeoutSeconds` cũ chỉ được giữ khi effect
không đổi (TASK-446).

**Soft-skip khi auth lệch nhưng không đụng phạm vi path của effect.** Effect có thể khai thêm
header trong 20 dòng đầu (cùng kỷ luật đọc byte với `# axon-touches:`):

```text
# axon-applies-paths: _src/**, bpfmock/**
```

Header là một phần của thứ người dùng duyệt: lúc `policy rule add|replace`, engine parse header
từ đúng byte tính `effectSha256` và ghi danh sách glob vào `standingAuthorization.appliesPaths`
(preview xác nhận hiện luôn trường này; header sai cú pháp bị từ chối ngay tại đây, không lưu
rule). Effect không có header thì declaration và token giữ nguyên như trước.

Khi standing authorization **lệch** mà authorization **đã duyệt** có `appliesPaths`, và **không**
có path nào trong `authoredChangedFiles` khớp các glob đó, `policy check` / `run_effect` / nhánh
propose trả `status: ok` với `code: skip-stale-auth-out-of-scope` — **không** chạy subprocess
effect. Glob dùng để quyết định luôn là glob **đã duyệt**, không phải header trong nội dung file
đang lệch: effect bị sửa không tự chọn được phạm vi cho mình. Hệ quả: thêm hoặc đổi header trên
một effect đã duyệt thì phải re-auth một lần mới có hiệu lực.

Fail-closed, giữ `needs-confirmation` như cũ khi: chưa có authorization; authorization đã duyệt
không có `appliesPaths` (kể cả khi file hiện tại vừa được thêm header); bản ghi `appliesPaths`
bị sửa tay nên không còn khớp `token`; `authoredChangedFiles` rỗng; hoặc có file in-scope. Header
sai cú pháp trong nội dung đang lệch làm lệnh fail hẳn. Auth **khớp** thì chạy effect bình
thường dù có header.

Cú pháp glob: `**/` là không hoặc nhiều thư mục, `**` là bất kỳ, `*` và `?` nằm trong một segment;
so khớp phân biệt hoa thường, tính từ gốc repo (`_src/**` không khớp `sub/_src/x.c`). Một glob
cũng phủ mọi thứ bên dưới nó khi là thư mục, nên `_src`, `_src/` và `_src/**` tương đương.
`{a,b}`, `[abc]` và phủ định `!` không được hỗ trợ và bị từ chối khi parse — liệt kê từng glob
cách nhau bằng dấu phẩy. Glob cũng không được chứa khoảng trắng, dấu nháy, `;` hay `#`: không
viết comment ở cuối dòng header. Dòng header được nhận diện theo dòng, kể cả khi nằm trong string
literal; kiểm lại `appliesPaths` trong preview trước khi duyệt.

Kết quả skip mang `authorization` + `authorizationToken`, và `message` ghi sẵn lệnh re-auth.
`policy check` dạng text in `message` đó; `ship create-mr` in thêm một dòng JSON
`{"status":"notice","code":"skip-stale-auth-out-of-scope",…}` ra stderr rồi đi tiếp. Host phải
đọc lại nguyên văn cho người dùng — đây là chỗ duy nhất authorization lệch còn được nhắc.

Vẫn nên dùng `match.changedPaths` khi biết trước path event (lọc rule trước auth). Header
`axon-applies-paths` bổ sung cho rule hay để `match: {}` (ví dụ effect chỉ quan tâm `_src` /
bpfmock nhưng ship chỉ đụng `skills/` + `docs/`). Consumer phải tự thêm header hoặc
`match.changedPaths` trên effect/rule của họ — engine marketplace không sửa policy repo khác.

**Artifact của Effect và routing qua Checkpoint manifest.** Khi một effect chạy và tạo ra artifact gắn liền với task (ví dụ báo cáo, tài liệu phát sinh), workflow/coordinator chịu trách nhiệm đưa các artifact này vào checkpoint manifest (`checkpoint TASK-NNN --kind <kind> --artifacts <paths>`) để commit bền vững cùng trạng thái task. Điều này ngăn việc artifact bị bỏ rơi hoặc lẫn lộn vào commit của command khác.

Nếu effect ghi file trực tiếp mà không đi qua checkpoint hoặc verb tương ứng, file đó rơi vào trạng thái residue: `flush_planning_residue` ở mutation kế tiếp sẽ commit riêng dưới `[planning] residue: …`, và `preflight` sẽ cảnh báo qua `planningResidue`. Tuy nhiên, đây chỉ là giải pháp cứu hộ thụ động (legacy fallback); các effect chuẩn phải có artifact được định tuyến rõ ràng qua checkpoint manifest.

Contract:

```jsonc
// stdin
{ "event": "ship.l3", "repoRoot": "<abs>", "shipLevel": "L3",
  "changedFiles": ["..."], "decision": { "segment": "minor" },  // tuỳ effect
  "rule": { "params": { /* ... */ } } }

// stdout
{ "status": "ok" | "warn" | "block", "message": "...", "appliedChanges": ["..."] }
```

Path effect báo trong `appliedChanges`/`appliedPaths` phải là file thường hoặc bị xoá; symlink bị từ
chối, thông báo nêu `ruleId` và cách sửa.

## Ví dụ: effect `bump-version` (mẫu, riêng từng repo)

Mẫu tham khảo: `plugins/axon/examples/effects/bump-version.py`. Cài cho một repo bằng cách
copy vào `.planning/effects/bump-version.py` rồi khai rule:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy rule add --id marketplace-bump-version --when ship.l3 --effect bump-version --reason "Đổi file bất kỳ thì bump version + cập nhật ngày README khi ship L3 merge default" --match '{"mergedToDefault":true}' --params '{"versionFile":"plugins/axon/.claude-plugin/plugin.json","readmeFile":"README.md","readmeDatePattern":"Release date: <DATE>","segment":"ask","keepSuffix":"-beta"}' --by user
```

Effect chạy **hai pha** vì subprocess không tự hiện menu hỏi:

1. **Đề xuất** — khi chưa chốt segment (`segment:"ask"`, payload chưa có `decision.segment`): trả
   `warn` + `proposedSegment`, **không** sửa file. Ship command hiện menu major/minor/patch
   (**major** = đập structure/breaking, **minor** = thêm tính năng, **patch** = sửa nhỏ/rename/fix).
2. **Áp dụng** — khi đã chốt segment: bump phần số của phiên bản (giữ `-beta`) và stamp ngày
   local vào README, trả `ok` + `appliedChanges`.

Chỉ kích hoạt khi ship **L3** và MR/PR đã merge về default branch; L0/L1/L2/keep/discard không chạy.
Repo không khai rule này ⇒ engine bỏ qua sạch.

> Lưu ý placeholder `<DATE>`: built-in `stamp-date` so khớp **chuỗi literal** (`pattern.replace`),
> còn `readmeDatePattern` của `bump-version` neo theo **prefix trước `<DATE>`** rồi thay ngày bằng
> regex. Cùng ký hiệu nhưng cách khớp khác nhau — đừng bê nguyên pattern giữa hai effect mà không
> kiểm lại.

### Engine đề xuất segment theo **task type**, không theo số file

`params.segment` nhận `ask` (hỏi), `auto` (lấy đề xuất của engine), hoặc một giá trị cứng
(`major`/`minor`/`patch`). Khi cần đề xuất, engine tra bảng theo `type` của task:

| `task.type` | segment |
| :-- | :-- |
| `feature` | `minor` |
| `bugfix` · `refactor` · `maintenance` · `research` · `work` | `patch` |
| thiếu / không rõ | rơi về heuristic cũ: `minor` nếu diff > 10 file, còn lại `patch` |

**`major` không bao giờ do engine chọn.** Breaking release là quyết định của người, khai bằng
`segment` cứng hoặc chọn tay ở menu `ask`.

**Vì sao là task type chứ không phải số file — đọc trước khi định "tối ưu" lại chỗ này.** Đây vừa
là chuyện đúng/sai, vừa là chuyện ship có chạy được không.

Đúng/sai thì rõ: một bugfix đụng 12 file vẫn là patch, một feature đụng 3 file vẫn là minor.

Phần thứ hai mới là phần đã cắn thật. Đường ship re-propose **sau khi** effect bump đã chạy:

```text
policy propose  →  ship create-mr (áp bump)  →  commit  →  evidence ship-commit (re-propose, so snapshot)
```

Commit bump chạm 16 file. Đo bằng số file thì `changedFiles` nhảy 3 → 18 qua ranh giới đó, đề xuất
lật từ `patch` sang `minor`, snapshot không còn khớp marker, và ship chết với
`policy/effect scope drifted after mutation`. Tức là **chính commit bump làm phình con số dùng để
quyết định bump** — với `segment:"auto"`, mọi task dưới 11 file đều kẹt, tức gần như mọi bugfix.

Nên đại lượng phải là thứ **lần ship không làm đổi**. Task type cố định suốt run; số file thì không.
Đừng vá tái phát bằng cách nới ngưỡng hay trừ file bump ra khỏi phép đếm — cả hai vẫn là đo một
mục tiêu đang chạy.

## Ví dụ: effect `docs-in-sync` — bắt doc lệch code

Khai một hoặc nhiều cặp `code → docs`. Chạm bất kỳ file nào khớp glob trong `code` thì **mọi** path
trong `docs` của cặp đó phải cùng nằm trong diff; thiếu path nào ⇒ effect trả `block` (mặc định)
hoặc `warn`, và thông báo liệt kê đúng những path còn thiếu.

Thêm rule (params là JSON một dòng):

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy rule add --id docs-engine --when ship.step.before:create-mr --effect docs-in-sync --reason "Doc engine phai di cung code engine" --params {"pairs":[{"code":["plugins/axon/scripts/**"],"docs":["docs/vi/12-rules-engine.md"]}]} --by user
```

`params`:

| Key | Mặc định | Nghĩa |
| --- | --- | --- |
| `pairs[]` | bắt buộc | mỗi phần tử `{ "code": [glob], "docs": [path] }`. Glob: `**/` nhảy nhiều tầng, `*`/`?` chỉ trong một segment. `docs` là **AND** — liệt kê 2 path nghĩa là mọi diff chạm `code` đều phải sửa cả 2, không phải "một trong hai" |
| `mode` | `block` | mức khi thiếu doc và **không** có nợ đang mở |
| `debtMaxDays` | `14` | nợ mở quá ngần này ngày thì escalate lại thành `block`; `0` = tắt escalate |

`docs` là path thường, nên trỏ được cả doc người viết (`docs/…`, `README.md`) lẫn doc do
`/axon:project map` sinh (`.planning/codebase/ARCHITECTURE.md`) — một cơ chế cho cả hai.

**Chỉ `code` được glob, `docs` thì không.** `docs` so khớp path chính xác, nên viết `docs/vi/*.md`
vào đó là không diff nào khớp được: rule chặn vĩnh viễn và thông báo nêu một path không hề tồn tại.
Liệt kê từng path một.

**Commit bump của AXON không trả nợ doc hộ.** Rule bump ở cùng event thường ghi dòng version vào
chính những file nằm trong `docs`. Nếu chỉ nhìn diff `base...head` thì từ lần ship thứ hai trở đi
commit bump đã có sẵn trong nhánh sẽ làm cặp đó trông như đã cập nhật, và cặp mất tác dụng.

Engine không tính như vậy. Câu hỏi "doc đã cập nhật chưa" được trả lời bằng tập
`authoredChangedFiles` — phần diff đến từ những commit **không** nằm trong sổ commit ship của task
(`task.shipGeneratedCommits`), tức là đã loại commit do `bump-all` và các effect ship khác sinh ra.
Doc bị giữ lại vì lý do này được đánh dấu `(bump-only)` trong thông báo.

Phía khớp glob `code` vẫn dùng diff đầy đủ, nên cách tính này chỉ làm rule chặt hơn, không bao giờ
lỏng hơn. Task chưa có commit ship nào thì hai tập bằng nhau và hành vi không đổi. Bạn không phải
tránh đặt doc trùng với `versionFiles` nữa.

**Chọn event cho đúng.** `ship.step.before:create-mr` là nơi engine **tự tính diff thật** giữa base
đã authorize và head của task, nên rule chạy ở đây là fail-closed và không host nào bỏ qua được.
Các mốc `verify.before:run` và `review.before:start` truyền `--changed` là **fileScope của task**
chứ không phải diff, nên chỉ dùng làm cảnh báo sớm.
Glob trong fileScope được mở rộng theo file đổi thật, nên doc đã sửa được tính là đã cập nhật;
workspace sạch thì vẫn chỉ cảnh báo sớm.
`fileScope` gồm cả path `--attach` (lặp được, gộp với dạng CSV); riêng scope inline của
`materialize-inline`/checkpoint là `fileScope` cộng `attachedPaths`, kể cả path đã bị `--file-scope` bỏ khỏi `fileScope` (TASK-400).
`bindingHash` của evidence gồm `fileScope`, nên `--attach` sau khi ghi evidence làm evidence cũ dù
code không đổi; vì vậy `evidence record` của task inline cảnh báo (stderr, không chặn) path bẩn
nằm ngoài scope đó để attach trước khi ghi (TASK-438).

### Sổ workspace máy cục bộ không phải một rule

`~/.axon/registry.json` (module `workspace_registry.py`)
nằm ngoài rule engine hoàn toàn — không có `when`/`effect` nào chạm tới nó, nó không đại diện task
state của repo nào, và không commit. Việc ghi được `try/except OSError` bọc ở `cmd_init` để một sổ
tiện ích không bao giờ có thể chặn cổng thật nào của rule engine (bootstrap `project init` vẫn phải
xong ngay cả khi `~/.axon` không ghi được).

### Xem yêu cầu tài liệu sớm (`documentation`)

`preflight TASK-NNN --include documentation` xem các rule `docs-in-sync` đang bật mà không
chạy effect. `requiredDocs` là các đường tài liệu thuộc cặp khớp fileScope literal; các
cặp được chuẩn hoá và cặp sai có `rules[].error`. Scope rỗng, sai, thư mục hoặc glob có
`unknownScope=true`, `scopeReason` và toàn bộ cặp. Orchestrate/authoring đưa tài liệu vào
plan và verification trước duyệt, đọc lại khi scope/rule đổi. Đây là tư vấn, không tạo
debt hay standing authorization; ship vẫn là cổng cưỡng chế theo diff thật.

### Bỏ qua điểm bắn `after:` không ai đăng ký (`policyEvents`)

`policyEvents` trong payload `preflight` là một tối ưu, **không phải một cổng**: nó liệt kê tên
event mà ít nhất một rule hiện tại thật sự được hỏi tới. Vắng mặt trong danh sách nghĩa là gọi
`policy check --when <event>` ở đó chỉ trả `{"status":"ok","results":[]}` — command được phép bỏ
qua lượt gọi rỗng đó để đỡ một round-trip.

**Chỉ áp dụng cho điểm bắn `after:`.** Năm điểm `after:` (`spec.after:approve`,
`plan.after:approve`, `verify.after:evidence`, `review.after:verdict`, `execute.after:complete`)
đều thuần advisory. `before:` **không bao giờ** nằm trong diện bỏ qua, kể cả khi vắng mặt trong
`policyEvents` — cái giá một lần gọi rỗng luôn rẻ hơn rủi ro đọc sai danh sách rồi bỏ sót một cổng
chặn thật. Hai điểm `before:` mà engine **không** tự tái bắn — `review.before:start` và
`execute.before:dispatch` — vẫn phải gọi thủ công như trước, không liên quan gì tới
`policyEvents`.

Đọc `policyEvents` bằng `preflight` trần hoặc `preflight --json` đều ra cùng một payload: cờ đó được
chấp nhận nhưng không có tác dụng, vì `preflight` luôn in JSON (TASK-324).

Một rule khai `when: "*"` khớp **mọi** event nhưng không lẫn vào danh sách chính: nó báo riêng
qua cờ `policy_events_cover_everything` trong engine, để caller không so `in` rồi hiểu nhầm là an
toàn khi thật ra mọi event đều có rule.

**Task inline phải materialize trước khi xin proposal.** `policy propose` dựng snapshot từ lịch sử
**đã commit** trong effect repo của task. Task chạy inline (`executionScope=default-branch`) chưa
`ship materialize-inline` thì chưa có commit task, nên snapshot là mù: `changedFiles`
rỗng và `finalTaskHeadSha` bằng đúng authorized base. Tệ hơn, `repoRoot`, `changedFiles` và
`authoredChangedFiles` đều nằm trong `context` mà `proposalFingerprint` băm, mà cả ba đều đổi khi
materialize — nên fingerprint xin trước materialize không bao giờ khớp cái `ship create-mr` tính
lại sau đó. Vì vậy `/axon:ship` chạy `materialize-inline` ở bước 2, trước khi xin proposal ở bước
3. Đây là ngoại lệ duy nhất được đi trước authorization: nó local thuần, không push/merge/gọi
provider và không giả định mức hay outcome nào.

Engine vẫn phòng thủ hai lớp: `policy propose` không deref worktree `None` mà lùi về checkout
chính, đúng như `ship create-mr` vẫn làm. Host gọi sai thứ tự thì nhận fingerprint mismatch rõ
ràng, không phải stack trace.

### Khất nợ doc: `docs-debt`

Khi chưa kịp cập nhật doc mà vẫn cần đi tiếp, ghi nợ thay vì bỏ qua im lặng. Lý do là bắt buộc.

Ghi nợ:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . docs-debt add --docs docs/vi/12-rules-engine.md --reason "Doi API chot roi viet mot the" --task TASK-131
```

Xem nợ đang mở:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . docs-debt list
```

Trả nợ sau khi đã cập nhật doc:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . docs-debt resolve DEBT-001
```

Sổ nợ nằm ở `.planning/docs-debt.json` (được commit cùng `.planning`). Trong lúc nợ còn mở:

- `docs-in-sync` hạ `block` xuống `warn` và **nhắc lại mỗi lần** chạm event, kèm id nợ + số ngày;
- `project doctor` báo warning `docs_debt_open`; sổ hỏng thì báo error `docs_debt_invalid` và
  detector chạy như thể không có nợ nào (fail-open để không chết ship);
- session brief đầu phiên in dòng `Doc debt: …`, kể cả khi không có task nào đang active;
- quá `debtMaxDays` thì `docs-in-sync` quay lại `block` — "để sau" không tự biến thành "không bao giờ".

**Effect đọc `.planning` qua con trỏ control-root.** Context truyền cho effect mang `repoRoot` là
workspace nơi task đang chạy — với task worktree-scoped thì đó là **task worktree**, không phải
control root. Mọi lần effect đọc `.planning` từ đường đó (rõ nhất là sổ nợ này) đều đi qua
`control_root()`, mà `control_root()` lại rơi về chính `repoRoot` khi thiếu file con trỏ
`<git-common-dir>/axon-control-root`.

Cú rơi đó im lặng, và hậu quả là một cái bẫy đã cắn thật: sổ nợ ở `<worktree>/.planning/docs-debt.json`
không tồn tại, `load_docs_debt` coi file vắng mặt là **sổ rỗng**, nên `docs-in-sync` không thấy nợ
nào phủ và chặn — trong khi chính thông báo của nó bảo người dùng đi ghi nợ. Nói cách khác, cửa
thoát mà rule quảng cáo là không với tới được với mọi task chạy trên worktree, và `doctor` hồi đó
không bắt.

Nay engine tự vá con trỏ tiến (chi tiết ở [06 · Kiến trúc](06-architecture.md) §"Con trỏ
control-root") và `project doctor` báo `control_root_unregistered` / `control_root_stale`. Khi nghi
một effect đọc sổ ra rỗng vô lý, kiểm tra con trỏ trước:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . doctor
```

### `doctor` nay trả thêm khối `pluginSource`

Kết quả `doctor` có thêm khóa `pluginSource` (`{root, package, url, recordedAt, present}` hoặc
`null`) và hai mã cảnh báo `plugin_source_unknown` / `plugin_source_missing` — nơi đặt mã nguồn
AXON trên máy này, xem [06 · Kiến trúc](06-architecture.md) §"Nhà của mã nguồn AXON". Rule hay
effect nào đọc output doctor phải **chấp nhận khóa mới** thay vì so khớp nguyên dict: khóa này có
mặt ở cả ba nhánh trả về, kể cả hai nhánh thoát sớm (control root không đọc được, thiếu
`state.json`) — cố ý, vì đó đúng là lúc người ta đang chẩn đoán.

Hai mã trên đều là `warning`, mà `healthy` chỉ đếm `severity == "error"`, nên **không cổng nào đổi
hành vi**. Cụ thể là `plugin_source_unknown` sẽ kêu trên mọi máy chưa chạy lại installer sau khi
nâng cấp: đó là nhiễu có chủ ý và tự lành, không phải dấu hiệu workspace hỏng.

## Không phải mọi cổng soát đều là rule engine

`wip push` (TASK-503) là một ví dụ: các điều kiện từ chối của nó (file sạch, file task khác giữ, task ở
worktree, nhánh ngoài `wip/`) là kiểm tra cứng trong engine, không có rule nào bật tắt được và không
bắn event rule nào.

Chặn thứ tự xuyên repo (TASK-187) là một cổng engine, không phải rule trong
`policy.json`: nó chạy tại `transition --to executing` và sống sót `--force`, không có cờ
override. Muốn đi tiếp phải hoàn thành task đích hoặc gỡ link bằng `update --unlink` (rồi gắn lại bằng `update --link-to` nếu cần). Các mã
`reasonCode` là `peer-repo-missing` (cảnh báo, cho qua), `peer-state-corrupt`,
`peer-task-missing` và `link-malformed` (đều chặn), cùng với peer có status chưa `completed`
(chặn). Không có dòng nào trong `policy.json` bật/tắt/đổi cổng này được.

Cổng ship xuyên repo (`affected_repositories`/`enforce_ship_evidence`, TASK-193) cùng họ với
cổng trên: cũng là engine cứng, không phải rule trong `policy.json`, và cũng sống sót
`--force`. Khác biệt duy nhất với chặn thứ tự ở trên là mốc chạy (`review → ship`, không
phải `transition --to executing`) và câu hỏi nó trả lời (evidence review+verify của peer có
tươi hay không, không phải peer đã `completed` hay chưa). Một peer đã kết thúc vòng đời
(`status` terminal) và `result=merged` được coi là tươi theo đúng ship gate của chính nó,
không bị dò lại trên workspace hiện tại của peer. `linked-scope-overlap` chỉ áp cho peer cùng
repo với owner (TASK-426); peer ở repo khác chỉ vào cổng qua `contractDependency=true`, và
`direction` vẫn không mở rộng tập này.

Kiểm provider của ship (TASK-394) cũng là engine cứng: query MR/PR dùng remote trong ship marker,
`git.provider`/`git.host` khai lệch forge của remote thì refusal `ship.gate` kèm lệnh
`config git set`; glab/gh timeout thử lại 20s/40s/60s rồi refusal `provider.timeout`, không đổi state.
Mặc định provider lúc `init` (TASK-392) cũng là engine cứng, không phải rule: repo không có remote và
chưa khai provider/host thì `init` ghi `git.provider=local`, `git.host=local`; lời khai sẵn có không bị đè.

Prune adapter Cursor/Antigravity (TASK-231) cũng nằm ngoài engine: không scope, không `when`, không
dòng `policy.json` nào bật/tắt nó. Installer tự sở hữu file nó sinh ra — tên file đi qua đúng một
công thức `install_common.axon_command_filename` dùng chung cho vòng ghi và cho prune, nên prune
không thể xoá file vừa ghi; chỉ file mang marker AXON và tên không còn trong `COMMANDS` mới bị xoá,
symlink chỉ xoá link chứ không xoá đích, file không nhận ra được thì giữ và báo stderr. Chi tiết:
[06-architecture.md](06-architecture.md) (mục *Seam dùng chung cho thin adapter*) và
[10-platform-support.md](10-platform-support.md) (mục *Quyền sở hữu file sinh ra và prune entry cũ*).

Kiểm vệ sinh bản public (`scripts/publish_public.py`, TASK-597) cũng nằm ngoài rule engine: không
scope, không `when`, không dòng `policy.json` nào bật/tắt nó. Path nội bộ, tên file giống secret, dạng
token và mẫu trong `.planning/public-export-deny` là kiểm cứng trong script; chỉ có cờ `--no-deny-file`
bỏ riêng phần mẫu riêng, các kiểm còn lại luôn chạy. Chi tiết: [06-architecture.md](06-architecture.md)
(mục *Bản public: snapshot một chiều*).

Suy ra `stalled-run` và mã từ chối usage (TASK-399) cũng là logic engine, không có rule nào đổi được:
run record đọc được có `status=stopped` không bị suy ra `stalled-run` dù lease đã hết hạn (`run stop`
không nhả lease); `resume` trên task chưa dừng hoặc đã kết thúc từ chối với `reason=transition.status`,
`--context` sai dạng từ chối với `usage.argument` — cả hai là lỗi usage nên không tạo task improve.

## Xung đột rule nối tiếp

Hai rule có thể đúng khi đứng riêng nhưng sai khi nối nhau (vd rule A dừng app, rule B chỉ khởi
động lại app "đang chạy" — B không còn thấy gì để khởi động). `policy rule add|replace` dò xung đột
bằng helper thuần `policy_conflicts` (`axon_state/policy_conflicts.py`).

**Khai `touches`.** Rule generic có thể mang trường tuỳ chọn `touches: [{resource, action}]`
(`--touches "apps:prod stop, apps:dev start"`). `resource` dạng `namespace:name`. Rule decision
không được mang `touches`. Effect project-local có thể khai header trong 20 dòng đầu:

```text
# axon-touches: apps:prod stop
```

Touches hiệu lực của rule = `touches` của rule ∪ header của effect. Khai hỏng (action lạ, thiếu
`:`, mục rỗng, hai dòng header) fail-closed exit 2 ngay trên đường đọc. `touches` riêng của rule
chỉ là metadata: đổi nó không bắt duyệt lại standing authorization của effect.

**Hai bảng, thêm loại = thêm một dòng.** `TOUCH_ACTIONS`: `stop`, `start`, `start-if-running`,
`create`, `delete`, `enable`, `disable`, `write`, `restore`. `CONFLICTING_ACTIONS` (cặp không thứ tự):

| Cặp | Nhãn |
|---|---|
| `stop` / `start` | opposite actions |
| `stop` / `start-if-running` | state loss: relaunch sees nothing running |
| `create` / `delete` | opposite actions |
| `enable` / `disable` | opposite actions |
| `write` / `restore` | opposite actions |

Xung đột `decision` (cùng scope): `lock X` vs `lock Y`, `lock X` vs `forbid ∋ X`, `default X` vs
`forbid ∋ X`.

**`needs-decision` exit 4.** Xung đột chưa chấp nhận → in JSON `status:"needs-decision"` kèm
`conflicts[]`, exit 4, **không lưu gì**. `/axon:rule` đưa ba lựa chọn: Merge, Adjust, Accept.
Accept = chạy lại với `--accept-conflict <id> --reason "<text>"`; engine chỉ nhận khi có reason,
id tồn tại và thật sự xung đột, rồi lưu `acceptedConflicts: [{with, reason, at}]` trên rule. Replace
giữ `acceptedConflicts` cũ khi rule kia còn tồn tại.

**Chỉ trong một lớp.** Global add so với tập global (load strict); project add/replace so với tập
project. Khác lớp thì rule project thắng theo precedence, không bao giờ bị báo xung đột.

**`doctor`** báo `policy_conflict` (warning) cho xung đột chưa chấp nhận trong từng lớp,
`policy_touches_invalid` (error, kèm tên effect) khi header effect hỏng, và `global_rules_invalid`
(error, vì mọi lệnh `--global` fail-closed trên store đó) khi store global hỏng — kiểm cả khi policy
project hỏng.

Header effect hỏng chặn mọi `policy rule add|replace` sau đó (lỗi nêu tên effect) cho tới khi sửa
header.

## Kiểm tra rule

Validate cấu trúc, effect và file tham chiếu:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy rule check
```

Liệt kê decision và generic rules:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy rule list
```

## Event registry data-driven

`when` của generic rule hợp lệ = **built-in** ∪ **project-declared**. Built-in gồm `command:menu`,
`ship`, `ship.step.before:create-mr`, `ship.l3`, `*`. Event project-local khai trong
`.planning/project/policy.json` → `events[]`, quản bằng CLI:

Thêm event:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy event add --name <literal-event> --description <literal-description>
```

Liệt kê event:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy event list --json
```

Xoá event sau khi không còn rule tham chiếu:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy event remove <literal-event>
```

Validate fail-closed: tên event chưa khai → bị từ chối. Thêm event/rule về sau là thuần config,
**không** phải update plugin — miễn là command đã có điểm bắn (`policy check --when <event>`) tại
mốc đó.

### Event `ship.step.before:create-mr` + effect `bump-all`

`ship.step.before:create-mr` bắn ở `/ship` **ngay trước khi tạo bất kỳ MR/PR nào**, không phụ thuộc
ship level/option (Option 1 L3, MR/PR để mở, hay Option 2 Push-and-Create-PR — cả `glab` lẫn `gh`).
Khác `ship.l3` (sau merge, advisory): event này **pre-merge** nên `block` chặn được ship.

Effect project-local `bump-all` (`.planning/effects/bump-all.py`) bump version + stamp release date
ở **nhiều file một lúc** theo từng marker `{file, pattern}` (placeholder `<VER>`/`<DATE>`), giữ
suffix `-beta` và regenerate `+codex.<timestamp>` của codex plugin. Hai pha PROPOSE/APPLY giống
`bump-version`. Ví dụ rule `bump-before-mr`:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . policy rule add --id bump-before-mr --when ship.step.before:create-mr --effect bump-all --by user --reason "Trước khi tạo MR phải bump version + release date ở tất cả file" --params '{"segment":"ask","keepSuffix":"-beta","versionFiles":[...],"dateStamps":[...]}'
```

`versionFiles[]` neo từng marker (2 `plugin.json`, `marketplace.json`, `README`, các header
`docs/vi/*.md`), `dateStamps[]` cho `README` + `docs/vi/README`. Vì neo theo pattern nên các câu
văn xuôi nhắc version không bị đụng.

**`warn` thuần (không kèm `proposedSegment`) tại event này bị rơi mất, không tới tay coordinator.**
`cmd_ship_create_mr` chỉ đọc `report["results"]` để dựng payload `needs-decision` khi có ít nhất
một kết quả mang `proposedSegment` (nhánh bump 2 pha); payload thành công cuối cùng — cả nhánh
`--json` lẫn nhánh in `task_id` thường — không bao giờ đưa `report["results"]` ra ngoài. Một rule
`when: ship.step.before:create-mr` chỉ để cảnh báo thuần (không đề xuất bump) coi như không tồn
tại: effect chạy, tính ra `warn`, rồi mất — không log, không lỗi. TASK-179 (cảnh báo task liên kết
xuyên repo còn mở/scope lệch tại thời điểm ship — trường `scopeSnapshotHash` trên back-ref, suy ra
`peerOpen`/`scopeStale` lúc đọc; chi tiết ở "Back-ref xuyên repo" trong `06-architecture.md`) từng
cân nhắc gắn vào đúng event này rồi bỏ, sau khi đọc thấy chỗ rơi mất này; chọn gắn vào bước
đọc-chỉ-đọc của skill `finishing-a-development-branch` thay vì effect, vì skill đó thực sự in
preview ra cho người dùng đọc. Muốn cảnh báo thuần thật sự tới tay coordinator qua rule engine thì
phải tự đọc `report["results"]` ở lớp gọi `check_policy_rules` trực tiếp (như `policy check` CLI
làm), không đi qua `ship create-mr`.

## Verb `research` — cưỡng chế "luôn tra sổ trước" bằng cơ chế

Không phải rule, cũng không phải command mới: một nhóm verb của state CLI. Nó có mặt ở đây vì
nó là **lớp cưỡng chế cùng họ** với ba lớp bên dưới — một luật được giữ bằng thứ phải tồn tại,
chứ không bằng một câu trong SKILL.md (bài học `task-145`: luật viết trong skill không tự tới
tay agent).

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . research log --query "<hỏi gì>" --topic <slug> --tool search --tier CITED --url <url> --finding "<đáp án, ngắn>" --valid-until YYYY-MM-DD
```

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . research recall --topic <slug> --json
```

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . research list --topic <slug> --limit 20 --json
```

- `--tool`: `search` · `fetch` · `browser` · `recall` · `ask`
- `--tier`: `VERIFIED` · `CITED` · `INFERRED` · `UNKNOWN`
- `--url` lặp được nhiều lần — đúng cách ghi một claim đã đối chiếu **hai nguồn**
- `research log` in ra mã **`RSCH-YYYYMMDD-NNNN`**

**Luật:** không có mã `RSCH-…` thì không được ghi kết quả web vào bất kỳ file nào. Mã là bằng
chứng lượt tra đã thật sự xảy ra và đã được ghi sổ.

`recall` trả `hit` / `fresh` theo đúng ngữ nghĩa `today < validUntil` mà `/axon:plan` dùng, nên
một topic không thể "còn hạn" ở chỗ này và "hết hạn" ở chỗ kia. Chi tiết hai chỗ ghi và tính
riêng tư: [06-architecture.md](06-architecture.md).

Hook `pre-tool-use` auto-approve `research list` và `research recall` (đọc thuần) nhưng
**không** auto-approve `research log` — nó ghi, và một trong hai đích của nó nằm ngoài repo.
Cùng lối chia đọc/ghi với `docs-debt list` vs `docs-debt add`.

Ngoại lệ có chủ ý: **cổng R3 (xin nối trình duyệt) cố ý không lockable**. Không có scope rule
nào cho nó, và đó là quyết định — ai lock được "đừng bao giờ hỏi cài extension" thì cổng chết,
mà chết im lặng. Đừng "dọn" nó vào registry scope ở vòng tối ưu sau.

## Lớp cưỡng chế thứ hai: hook `pre-tool-use`

Rule engine gác **sự kiện của task** (ship, verify, approve). Còn một lớp nữa gác **từng lệnh
shell**: hook `pre-tool-use`. Hai lớp khác nhau ở nhịp và ở thứ chúng bảo vệ, nhưng cùng một triết
lý — **từ chối kèm cách sửa**, chứ không đẩy một câu hỏi sang người dùng.

Cursor Agent dùng cùng classifier qua `hooks/cursor-before-shell` (`beforeShellExecution` → wrap
`pre-tool-use`; allow/deny/ask map sang Cursor `permission`). Install Cursor merge user-global
`~/.cursor/hooks.json`. Chi tiết: [10-platform-support.md](10-platform-support.md) mục Cursor.

Verb `end` (chốt phiên) được hook auto-approve như mọi verb chỉ đụng lease/claim của chính
context gọi nó: engine tự bỏ qua task bị context khác giữ (hoặc lease đọc lỗi) thay vì chạm vào,
nên hook không cần khai riêng một luật deny cho `end`.

Verb `explore` chỉ được auto-approve ở đúng một hình dạng: `explore commit-note <đường dẫn tương
đối>`. Action khác, thêm đối số hay cờ, đường dẫn tuyệt đối hoặc có `..` đều rơi về hỏi — để một
action mới thêm vào CLI sau này không tự động được allow. `--findings` (số finding của
`plan-review record`) là một option đầy đủ trong danh sách option nhạy cảm, không còn bị coi là
viết tắt của `--findings-file`; viết tắt thật (`--findings-f`) và lặp option vẫn bị hỏi.

Hook có ba luật về *hình dạng* lệnh. Chúng tồn tại vì host phân tích chuỗi lệnh **trước** khi so
allow-rule, nên các hình dạng này tốn một lần hỏi mà **không allow-rule nào cứu được**:

| Hình dạng | Vì sao tốn prompt | Cách sửa hook đưa ra |
| :-- | :-- | :-- |
| Heredoc chứa `{` kèm dấu nháy | Host đọc là ý đồ ẩn và hỏi bất kể rule đã lưu — prompt này còn không có nút "đừng hỏi lại" | Ghi script ra file rồi chạy `python3 <path>`; commit message nhiều dòng thì `git commit -F <path>`. Agent chỉ-đọc thì tách thành nhiều lệnh trần không có `{}` |
| `cd X && lenh` / `cd X; lenh` | Host tách chuỗi rồi so từng nửa, nên rule lưu cho lệnh thật không bao giờ khớp | Chạy lệnh thật một mình với đường dẫn tuyệt đối, hoặc dùng cờ chỉ thư mục của chính lệnh (`git -C`, `make -C`) |
| `bash -c "..."` (mọi cách viết cờ, kể cả `-lc`, `-ec`) | Nhét cả đoạn lệnh vào một đối số: không rule nào khớp, mà còn khó đọc hơn chuỗi gốc | Chạy thẳng từng lệnh, mỗi lệnh một tool call; chạy file script thì `bash <path>` (không `-c`) |

Một luật thứ tư chỉ bắn khi **chứng minh được là an toàn**: gọi interpreter bằng đường dẫn tuyệt
đối (`/opt/homebrew/bin/python3.13 x.py`) làm mất mọi rule đã lưu cho tên trần. Hook chỉ từ chối khi
tên trần trỏ **đúng cùng một file** *và* tên đó đã mang số hiệu phiên bản đầy đủ. Lý do: hook resolve
`PATH` trong môi trường của nó, khác shell của tool — với tên trần `python3` thì ép về tên trần có
thể lặng lẽ đổi 3.9 thành 3.13. Đổi interpreter mà nói là dọn hygiene thì tệ hơn thứ nó sửa.

Luật đầy đủ nằm ở `skills/task-state/SKILL.md` §"Command hygiene"; bản rút gọn
(`skills/task-state/command-hygiene-digest.md`) được **chép nguyên văn** vào mọi định nghĩa
subagent và bơm lên đầu context ở session-start — xem [06-architecture.md](06-architecture.md).
Cursor không có session-start hook để bơm theo lượt, nên bản rút gọn đó được chép nguyên văn một
lần nữa, ở install time, vào `platforms/cursor/rule.mdc` (rule always-on) và vào
`GLOBAL_BOOTSTRAP` của `scripts/install_cursor.py` cho lối cài `--global` — cùng cơ chế thay thế
`{{...}}` với `{{COMMON_BUNDLE}}`, fail-closed nếu thiếu file nguồn.

## Lớp cưỡng chế thứ ba: guard trong chính test runner

Hai lớp trên gác **sự kiện task** và **hình dạng lệnh**. Còn một loại lỗi không lớp nào bắt được:
cây nguồn đổi *trong lúc* suite chạy. Rule engine không thấy vì không có sự kiện nào bắn ra; hook
không thấy vì lệnh hoàn toàn đúng hình dạng. Suite vẫn in `OK`, và kết quả thì vô nghĩa.

Nên lớp thứ ba nằm trong chính `plugins/axon/scripts/run_tests.py`: dấu vân tay cây lúc launch và
lúc exit, lệch thì `VERIFICATION VOID` + exit khác 0. Cùng triết lý với hai lớp kia — **từ chối kèm
cách sửa** (chạy lại trên cây đã đứng yên), không đẩy câu hỏi sang người dùng. Cờ `--require-clean`
là dạng chủ động: từ chối *trước khi* chạy khi vùng đọc đang bẩn, dùng cho lượt mà output sẽ thành
evidence của `verify`/`review`/`ship`. `affected --changed` cảnh báo khi có path không nằm trong cây đang
chạy, để lượt chạy nhầm checkout không in `OK` một cách im lặng.
Dòng `progress:` trên stderr khi chạy `--jobs N` chỉ là tín hiệu sống; guard cây và verdict trên
stdout không đổi.

Đây là lý do một rule cần bằng chứng tươi (ví dụ `execution.autoReadiness` ở trên, vốn tự hết hạn
khi `headSha` đổi) không phải tự đi kiểm tính toàn vẹn của lượt chạy sinh ra bằng chứng đó — runner
đã bảo đảm sẵn. Chi tiết vận hành: [03-workflows.md](03-workflows.md#7-verify), kiến trúc:
[06-architecture.md](06-architecture.md).

**Một lỗ của lớp này, và nó nằm ở người viết test chứ không ở runner.** Guard chỉ canh cây đứng
yên; nó không biết một file test **chưa được xếp tier**. File như vậy rơi vào
`UNCATEGORIZED_FILES`: `all` có nhặt, nhưng `fast` và `slow` thì không — mà đó mới là hai lệnh
thường dùng làm bằng chứng lúc ship. Kết quả là một vùng mã có test hẳn hoi nhưng lượt verify xanh
chưa hề chạy tới. Thêm file test mới thì đăng ký **cả tier lẫn `IMPACT_MAP`** ngay, đừng để đó.
Ví dụ: `test_contract_brainstorming_scripts.py` nằm trong `FAST_FILES` và có entry `IMPACT_MAP` cho
`skills/brainstorming/SKILL.md`, `visual-companion.md` cùng chính nó.

## Lớp cưỡng chế thứ tư: dấu chiếm phiên trong preflight

Ba lớp trên gác sự kiện task, hình dạng lệnh, và tính toàn vẹn của một lượt test. Còn một loại va
chạm không lớp nào trong ba lớp đó bắt được: **hai phiên agent cùng mở một checkout cùng đi vào một
task**. Không có sự kiện `policy` nào bắn ra (đây không phải một mốc vòng đời), không có hình dạng
lệnh nào sai (mỗi lệnh riêng lẻ đều hợp lệ), và không có cây nguồn nào đổi giữa chừng một lượt chạy
— nên cả rule engine, hook `pre-tool-use`, lẫn guard trong test runner đều im lặng đi qua.

Cơ chế bắt nó — dấu chiếm mềm (`claim`) đóng ở `preflight`, cộng execution lease đã ràng danh tính
qua `--holder`/`--context` — **không phải một rule**: nó không có `scope`, không xuất hiện trong
`policy rule list`, và không tắt được bằng cách sửa `policy.json`. Nó cùng họ với hai lớp cưỡng chế
trước (hook `pre-tool-use`, guard trong test runner): mã cứng trong engine, canh đúng một loại lỗi
cụ thể. Nhưng hai nửa của nó KHÔNG hành xử giống nhau, đừng gộp chung làm một:

- **Lease** mới thật sự cưỡng chế: `acquire` từ chối thẳng nếu task đã có lease sống của holder
  khác — lệnh chết, không có gì được ghi.
- **Claim** không từ chối gì cả. Nó là **advisory**: `preflight` của phiên thứ hai vẫn thành công
  bình thường, không có bước nào bị chặn, không cấp/không tước quyền thực thi nào — nó chỉ làm va
  chạm **hiện ra** bằng cách đổi `heldBy` và `nextCommand` (đổi thành `/axon:tasks`) trong kết quả
  đọc, kèm cách sửa (`unclaim`/`--force` cho claim, `release --force` cho lease) thay vì đẩy một câu
  hỏi mơ hồ sang người dùng. Dấu chiếm không bao giờ là bức tường.

Chi tiết cơ chế và giới hạn (chỉ trong cùng máy/control root, không commit):
[06-architecture.md](06-architecture.md) mục 5 § *Dấu chiếm mềm (claim)*; luật cho agent:
`skills/task-state/SKILL.md` § *Hai phiên trên cùng một task*.

## Chỗ đặt luật thi hành rule

Luật dùng `policy enforce` / `policy check --when` (bảng Scope registry, event-time rules) nằm ở
`plugins/axon/skills/interaction-contract/references/policy-enforcement.md` từ TASK-247; file lõi
`interaction-contract/SKILL.md` chỉ còn con trỏ tới đó.
