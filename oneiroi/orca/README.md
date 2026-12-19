# 在 Orca 中使用 Oneiroi

侧栏和岗位工具可以独立使用。以下命令都从包含 `app.py`、`team_mcp.py` 和 `orca/` 的 Oneiroi 目录执行。

| 目录                                  | Orca 最低版本 | 用途                                                                                                 |
| ------------------------------------- | ------------- | ---------------------------------------------------------------------------------------------------- |
| `orca/panel/`                         | 1.4.246       | 在原生侧栏查看当前工作区的 Agent，优先显示等待回应或受阻的成员。点击按钮在本机浏览器中打开团队工作台 |
| `orca/generated/<项目 ID>/<成员 ID>/` | 1.4.276       | 经 Orca 的 `contributes.mcpServers` 注册一个项目成员的 stdio 服务，给指定会话提供团队工具            |

## 先试侧栏

1. 执行 `python3 app.py`，保留该进程。默认地址是 `http://127.0.0.1:19827`。
2. 在 Orca 桌面端进入 **Settings → Plugins → Turn on plugins → Development folders…**，添加仓库的 **`orca/panel`** 目录，核对并启用。插件标识为 `local.oneiroi-desk`。
3. 在右侧栏打开 **Oneiroi**。试着切换工作区，勾选「只看待处理」，再点击「打开团队工作台」。首次打开本机网址时，Orca 可能会要求确认。浏览器版 Orca 请手动在运行工作台的电脑上打开显示的地址。
4. 自定义端口时，例如 `python3 app.py --port 19830`，在该插件设置里将端口改成 19830，再点面板的「刷新」。

面板使用 `workspace:read` 和 `agent:read` 读取当前工作区、任务标题与状态，使用 `settings:own` 读取端口。Orca 限制沙箱网页直接联网。这里借助 `shell.openExternal` 打开本机工作台，不向工作台发送 Orca 的终端内容、任务或会话记录，也不会把桌面 Agent 状态视为团队的评审结果。

## 为项目成员启用 MCP

可以先试示例项目 `demo` 的 QA 岗位。确认当前电脑的 Python 解释器和仓库位置可以长期使用，再运行生成器。

```sh
python3 orca/build_plugins.py --project demo --role qa
```

将打印出的 **`orca/generated/demo/qa`** 目录单独添加到 **Development folders…**。检查命令是否指向本地的 `team_mcp.py --project demo --role qa`，再批准。进入 **Settings → MCP servers → From plugins**，找到 `oneiroi-demo-qa`，核对启用的 Agent 和工作区。建议先限制到一个测试工作区，关闭 **Workspaces added later**，再开启新的终端会话。已有终端会保留启动时的工具集。

在新会话里试一句「请用 oneiroi-demo-qa 的 my_tasks 读我的岗位和待审议题，只检查，不写入」。返回的 `project` 应为 `demo`，`role` 应为 `qa`。评审前用 `discussion_read` 读取当前版本，提交评审时传入实际阅读过的版本。发现版本变化要重新评估。

### 换成自己的项目

先在 Oneiroi 工作台创建项目并指定成员。把下面的示例 ID 换成该项目与成员的实际 ID。成员 ID 由项目定义，可能与示例中的岗位不同。

```sh
python3 orca/build_plugins.py --project p-0123456789
python3 orca/build_plugins.py --project p-0123456789 --role pm --role writer
```

第一条为这个项目的所有成员分别生成插件，第二条只生成两个指定成员的插件。将**各成员目录**分别加入 Orca。生成器把项目 ID 和成员 ID 固定在启动参数里，工作台切换项目不会改变已启动的 Bot。每次调用都会携带 `X-Oneiroi-Project` 请求头，接收方、任务负责人和可选评审者只来自该项目。用 `my_tasks` 返回的 `project`、`role` 与 `roster` 核对身份及成员清单。

手动配置时可用 `ONEIROI_PROJECT` 指定项目。生成器和适配器都优先使用显式的 `--project`，未指定且没有环境变量时使用 `demo`。两个项目可以各有一位 `pm`，服务名称会带有不同的项目 ID。请按工作区与成员分配插件，避免把示例项目工具交给真实项目的 Bot。

**主机和 Bot 的范围不同。** 主机 MCP 默认不提供给 Bot。打开 Bot 的 **Tools → Your MCP servers** 会让它获得符合主机策略的一组服务。若同一主机上有多个岗位，请勿把所有岗位的工具同时交给一个 Bot。需要逐个指定时，保持此开关关闭，改用 [Bot 专属 MCP](https://orca.dev/docs/bots/connectors) 逐个添加对应清单中的 command、args、env。每个岗位工具只固定调用身份，具有同一本机账户访问权的程序仍能读取共享数据。这里只适合单一可信操作者。

## 其他岗位、地址和凭据

- 生成器只创建本地清单。更新项目成员后请重新生成、检查清单并重启对应会话。撤销旧岗位时，在 Orca 中移除对应开发目录。若使用 `--output`，请为每个项目选用不同的输出目录。
- 已创建的团队从 `projects/<项目 ID>/people/<成员 ID>/mcp.token` 读取该成员的本机凭据。旧版未迁移的配置仍支持工作台凭据。使用自定义 `ONEIROI_HOME` 时，工作台和生成器应指向同一目录。请勿分享凭据。
- 自定义端口使用 `python3 orca/build_plugins.py --role qa --url http://127.0.0.1:19830`。也可设置 `ONEIROI_URL`。仅接受回环地址。工作台、Python 解释器和发起 MCP 进程的 Orca 主机应在同一台电脑上。
- 生成的文件含绝对路径，已从 Git 忽略。移动仓库、更换 Python 或修改地址后，重新生成并检查 Orca 提示的变更。清单指向的本地脚本每次都会从磁盘加载，更新仓库后也应检查脚本变动。
- 注册 MCP 只提供调用工具的能力。Agent 要主动查询新任务，工具调用不会自动唤醒休眠的 Bot，也不会创建 Orca 原生 Run。

## 验证与卸载

```sh
python3 orca/test_plugins.py -v
# 若已安装支持插件的 Orca CLI
orca plugin validate orca/panel
orca plugin validate orca/generated/demo/qa
# 启用后，检查实际注册的服务和作用范围
orca mcp list --json
```

Python 测试使用临时目录和随机回环端口，启动真实的工作台与生成清单中的 stdio 命令，检查角色工具列表及 QA 读取任务。它不启动 Orca。卸载时在 **Development folders…** 中移除相应目录，另行停止工作台。团队数据库会保留。

## 来源和许可

面板由 [Orca 的 hello-orca 示例](https://github.com/stablyai/orca/tree/83d0b46363604ce7ade6f4cf2d0862eb0cdc9f18/examples/plugins/hello-orca) 的清单和 HTML 改写，移除了示例的 Node Worker、通知和命令权限，增加了只读 Agent 列表、状态事件和本地工作台入口。原始许可保留在 [panel/LICENSE](panel/LICENSE)，版权归 Lovecast Inc. 所有。本项目由社区独立维护。

版本和接入规则以 Orca 的 [插件清单](https://github.com/stablyai/orca/blob/main/docs/reference/plugin-manifest.md)、[宿主 API](https://github.com/stablyai/orca/blob/main/docs/reference/plugin-host-api.md)、[插件开发指南](https://github.com/stablyai/orca/blob/main/docs/reference/plugin-authoring.md) 和 [MCP 范围说明](https://orca.dev/docs/agents/mcp-servers) 为准。
