# Oneiroi

**一个人管理一支 Agent 团队。** 先把目标、仓库和验收条件交给 PM，让它提出需要哪些人。成员直接交换证据，受影响的领域独立评审。你可以调整阵容、检查分歧，或叫停不再成立的决策。

[组织运行图解](oneiroi/docs/organization.md) · [25 个组织场景](oneiroi/docs/scenarios.md) · [架构和目录](oneiroi/docs/architecture.md) · [上游 Orca 说明](README.upstream.md)

![Oneiroi 组织总览，展示每个成员的职责、评审与任务](oneiroi/docs/overview.png)

## 先跑一次

需要 Python 3.10 或以上。团队服务只用标准库。本地示例不需要模型账号。

```sh
git clone --depth=1 --filter=blob:none --sparse https://github.com/traderSimon/Oneiroi.git
cd Oneiroi
git sparse-checkout set oneiroi
python3 oneiroi/app.py --open
```

打开 [本机工作台](http://127.0.0.1:19827/)，进入「会议室」里的重复发货示例。点「体验第二轮评审」，查看修订后是否还存在异议。发布决策，再到「统一订单事件编号」暂停上游依据。回到原议题，检查交付是否冻结。这个演练使用预设意见。

### macOS App

在 macOS 13 以上安装 Command Line Tools 和 Python 3.10+ 后，可在仓库根目录构建原生精简客户端。用仓库外的路径保存应用。

```sh
bash oneiroi/macos/build.sh
open ../Oneiroi.app
```

客户端用 Swift、AppKit 和 WKWebView 实现，内置相同的团队服务和图解。使用本地 ad hoc 签名，没有 Apple 公证。它适合试用组队、会议、知识和任务，完整的代码编辑、终端与工作树功能留在 Electron 桌面端。

### 基于 Orca 主程序的改造

本仓库直接派生自 [stablyai/orca](https://github.com/stablyai/orca)。[主进程](src/main/index.ts)启动内置的[本机服务](src/main/startup/oneiroi-service.ts)，[原生标题栏](src/renderer/src/app-shell/chrome/TitlebarLeftControls.tsx)增加了[项目团队入口](src/renderer/src/app-shell/OneiroiTeam.tsx)。选中本地 Git 仓库后点团队图标，再点「交给 PM 组队」即可带入项目名称与本机路径。程序标识、开发目录及打包资源分开配置，关闭了上游二进制自动更新。无需安装插件。

完整 Electron 开发需要完整检出和上游构建工具链。若从上述稀疏克隆开始，先运行 `git sparse-checkout disable`，再按 [上游开发指南](README.upstream.md) 安装依赖。该分支仍保留上游 CLI 名称和部分文案。预览版未完成全量 Electron 构建和跨平台验证。

## 创建真实项目

1. 在「组织总览」点 **让 PM 组队**。输入项目目标、约束和验收条件。可以选择已有本地 Git 仓库。
2. 使用已登录的 Codex 或 Claude Code CLI。默认允许 PM 直接建队并发起启动议题。取消勾选即可先编辑人选、职能和启动议题。选择手动组队可离线使用。
3. 在「会议室」选择 **召开会议**。PM 可拆任务并选择一至三名专业评审。先各自评估，有异议时再交叉回应一轮。收齐反馈、无人要求修改且至少有一人同意，才允许用户或 PM 通过工具发布。
4. 在「PM 跟进」处理阻塞。生效决策进入知识库，交付证据与模型会议纪要自动保存为草稿。决策失效时沿明确引用关系暂停下游，重新评审后逐项恢复。
5. 点成员卡查看身份、当前任务及 MCP 配置。每个外部 Bot 用自己的项目与成员 ID。接入[其他 Orca 实例](oneiroi/orca/README.md)时另有插件可用。

![同一份提案下的定向提问与异议](oneiroi/docs/meeting.png)

## 数据和能力边界

- 身份和任务存放在 `~/.local/share/oneiroi/projects/<项目 ID>/`。可设置 `ONEIROI_HOME` 指向其他目录。用全新目录启动 `python3 oneiroi/app.py --empty` 可跳过演示议题。
- 适用于单个可信本机操作者。仅监听回环地址，MCP 角色是协作约定，同一系统用户能读取本地数据。不要将端口转发到公网。
- 主动调用模型会使用已登录 CLI 的额度。PM 组队发送名称、说明和可选的受跟踪目录摘要。讨论会发送本项目目标、成员职责、提案、相关消息和已选决策。输入材料请先移除敏感内容。
- 模型按次启动，会议只做分析和记录。登记任务不会自动编码、部署、撤销生产变更或唤醒休眠 Bot。接入了 MCP 的实际编码 Agent 可主动读取任务和回填证据。
- 项目关联和 PM 组队不会在源仓库里写入文件。真实仓库依赖仍需领域成员主动报告，系统只自动冻结显式依赖。
- 已在 Apple Silicon 上试跑精简客户端和 Codex。Claude Code 适配使用隔离参数，实际可用性取决于本机 CLI 版本与授权。

## 验证

```sh
cd oneiroi
python3 -m unittest discover -v
python3 orca/test_plugins.py -v
```

演练含并发交付、成员交接、身份隔离、依赖暂停与 33 个身份的消息范围。离线测试使用临时数据库和确定的模型回复，身份数量不等于并行模型数量。

## 许可

上游代码保留 [Lovecast Inc. 的 MIT 许可](LICENSE)。新增团队模块采用 [MIT 许可](oneiroi/LICENSE)。本项目独立维护。
