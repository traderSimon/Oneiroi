# Oneiroi 的身份、上下文与工作区

从同一张任务单开始看。项目 A 和项目 B 都可以有一个名为 `qa` 的岗位，甚至都可以有 `T-001`。读取、投票和交付必须先选项目，再选身份与议题版本。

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
  Server --> Meetings["PM 规划与会议调度"]
  Meetings --> CLI["Codex 或 Claude Code<br/>临时目录、按次调用"]
  CLI --> Check["版本、会议编号、状态检查"]
  Check --> Registry
```

## 谁保留什么

| 对象 | 持久化位置 | 用途 |
| --- | --- | --- |
| 项目 | `project.json` | 目标、本机仓库位置、人员、职责、组队理由 |
| 身份 | `people/<id>/identity.json` | 当前成员的名称、专业岗位和交付边界 |
| 交接 | `people/<id>/context.md` | 操作者或外部 Agent 可编辑的个人笔记，不自动进入模型上下文 |
| 资料 | `people/<id>/workspace/` | 存放该成员的工作材料，自行管理文件 |
| 会议、任务、知识 | `board.sqlite3` | 议题、定向消息、独立意见、纪要、决策、任务与版本历史 |
| 代码 | 原本的仓库或工作树 | 仍由桌面端或编码 Agent 管理。成员资料目录不替代 Git 工作树 |

```text
~/.local/share/oneiroi/
├── token
├── roles.json               # 可选，演示项目初建时追加岗位
└── projects/
    ├── demo/
    └── p-0123456789/
        ├── project.json
        ├── board.sqlite3
        └── people/
            ├── pm/
            │   ├── identity.json
            │   ├── context.md
            │   └── workspace/
            └── qa/
                ├── identity.json
                ├── context.md
                └── workspace/
```

运行中的名册由项目配置提供。主服务用 ContextVar 隔离每次请求的项目，在启动会议线程和并行评审时显式复制上下文。身份文件用于交接，改组请通过界面完成。被移除成员的目录保留，重新使用同一个 ID 会沿用旧资料。给新员工分配新的 ID。

## 一次真实调用读什么

- **PM 组队**读取项目名称、说明和可选的 Git 受跟踪目录摘要。只取前两层、至多 65 个目录名。目录名也可能敏感，选择仓库前要核对。
- **独立评审**读目标、方案、职责、任务、当前版本最近十条普通讨论及明确引用的生效决策。不会把同轮其他人的投票作为首轮输入。
- **交叉评审**加入同一轮的各领域意见，要求指出依据和未解决的问题。PM 纪要保留分歧。
- **外部 MCP 成员**可查 `my_tasks`、`knowledge_search`、`discussion_read`、`decision_history`。默认搜索排除草稿，显式开启 `include_drafts` 才能查未核实材料。普通聊天是共享记录，定向收件不等于私聊。
- **交付**要求当前决策仍生效。任务关联的版本失效，迟到的模型结果和旧证据不能改变新决策。人工代录属于本机操作者权限。

## 从哪里改代码

| 目标 | 源码 |
| --- | --- |
| Orca 桌面主进程与渲染入口 | [服务生命周期](../../src/main/startup/oneiroi-service.ts) · [团队面板](../../src/renderer/src/app-shell/OneiroiTeam.tsx) |
| 精简原生 App | [Mac 客户端](../macos/main.swift) |
| 项目、身份与数据目录 | [projects.py](../projects.py) · [roster.py](../roster.py) |
| 并发和状态机 | [board.py](../board.py) · [meeting.py](../meeting.py) |
| 调用模型与 MCP | [agents.py](../agents.py) · [team_mcp.py](../team_mcp.py) |
| 界面、管理图解 | [ui.js](../web/ui.js) · [guide.html](../web/guide.html) |

当前数据模型面向单机小团队。每次写入使用 SQLite 事务更新整个项目文档。长历史需要分页或拆表。当前没有多用户权限系统、分布式队列或自动影响分析。备份前先停止服务，再复制整个项目目录。
