---
name: engineering-workflow
description: Coordinate version-based Git tasks across machines and agents using the installed engineering CLI, shared task registry, cooperative claims, worktrees and explicit pull request routing. Use in trusted pilot repositories only.
---
# Engineering Workflow — pilot
Read `.engineering/README.md` from the repository root before acting. CLI: `python3 .engineering/bin/eng.py` (use absolute path from the original trusted checkout when the task worktree predates installation).

- Identify repo and intent. `registry-show` and `resolve --issue N` or `--branch NAME` are read-only. Use existing explicit mapping. For a new natural-language task choose a meaningful slug/kind and explicit version; do not infer from checkout. Ask only if multiple active versions remain ambiguous. With authorization use `issue-create` or `register-issue`. Never invent issue numbers. For private experimentation use `start --local SLUG --version VERSION --path PATH`; do not publish experimental branches.
- `claim --issue N --owner MACHINE/SESSION` returns a concurrency SHA, not a secret or identity. Keep it in session state; never impersonate another claim or auto-takeover. `status` inspects; `start` creates a worktree, `resume` locates an existing worktree and preserves dirty files. Do not switch/reset original checkout.
- Test locally. Use Conventional Commits. With permission, `publish --issue N --claim-sha SHA` atomically updates code and claim when the server supports atomic pushes; save its new SHA. Never bypass publication by direct push. `pr-open` uses registered base; check existing PR. Do not automatically merge or release.
- Stop the old executor before `handoff` (explicit recipient, notes, and `--confirm-stopped`). First publish current clean HEAD. Receiver obtains the new SHA through authorized handoff and starts/resumes. Ignored files, secrets, services and local process state require separate handling.
- `version-verify` checks ancestry only, not test results or approval. Require real integration testing and human acceptance; no auto-release.
- On failures inspect remote state, do not blindly retry mutations, force overwrite, delete locks, or degrade to insecure modes. All holders of Git write credentials can bypass cooperative locks. This is a testable pilot, not server-side isolation. CI template must be reviewed and installed by a maintainer.
