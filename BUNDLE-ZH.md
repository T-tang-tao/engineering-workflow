# 版本安装包（候选）

在可信源码 checkout 中运行：

```sh
python3 build_bundle.py --repo . --version v1.0.0 --head-sha FULL_REVIEWED_COMMIT --output /tmp/engineering-workflow-v1.0.0.zip
```

构建器只从精确 Git commit 的允许列表读取普通文件；不读取工作区未提交改动，不打包 .git、环境变量、任意项目文件、依赖缓存或第三方源码。必须包含全部安装模块，否则拒绝构建。ZIP 固定顺序、时间、权限及存储方式，内含文件 SHA-256 清单，输出另有整包 SHA-256。不覆盖已有包。解包到新的可信目录，再使用 install.py；不要从未经审查的候选执行代码。

本命令不授权发布，不写远端，不创建 tag，也不签名。正式发布前必须核实版本、固定源码、许可证、完整 CI、独立审核及人工验收。没有 LICENSE 时只标记缺失，不替维护者选择许可。候选版本标识不代表已正式发布。
