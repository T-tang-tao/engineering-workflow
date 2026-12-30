# Engineering Workflow 0.3.0 — controlled pilot

## Setup
Python 3.10+, modern Git with atomic push and worktree support; origin must be a trusted writable Git remote. `gh` (authenticated explicitly) is required only for GitHub operations. Use a disposable test repository first. The standalone CLI has no pip dependencies. Project installation copies source, Skills for Codex (`.agents/skills`) and Claude Code (`.claude/skills`), and an AGENTS fragment; it refuses to overwrite different existing files. It never installs hooks or changes remote settings. Run `python3 install.py --repo /path/to/repo [--with-ci]` from the extracted bundle and review files before committing. Run `python3 .engineering/bin/eng.py --help` from the installed project. No native marketplace plugin manifest is provided; these are project Skills plus CLI.

### Installation lifecycle
Use a trusted, fixed checkout of this distribution and stop all affected workspace executors before modifying installed files. Back up and review your working tree. Install and upgrade are additive; they never overwrite unowned or modified files. Use `--upgrade --dry-run` before `--upgrade`. If a previously installed manifest-owned CI template has changed in the new distribution, upgrade fails before any writes unless you explicitly include `--with-ci`. Review the CI update with `--upgrade --with-ci --dry-run` first. Modified or missing managed CI files require manual reconciliation; do not bypass the check. Use `--uninstall --dry-run` before `--uninstall`; only unchanged manifest-owned files are removed, not directories, project configuration, manually merged AGENTS instructions, or Git state. Do not run concurrent installers; these operations are not cross-file atomic.

For a legacy installation without a manifest, obtain a separate trusted checkout of the exact old distribution (verify its commit independently). Explicitly attest only files that you know the old installer created, e.g.:

```sh
python3 install.py --repo /path/to/project --adopt-legacy /path/to/old-distribution --adopt-file .engineering/bin/eng.py --dry-run
# Repeat --adopt-file for each known owned file; review and remove --dry-run.
python3 install.py --repo /path/to/project --upgrade --dry-run
```

Adoption only writes the ownership manifest; exact old source bytes must match the target. It does not infer ownership from identical bytes, overwrite files or run legacy code. Resolve unowned or modified files manually; never attest files created by someone else.

## Multi-machine workflow
All machines clone the same origin. Maintainer creates initial version refs and a JSON config with `protected`, `versions`, `tasks` (initial tasks can be `{}`); initialize once via `registry-init --config FILE`. `version-create --version v1.1.0 --source master` atomically creates a new version ref and registry mapping. No guessing among multiple versions. Version refs use `version/`. Stable/dev names are configured; this pilot retains registered versions and task refs until verification; freeze/retirement/migration not implemented.

Examples below use `eng` as shorthand for `python3 /absolute/trusted/checkout/.engineering/bin/eng.py` (or the extracted `eng.py`); run in target repo/worktree or pass `--repo PATH` before subcommand. Replace claim SHA placeholders with returned values. Never paste secrets into metadata.

```sh
eng registry-show
eng issue-create --title 'Improve cards' --body 'Scope and acceptance' --version v1.1.0 --slug cards --kind feat
eng register-issue --issue 101 --version v1.1.0 --slug cards --kind feat
eng resolve --issue 101
eng claim --issue 101 --owner machine-a/session-a
eng start --issue 101 --claim-sha SHA_A --path /absolute/new-worktree
# cd into workspace, develop, test, commit
eng publish --issue 101 --claim-sha SHA_A
# Record new SHA_P returned by publish
eng pr-open --issue 101 --claim-sha SHA_P --title 'feat: improve cards'
eng handoff --issue 101 --claim-sha SHA_P --recipient machine-b/session-b --notes 'Tests, remaining work' --confirm-stopped
# On machine B (after explicit handoff):
eng status --issue 101
eng start --issue 101 --claim-sha SHA_B --path /absolute/new-worktree-b
# Or resume an existing worktree in this clone:
eng resume --issue 101 --claim-sha SHA_B
eng version-verify --version v1.1.0
```

Choose issue-create OR register-issue; not both for a new task. If GitHub creates an issue but registration fails, repair that issue via register-issue instead of duplicating it. gh adapter supports github.com origin only and always selects the origin repository. Direct `register` is available for preexisting IDs in a non-GitHub sandbox; cannot verify they exist remotely as issues. `start --local` makes an isolated experiment (not publishable; no cross-machine uniqueness or formal promotion). `resume` returns path, dirty flag and HEAD, never resets. If remote diverged or changed outside protocol, reconcile manually. Claim SHA is public compare-and-swap marker, not identity authentication. Do not reuse old SHA after publish or handoff. `release --confirm` is an administrative recovery operation only for claims without published or handoff checkpoints, not task completion. Preserve published/handoff claims and task branches for version verification; use explicit handoff for reassignment. Post-acceptance checkpoint cleanup requires a separately reviewed maintainer recovery procedure. No automatic expiry or destructive cleanup. Network errors: inspect `status` and remote refs before retries; no unsafe fallback.

