# AXON Kit

> **Phiên bản:** `1.185.14-beta` · **Ngôn ngữ:** Tiếng Việt · **Cập nhật:** 2026-12-22

> **Giấy phép:** Apache License 2.0. Xem `LICENSE` và `NOTICE` ở thư mục gốc.

AXON Kit là quy trình phát triển có trạng thái cho Claude Code, OpenAI Codex, GitHub Copilot,
Google Antigravity, Cursor và Gemini CLI. Mỗi công việc được quản lý thành một **task** riêng, có
bước thực hiện rõ ràng, cổng phê duyệt, tiến độ lưu trên đĩa và khả năng tiếp tục sau khi đổi phiên
hoặc nén ngữ cảnh.

> **AXON** = _Agent eXecution & Orchestration Node_ — nút trung tâm nối developer ↔ AI ↔ source
> code ↔ công cụ (skill/plugin/tool). Lệnh đều có tiền tố `/axon:`; gọi `/axon:axon` để
> đánh thức trợ lý AXON dẫn đường.

## Sử dụng nhanh trong 60 giây

### Không biết bắt đầu từ đâu? Gọi AXON

```text
/axon:axon
```

AXON là cửa vào thân thiện: chào hỏi, đọc ngữ cảnh dự án, kiểm tra task dang dở và gợi ý bước
tiếp theo (chỉ đọc, không tự thay đổi gì). Có thể hỏi tự nhiên: `/axon:axon "tôi nên làm gì tiếp"`.

### Công việc đầy đủ

```text
/axon:project init
/axon:task new "Add invoice PDF export"
/axon:discuss TASK-1
/axon:plan TASK-1
/axon:execute TASK-1
/axon:review TASK-1
/axon:ship TASK-1
```

`/axon:project init` mặc định lưu state tại `<workspace-hiện-tại>/.planning`. Dùng
`/axon:project info` để xem đường dẫn chính xác; control worktree riêng chỉ được tạo khi
chủ động truyền `--control-path <path>`.

### Thay đổi nhỏ, yêu cầu đã rõ

```text
/axon:do "Fix invoice date formatting"
```

### Sửa cực nhỏ, không tạo task

```text
/axon:quick "Fix typo in login error message"
```

`quick` mặc định giới hạn 3 phút và tối đa 3 tệp. Nếu chưa rõ root cause, dùng `/axon:debug`.

> **Lưu ý namespace:** mọi lệnh plugin đều có tiền tố `/axon:` (vd `/axon:discuss`,
> **không** phải `/discuss`). Sau khi cài/cập nhật plugin, **mở session Claude Code mới** thì các
> lệnh mới hiện ra; gõ `/axon:` để autocomplete liệt kê.

### Không nhớ task đang làm

```text
/axon:tasks
```

Lệnh `tasks` liệt kê các task chưa hoàn thành, đề xuất task phù hợp và hỏi bạn muốn tiếp tục
task nào. Plugin không tự chạy bước tiếp theo khi chưa được chọn.

### Xem báo cáo toàn bộ task

```text
/axon:report
```

`report` là dashboard chỉ đọc: hiển thị active task, task được đề xuất, status, step,
progress, blocker và command nên chạy tiếp.

### Khám phá ý tưởng mới, không ảnh hưởng active task

```text
/axon:clarify "Thêm command hỗ trợ mô tả yêu cầu trước khi viết spec"
```

`clarify` chỉ hỏi thêm và tổng hợp **Clarified Brief** + reusable prompt; không tạo task, không ghi
spec và không cần `.planning`.

```text
/axon:explore "Should we replace REST with GraphQL?"
```

Sau khi thảo luận, bạn có thể tạo task mới, gắn kết quả vào task có sẵn, lưu thành project
note hoặc bỏ kết quả.

### Lập bản đồ codebase

```text
/axon:project map
/axon:project map --focus architecture
```

Khai báo context/policy và kiểm tra sức khỏe dự án:

```text
/axon:project configure
/axon:project doctor
```

## Giá trị chính

- **Không mất việc đang làm:** trạng thái nằm trong `.planning/`, không phụ thuộc trí nhớ hội thoại.
- **Kiểm soát từng bước:** duyệt thiết kế, kế hoạch, thực thi và bàn giao theo chính sách task.
- **Quản lý nhiều task:** list, chọn, pause, resume và chạy task độc lập song song.
- **Tiết kiệm token:** chỉ nạp task và artifact cần cho bước hiện tại.
- **Dễ audit:** lưu spec, plan, progress, summary và lịch sử sự kiện.

## Tài liệu

| #   | Tài liệu                                                                | Nội dung                                                                                   |
| :-- | :---------------------------------------------------------------------- | :----------------------------------------------------------------------------------------- |
| 01  | [Tổng quan](01-overview.md)                                             | Vì sao AXON Kit tồn tại và giải quyết vấn đề gì                                            |
| 02  | [Bắt đầu nhanh](02-getting-started.md)                                  | Cài đặt và chạy một chu trình hoàn chỉnh                                                   |
| 03  | [Quy trình làm việc](03-workflows.md)                                   | Chọn explore, full, fast-track, quick, debug hoặc parallel                                 |
| 04  | [Quản lý task](04-task-management.md)                                   | State, vòng đời, chọn và tiếp tục task                                                     |
| 05  | [Tham chiếu lệnh](05-commands.md)                                       | Cú pháp và hành vi của toàn bộ command                                                     |
| 06  | [Kiến trúc](06-architecture.md)                                         | Control plane, state ownership và phục hồi                                                 |
| 07  | [Song song & nhóm](07-parallel-and-team.md)                             | Worktree, scheduler, lease và phối hợp                                                     |
| 08  | [Ngữ cảnh & token](08-context-and-token.md)                             | Cách giảm context và bàn giao giữa phiên                                                   |
| 09  | [Luồng command chi tiết](09-command-flows.md)                           | Sơ đồ init, chọn task, lease/run, cách gọi lệnh shell và từng command                      |
| 10  | [Hỗ trợ đa nền tảng](10-platform-support.md)                            | Cài đặt và adapter Claude Code, Codex, Copilot, Antigravity, Cursor, Gemini CLI             |
| 11  | [Evidence, Default branch & Profile](11-evidence-and-default-branch.md) | Ship theo evidence freshness, default branch chuẩn hoá, dirty-tree guard, profile toàn cục |
| 12  | [Project Rules & Effect](12-rules-engine.md)                            | Rule decision + rule generic theo sự kiện, effect built-in/project-local, ví dụ bump-version |

## Beta

Đây là bản beta (tiền phát hành). Command và cấu trúc dữ liệu có thể thay đổi trước bản ổn định.
