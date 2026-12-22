# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Report them privately with
GitHub's **"Report a vulnerability"** button on the repository's **Security** tab. If that is
not available, contact the maintainer through their GitHub profile and ask for a private
channel.

Include the AXON version, the AI host (Claude Code, Codex, Copilot, Antigravity, Cursor or
Gemini CLI), your operating system, the impact, and the steps to reproduce. This is a small,
part-time project, so please allow a few days for a reply. Fixes ship in the next release, and
you will be credited unless you prefer not to be.

## Supported versions

Only the latest release gets security fixes.

## Security model and known limits

- **No telemetry.** AXON opens no network connection of its own. Git talks to the remotes you
  configure, and the optional cloud backends talk to the provider you choose with your own
  credentials.
- **AXON runs with your permissions.** Its hooks and scripts run as you, inside the AI host's
  session. The pre-tool-use hook and the permission rules reduce prompts and catch mistakes;
  they are not a sandbox.
- **Project-local effects are trusted code.** A rule in `.planning` can run a script from the
  repository. Review those scripts as you would any code you run.
- **`.planning` holds task text in plain files.** Keep secrets out of task titles, specs and
  notes, especially when the planning folder syncs to a Git remote.
- **Cloud briefs are checked for secrets and local paths before they are sent,** on a
  best-effort basis. Do not rely on that check as the only safeguard.