## CI and review
Optional workflow is a *template* to install on every managed trusted version and stable base; it uses `pull_request_target` to checkout only the event base SHA, not head code. It checks actual event repo/head/base against registry and published checkpoint, posts a commit status for the exact head SHA and base-specific context `engineering/route/<base>` (maximum 100 characters). Configure required checks for each exact base; a status for the correct version must not satisfy another branch. Status still is not unique to a PR or head ref, and GitHub enforcement needs sandbox testing. The status can become stale when registry or claim changes without a PR event; before merging rerun validation, require separate tests and human review. Do not enable auto-merge or rely on this as sole gate. Maintainers should protect registry and version refs, verify trusted workflow sources and status origin, disable automatic deletion of task branches until version acceptance, prohibit squash/rebase for the ancestry-based version check, and disallow direct pushes to protected version/stable branches. Because clients need metadata-write permission, protecting registry against arbitrary client edits requires an independent trusted write service or permission model not provided here. A branch name/commit status is not authorization. For version-to-protected promotion, a trusted maintainer must explicitly configure `.engineering/release-policy.json` on the target base, e.g. `{"release_targets":{"v1.1.0":"master"}}`. Default is deny; gate checks exact source version SHA and task ancestry, not tests or approval. A dev-to-master or other non-version route is unsupported by this gate; use a separately reviewed release procedure. No real Actions or ruleset test has been performed. Do not execute PR head code in this privileged workflow; configure independent unprivileged test workflows.

`version-verify` checks registered published task commits are ancestors of current version HEAD. It cannot prove tests passed, scope completeness, review or publish permission. Use merge-commit strategy for task PRs and keep task refs until acceptance. Manual integration and release only. No automatic issue closure; update issue state only after verified integration/acceptance per project policy.

## Local runtime isolation planning

Use the installed workspace helper to obtain task-local paths and check explicit ports:

```sh
python3 .engineering/bin/workspace.py --repo . --branch feat/101-cards --runtime --port APP=18081
```

The JSON `env` object contains a per-worktree runtime directory in Git metadata, a SQLite path, a process namespace label, and requested `EW_PORT_*` values. Paths and namespace differ between worktrees and independent clones; they are local and must not be published as shared metadata. The application must explicitly consume these variables, create its own directory, and bind the requested IPv4 loopback TCP port. The port check is a snapshot, not a lease: startup must handle bind failure. No process is launched or killed, no database is created, and no cleanup is performed. External database servers, UDP/IPv6, container isolation and owned-resource lifecycle still require project adapters.

### Foreground runtime execution (POSIX)

```sh
python3 .engineering/bin/workspace.py --repo . --branch feat/101-cards --runtime --port APP=18081 --run python3 app.py
```

Explicitly selected trusted commands run in the selected worktree with its runtime environment and a per-worktree advisory flock. Concurrent cooperative launches fail closed. A private supervisor reports the command's exit status before the runner reaps the process-group leader. Normal exit, timeout and interruption trigger TERM followed by KILL for that group only; the runner checks that no live group members remain before reporting success. This works with Python 3.10+ on Linux/macOS and requires exclusive child reaping (default SIGCHLD, no external waiters). A descendant that changes process group or session is outside this cleanup scope. The lock descriptor is closed on exit; the lock file is intentionally retained. The child receives the lock descriptor so it may retain ownership if the launcher exits, provided it does not close inherited descriptors. Do not daemonize, delete the lock file, or remove a running worktree. No shell is invoked by the launcher. This does not sandbox the application, authenticate ownership, supervise detached descendants, reserve ports, or safely reclaim arbitrary processes or database files. Persistent runtime data is preserved.

For recovery diagnostics, run `python3 .engineering/bin/workspace.py --repo . --branch feat/101-cards --runtime-status`. The POSIX foreground lock reports `not_initialized`, `busy`, or `idle` without creating or deleting files. Idle is not proof that detached or non-cooperative processes have exited; never use this snapshot alone to authorize cleanup or worktree removal.

## Known limitations and operational security
Trusted repository only; local Git hooks/filters/config may execute code. No automatic dependencies or third-party hooks, no server-side fencing or authenticated agent identity, no hard protection against holders of equivalent credentials, no auto-retry of ambiguous external mutations. Cross-ref atomic push works only on supporting remotes; fail closed otherwise. Tests simulate independent clones on local bare Git, not separate physical machines. GitHub API/Actions templates need real sandbox validation, native plugin packaging and GTR/Commitlint adapters are deferred until audited. Runtime path planning, IPv4 loopback port probing and cooperative foreground execution are available; external resource cleanup, detached process supervision and application integration remain project-specific. No automatic hotfix backport, registry migration, version freeze, status automation or task cleanup. For full production, finish the acceptance checklist in ROADMAP.md.
