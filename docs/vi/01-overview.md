# 01 · Tổng quan

> **Phiên bản:** `1.185.14-beta`

Tài liệu này nên đọc đầu tiên. Nó giải thích **vì sao** AXON Kit tồn tại và sản phẩm
giúp gì — trước khi bạn đi vào lệnh cụ thể.

---

## 1. Vấn đề: AI nhanh nhưng công việc vẫn khó kiểm soát

AI có thể viết code rất nhanh, nhưng tốc độ không tự tạo ra một quy trình giao hàng đáng tin cậy.
Khi công việc nằm rải rác trong cửa sổ chat, nhiều agent và trí nhớ từng người, team thường gặp:

- **Thiếu continuity:** đổi phiên, đổi AI hoặc bàn giao người khác là mất ngữ cảnh và quyết định.
- **Thiếu control:** agent có thể bỏ bước, lệch phạm vi hoặc ship khi evidence chưa đủ.
- **Thiếu ownership:** không rõ ai chịu trách nhiệm và ai vừa thực hiện thay đổi.
- **Thiếu visibility:** quản lý khó biết task đang ở đâu, vướng gì và đã review/verify chưa.

Các vấn đề này tăng theo số task, số người và số AI agent. Thêm AI mà thiếu control plane có thể
làm tăng throughput, nhưng cũng tăng chồng chéo và rủi ro.

## 2. Vai trò của AXON

**AXON — Agent eXecution & Orchestration Node** biến AI coding từ một công cụ hội thoại thành
một **hệ thống thực thi có trạng thái, kiểm soát và khả năng kiểm toán**.

| Trụ cột | AXON thực hiện |
| :-- | :-- |
| **Control** | Giữ scope, approval, worktree isolation và các cổng review/verify/ship |
| **Continuity** | Lưu state, quyết định, progress và evidence để tiếp tục qua phiên, người hoặc AI |
| **Visibility** | Gắn owner, actor, Jira/custom ID, blocker và audit trail vào từng task |

Luồng thống nhất: `Yêu cầu → AXON điều phối → Plan → Execute → Review/Verify → Ship → Audit`.

## 3. Năng lực chính

| Năng lực | Cam kết |
| :-- | :-- |
| Quy trình có trạng thái | Mỗi task biết đang ở bước nào; phục hồi sau nén ngữ cảnh / đổi phiên |
| Nhiều task | Nhiều task tồn tại đồng thời trong một dự án; liệt kê / chọn / tạm dừng / tiếp tục |
| Phê duyệt theo cổng | Cấu hình dừng-để-duyệt theo từng task (`manual` / `checkpoints` / `autonomous`) |
| Thực thi song song có cô lập | Nhiều task độc lập chạy song song, mỗi task một nhánh + worktree riêng |
| Sẵn sàng cho nhóm | Phân công người/agent; lease local hoặc shared-filesystem để tránh giẫm chân |
| Tiết kiệm token | Chỉ nạp state index + hồ sơ task đang chọn + tài liệu cần cho bước hiện tại |
| Tương tác nhất quán | Mọi command theo interaction contract: invocation/lựa chọn ủy quyền việc routine; chỉ scope mở rộng, external/destructive/ship mới confirm chính xác; ưu tiên UI callable của runtime, fallback menu số `n`/`b`/`q`, next-action menu, `--json` thuần |
| Audit | Quyết định, tiến độ, review, kết quả ghi vào `events.jsonl` (máy) + journal người-đọc (task + project) để audit/resume |
| Phân bổ model | Chọn hạng model theo độ phức tạp của từng bước |

## 3b. AXON mang lại gì cho cá nhân, team và quản lý

| Đối tượng | Giá trị chính |
| :-- | :-- |
| Cá nhân | Làm nhanh với `.planning` **local**; tuỳ chọn đồng bộ **remote** để backup; tiếp tục việc dở sau nén ngữ cảnh / đổi phiên / đổi AI agent mà không mất ngữ cảnh |
| Team | Chia sẻ planning qua **một Git remote chung** (`origin/main`): fetch+rebase trước mỗi mutation, commit rồi push, không force-push; conflict do người dùng tự xử lý, engine không tự đoán |
| Quản lý | Thấy rõ `owner`, `lastActor`, trạng thái, progress, blocker và Jira/custom ID; dữ liệu planning chung tạo nền tảng cho báo cáo workload/đóng góp nâng cao trong tương lai |

> **Local hay remote là cùng một cơ chế** — chỉ khác "có remote hay không". Remote dùng được cho cả
> backup cá nhân lẫn chia sẻ team; AXON không phân biệt hai use case. URL remote nằm ở
> `.planning/.git/config` (không lưu trong `config.json`); branch chia sẻ luôn là `main`.

## 4. So sánh với các framework khác

