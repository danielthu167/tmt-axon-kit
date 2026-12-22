# finishing-a-development-branch — provider merge proof
Loaded on demand from skills/finishing-a-development-branch/SKILL.md.

Once the provider may have merged the MR/PR, ask the engine to verify it. Do not query it in the
host and do not infer merged state from target-branch movement. The engine loads the configured
Git provider adapter and queries the **exact recorded `prRef`** with one of these read-only calls:

```text
glab mr view <literal-exact-task-pr-number> --repo <literal-provider-repository> --output json
```

For GitHub, the adapter uses:

```text
gh pr view <literal-exact-task-pr-number> --repo <literal-provider-repository> --json state,mergeCommit,headRefOid,baseRefName,number,url
```

For GitHub the exact field list is
`state,mergeCommit,headRefOid,baseRefName,number,url`. For GitLab, the adapter
reads `merge_commit_sha` (or `squash_commit_sha` when that is the provider's
merge record), source `sha`, and `target_branch`. For GitHub, it reads
`mergeCommit.oid`, `headRefOid`, and `baseRefName`. The engine requires state
`merged`/`MERGED`, binds the queried record to the marker's exact PR ref, final
task head, target branch, and canonical fetch/push remote identity, and verifies
the provider merge SHA equals or is an ancestor of the current remote target.
The persisted proof records the authoritative values as `providerMergedSha` and
`providerTargetBranch`. Caller-supplied provider state/head/merge/ref fields are
not authoritative and must not be passed:

