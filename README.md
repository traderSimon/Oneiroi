# Oneiroi

**给一个长期协作的 Agent 团队交代目标。** 你决定产品方向和授权。PM 兼任技术负责人，组织分工、决定技术取舍并验收。架构师独立检查重大变更。成员直接沟通，在各自的 Git 分支上开发，遇到系统性分歧再召集短会。

由 [@traderSimon](https://github.com/traderSimon) 发起并维护。Oneiroi 在 [Orca](https://github.com/stablyai/orca) 的代码基础上开发，保留上游提交历史，在自己的仓库中独立发布。

[组织运行图解](oneiroi/docs/organization.md) · [25 个组织场景](oneiroi/docs/scenarios.md) · [架构和目录](oneiroi/docs/architecture.md) · [上游 Orca 说明](README.upstream.md)

## v0.7 本机试用

准备好本机 Git，登录 Codex CLI。在空白的「新建团队」页选择 Codex，依次点「试用双仓回测」「准备本地样例」。应用会生成两个本地 Git 仓库，包含八天合成价格和两个待实现的函数。无需提供交易账户或真实代码。准备样例不调用模型。核对项目目标、模型和分支授权后，点「让 PM 组队」才会开始使用 Codex 额度。

- 在「直接对话」选择 PM 或员工，查看公开进度和回复。选择「交给 PM 执行」才会新建任务。切换项目、停止回复和重新打开应用都会保留已保存的记录。
- 在「团队总览」检查谁在工作、谁在等前置交付。重大改动会经过独立复核，联合验证发现实现缺陷时可带着原失败用例退回对应开发。
- 在已核验的交付上点「继续迭代」，从本地提交接着做。「知识库」自动索引目标、技术方案、代码路径、交付说明与踩坑记录，团队也能通过 MCP 查询。

[真实试用记录与边界](oneiroi/docs/dogfood-v0.7.md) · [分支和联测规则](oneiroi/docs/git-branches.md)

![Oneiroi 的 PM 组队对话](oneiroi/docs/start.png)

**[试用多仓库项目](oneiroi/docs/repositories.md)** · [PM 提问示例](oneiroi/docs/question.png) · [团队总览](oneiroi/docs/overview.png)

**[员工在 Git 分支上开发](oneiroi/docs/git-branches.md)**。在「团队总览 → 开启分支开发」核对仓库和本机提交。成员各自在独立副本中改代码、复测并交付本地分支。PM 看差异，QA 可载入多位同事的提交联调。工作台保留你当前的分支和未提交改动，不自动合入或推送。

**[PM 自主推进与同事直接交流](oneiroi/docs/autonomy.md)**。给 PM 一个想法，成员在会外就能交流信息、查阅同事提交的样例，遇到分歧再邀请相关人讨论。PM 负责修订、复核与交付跟进。已有团队可在原议题点「交给 PM 推进」，升级本身不会启动模型。

一个团队可以同时处理两个议题。两个名额都在使用时，新想法按提交顺序排队，空出名额后自动开始。团队总览会显示排位、当前岗位、本次调用用时、最近的进展和等待回执的时间。

你可以[逐人设置模型、推理强度和持续模式](oneiroi/docs/pm-controls.md)，也可授权 PM 动态增减人员、调整未锁定员工的模型与推理强度。

## 项目来源与致谢

感谢 **[Orca 团队和所有贡献者](https://github.com/stablyai/orca/graphs/contributors)** 开源桌面工作区、终端、Git 工作树和 Agent 运行环境。感谢 Lovecast Inc. 以 MIT 许可开放这些代码。

Oneiroi 从 [Orca 的这次提交](https://github.com/stablyai/orca/commit/3e93a580ec8d10c747956718ca78942fe4e7f61d) 分叉。[首批改动](https://github.com/traderSimon/Oneiroi/commit/c197bb802c58771260f26cad85907f32019e6287) 增加了 PM 组队、长期身份、领域评审、决策复核、团队知识库、MCP 工具和 Mac 试用客户端。

| 位置                                         | 与 Oneiroi 的关系                                                                                |
| -------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| 项目根目录的 `src/` 和 `config/`             | 继承上游的桌面端，并在主进程、标题栏、服务生命周期和打包配置中接入团队功能。                     |
| [`oneiroi/`](oneiroi/app.py)                 | 本项目新增的团队服务、交互界面、MCP 适配器与组织文档。它是同一仓库内的一个模块。                 |
| [`oneiroi/macos/`](oneiroi/macos/main.swift) | 用 Swift 编写的精简客户端。它与 Electron 版共享团队服务，可以单独构建。                          |
| [`oneiroi/orca/`](oneiroi/orca/README.md)    | 供其他 Orca 实例使用的可选连接器。面板改编自上游示例，保留[原许可](oneiroi/orca/panel/LICENSE)。 |

## 先跑一次

需要 Python 3.10 或以上。关联仓库需要 Git。团队服务只用标准库。本地示例不需要模型账号。

```sh
git clone --branch feat/workbench-delivery --depth=1 --filter=blob:none --sparse https://github.com/traderSimon/Oneiroi.git
cd Oneiroi
git sparse-checkout set oneiroi
python3 oneiroi/app.py --open
```

打开 [本机工作台](http://127.0.0.1:19827/)，进入「议题与会议」里的重复发货示例。点「体验第二轮评审」，查看修订后是否还存在异议。发布决策，再到「统一订单事件编号」暂停上游依据。回到原议题，检查交付是否冻结。这个演练使用预设意见。

### macOS App

在 macOS 13 或以上版本安装 Command Line Tools 和 Python 3.10+ 后，可在仓库根目录构建原生精简客户端。用仓库外的路径保存应用。

旧版仍在工作时，可以构建独立的 **Oneiroi 试用.app**。试用版使用 `127.0.0.1:19828` 和 `~/.local/share/oneiroi-trial/`，不会自动导入旧团队或接管正在运行的任务。退出后再次打开试用版可继续使用试用项目。两个版本使用本机已登录的模型账号，调用会消耗同一账号的额度。建议先用内置样例，避免把同一仓库同时交给两个版本。

```sh
bash oneiroi/macos/build.sh --trial
open "../Oneiroi 试用.app"
```

标准版使用 `127.0.0.1:19827`。如果提示「另一个版本的 Oneiroi 正在运行」，先保存工作、确认任务已经交付或暂停，再按 ⌘Q 退出旧版。如果提示「检测到其他版本的团队服务」，先退出占用该端口的旧服务，再打开新版本。

```sh
bash oneiroi/macos/build.sh
open ../Oneiroi.app
```

默认构建优先查找本机已安装的 `gh`。如需在应用内打包 GitHub 官方 CLI，请先从[官方发布页](https://github.com/cli/cli/releases)下载并核对目标架构的压缩包，再用 `ONEIROI_GH_DIR=/解压后的目录 bash oneiroi/macos/build.sh` 构建。该目录应包含 `bin/gh` 和 `LICENSE`。

客户端用 Swift、AppKit 和 WKWebView 实现，内置相同的团队服务和图解。使用本地 ad hoc 签名，没有 Apple 公证。它适合试用组队、会议、知识和任务，完整的代码编辑、终端与工作树功能留在 Electron 桌面端。

### 基于 Orca 主程序的改造

本仓库直接派生自 [stablyai/orca](https://github.com/stablyai/orca)。[主进程](src/main/index.ts)启动内置的[本机服务](src/main/startup/oneiroi-service.ts)，[原生标题栏](src/renderer/src/app-shell/chrome/TitlebarLeftControls.tsx)增加了[项目团队入口](src/renderer/src/app-shell/OneiroiTeam.tsx)。选中本地 Git 仓库后点团队图标，再点「交给 PM 组队」即可带入项目名称与本机路径。程序标识、开发目录及打包资源分开配置，关闭了上游二进制自动更新。无需安装插件。

完整 Electron 开发需要完整检出和上游构建工具链。若从上述稀疏克隆开始，先运行 `git sparse-checkout disable`，再按 [上游开发指南](README.upstream.md) 安装依赖。该分支仍保留上游 CLI 名称和部分文案。预览版未完成全量 Electron 构建和跨平台验证。

## 创建真实项目

1. 点「新建团队」，交代项目目标、约束和验收条件。在「添加仓库」一次粘贴多个 HTTPS、SSH 地址或本地 Git 路径。保存后可跨仓检索、引用代码。已有项目可从团队总览管理仓库。
2. 选择本机已登录的 Codex 或 Claude Code。PM 会说明关键取舍，必要时先提问。你可以直接回复，或选择「交给 PM 决定」。关闭「自动建队」能先查看提案和调整成员。等待期间可切换页面、查看进度或停止。遇到网络问题可保留需求重试，也可以离线手动分工。
3. 新建 Codex 团队默认开启「PM 自主推进」，建队后开始处理启动议题。后续点「提个想法」。局部且可逆的单项工作可直接执行。需要独立评审时，PM 收齐反馈、没有修改请求且至少一人同意后，可发布内部决定并开始分工交付。只需评审和纪要时，可单独用「单次会议」。
4. 「团队消息」支持无议题的直接交流和定向答复。「PM 跟进」列出需要判断或补证的事项。生效决策进入知识库，交付证据和单次会议纪要保存为草稿。决策失效时沿明确引用关系暂停下游，重新评审后逐项恢复。
5. 点成员行查看身份、当前任务及 MCP 配置。`pm`、`dev-web`、`dev-api`、`qa` 等成员按职责命名，每个项目单独组队。每个外部 Bot 用自己的项目与成员 ID。接入[其他 Orca 实例](oneiroi/orca/README.md)时另有插件可用。

![同事之间直接提问、答复和通知成果](oneiroi/docs/team-messages.png)

## 数据和能力边界

- 身份和任务存放在 `~/.local/share/oneiroi/projects/<项目 ID>/`。每个数据目录同时只运行一个服务。并行体验请设置独立的 `ONEIROI_HOME` 和 `--port`。用全新目录启动 `python3 oneiroi/app.py --empty` 可跳过演示议题。
- 适用于单个可信本机操作者。仅监听回环地址。新建团队为每个成员分配独立 MCP 凭据，本机服务核对项目和成员。相同操作系统账号仍能读取本地数据。不要将端口转发到公网。
- 主动调用模型会使用已登录 CLI 的额度。PM 组队发送名称、说明、问答、仓库名和受跟踪目录概览，以及你选择的代码摘录。讨论还会发送本项目目标、成员职责、提案、相关消息和已选决策。外部 MCP 成员的代码检索默认关闭。输入材料请先移除敏感内容。
- 自主推进使用 Codex，每次启动或继续最多 24 次模型调用。组队、单次会议和会外定向答复单独计算。普通消息只投递，定向问题按收件人设置调用一次。持续模式仅对当前调用生效。可停止运行或在「模型与权限」收回权限。
- 成员可提交说明、代码草案、补丁或测试文件。只读检索需单独授权。工作台会记录提交、核验和返工，无法运行代码或验证外部结果时标为「待外部验证」。接入 MCP 的编码 Agent 可以读取文件、确认接手、在自己的权限范围内执行并回填证据。
- 仅关联仓库不会修改代码。开启分支开发后，可信仓库的已提交源码和工具输出可能发送给 Codex，任务会在临时副本中执行命令并在关联仓库创建本地分支。远程仓库会浅克隆到单独的本机目录，不会自动推送。GitHub 登录需要你在官方页面确认，未获仓库访问权限时仍需管理员授权。真实仓库依赖仍需领域成员主动报告，系统只自动冻结显式依赖。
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
