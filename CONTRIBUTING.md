# Contributing to AXON Kit

Thank you for your interest! Bug reports, fixes, new host adapters, docs and translations are
all welcome. For a small change, just open a pull request. For a bigger one, open an issue
first so we can agree on the approach.

## How it works

1. **Fork** the repository and create a branch from `main`.
2. Make your change and run the tests that cover it (see below).
3. **Open a pull request** against `main`. Describe what changed and why.
4. The maintainer (**@danielthu167**) reviews every pull request and merges it when it is ready.

Community code comes in only through pull requests. Day-to-day development happens in a
private repository, and this one receives a clean snapshot for each release (one `Release v…`
commit). A merged pull request is carried over there before the next release, so your change
stays in every later one.

Bug reports and ideas go in GitHub Issues. Please include the AXON version (`/axon:about`), the
AI host, your operating system and the steps to reproduce.

## Build and test

AXON needs Python 3, Bash and Git. There is no build step.

```sh
python3 plugins/axon/scripts/run_tests.py fast        # quick tier
python3 plugins/axon/scripts/run_tests.py affected    # tests for the files you changed
python3 plugins/axon/scripts/run_tests.py all         # everything (slow)
```

macOS and Linux are the supported platforms for the test suite; many tests are skipped or fail
on native Windows.

## Guidelines

The project rules are in [`AGENTS.md`](AGENTS.md); they apply to people and to AI agents. The
main ones:

- **Token cost first.** AXON runs inside other repositories' sessions. Anything it loads or
  prints there (hooks, session context, skills, commands, CLI output) must stay as small as
  quality allows. Say in the pull request how many tokens your change adds per session or call.
- **A test must fail on the buggy revision.** Add or change a test with every fix.
- **Do not bump version numbers or release dates,** and do not edit a changelog unless asked.
  Releases are cut separately.
- **Never hand-edit task state.** Use the state CLI.
- Scripts live in `plugins/axon/scripts`. Do not add scratch scripts.
- This is a public repository. Keep secrets, personal data and local paths out of code,
  fixtures and commit messages.

## Licence

By submitting a pull request, you agree that your contribution is licensed under the
[Apache License 2.0](LICENSE), like the rest of the project (section 5 of the license).

## Code of conduct

Be kind and constructive. See [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
