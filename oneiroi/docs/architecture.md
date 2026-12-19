# Oneiroi 的身份、上下文与工作区

在同一个团队里，员工看到发件人的岗位、项目内身份和职责。服务以成员凭据核对身份，按角色、任务归属与版本判断权限。项目之间没有消息通道。

```mermaid
flowchart TB
  subgraph desktop["桌面入口"]
    Orca["Orca 分支主程序<br/>标题栏团队面板"]
    Mac["Swift 试用客户端<br/>目录选择器"]
    Web["本机浏览器"]
  end
  Bot["外部编码 Agent"] --> MCP["stdio MCP<br/>固定项目与成员"]
  Orca --> Server
  Mac --> Server
  Web --> Server
  MCP --> Server["本机服务 · 127.0.0.1"]
  Server --> Registry["项目注册表与身份映射"]
  Registry --> A["项目 A 的 SQLite 与个人目录"]
  Registry --> B["项目 B 的 SQLite 与个人目录"]
  Server --> Intake["组队对话 · 即时回执与恢复"]
  Intake --> CLI
  Intake --> Registry
  Server --> Sources["多仓库关联与权限核对"]
  Sources --> Local["本机工作树"]
  Sources --> Remote["HTTPS 或 SSH 独立副本"]
  Local --> Search["用户选取摘录或授权 MCP 只读检索"]
  Remote --> Search
  Search --> Intake
  Server --> Mail["团队消息 · 同事直接收发"]
  Mail -->|定向提问| CLI
  Server --> Meetings["PM 规划与会议调度"]
  Meetings --> Drive["自主推进 · 修订与核验"]
  Drive --> Mail
  Search -->|另行授权| Drive
  Drive --> Files["成员工作区 · 文件快照与执行编号"]
  Drive -->|授权分支开发| Branch["成员临时 Git 副本"]
  Branch --> Replay["从提交重建副本并复测"]
  Replay -->|校验任务与授权| Ref["新增本地分支，保留原工作区"]
  Ref --> Drive
  Drive --> CLI
  Meetings --> CLI["Codex 或 Claude Code<br/>临时目录、按次调用"]
  CLI --> Check["版本、会议编号、状态检查"]
  Check --> Registry
```

## 谁保留什么

| 对象             | 持久化位置                  | 用途                                                                     |
| ---------------- | --------------------------- | ------------------------------------------------------------------------ |
| 项目             | `project.json`              | 目标、仓库、检索授权、分工、摘录、成员模型、调配权限、团队版本和调配历史 |
| 身份             | `people/<id>/identity.json` | 项目 ID、职责 ID、专业岗位、交付边界和当前 Codex 设置                    |
| 交接             | `people/<id>/context.md`    | 操作者或外部 Agent 可编辑的个人笔记，不自动进入模型上下文                |
| 资料             | `people/<id>/workspace/`    | 按执行编号保存工作文件，不在这里执行生成的代码                           |
| 会议、任务、知识 | `board.sqlite3`             | `board` 保存议题、评审、交付快照和历史，`inbox` 分页保存日常消息         |
| 代码             | 原本的仓库或工作树          | 开启分支开发后按团队、角色和任务生成独立本地分支，保留当前工作区         |

```text
~/.local/share/oneiroi/
├── token                    # 工作台操作者凭据
├── intakes/<对话 ID>.json    # 提问、回复、阶段和组队方案
├── repositories/<导入 ID>/   # 不同远程仓库的独立浅克隆
├── roles.json               # 可选，演示项目初建时追加岗位
└── projects/
    ├── demo/
    └── p-0123456789/
        ├── project.json
        ├── board.sqlite3
        └── people/
            ├── pm/
            │   ├── identity.json
            │   ├── mcp.token
            │   ├── context.md
            │   └── workspace/
            └── qa/
                ├── identity.json
                ├── mcp.token
                ├── context.md
                └── workspace/
```

