---
description: "Show what AXON is, who made it, contact links, and common installed runtime metadata"
---

`/axon:about` is read-only and works without `.planning`.

Resolve the executing plugin root from the selected skill. Read metadata only from manifests inside
that executing plugin root. A manifest is valid only when it is a valid JSON object with a non-empty
string `version` field.

1. When the active host is Codex, try `.codex-plugin/plugin.json` first, then
   `.claude-plugin/plugin.json`.
2. When the active host is GitHub Copilot, try `.copilot-plugin/plugin.json` first, then
   `.claude-plugin/plugin.json`.
3. For every other or unknown host, try `.claude-plugin/plugin.json` first, then
   `.codex-plugin/plugin.json`.
4. If the first manifest is absent or invalid, try the second manifest in the same root.
5. Never read the project application version or checked-out marketplace source as a substitute.
6. If no valid version is available, print both `Version: unavailable` and
   `Release channel: unavailable` without guessing.

Derive the release channel only from a valid SemVer version. Use `beta` when a SemVer prerelease
identifier contains `beta` case-insensitively. Use `prerelease` for every other SemVer prerelease,
and `stable` when the SemVer version has no prerelease. Build metadata does not change the release
channel. If the resolved version is not valid SemVer, print `Release channel: unavailable`.

Report the current host only when it is known from the active adapter/runtime; otherwise omit the
host instead of guessing.

Explain briefly that AXON means **Agent eXecution & Orchestration Node**, named after the biological
axon that carries a signal to the right destination. AXON receives a request, connects the right
agent, skill, and tool, tracks the work, and drives a task through review and shipping.

Always include:

- **Made by TMT Electronic**
- Website: [tmtelectronic.com](https://tmtelectronic.com/)
- Facebook: [Sếp Thư](https://www.facebook.com/danielthu167/)
- Zalo: `0354 171 600`
- Hotline: `0775 050 039`

Then show common installed metadata only: version, release channel, current host when known, and
resolved plugin root. Do not mention repository, homepage, Git remote, Git branch, or other
source-control details in the user-facing answer. Keep the result concise. Do not run state
preflight, mutate state, check the network, or offer an AXON lifecycle next-action menu.
