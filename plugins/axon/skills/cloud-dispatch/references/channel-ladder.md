# Channel ladder: checking a cloud run and fetching its result

Loaded on demand by `cloud-dispatch` steps 3 and 4. It fixes the order in which a local session checks a
cloud run and fetches its result. For a `write` session the read-only Chrome page check is the gate:
the headless read, which fetches the patch, happens only once the page shows the run finished.

## Measured facts

Probes P1-P14 were measured on 2026-10-14, P15 on 2026-10-15.

| Probe | Result |
| --- | --- |
| P1 | `claude agents --json --all` lists only local background and interactive sessions, no cloud session. |
| P2 | `claude logs session_<id>` exits 1 with "No job matching". |
| P3 | `claude -p "<ask>" --teleport session_<id>` from a clean detached worktree on a finished run returned in about 5 s the full final report, including a 4 KB patch block and the CLOUD-PROOF block. |
| P4 | The same read on a running `sleep 150` run returned `NO-MESSAGE` in 5.0 s. |
| P5 | A second read after the sleep returned `PROBE-DONE`, so the P4 read did not stop the run. |
| P6 | `claude --help` has no cloud status, list or wait command, and `-p` cannot be combined with `--cloud` to start a session. |
| P7 | The claude.ai session page read with Chrome shows finished or running, but its page text omitted the patch block and the CLOUD-PROOF block. |
| P8 | `claude -p "<msg>" --cloud session_<id>` on a finished session was accepted ("Sent to cloud session"); a headless read about 1 minute later returned the new reply `PROBE-AGAIN sleep`, which named a command from the session's first turn. A follow-up to the same session works and keeps context (verified). |
| P9 | A cloud author retyped a 165-line patch from memory when its first report carried no patch block, and one context line came back with a wrong digit (`TASK-367` for `TASK-357`). `extract-patch` exited 2 on the first text; the second text extracted but `git apply --check` failed. `git apply -C1` applied it and `verify-applied` matched every file blob. |
| P10 | A launch from a checkout holding uncommitted changes delivered the modified tracked files but not the new untracked files; the cloud reported them missing and stopped. New files must be staged (`git add`) before launch to travel. |
| P11 | A session that was read headless reported that it had moved to a different working directory (the scratch worktree used for the read), so a read session cannot be relied on to keep its original repository copy. |
| P12 | `claude --model <m> --effort <e> --cloud "<brief text>"` started on a Python pseudo-terminal (`pty.fork`, `CCR_FORCE_BUNDLE=1`), with no Terminal.app window, created a cloud session, printed the `Created cloud session` and `View:` lines and exited by itself; a headless read about 1 minute later returned the probe's reply, so the launch needs a TTY but no window and no Dock icon appears. |
| P13 | A headless read about 5 minutes into a write session that was still running its test suite moved the session to the reader's directory and destroyed its uncommitted cloud work; no patch was recoverable. |
| P14 | A large headless output is saved outside the worktree under `~/.claude/projects/<project-key>/<session>/tool-results/` and stdout prints only `Output too large (16.3KB). Full output saved to: <absolute path>`. |
| P15 | The finished Vietnamese claude.ai page text holds the footer (`Môi trường`, `Chưa kết nối`, `Ngữ cảnh`, `Nhập / để xem lệnh`, `Chấp nhận chỉnh sửa`, `Đã tắt chế độ nhanh`), `Claude đã phản hồi:`, `Đã chạy N lệnh`, a relative time (`20 phút trước`) and the report's own `RESULT:` and `ROUND: <nonce>` lines. A loading page shows only `Đang tải`. These labels also show while a session runs, so they are not done evidence, and no running page text is recorded. |

P13 is a measured fact: a headless read of a running write session destroyed its uncommitted cloud work.
A surviving `sleep` run (P4/P5) does not generalize, because it holds no uncommitted edits.
Explore sessions that only produce a final report survived mid-run reads in this run's plan reviews.

Consequence of P1, P2 and P6: no `claude` command reports cloud state. The state of a run is
learned only by reading its session.