AXON không phải một bộ prompt rời. AXON là **control plane cho AI coding**: nhận yêu cầu, giữ
state, điều phối skill/agent, cô lập worktree, ghi audit và đưa việc tới ship. Điểm nổi bật của
AXON nằm ở phần workflow dài hơi thường dễ bị rơi khỏi chat: **task state, approval, progress,
evidence, rules và recovery**.

> **Định vị một câu:** AXON = nền kỹ năng thực chiến của **Superpowers** + workflow
> spec/plan/execute/review/ship được **đóng gói thành state engine có kiểm soát**. Superpowers cho
> agent "biết cách làm việc tốt"; AXON biến các cách làm đó thành **lệnh, task state, gate, audit,
> multi-task và multi-platform runtime**.

### 4.1. Quan hệ với Superpowers

AXON custom trực tiếp từ Superpowers, không giấu nguồn gốc này. **Phần lớn lõi kỹ năng thực thi**
của AXON là Superpowers-derived: brainstorming, writing plans, systematic debugging, TDD,
verification, subagent-driven development, worktree usage, parallel agents, code review,
finishing branches và writing skills. Đây là nền giúp agent làm việc có kỷ luật ngay từ đầu.

Phần AXON tự xây thêm là lớp sản phẩm/control plane quanh các skill đó:

| Lớp | Superpowers cung cấp | AXON custom thêm |
| :-- | :-- | :-- |
| Skill workflow | Phần lớn kỹ thuật brainstorm, plan, TDD, debug, review, worktree, subagent | Đóng gói thành command `/axon:*` và flow thống nhất |
| State | Chủ yếu nằm trong hội thoại/artifact | `.planning` với task state, progress, summary, events, journal |
| Điều phối | Agent dùng skill đúng lúc | Resolver, task chooser, lifecycle, approval gate, ship level |
| Nền tảng | Tối ưu cho skill workflow | Adapter cho Claude Code, OpenAI Codex, GitHub Copilot, Google Antigravity, Cursor, Gemini CLI |

Nói ngắn gọn: **Superpowers là nền kỹ năng chính; AXON là hệ điều hành workflow/stateful product**
mà TMT build lên trên nền đó.

### 4.2. AXON giống ai, khác ở đâu

| Nhóm / framework | Họ mạnh ở đâu | AXON khác ở đâu |
| :-- | :-- | :-- |
| **Superpowers** | Skill rất tốt cho cách agent suy nghĩ và làm việc | AXON reuse/adapt phần lớn lõi skill, rồi thêm state/lifecycle/audit |
| **Spec-Kit** | Spec-driven gọn, dễ vào luồng spec → plan → implement | AXON gần hơn với delivery control: task state, review/verify/ship |
| **BMAD-METHOD** | Persona/role rõ, hợp discovery sản phẩm và nhiều phase | AXON ít persona hơn, tập trung hơn vào execution state và guard |
| **Task-Master** | Quản task/subtask bền qua phiên, hợp backlog AI | AXON mở rộng từ task management sang lifecycle + evidence + ship |
| **OpenSpec** | Nhẹ, nhanh cho thay đổi nhỏ/medium theo spec | AXON nặng hơn, hợp việc cần coordination/audit hơn |
| **SuperClaude / cc-sdd** | Command pack tiện, thao tác nhanh trong Claude-style workflow | AXON command gắn với state engine thay vì chỉ là prompt pattern |

### 4.3. Ma trận Superpowers → AXON

Bảng này cố ý không đặt AXON và Superpowers như hai đối thủ ngang hàng. Cách đọc đúng là:
**Superpowers là nền skill**, còn **AXON là lớp stateful workflow/product** build lên trên nền đó.

| Năng lực | Superpowers là nền | AXON thêm để thành sản phẩm workflow |
| :-- | :-- | :-- |
| Brainstorm / clarify hướng đi | `brainstorming` | `/axon:clarify`, `/axon:explore`, outcome menu |
| Viết spec / plan | `writing-plans`, `brainstorming` | task step `discuss → plan`, approval `design/spec/plan`, artifact trong `.planning/tasks/` |
| Debug có kỷ luật | `systematic-debugging` | task `bugfix`, blocker, evidence, resume qua state |
| TDD / verify | `test-driven-development`, `verification-before-completion` | `testStrategy`, verify evidence, freshness trước ship |
| Subagent / parallel / worktree | `subagent-driven-development`, `dispatching-parallel-agents`, `using-git-worktrees` | task lease, branch/worktree theo task, progress per subtask |
| Code review | `requesting-code-review`, `receiving-code-review` | review gate, verdict/evidence, transition `executing → review → ship` |
| Finish branch | `finishing-a-development-branch` | ship levels L0–L3, policy check, project rules |
| Skill authoring | `writing-skills` | command/skill packaging cho Claude Code, OpenAI Codex, GitHub Copilot, Google Antigravity, Cursor, Gemini CLI |

### 4.4. Ma trận định vị với framework khác

