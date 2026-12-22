---
description: "Clarify a rough request into a reusable prompt brief without creating a task"
argument-hint: "<one-sentence-request>"
---
> Native-first: gọi AskUserQuestion (Claude) / request_user_input (Codex) / AskQuestion (Cursor) / ask_question (Antigravity) / ask_user (Gemini) trước; chỉ in menu số khi không callable.


**Host project-guide discovery:** Before clarifying the request, follow `using-axon` § Host project-guide discovery
(exist-only Read of the TASK-210 inventory; skip missing; silent if none).

Parse **$ARGUMENTS** and require a non-empty one-sentence request. Follow
`axon:interaction-contract`.

This command is intentionally lighter than `/axon:explore`:

- Do not run task-state preflight.
- Do not create, select, pause, resume, or mutate a task.
- Do not write `spec.md`, `plan.md`, project notes, journal entries, or `.planning` files.
- Do not implement code.
- Do not invoke `axon:writing-plans`; this is not a spec or plan.
- Work without `.planning`.

**Cloud.** Run `cloud get --host <id> --gate --json` once (never guess `<id>`). The gate may probe when the mode is not `off`. Mode `only` or action `stop` → skip the optional "Neo code (soi code nhẹ — tùy chọn, mô hình A)" step below, overriding the Boundaries sentence that allows bounded code reading, and print one line: "cloud only: Neo code step skipped".

Goal: help the user turn a rough sentence into a detailed requirement prompt that can be reused
later for `/axon:task new`, `/axon:discuss`, `/axon:explore`, `/axon:orchestrate`, or an external
ticket.

## Flow

1. Restate the one-line request as **Draft title**.
2. Extract any details already present into a compact **Known details** list.
3. Identify the most important missing areas from this checklist:
   - user / actor
   - desired outcome
   - current behavior or context
   - expected behavior
   - affected surfaces: UI, API, data, docs, infra, integrations
   - constraints: compatibility, security, performance, design, deadlines
   - acceptance checks and evidence
   - explicit non-goals
4. Ask exactly one focused follow-up question at a time. Prefer the highest-risk missing area.
   Use native structured-choice only when the answer has 2-3 clear options; otherwise ask a
   concise plain-text question.
5. After each user answer, update the working summary in the conversation and ask the next
   highest-value question.
6. Stop asking when the request is detailed enough to hand to another agent, or when the user says
   to stop/summarize.
7. Produce a final **Clarified Brief** with these sections:
   - Title
   - Problem / intent
   - Users / actors
   - Current context
   - Expected outcome
   - Scope
   - Non-goals
   - Constraints
   - Acceptance checks
   - Neo code (file/khu vực liên quan tìm thấy, hoặc "không tìm thấy neo")
   - Gợi ý phân loại: nghiêng bug hay task (kèm lý do ngắn)
   - Open questions
   - Reusable prompt

The **Reusable prompt** must be a single copy-ready paragraph or short bullet list. It should ask
the next agent to continue from the clarified brief, not to invent missing requirements.

## Neo code (soi code nhẹ — tùy chọn, mô hình A)

Clarify mặc định KHÔNG đọc code. Chỉ soi code nhẹ khi có **neo code**:

- người dùng đính path/glob vào lệnh (vd `/axon:clarify "..." src/foo.ts`), **hoặc**
- text yêu cầu nhắc tên file/symbol/đường dẫn rõ ràng (vd `useSmartSwitch`,
  `invoice.service.ts`).

Không có neo → bỏ qua bước này, chạy y như clarify thuần hội thoại.

**Ngưỡng cứng (token-cheap):** tối đa 3 lệnh grep + tối đa 2 file đọc từng phần
(vùng liên quan, không đọc nguyên file lớn; không quét cả cây thư mục, không mở
rộng đệ quy). Không suy diễn vùng code đắt đỏ từ text mơ hồ — chỉ dùng neo tường minh.
Nếu không định vị được trong ngưỡng → dừng và ghi "không tìm thấy neo".

## Boundaries

Được đọc code ở mức **bounded** (tối đa 3 grep, tối đa 2 file đọc từng phần) để neo
brief vào workspace khi có neo code; tuyệt đối không sửa/viết code, không tạo task,
không ghi `.planning`.

If the user asks to act on the brief once it is complete, pick the destination from
`axon:interaction-contract` § *Soft size taxonomy (routing hint)* (`skills/interaction-contract/references/routing-taxonomy.md`) and name the band out loud so
the choice is inspectable: `tiny` goes to `/axon:quick "<change>"`, `small` to
`/axon:work "<brief>"`, `medium` to `/axon:do "<brief>"` or `/axon:task new "<title>"`, `large`
to `/axon:task new "<title>"` then `/axon:work TASK-NNN`. If they ask for product or technical
trade-off exploration, route to `/axon:explore "<title>"` instead — an open direction is not a
size question. Recommend, never switch commands silently. The mapping above is a shortcut; when
the band is genuinely unclear, read the shape-of-work column in the contract rather than guessing
from the request's wording.

End with the interaction-contract next-action menu unless the user explicitly asked only for the
brief text.
