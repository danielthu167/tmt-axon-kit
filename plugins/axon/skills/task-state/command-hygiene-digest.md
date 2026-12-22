These rules apply to every shell command you issue, not only AXON state calls. A command's
shape, not its intent, decides whether it costs the user a prompt.

1. **One bare command per tool call.** No `A && B`, no `A; B`, no `|`, no redirect, no `2>&1`.
   Issue independent commands as parallel tool calls.
2. **No variables, substitutions, braces-with-quotes, or loops.** A brace holding a quote
   (`jq '{n: .n}'`, a Python dict in a heredoc) reads as hidden intent and prompts regardless
   of any saved rule.
3. **No inline multi-line interpreter code.** Never `python3 - <<'PY'`. Write the script to a
   file, then run one bare `python3 <path>`. No file-write capability? Restructure with your
   read tools or into several brace-free bare commands — never re-issue the same string.
4. **Prefer your file-read capability over Bash** (`Read`/`Grep`, not `cat`/`find`/`cp -R`):
   it skips command-string analysis and gives offset/limit reads.
5. **Slice output with the command's own flag** (`--json`, `--limit`, `-n`), never by piping
   to `head`/`wc`.
6. **Call a binary by its bare name** (`python3`, `git`) — never `/usr/bin/python3`. Rules
   match one spelling literally, so each new spelling costs another prompt. Exception: the
   state CLI shim is matched by realpath, so its absolute path is right.

**When you cannot comply:** write a file and act on it (`git commit -F <path>`, never a
heredoc; let the script write its own output, never `>`), or use the command's own flag
(`--output`, `-F`, `--file`, `-n`). If neither fits, issue it and accept one prompt — never
fall back to a chained string, which saves nothing: a chain can never be saved as a rule,
while split calls converge to zero prompts.