| Tiêu chí | AXON | Spec-Kit | BMAD | Task-Master | OpenSpec | SuperClaude / cc-sdd |
| :-- | :-: | :-: | :-: | :-: | :-: | :-: |
| Spec/plan có artifact rõ | ✅ | ✅ | ✅ | ◻️ | ✅ | 〜 |
| State engine bền qua phiên | ✅ | ◻️ | ◻️ | ✅ | ◻️ | ◻️ |
| Multi-task first-class | ✅ | ◻️ | ◻️ | ✅ | ◻️ | ◻️ |
| Approval/audit theo gate | ✅ | 〜 | 〜 | ◻️ | 〜 | ◻️ |
| Worktree isolation theo task | ✅ | ◻️ | ◻️ | ◻️ | ◻️ | ◻️ |
| Review/verify/ship là lifecycle chính | ✅ | 〜 | 〜 | ◻️ | 〜 | ◻️ |
| Rules / policy engine | ✅ | ◻️ | ◻️ | ◻️ | ◻️ | ◻️ |
| Khởi động nhẹ cho việc nhỏ | 〜 | ✅ | ◻️ | ✅ | ✅ | ✅ |

> ✅ mạnh/first-class · 〜 có một phần hoặc phụ thuộc cách dùng · ◻️ không phải trọng tâm.

### 4.5. Điểm nổi bật của AXON

- **Control plane:** task có status/step, resolver, gate, progress và next command.
- **Continuity thật:** đổi session, nén context, đổi người hoặc đổi AI vẫn tiếp tục từ
  `.planning/tasks/TASK-NNN/summary.md` + `progress.json`, không phụ thuộc trí nhớ chat.
- **Audit:** `events.jsonl` cho máy đọc, `journal.md` cho người đọc, có actor/owner/evidence.
- **Parallel có kiểm soát:** branch/worktree riêng khi cần chạy song song.
- **Policy:** rule có thể khóa/default quyết định hoặc chạy effect tại event workflow.
- **Multi-platform:** cùng command contract/engine qua Claude Code, OpenAI Codex, GitHub Copilot,
  Google Antigravity, Cursor và Gemini CLI; transport lựa chọn dựa vào capability đang callable
  ở runtime.

### 4.6. Trade-off của AXON

**Đổi lại để có control/continuity/audit:**

- Nặng hơn Superpowers thuần, Spec-Kit hoặc OpenSpec cho việc rất nhỏ. Vì vậy AXON có `/quick`,
  `/do` và `/clarify` để tránh kéo full workflow vào mọi việc.
- Ít persona/product template hơn BMAD; AXON ưu tiên state và delivery guard hơn đội hình agent
  nhiều vai.
- Cộng đồng/template bên ngoài nhỏ hơn các framework phổ biến; đổi lại có thể khóa chuẩn nội bộ TMT
  chặt hơn.
- Phụ thuộc Git/worktree cho phần execution isolation; môi trường không Git sẽ không dùng hết năng
  lực AXON.

## 5. Nguyên tắc thiết kế

1. **Trạng thái là sự thật, không phải trí nhớ hội thoại.** Mọi quyết định tiếp tục dựa trên
   tệp trạng thái + tóm tắt, không dựa vào những gì "còn nhớ".
2. **Lệnh mỏng, kỹ năng dày.** Lệnh chỉ định tuyến và canh cổng; quy trình thực nằm trong kỹ năng.
3. **Sản phẩm trung gian phân lớp.** Index nhỏ để định tuyến; nội dung đầy đủ chỉ mở khi cần.
4. **Hành vi xác định.** Mỗi lệnh và mỗi chuyển trạng thái có điều kiện và kết quả rõ ràng.
5. **Ưu tiên người dùng.** Chỉ thị của bạn cao hơn mặc định của plugin.

## 6. Sơ đồ tổng quan

```text
        bạn ── /command (kèm task-id) ──▶ Bộ điều phối
                                              │
                 ┌────────────────────────────┼────────────────────────────┐
                 ▼                            ▼                            ▼
          Bộ giải-task               Kỹ năng / Tác nhân            Kho trạng thái
         (chọn task đúng)         (quy trình thực thi)         .planning/ (state + task)
                 │                            │                            │
                 └──────────── cổng phê duyệt + rà soát ───────────────────┘
                                              │
                                     chuyển trạng thái task
```

Chi tiết kiến trúc: [06-architecture.md](06-architecture.md).

## 7. Những gì sản phẩm KHÔNG cố làm

- Không thay thế hệ quản lý dự án (Jira/Linear) — đây là lớp quy trình cho công việc lập trình
  cùng trợ lý, không phải bảng kanban đầy đủ.
- Không tự ý ra quyết định lớn thay bạn — các mốc quan trọng luôn có cổng phê duyệt.
- Không khóa cứng toàn bộ dự án — phối hợp nhóm dựa trên lease theo từng task, không phải khóa
  toàn cục.

## 8. Lưu ý beta

Đây là bản beta (tiền phát hành). Command và cấu trúc dữ liệu có thể thay đổi trước bản ổn định.
