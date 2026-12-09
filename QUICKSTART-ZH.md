# Engineering Workflow 0.3.0｜受控试用版

这套包包含独立 Python CLI、Codex/Claude Code 项目 Skill、项目安装器、GitHub PR 路由检查模板和真实本地 Git 集成测试。当前不是正式生产版，也不是两个平台的原生 Marketplace 插件。

## 1. 先用独立测试仓库

要求：Python 3.10+、较新版本 Git、可写可信 origin（支持 atomic push）。GitHub Issue/PR 操作需要自行安装并登录 `gh`，不要在日志或命令中填写访问令牌。先准备一个带 `master` 或 `main` 的测试远端及本地 clone，勿直接安装到正在开发的业务仓库。

解压包，在包目录执行：

```sh
python3 -m unittest discover -s tests -v
python3 install.py --repo /绝对路径/测试仓库
```

如果要在 GitHub 专用测试仓库评估 CI，安装时添加 `--with-ci`。安装器不会覆盖已存在但内容不同的文件，不自动提交、安装第三方脚本、修改规则或启用 Git Hooks。检查 `.engineering`、`.agents/skills`、`.claude/skills`，把 `.engineering/AGENTS.fragment.md` 中的规则人工合入现有 AGENTS.md，避免覆盖原有内容。通过受信任维护者审查提交这些文件。正式开启版本前，确保基础分支上已包含安装文件。

## 2. 初始化与版本创建（仅一次）

在测试仓库根目录创建一个明确的初始化 JSON 文件（例如 `/tmp/ew-init.json`，Windows 用适合的路径）：

```json
{"protected":["master"],"versions":{},"tasks":{}}
```

如果稳定分支叫 main，就把 master 全部换成 main。如果还需要 dev，则把它列为 protected。不要凭猜测指定分支。

```sh
python3 .engineering/bin/eng.py registry-init --config /tmp/ew-init.json
python3 .engineering/bin/eng.py version-create --version v0.1.0 --source master
```

这个命令会原子创建版本分支和共享登记。多机均从同一个 origin 获取数据。每次只初始化一次，另一台机器不能重复初始化。

## 3. 实际交给 Agent 的提示词

> 使用项目内 engineering-workflow Skill 开发 GitHub Issue #101。读取共享 registry，确认所属版本和目标分支，认领并创建独立工作区。保留现有工作目录的所有改动。完成测试并提交后，通过 eng publish 发布任务分支，通过 eng pr-open 向登记的版本分支提交 PR。不要直接推送稳定分支或自动合并。如果该 Issue 还没有登记，先检查目标版本是否明确，再登记，不得猜测。如果已被其他机器认领，停止并报告。

你也可以直接说「为 v0.1.0 增加卡片筛选功能」。Agent 通过 `issue-create` 建立 GitHub Issue 并登记任务；如果多个版本都可能适用，必须先确认。已有 Issue 使用 `register-issue`，已有分支使用 `resolve --branch`；本地实验通过 `start --local` 隔离，不自动发布。

## 4. 多机、交接、验证

机器 A 和机器 B 可以同时认领同一版本中的不同任务，也可同时开发不同版本。每台机器同一仓库的多个 Agent 应使用独立 Worktree。任务交接前停止旧执行者，确保代码通过 `publish` 同步，然后运行 `handoff`（明确接收者和交接说明），新机器获得新的 claim SHA 后启动或恢复。SHA 是并发标记，并非密码。网络异常不要盲目重试；查询 `status` 再处理。完整命令及安全边界见 PILOT-GUIDE.md。

`version-verify` 检查任务提交是否包含在版本分支中；需采用保留提交祖先关系的合并方式并在验收前保留任务分支及记录。它不能替代项目 CI、代码审核和人工验收。GitHub CI 模板需维护者在所有受保护目标分支审查安装，并按每个目标分支要求对应的 `engineering/route/<branch>` 状态；发布目标需要在可信目标分支的 release-policy.json 中显式配置。当前模板未部署，状态不是不可绕过的授权机制。

## 5. 已知边界

- 本地集成测试使用独立 clone 与临时 bare 远端；不是真实 GitHub 多机验收。
- GitHub `gh` 的 Issue/PR 流程使用模拟测试，未执行真实写入；CI 模板未实际部署。
- 所有持有同等远端 Git 写权限的人仍可绕过协作协议，必须增加受信任的授权/写入服务或权限隔离才能实现强制保护。
- 先使用原生 Git 实现精确 SHA 与原子更新，尚未实际集成 GTR、Commitlint 或审计/安装第三方插件。工作区只隔离代码，不自动隔离端口、数据库和进程。
- 不自动合并、发布、关闭 Issue、删除任务分支或接管异常任务。原生平台插件安装、真实设备测试、升级、回补、版本冻结仍待完成。