运行中的名册由项目配置提供。主服务用 ContextVar 隔离每次请求的项目，在启动会议线程和并行评审时显式复制上下文。身份文件用于交接，改组请通过界面完成。被移除成员的目录和 ID 会保留。为新成员分配新的职责 ID，避免继承前一位成员的历史与凭据。

## 一次真实调用读什么

- **PM 组队**读取项目名称、说明、问答、仓库名、摘要和用户主动选择的代码摘录。每仓库只列前两层、至多 65 个受跟踪的目录名。仓库名和目录也可能敏感，选择前请核对。授权链接和验证码不会进入模型上下文。
- **[Git 分支开发](git-branches.md)** 由负责人按团队授权。内置 Codex 成员在评审、会外答复和核验时只读查看提交快照，接到任务时在本人的临时副本内工作。测试在由提交重建的干净副本中复跑，实际证据与任务执行编号绑定。
- **多仓库检索**按项目核对 MCP 成员凭据。开关默认关闭，外部工具不得指定未关联路径。参见[范围和操作示例](repositories.md)。
- **会外答复**只在已获授权并明确要求答复时调用一次收件人的 Codex。使用本人的职责、团队背景、可见的近期往来、近期生效决策和本人的任务摘要。普通消息不会启动模型。
- **独立评审**读本人的项目身份、目录概览、所选代码快照、目标、方案、职责、任务、当前版本最近十条普通讨论及明确引用的生效决策。不会把同轮其他人的投票作为首轮输入。
- **交叉评审**加入同一轮的各领域意见，要求指出依据和未解决的问题。PM 纪要保留分歧。
- **PM 调配**读取本团队的在岗分工、未结事项、离队 ID、授权和可选配置。调用模型时释放锁，提交时重新检查 `teamVersion`、员工锁定状态及最新的任务和评审。配置和历史保存在 `project.json`，每次运行使用当次选定的配置。外部 PM 也能用 `team_state` 和 `team_adjust` 执行[相同的授权流程](pm-controls.md)。
- **外部 MCP 成员**可查 `my_tasks`、`knowledge_search`、`discussion_read`、`decision_history`。默认搜索排除草稿，显式开启 `include_drafts` 才能查未核实材料。议题留言全队共享。独立的 `inbox_read` 只返回本人收发和全体通知。本机操作者能看全队消息。
- **交付**要求当前决策仍生效。工作台轮询带文件摘要，已验收的短文本说明可直接预览。长正文按议题、版本、任务和执行编号读取。PM 核验每份材料最多读取 8000 字，超长文件单独验证。MCP 成员可分段读取当前版本的文件。用 `task_claim` 接手后，迟到的旧回执不能提交。人工代录属于本机操作者权限。

多仓项目的 PM 可以把本版执行范围限定到一个仓库。服务用快照校验仓库编号和登记身份。开发、复测、分支导出与发布沿用这个范围。PM 和架构师保留已授权的项目只读视图。已有异议、依赖或重大改动需要独立评审。架构师检查提交时能看到该项上次退回的依据，PM 负责技术取舍。只有新提交通过复测、出现不同意见、PM 同意退回且有调用预算时，才允许再纠正一次。

## 组队中断时如何恢复

```mermaid
stateDiagram-v2
    state "规划中" as Planning
    state "等待回答" as Question
    state "等待确认" as Preview
    state "创建中" as Creating
    state "已停止" as Stopped
    state "未完成" as Incomplete
    state "已建立" as Ready
    [*] --> Planning: 保存输入后立即回执
    Planning --> Question: 取舍影响分工
    Question --> Planning: 负责人回复或委托
    Planning --> Preview: 先审名单
    Preview --> Creating: 调整并确认
    Planning --> Creating: 自动建队
    Planning --> Stopped: 用户取消
    Planning --> Incomplete: 断网或格式错误
    Stopped --> Planning: 重试
    Incomplete --> Planning: 重试
    Incomplete --> Preview: 手动分工
    Creating --> Ready: 身份与启动议题一起提交
```

