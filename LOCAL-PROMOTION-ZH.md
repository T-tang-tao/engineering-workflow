# 实验任务转正式任务

先为已确认的需求创建或注册正式 Issue，明确版本与分支，认领后获取 claim SHA。不要直接推送 experiment/*。在停止旧实验执行者、提交全部需要保留的改动、审核实验 HEAD 后，从实验 worktree 运行：

```sh
python3 /trusted/install/.engineering/bin/eng.py promote-local --issue 101 --version v1.0.0 --claim-sha CLAIM_SHA --head-sha REVIEWED_FULL_SHA --path /path/to/formal-worktree --confirm-stopped
```

仅创建一个正式任务 worktree，从指定实验 HEAD 开始；保留实验原分支及工作区，不写远端。要求目标任务无现存发布/交接检查点，且实验包含当前版本 HEAD。不自动合并、rebase 或复制 ignored 文件、运行时状态和秘密。若版本推进，显式协调后再审查新 HEAD。然后在正式工作区测试并按常规 publish、pr-open 流程推进。遇到部分成功或状态变化，先 status 检查，不自动删除。
