# Engineering Workflow contributor instructions

## Task routing
- Read ROADMAP.md and the assigned GitHub issue before editing. Confirm its version, base, task branch, dependencies and acceptance criteria. Never infer a version when multiple versions are active.
- For V1 use `version/v1.0.0` as integration base. Create a task branch from the current integration head, or resume its existing branch after checking ownership and remote changes. Use separate Git worktrees for concurrent tasks. Do not reset another checkout or force-push.
- Open task PRs against their version branch, not main. Use merge commits while version verification depends on ancestry. Only an independently accepted version release PR may target main.

## Verification and safety
- Run `python3 -m unittest discover -s tests -v` and report the exact result and tested commit. Inspect CI on the current PR head; stale success is not acceptance. Record failures and unresolved limitations in the issue.
- Use Conventional Commits. Review changes and upstream licenses before importing code or running external hooks. Do not install dependencies or change repository protection silently.
- Registry and claim SHAs are public concurrency markers, not credentials. Do not claim strong authorization from cooperative locks. Do not publish real machine identities, secrets, or private project data.
- Never execute untrusted PR code with privileged credentials. Do not weaken gates or claim independent approval from self-review. Preserve human release acceptance.
- Keep changes scoped to this repository. Update the issue with commit/PR links, test evidence, and remaining acceptance work. Do not close an issue before its acceptance criteria are satisfied.
