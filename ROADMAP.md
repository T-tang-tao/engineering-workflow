# V1 delivery status — 0.3.0 pilot, not production complete

| Task | Actual delivery | Remaining acceptance |
|---|---|---|
| EW-001 upstream | Qubernetic/Superpowers workflow ideas referenced; native Git for tested transaction protocol | Pin/audit upstream source and licenses; GTR and Commitlint integration not executed |
| EW-002 policy and versions | Shared schema-1 registry; atomic version creation; multiple versions | Freeze/retire, migration, backport and policy upgrade |
| EW-003 task resolver | Existing Issue/branch, explicit new Issue/slug/version, isolated local experiment | Semantic dedupe and local-to-formal migration; actual Agent integration |
| EW-004 multi-machine claim | CAS registration/claim/atomic publish; dual clone tests | Real GitHub atomic push support, authenticated identity, authorization/fencing independent from shared write credentials |
| EW-005 workspace | Git Worktree create, resume, dirty preservation | GTR adapter, host-managed worktree, port/database/process isolation |
| EW-006 handoff | Atomic handoff, published SHA check, stale marker rejection | Real physical devices, safe external runtime-state transfer, authorized recovery procedure |
| EW-007 PR gate | gh adapter (mock tested), event-based task/explicit version route check, per-base CI status template | Deploy CI, verify actual status semantics and Rulesets; prevent untrusted metadata updates; Commitlint and independent test gate |
| EW-008 release | Ancestry verification for registered tasks and explicit version promotion policy | GitHub issue-state lifecycle, actual release, human acceptance, dev-to-master/hotfix backport, version freeze |
| EW-009 distribution | Additive project installer; shared Codex/Claude Skills and instructions fragment | Test actual hosts; native marketplace packaging, safe upgrades and pinned upstream dependencies |
| EW-010 testing | 39 local tests initially, see latest TEST-RESULTS.txt for exact count | Real GitHub, independent credentials/machines, workflow run and permissions, review/merge gates |
| EW-011 pilot | Standalone bundle | Create dedicated GitHub sandbox/repo, then optional real project trials |

## Production stop conditions
Do not label V1 complete until independent GitHub sandbox runs prove: branch and claim transactions work or fail closed; direct task push cannot bypass required merge checks; stale state cannot authorize a merge; independent credentials and protected registry/authorization service prevent arbitrary claim changes; actual Codex/Claude discovery and execution; environment isolation appropriate to target project; stable release is gated by tests and human approval. Current implementation is cooperative and cannot guarantee strict distributed mutual exclusion against clients sharing credentials.

Use a dedicated repo first. Create one integration branch `version/v1.0.0` from the chosen stable branch; assign each implementation task a child branch/PR to that version. Do not modify DSH Workbench or AI Trading OS until explicit pilot approval.