每次调用持有独立编号。用户取消时，旧编号的回复无法覆盖新一轮结果。项目目录先在临时位置创建，身份文件和启动议题都写好以后再整体移入项目目录。服务重启会检查项目是否已经存在，避免重复建队。未完成的模型调用需要用户主动重试，避免重复消耗额度。每次调用使用独立临时目录。长期身份和协作记录由工作台保存，不依赖常驻模型进程。

同一份数据目录同时只能由一个本机服务管理。服务在读取项目之前取得独立 SQLite 事务锁，退出或异常中止后自动释放。换端口无法绕过这项检查。普通打开任务板不会清除运行中的任务，只有服务启动恢复时才能把上次未完成的执行标为中断。要并行试验另一个版本，请使用不同的 `ONEIROI_HOME` 和端口。

## 会话、交付和知识如何衔接

- [agents.py](../agents.py) 分开传递成员长期职责和服务端确认的当前议题、版本与分工。定向求助沿用本次派工。历史消息和建队时的排班可供参考，无法授予访问权限。
- [conversation.py](../conversation.py) 为直接问答建立临时只读会话。只转发公开回复片段和受限的活动提示，重连时读取当前完整片段。结束或停止后清空临时文本，正式答案另存到本项目收件箱。无法确认只读隔离时，不把项目正文交给该流式会话。
- [handoff.py](../handoff.py) 在问答时核实项目、角色、任务版本、执行编号和分支。连续迭代要求每个使用的仓库只有一个可复测的已验收后代。当前分支、工作区和未跟踪文件不会当成上次交付。
- [repair.py](../repair.py) 把失败命令与提交绑定。只有 PM 指定、直接被该次 QA 消费、不会使已开工的其他依赖失效的实现才能重开。原 QA 文件受保护，开发和 QA 都要重跑原命令。失败仍然保留，避免循环。
- [knowledge.py](../knowledge.py) 将已有材料按当前版本投影为目标、技术方案、代码路径、交付说明和复盘。文档类交付只索引已验收的共享摘要、议题版本、任务与执行编号。正文和预览不进入该条目。未验收材料、旧版、暂停项、私人笔记不能成为有效交付。成员通过 `knowledge_search` 查阅。索引不会重写仓库文件。
- [retrospective.py](../retrospective.py) 按实际分派到交回的时间区间计算不同成员并行的时长，按议题记录各轮调用。旧数据缺失时显示已记录的次数。没有把并行区间折算成成本或节省时间。

## 从哪里改代码

| 目标                      | 源码                                                                                                                                  |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| Orca 桌面主进程与渲染入口 | [服务生命周期](../../src/main/startup/oneiroi-service.ts) · [团队面板](../../src/renderer/src/app-shell/OneiroiTeam.tsx)              |
| 精简原生 App              | [Mac 客户端](../macos/main.swift)                                                                                                     |
| 项目、身份与数据目录      | [projects.py](../projects.py) · [roster.py](../roster.py)                                                                             |
| 模型目录与 PM 调配校验    | [profiles.py](../profiles.py) · [allocation.py](../allocation.py)                                                                     |
| 组队对话与模型状态        | [staffing.py](../staffing.py) · [pm_cli.py](../pm_cli.py)                                                                             |
| 仓库导入与检索            | [remote_git.py](../remote_git.py) · [code_search.py](../code_search.py)                                                               |
| 并发和状态机              | [board.py](../board.py) · [meeting.py](../meeting.py)                                                                                 |
| 自主推进、团队消息与交付  | [coordination.py](../coordination.py) · [inbox.py](../inbox.py) · [deliverables.py](../deliverables.py) · [drive.js](../web/drive.js) |
| 调用模型与 MCP            | [agents.py](../agents.py) · [team_mcp.py](../team_mcp.py)                                                                             |
| 界面、管理图解            | [ui.js](../web/ui.js) · [guide.html](../web/guide.html)                                                                               |

当前数据模型面向单机小团队。每次议题写入使用 SQLite 事务更新整份议题记录。消息独立逐行保存，议题长历史仍需进一步拆表。当前没有多用户权限系统、分布式队列或自动影响分析。备份前先停止服务，再复制整个项目目录。
