# Upstream review and provenance

No upstream plugin code has been copied or bundled in this pilot. Current implementation is based on Git plumbing and original Python adapters; the upstream choices below are candidates/reference designs, not installed dependencies.

- Qubernetic: https://github.com/qubernetic/git-workflow-agent-skill — Epic/version task structure and conventions; no whole-skill import. Full fixed-revision license and hook/script audit pending.
- Superpowers: https://github.com/obra/superpowers — worktree safety and task finish concepts; no code imported.
- CodeRabbit GTR: https://github.com/coderabbitai/git-worktree-runner — future workspace adapter candidate. Native Git intentionally retained for exact SHA and protocol tests. GTR executable hooks and copy operations require audit/explicit trust; no install performed.
- Commitlint: https://commitlint.js.org/ — selected candidate for actual commit policy; not integrated in this pilot. Conventional Commits guidance is currently in the Skill only.
- GitHub CLI: https://cli.github.com/ — explicit `gh` adapter, mocked in local tests; install/authentication by maintainer. GitHub Actions checkout reference pinned in template; verify upstream pin before use. No third-party code was executed in the CI template locally.
- GitHub Rulesets: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets — required check and protection configuration is a deployment responsibility.
