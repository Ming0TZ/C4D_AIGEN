# 工作原理

这份文档写给想了解或修改插件的人：它在背后做了什么，代码怎么分工，哪些地方最容易坏。只想用插件的话，看首页的 [README](../README.md) 和[使用手册](../AIImageStudio/README.md)就够了。

## 总体思路

插件自己不带模型，也不直接调用任何云端接口。Antigravity 和 Codex 都是装在你电脑上、用你自己的账号登录好的 AI 工具，各自带着生图工具。插件做的是替你向它们下指令、等结果、把图取回来。

```mermaid
flowchart LR
    subgraph C4D["Cinema 4D"]
        P["AI 生图工作台（面板）"]
        M["C4D 自带的 MCP 服务器"]
    end
    P -- "本机 HTTP（127.0.0.1）" --> A["Antigravity"]
    P -- "在后台运行命令行" --> X["Codex"]
    A -- "MCP" --> M
    X -- "MCP" --> M
    A -.-> G["Antigravity 的云端服务"]
    X -.-> O["Codex 的云端服务"]
```

实线都发生在这台电脑上。虚线是引擎自己和云端的通信，插件不参与。

## 生图

### 用 Antigravity

1. **找到正在运行的 Antigravity**。它启动后会在 `~\.gemini\antigravity\daemon\` 下留一个 `hub_*.json`，里面有本机服务的端口和访问令牌。插件取最新的、进程还在、服务有回应的那一个
2. **新建一条对话**（Antigravity 的 ConversationService 接口）。内容是一段固定的指令：只生成一张图，用内置的生图工具，参数原样照传；后面跟着提示词、图片名、比例和参考图的路径
3. **等图出现**。每 1.5 秒看一次这条对话的工作目录（`~\.gemini\antigravity\brain\<对话 id>\`）里有没有以指定图片名开头的图，文件大小不再变化就算完成。同时查询对话和它启动的子代理是否还在运行，用来发现失败
4. **取回**。把图复制到画廊（文件名以 `ag_` 开头），从对话记录里读出实际用的模型，默认把这条对话归档
5. **停止和超时**。调用 Antigravity 自己的停止按钮背后的接口把这次任务停掉，免得它在没人等的情况下继续跑完、白白消耗额度。没停成时日志里会说明

Antigravity 的生图工具只认 7 种比例。选了它没有的 21:9 时，插件让它出最接近的 16:9，在提示词里说明上下各有一条会被裁掉、主体要放在留下的部分里，拿到图之后用 Windows 自带的 GDI+ 裁成 21:9（`imaging.py`）。

### 用 Codex

1. **找到 Codex**。Codex 桌面版把命令行程序放在 `%LOCALAPPDATA%\OpenAI\Codex\bin\<版本>\codex.exe`，插件取最新的那个
2. **在后台运行一次** `codex exec --json`，指令从标准输入传进去。这一次运行：
   - 用只读沙箱，并且不询问审批（没有人在旁边点“允许”，需要审批的操作会直接失败）
   - 关掉 Codex 配置里所有的 MCP 服务器和插件
   - 当前目录是一个空文件夹（`文档\AIImageStudio\codex_work`）

   这些都只对这一次运行生效，不改你的 Codex 配置
3. **指令**是：只调用一次内置的 `image_gen` 工具，参数照传；除了列出的参考图，不读别的文件，不运行命令。这个工具没有尺寸参数，所以比例写在提示词里
4. **等结果**。Codex 每完成一步就输出一行 JSON，插件从中得到会话 id 和结束信号
5. **取回**。图在 `~\.codex\generated_images\<会话 id>\` 里，复制到画廊（文件名以 `cx_` 开头），默认用 `codex archive` 把会话归档
6. **停止和超时**。Codex 和它启动的所有子进程放在同一个 Windows 作业对象（Job Object）里，停止、超时或者 C4D 退出时一起结束，正常情况下不会留下后台进程（`proc.py`）

### 提示词是怎么拼的

在 `prompts.py` 里，顺序是：参考图怎么用（锁定构图、普通参考，或者多张图各自的编号）→ 快捷模板 → 你写的提示词 → 要排除的要素。指令要求引擎把这段文字原样交给生图工具。

## 照图建模

每一轮的过程：

1. 检测建模引擎能不能用，不能用就到此为止，场景和对话都不动
2. 备份当前场景（`scene_backup.py`，可以在设置里关掉）。备份没成功时日志里会说明，建模照常进行
3. 把规则、你的要求和参考图发给代理
4. 代理通过 C4D 的 MCP 服务器在当前文档里建模。插件把它调用的每个工具和它的回复写进执行日志
5. 代理做完、被你停止，或者超过单轮时限

发给代理的规则（英文原文是 `modeling.py` 里的 `_RULES`）大意是：

- 只用 `cinema4d` 这个 MCP 服务器的工具，不运行命令，不新建或修改文件
- 优先用现成的工具，少用 `exec_python`；用的时候要登记撤销步骤，方便你按 Ctrl+Z
- 你没要求时，不保存、关闭、重置、打开文档，不改渲染设置
- 你没要求时，不动不是它在这次对话里建的对象
- 给新对象起清楚的名字，一个模型的各个部分放在同一个空对象下面，尺寸按真实世界来
- 只建画面里的主体，不建背景
- 用中文简短回复：建了什么、改了什么、需要你检查什么

规则是写给 AI 的要求，不是技术上的限制。代理没有照做时（调用了别的 MCP 服务器、运行了命令、改了文件），日志里会用 ⚠ 标出来。

两个引擎的做法不同，规则和消息格式是同一套：

| | Antigravity（`agent_chat.py`） | Codex（`codex_chat.py`） |
|---|---|---|
| 第一轮 | 新建一条带规则的对话 | `codex exec` 开一个新会话 |
| 之后几轮 | 用 Antigravity 的 `agentapi send-message` 往同一条对话里追加消息 | `codex exec resume <会话 id>` |
| 参考图 | 路径写在消息里，代理自己去读 | 用 `-i` 附在消息上 |
| 进度 | 读对话的记录文件 `transcript.jsonl` | 读 Codex 输出的事件 |
| 停止 | Antigravity 的停止接口；它不能用时发消息请代理停下 | 结束 Codex 进程 |
| 限制 | 只有上面的规则 | 规则，加上只读沙箱；只保留 `cinema4d` 一个 MCP 服务器，并且只对它的工具免审批 |

换了建模引擎或模型，或者原来的对话接不上了，插件会开一条新对话，并把前几轮（最多三轮）的要求和回复带上。已经建好的东西都在场景里，所以可以接着做。

## 面板和后台任务

- C4D 的界面只能在主线程上操作，而生图和建模要等几十秒到几分钟。所以它们在工作线程里跑（`jobs.py`，同一时间只跑一个任务），面板用定时器把进度取回主线程显示。工作线程里不碰 `c4d` 模块
- 面板关着的时候定时器不走，所以重新打开面板时会先把积压的结果取一遍
- 参考图队列和画廊就是两个普通文件夹（`store.py`）。每张结果图旁边有一个同名的 `.json`，记着引擎、提示词、模板、比例和参考图
- “捕捉渲染视图”不是截屏：它让 C4D 的视窗渲染器在后台画一张渲染视图，裁到渲染框，不带网格、坐标轴这些编辑器里的标记（`c4d_capture.py`）
- 按钮、下拉框、缩略图条、预览和日志是插件自己画的（`ui_widgets.py`），为的是在很窄的面板里也排得下

## 代码结构

都在 `AIImageStudio/` 下。

| 文件 | 负责什么 | 需要 `c4d` |
|---|---|:---:|
| `ai_image_studio.pyp` | 插件入口，注册菜单命令 | 是 |
| `imgstudio/ui_dialog.py` | 面板：布局、按钮，把各部分连起来 | 是 |
| `imgstudio/ui_widgets.py` | 自己画的控件 | 是 |
| `imgstudio/c4d_capture.py` | 从 C4D 取图：渲染视图、图片查看器、剪贴板、框选截图 | 是 |
| `imgstudio/scene_backup.py` | 建模前备份场景，打开备份的副本 | 是 |
| `imgstudio/engines/base.py` | 生图引擎的统一接口 | |
| `imgstudio/engines/antigravity.py` | 用 Antigravity 生图 | |
| `imgstudio/engines/codex.py` | 用 Codex 生图 | |
| `imgstudio/codex_cli.py` | 找到并运行 Codex 命令行，读它的事件 | |
| `imgstudio/agent_chat.py` | Antigravity 的建模对话 | |
| `imgstudio/codex_chat.py` | Codex 的建模对话 | |
| `imgstudio/modeling.py` | 两种建模对话共用的规则和消息 | |
| `imgstudio/prompts.py` | 快捷模板、比例、发给引擎的文字 | |
| `imgstudio/imaging.py` | 用 GDI+ 裁图 | |
| `imgstudio/store.py` | 参考图队列、画廊、备份的轮换、回收站 | |
| `imgstudio/settings.py` | 设置和可选的模型 | |
| `imgstudio/jobs.py` | 后台任务 | |
| `imgstudio/proc.py` | 子进程和 Windows 作业对象 | |
| `imgstudio/winclip.py` | Windows 剪贴板 | |
| `imgstudio/layout.py` | 控件排版用的计算 | |

不需要 `c4d` 的模块可以在普通的 Python 里测试。测试用假的 Antigravity 服务（`tests/fake_antigravity.py`）和假的 Codex 命令行（`tests/fake_codex.py`）代替真的，所以不需要 C4D，也不消耗额度。

## 容易因为升级而坏的地方

插件用到了一些没有公开文档的东西。它们各自集中在少数几个文件里，坏了知道去哪儿改：

| 用到的东西 | 在哪儿 | 坏了的表现 |
|---|---|---|
| Antigravity 的 `hub_*.json`（找端口和令牌）和 `brain` 目录的结构（找生成的图） | `engines/antigravity.py` | 状态显示“未连接”，或者图生成了却取不回来 |
| Antigravity 的停止接口 `ForceStopCascadeTree` | `engines/antigravity.py` | 停不下来；日志里会说明，建模时改为发消息请代理停下 |
| Antigravity 的 `agentapi send-message` 和 `transcript.jsonl` | `agent_chat.py` | 追加消息失败（会改为新建对话接着做），或者建模进度不显示 |
| Codex 命令行的参数和事件格式（目前是 alpha 版） | `codex_cli.py`、`engines/codex.py`、`codex_chat.py` | Codex 报错，或者一直等到超时 |
| Codex 存图和存会话记录的位置 | `codex_cli.py` | 图生成了却取不回来；日志里不显示实际用的模型 |
| 两个引擎的生图工具的名字和参数 | `prompts.py` | 引擎回复说找不到工具，或者不出图 |
| 可选的模型 | `settings.py` | 日志里出现“实际用的是…”的警告，或者引擎报错说没有这个模型 |

插件生成的文件都放在哪儿，见[使用手册的“文件位置”](../AIImageStudio/README.md#文件位置)。