## Rung results

Every rung returns `done`, `running` or `unknown`.
`unknown` never authorizes the next irreversible step (applying a patch, advancing the task,
shipping); treat it as `running` for waiting and stop at the deadline.

## Rung 1: Chrome page check

For a `write` session, no headless read of a write session happens until the page shows the run finished.

1. Bounded wait with no reads, sized from the brief's verify list (2-minute slices by default); for a `write` session the wait precedes every read, Chrome check or headless. An `explore` session skips this wait (Rung 2).
2. One read-only read of the claude.ai session page decides finished versus running without moving
   the session. Save the page text to a private file and run `cloud_launch.py check --page-file <file>`: it prints
   `{"state", "evidence"}` and exits 0 `done`, 2 `running`, 3 `unknown`. It is fail-closed: `done` only when a done marker
   is present and no running marker is.
   Pass the round's nonce: `cloud_launch.py check --page-file <file> --nonce <n>`. The page is `done` when the line `ROUND: <n>` (the word `ROUND` matched
   case-insensitively, so `Round: <n>` counts; the nonce exact) appears at least 2 times and the last one comes after the echoed brief
   (a line starting with `Bạn đã nói:`, which may share its line with brief text); one occurrence is the brief echo alone and gives `unknown`.
   A page that is only `Đang tải` is `unknown` (`loading`). There is no Vietnamese done marker, because the label and footer also show on running pages (P13);
   the running markers are still unrecorded and the English ones are synthetic. Without `--nonce` only the English markers apply.
3. `running`: wait again (`cloud_launch.py wait --minutes N`, bounded chunks, heartbeating the lease with the same `--ttl`) within the caller's deadline, then check the page again; at the deadline stop and print the session URL.
4. `finished`: go to Rung 2 for the headless read.
5. If the page cannot be read, or no Chrome tools are exposed, the result is `unknown`: stop at the deadline and print the session URL, and never fall through to a headless read.

To record a running page: while a session runs, save the Chrome page text to a file, add the first line
`# provenance: <date>, <session kind>, <UI language>`, put it in `plugins/axon/tests/fixtures/claude_page_running_<lang>.txt`,
then add its marker to `PAGE_RUNNING_MARKERS` with a test.

Chrome is never a fetch channel: its page text omits the patch block and the CLOUD-PROOF block (P7).

## Rung 2: headless read

One headless read of the recorded session from a clean detached scratch worktree under `.claude/worktrees`:
`cloud_launch.py fetch-result --session <id> --nonce <n> --kind write|explore --out <file>` (a `write` patch file ends in `.patch`: under `only` `git apply` takes no other name) runs
`claude -p "<ask>" --teleport <session>` there and always removes the worktree. A `write` kind needs `--page-file` whose `check` state is `done`, evaluated inside the command; otherwise it exits 2 without starting `claude`. An `explore` kind given `--page-file` is gated the same way; without it the read runs, and the ask tells an unfinished session to continue its brief instead of reprinting. The result is `done` only when the text carries the
round's `ROUND: <nonce>` line before a CLOUD-PROOF block. `NO-MESSAGE`, a missing nonce or an
empty reply is `running`; a read that cannot run or errors is `unknown`.
A `done` write result with `patchPresent=false` carries a `hint`: send the follow-up it names (`followup`, wait, `fetch-result`, then `accept --followup-report`).

For a `write` session this read happens only after Rung 1 shows finished.
An `explore` session holds no uncommitted edits (its report is its final message), so this read is allowed right after launch without a wait or the Chrome gate: the read itself blocks until the session reports, so a sleep first only adds idle time. `running` or `unknown` reads again until the deadline, where the ladder stops and prints the session URL.

