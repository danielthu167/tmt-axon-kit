# Display and menus
Loaded on demand from skills/lean-core/SKILL.md.

## Display convention

For a human-readable task list or dashboard, show a concise markdown or terminal table with stable
columns and Unicode-aware alignment, plus a short legend for markers such as `* = focus` and
`← = suggested`. Keep JSON machine-only: do not paste raw JSON or a raw CLI table into a normal
answer unless the user asks for raw output.

When a task has an external alias, pair it as `TASK-NNN · ALIAS · Title`.

## Text-menu fallback

Use this only when no native structured-choice tool is callable. Mark the recommended option and
let Enter accept it.

```
1. <option>   ← gợi ý
2. <option>
b = quay lại   q = dừng
Chọn [số / TASK-NNN / Enter = 1 / b / q]:
```

- Enter takes option 1. `b` goes back one step. `q` stops and keeps resumable state. `n` starts
  something new where that applies. A `TASK-NNN` id is always accepted.
- A small decision shows the 2–3 most likely options. A task or command chooser lists **every**
  candidate; never truncate it. With four or more tasks on a native control, say that it needs
  search or pagination to stay lossless.

A numbered menu written inside a command file is an illustration of this fallback, not output to
copy while a native control is available.

## Confirmation for a high-impact action

Prefer the native control. Otherwise:

```
1 = làm luôn   2 = chỉnh lại   b = quay lại   q = dừng
Chọn [Enter = 1 / 2 / b / q]:
```

The preview states in plain terms what will change — files, scope, state — in a couple of lines.
One preview and one confirm; never ask the same thing twice.

## Next-action menu

After the command's work, do the bookkeeping silently and ask exactly one thing: this menu.

```
✅ <what finished>.  Tiếp theo:
  1. <natural next command>    ← gợi ý
  2. <alternative>
  3. để sau
Chọn [Enter = 1 / 2 / 3 / q]:
```

Take option 1 from the engine's `nextCommand` when a task is in play; do not invent a sequence.
The one exception is routing-taxonomy § Open tracked task
(`skills/interaction-contract/references/routing-taxonomy.md`): `/axon:work TASK-NNN` first.
Do not prompt the user to type a summary or a note.
