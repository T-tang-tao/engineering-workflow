# 失联恢复（已发布检查点）

仅在维护者确认旧执行者已经停止、并接受未发布改动可能无法恢复后，使用可信安装目录中的 CLI。先运行 status，核实当前 claim SHA 和已发布/交接 checkpoint SHA，人工检查任务分支和远端状态。

```sh
eng recover-claim --issue 101 --claim-sha CURRENT_FULL_SHA --checkpoint REVIEWED_FULL_SHA --recipient machine-b/session-b --notes '旧执行者已停止，检查点已审查' --confirm-stopped-and-unpublished-loss
eng start --issue 101 --claim-sha NEW_SHA --path /absolute/new-worktree
```

此操作无需旧工作区，仅 CAS 更新认领记录，保留已发布记录、父提交和任务分支。不修改旧设备，不自动清理、不回滚、不恢复未提交或未发布文件。未有远端检查点的任务需单独协调；远端分支与记录不一致时拒绝接管。若提示 claim 已更新但快照变化，先 status 检查，禁止盲目重试。确认标志是操作员声明，不是旧进程停止的技术证明；共享写凭据无法强制身份隔离。真实独立身份/远端保护仍须验收。