Fetch: the report and patch come from this headless read of a finished session. `fetch-result` prints
`{"state", "patchPresent", "bytes", "out"}`; when stdout points at a saved file it copies that file out before the worktree is
removed, and an unrecognised pointer is `unknown`. To turn the text into a patch, run
`cloud_launch.py extract-patch --file <file>`, and count exit 2 or exit 4 as an incomplete read.
When a read is incomplete, ask the same session once (see Follow-up round). Never repair a patch by hand. `git apply -C1`
followed by `cloud_launch.py verify-applied` is allowed, because the blob check, or after a rebase the pre-image rebuild plus `git apply -R --check`, proves the result.

## Large-patch recipe

1. The writer makes one commit and prints `git format-patch -1 -U0 --stdout` right after the RESULT lines, and does not run the full suite or the affected command.
2. If the report has no patch, send a follow-up to the same session, never a new one.
3. Read it with `fetch-result` from a clean detached scratch worktree under `.claude/worktrees`.
4. A patch under about 50 KB comes back inline.
5. Above about 50 KB the harness saves the output to a file under the scratch worktree's project directory, which is deleted when that worktree session ends, so the reader copies it out immediately.
6. Apply with `git apply --unidiff-zero` (`accept` does), then `verify-applied`.
7. Above 40000 bytes the brief makes the writer split the work: one patch per round, the first part returned first.

The harness pointer line for saved output is not yet recorded (P14, to be added from the first real run).

## Rung 3: Terminal window

The Terminal procedure is the fetch fallback. Use it only when
the headless read cannot run (no `claude` on the path, no clean scratch worktree) or returned an
incomplete patch twice. For a write session the Terminal rung is reachable only after the Rung 1 gate says finished, because it also runs `claude --teleport`, which carries the same risk. A patch is never repaired by hand.

For `teleport-patch`, never address a window by its position: use `first window whose name contains "axon-cloud"` before
the teleport and `first window whose name contains "<session_id>"` after it. When that tab is
not busy, run `claude --teleport <session_id>` in it with `do script`. From then on the tab is a
live Claude Code session: never send it text again, only read it. Set the tab to 400 columns and
200 rows (`set number of columns` / `set number of rows of selected tab`) and read it with
`get contents of selected tab`, never `history`. Save the text with the file tool to a private
scratch file outside the repository. Run
`cloud_launch.py extract-patch --file <file>`: exit 2 means the text is wrapped or truncated, so
fetch the report again headless from the same session, at most twice; exit 4 means it is not a patch. After two failed
reads or an exit 4, fall back to the `manual` return path (copy it from claude.ai/code).

Once the report is read, delete the scratch file and close the Terminal window whose name contains
`session_<id>` with `close window`, never by typing into it; never close any other window. The user
archives the session on claude.ai; no CLI command archives a cloud session.

## Follow-up round

Another round for the same writer uses `cloud_launch.py followup --session <id> --message-file <file>`
(`claude -p "<msg>" --cloud <session>`, no shell), and only after the previous round is `done`. The message carries a new
`ROUND: <nonce2>` line, asks for `git format-patch -1 -U0 --stdout` right after the RESULT lines, and forbids the full suite
and the affected command. Its completion is judged by the Rung 1 gate for a write session and the Rung 2 nonce rule with that
nonce. Then `accept --followup-report <file> --followup-nonce <nonce2>`: the patch, ROUND and proof come from the follow-up
report, the RESULT lines from the first. P8 verified that the session keeps its context; P11 says to repeat the commit-state check.
`cloud_launch.py followup --session <id> --kind patch|reprint --nonce <nonce2>` builds the message (`patch`: the report had no patch or only a pointer; `reprint`: `git apply --check` failed); `accept` and `fetch-result` name the kind in `next`/`hint`.

## Flagged round

When a round is cut off or refused by the cloud safeguard, stop and report it to the user. Never reword or rephrase the request around the flag, and never ask the same session to print it again. Start a fresh session with the same brief plus a request for a compact answer. A plan or patch over 40000 bytes is split into several rounds.

## Hosts

Codex, Cursor, Antigravity, Gemini CLI and Copilot have no cloud launcher. Whether a host can run
this flow is decided by `cloud_launch.py capability` and `route`, not by this file.
