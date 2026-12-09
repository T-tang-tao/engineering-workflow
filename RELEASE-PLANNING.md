# Release planning — read-only increment

Run the trusted version of release_plan.py from the distribution checkout, not a candidate PR's unreviewed code.

- Hotfix: `python3 release_plan.py --repo /path/to/repo hotfix --stable main --commit FULL_SHA`
- Release evidence: `python3 release_plan.py --repo /path/to/repo release --version v1.0.0 --target main --head-sha FULL_SHA --policy /trusted/release-policy.json`

The hotfix planner checks exact ancestry in every registered version. A non-ancestor is flagged for manual backport review; a semantically equivalent cherry-pick may already exist. Use registered task branches and independent PRs, never cherry-pick directly into a shared version branch. The release planner checks the explicitly allowed target, exact candidate SHA, registered task integration, and that stable history is already contained in the candidate. It refuses a stale candidate or unreconciled hotfix. An already-identical target is not a reason to publish again.

Both commands are read-only remote snapshots (local Git fetch objects may change), not a durable freeze, authorization, CI attestation, merge, tag, or release. The registry/branch snapshots must still be revalidated at acceptance. Use trusted current CI, independent review, real host acceptance, issue closure checks and explicit human approval. The policy path must come from the trusted base; the caller is responsible for that provenance. Freeze/retire, conflict resolution, authenticated acceptance and actual release remain outstanding.
