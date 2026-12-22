# task-state — concurrent sessions
Loaded on demand from skills/task-state/SKILL.md.

### Hai phiên trên cùng một task

`--context` không chỉ định tuyến focus; nó còn là **danh tính** của phiên trước
engine. Hai cơ chế dùng nó:

- **Dấu chiếm mềm (claim).** Mỗi `preflight` kèm `--context` **mà thật sự nhắm vào
  một task** — người gọi nêu tên task, hoặc task đó là focus của chính phiên này —
  đóng một dấu `.planning/runtime/claims/TASK-NNN.json` (TTL lấy từ
  `policy.lease.defaultTtlSeconds`, mặc định 1800s, tự làm mới ở lần `preflight`
  sau). Một `preflight` trần rơi về con trỏ global thì **không**
  đóng dấu: ngó qua không phải là tuyên bố chủ quyền. Dấu này không ghi
  `state.json`, không đặt `executionScope`, và không cấp quyền thực thi nào — nó
  chỉ trả lời "đang có phiên nào trong task này không". Khi có, `nextCommand` đổi
  thành `/axon:tasks`, vì mời phiên thứ hai đi tiếp mới là lỗi, không phải im
  lặng. Nhưng **không phải mọi bề mặt đọc** đều trả `heldBy` giống nhau:
  - `preflight`, `report`, `show`, `session-brief` trả thêm trường `heldBy`
    (`holder`, `host`, `since`, `kind`, `step`) ngay trong bản ghi task.
  - `list --json` **không** có `heldBy` trong từng bản ghi task; nó dùng một
    khoá riêng ở cấp cao nhất của payload, `held[taskId]`.
  - `continue` tính `heldBy` nội bộ để suy `nextCommand` nhưng **không** in nó
    ra — output chỉ có `{"taskId", "nextCommand"}`; đọc `nextCommand` là đủ.
  - `history` cố ý **không** kiểm hold (bề mặt hồi cố, `holder=None`): nó
    không nói task "đang bị giữ", vì đang nhìn về quá khứ, không phải hiện tại.
- **Execution lease.** `--holder` **phải** bằng id `<AXON-SESSION-CONTEXT>` và phải
  đi kèm `--context` cùng giá trị; engine từ chối nếu lệch. Một lease đã ghi
  `identity=session` chỉ chính phiên đó `acquire`/`heartbeat` lại được; cùng chuỗi
  holder từ máy khác cũng bị từ chối. `release` cố ý không chịu luật này — chặn
  một lần nhả khoá là cách bỏ lại một cái khoá không ai gỡ được.

**Dấu chiếm không bao giờ là bức tường.** Id phiên được sinh từ session id của
host, nên một phiên đóng rồi mở lại nhận id MỚI và sẽ thấy dấu cũ của chính mình
là "phiên khác". Vì vậy luôn có đường ra, và phải đưa nó cho người dùng chứ đừng
giấu:

- `lease TASK-NNN unclaim --holder <session> --context <session>` — chính chủ nhả.
- `lease TASK-NNN unclaim --holder <session> --context <session> --force` — tiếp
  quản một dấu chiếm (`heldBy.kind == "claim"`) có chủ ý. **Không** đụng gì tới
  lease: gọi lệnh này khi `heldBy.kind == "lease"` sẽ thoát mã 0 mà không giải
  quyết gì — `heldBy` vẫn y nguyên.
- `lease TASK-NNN release --holder <session> --force` — đường ra khi
  `heldBy.kind == "lease"`. Đây là hành động NẶNG HƠN NHIỀU so với `unclaim`:
  một lease sống nghĩa là một phiên khác có thể đang thực sự chạy code, nên
  cướp nó có thể làm hỏng một tiến trình đang chạy dở. Chỉ dùng khi người dùng
  chủ động khẳng định (biết chắc phiên kia đã treo/chết), không phải một lựa
  chọn nhẹ nhàng ngang hàng "chờ".
- `doctor --fix` dọn mọi dấu đã hết hạn.

**Giới hạn phải nói ra, không được hứa hơn:** cả claim lẫn lease sống trong
`.planning/runtime/`, vốn không được commit. Chúng chỉ có tác dụng giữa các phiên
trên **cùng một máy và cùng một control root**. Riêng `planning.sync=remote` có
thêm một tầng lease dùng chung cho cả team, xem mục cuối. Host không phát
`<AXON-SESSION-CONTEXT>` thì không có `--context`, không có dấu chiếm, và không có
gì bị chặn — nói thẳng rằng máy này không phân biệt được phiên, đừng nói là đã
kiểm tra và thấy ổn.

