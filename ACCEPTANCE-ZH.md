# V1.0 验收分层与证据要求

## 可自动复现的本地沙箱

运行 `python3 -m unittest discover -s tests -v`。单独运行安装后端到端场景：
`python3 -m unittest discover -s tests -p test_acceptance.py -v`。

新增场景在临时目录创建 bare origin、两个独立 clone 和多个 worktree，使用实际安装的 CLI，覆盖任务入口、版本冲突、同机多任务、多版本并行、重复认领、交接后旧执行者拒绝、重新启动、发布、保留祖先的 merge commit、分阶段版本验证及 main 不变。测试不连接外部仓库，不执行宿主 Agent，不使用真实身份；Git commit 作者不是鉴权身份。

## 正式发布前必须分别收集的证据

| 环境 | 验收内容 | 证据 |
|---|---|---|
| 集成分支 | 全量回归，包含所有已合并任务 | 精确 commit SHA、CI run/job、失败与修复记录 |
| 独立 GitHub 沙箱 | 真实 PR、错目标、陈旧 SHA、atomic push、Rulesets、禁止绕过 | 仓库及 PR 链接、规则配置、正反例日志 |
| 双独立账号与设备 | 竞争认领、交接、旧执行者拒绝、失联恢复 | 脱敏身份标识、操作序列、检查点 SHA |
| Codex 与 Claude Code 宿主 | 安装发现、任务入口、升级、卸载、自定义文件保留 | 各宿主版本、操作和结果 |
| 运行环境 | 端口、进程、数据库、文件等隔离 | 实际目标项目场景记录 |
| 发布与安全 | 许可证、敏感信息检查、文档、回补、独立审核和人工验收 | 审核记录、固定版本、验收结论及发布授权 |

未执行的环境不能记录为通过。本文件是验收规范，不是通过证明。沙箱测试中的本地 merge 不代表真实 GitHub PR 审核或规则生效。任何阻塞项留在对应 Issue，全部 P0 关闭且人工验收通过后才提出 main 发布 PR。

## 跨 PR 集成预演

`tests/integration-preview.json` 固定七个功能 PR 的 head SHA 及版本基线。验收分支上的 CI 使用只读权限，在 runner 临时 detached worktree 中按 PR #11–#18 顺序执行 merge commit 并运行全量回归。任何 pin 或版本基线变化、冲突、测试失败都会阻止预演通过；须重新审查并刷新 pin。预演不推送任何引用，也不替代独立审核或正式版本分支的 CI。