`--ttl` của lease mặc định lấy từ `policy.lease.defaultTtlSeconds` (mặc định
1800s). Repo có lệnh engine chạy hàng chục phút thì đừng hạ nó xuống: một TTL ngắn
hơn lệnh kế tiếp chỉ sinh cảnh báo "lease treo" giả.

Hai giới hạn nữa của claim, cũng phải nói ra chứ không hứa hơn:

- **Race hẹp khi cùng claim một task đang rảnh.** Đây không phải khoá cứng: nếu
  hai phiên cùng gọi claim CÙNG LÚC trên một task đang rảnh (cả hai đọc thấy
  "không ai giữ"), cả hai đều ghi và **ai ghi sau thắng** — chủ ý theo thiết kế
  (dấu không bao giờ là bức tường), không phải lỗi cần vá.
- **TTL reclaim là một đường tiếp quản ngầm, không chỉ là làm mới.** Một claim
  hết hạn TTL được coi là RẢNH và bị **ghi đè bởi holder khác mà không cần
  `--force`** — không có bước hỏi hay cảnh báo nào ở giữa, ai đến sau khi hết
  hạn tự động thắng.

### Lease dùng chung cho team (`planning.sync=remote`)

Khi `.planning` đồng bộ qua remote, `lease acquire` ghi thêm một bản ghi **được
commit** `.planning/leases/TASK-NNN.json` (`holder`, `host`, `session`,
`acquiredAt`, `heartbeatAt`, `ttlSeconds`). Bản ghi này đi theo commit+push sẵn có
của planning, nên **ai push thành công trước thì giữ lease**. Lease local trong
`runtime/` vẫn còn, làm khoá nội máy.

- **Chờ thay vì dừng.** Máy khác đang giữ một lease còn hạn thì `acquire` in một
  dòng "đang chờ…" rồi tự thử lại, giãn cách 5s → 10s → 20s → … tối đa 60s, có
  jitter. Mỗi lần thử lại đều fetch+rebase, nên thấy ngay khi bên kia nhả. Thời
  gian chờ tối đa là `policy.lease.waitSeconds` (mặc định 600s). Truyền
  `--no-wait` để thất bại ngay.
- **Hết giờ chờ** thì stderr in `{"error": "lease_busy", "status": "busy", …,
  "choices": ["wait", "other-task", "takeover"]}` và thoát mã 2. Host đưa người
  dùng chọn: chờ tiếp, chọn task khác, hoặc tiếp quản bằng `--force`. Tiếp quản
  là hành động NẶNG vì lease còn sống, đừng đặt nó làm mặc định.
- **Lease hết hạn** (`now - heartbeatAt > ttlSeconds`) thì người khác lấy được
  mà không cần `--force`. Bản ghi mới giữ lại người cũ trong `takenOverFrom`.
- **Push bị từ chối vì non-fast-forward:** engine bỏ đúng một commit chưa push
  của mình, về lại `origin/main`, chạy lại thao tác trên state mới, tối đa 5 lần.
  Lỗi xác thực hoặc lỗi mạng không thử lại, vẫn đi đường `pending_push` như cũ.
  Hiện chỉ các verb `lease` và `task new` dùng vòng thử lại này.
- **Lệnh chỉ đọc** (`list`, `status`, `report`, `preflight`) fetch tối đa 30s một
  lần và chỉ fast-forward khi cây `.planning` sạch, không push treo; không bao giờ
  rebase/commit/push. Mất mạng thì dùng state local và in một dòng ghi chú stderr.
- `heartbeat` chỉ commit bản ghi team khi nó đã cũ hơn một phần ba TTL, để lịch sử
  `.planning` không bị ngập commit. `release` luôn xoá bản ghi team, nên ở chế độ
  remote nó cũng fetch+rebase+push. Việc đồng bộ này là best-effort: máy offline
  thì `release` vẫn nhả lease local, thoát mã 0 và in cảnh báo, còn bản ghi team tự
  hết hạn theo TTL. Nếu commit đã tạo mà push lỗi (ví dụ lỗi xác thực) thì
  `pending_push` sẽ chặn mọi lệnh ghi sau; gỡ bằng `sync --retry-push`.

