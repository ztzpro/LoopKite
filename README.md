<div align="center">

# LoopKite

*用 Python 运行可调用工具的智能体，从同一条事件流观察它怎样完成任务。*

:star: 如果你喜欢这个项目，欢迎在 GitHub 上给它一颗星。

[快速启动](#快速启动) • [工具管理](#工具管理) • [上下文与记忆](#上下文与记忆) • [接入模型](#接入模型) • [文档检索](#文档检索) • [评测](#评测) • [架构](docs/architecture.md)

</div>

LoopKite 1.0 是一个面向 Python 3.11+ 的智能体运行时。一次任务可以包含多轮模型请求、工具调用和追加指令。终端、Web 工作台和 Python 程序共用同一个循环。运行时不知道什么是医学文献，也不依赖 LangChain 或 LangGraph。

## 快速启动

在 Windows x64 上，用 PowerShell 7.4 或更高版本从仓库根目录运行以下命令。首次初始化会下载并校验便携版 CPython 3.13 和依赖，将解释器放在 `python\`。不需要预装 Python、创建虚拟环境或修改 PATH。

```powershell
.\scripts\setup_python.ps1
.\python\python.exe -m loopkite_web
```

如果使用已打包的 Windows ZIP，请完整解压，在其中的 `LoopKite` 目录双击 `loopkite-web.exe`，无需初始化。下文的开发命令针对源码目录。

Web 服务启动后自动打开 <http://127.0.0.1:8765>（加 `--no-browser` 可关闭自动打开）。没有模型也能进入工作台；首次尝试发送时才会提示配置，草稿保留，不会自动补发。可从右上角「模型设置」连接模型，或选择「离线演示」并应用，再输入 `/tool calculate {"left":24,"op":"*","right":17}` 并运行。预期输出 `[offline] 408`。用 Ctrl+C 停止服务。

双击 `loopkite.exe` 或运行 `.\python\python.exe -m loopkite_cli` 可直接进入终端。未配置模型时仍可执行 `/tools` 等本地命令；发送消息或请求模型压缩时会提示如何配置，并保留交互会话。

`--demo` 不连接模型，但启用的 MCP 服务仍可产生网络请求。它只识别 `/tool 工具名 JSON对象`，其余消息会原样回显。工具仍然实际运行，不要把演示模式当作沙箱。下面的例子不需要网络或密钥。

```powershell
.\python\python.exe -m loopkite_cli --demo '/tool calculate {"left":24,"op":"*","right":17}'
.\python\python.exe -m loopkite_cli --demo --store .loopkite/chat.sqlite3
```

交互模式可用 `/tools`、`/resume`、`/remember 标签 正文`、`/fork 新分支`、`/switch 分支` 和 `/quit`。后两个分支命令以及记忆需要 `--store`；先完成至少一轮再创建分支。未指定存储时，仅在进程内保留上下文。Web 不使用 CLI 的数据库。

> [!NOTE]
> 初始化脚本以可编辑方式安装 `packages/` 下的九个包。改动 Python 源码后重启程序即可；修改依赖、包元数据或移动仓库后，请重新运行初始化脚本。医疗插件需显式选择或传入 `--plugin medical`。

## Windows 安装与更新

首次安装使用 `LoopKite-vX.Y.Z-Setup-x64.exe`，默认安装到当前用户的 `%LOCALAPPDATA%\Programs\LoopKite`。便携版请完整解压 `LoopKite-vX.Y.Z-Portable-x64.zip`，保留 `portable.flag`。便携版的数据目录为程序旁的 `Data\`，安装版及源码运行时沿用 `%USERPROFILE%\.loopkite\`。明确指定的会话、索引、工具配置路径不变。请勿在 `_internal` 中保存自己的文件。

Web 右上角的「版本与更新」可以手动检查、查看说明或关闭启动检查。CLI 支持以下命令，交互中输入 `/update` 只检查，不安装：

```powershell
.\loopkite.exe update status
.\loopkite.exe update check
.\loopkite.exe update auto-off
.\loopkite.exe update auto-on
.\loopkite.exe update install
```

正式版的交互终端和 Web 在启动时异步检查，缓存六小时。`--demo` 和 `--no-update-check` 跳过启动检查，手动检查仍然联网。更新前保存工作并关闭同一目录下的其他实例。源码运行时不能原地安装。只在明确确认后下载更新器和新版本；新进程重启后需重新输入未保存的密钥。详见[更新机制](docs/operations.md#发布版更新)。

## 工具管理

首次启动默认提供 `calculate`、`delegate`、`delegate_many`。打开工作台右上角「工具管理」，也可以点击右侧工具名称查看说明、审批要求和参数。无需先配置模型。

- **基础与委派**：单独开关计算器、单个或并行委派，调整最大并发数（1–8）。真实模型的委派可能增加用量。
- **文件权限**：选择专用工作目录，分别授权读取和新建文本。新建需要逐次审批，不覆盖已有文件。
- **知识库与领域插件**：选择 `examples/public-notes.md`，应用后即可检索并读取引用。可同时在「领域插件」选择 Medical，增加文献检索、引文核对和技能加载。移除来源不会删除原文件。
- **MCP 服务**：为可信的 Streamable HTTP 服务填写名称与地址，点击「发现工具」，勾选允许的工具再应用。发现只读取元数据；每次调用仍须确认目标和参数。

「应用工具」后立即刷新工具列表、清空工作台内存会话，保留输入草稿。安装版默认写到用户目录的 `.loopkite/tools.json`，便携版写到程序目录的 `Data/tools.json`；取消勾选只改变当前服务，不会覆盖已保存配置。CLI 启动时读取同一文件；已打开的 CLI 可输入 `/tools reload` 重载。见[配置规则与权限边界](docs/operations.md#工具配置与权限)。

```powershell
.\python\python.exe -m loopkite_cli --list-tools
.\python\python.exe -m loopkite_web --demo --no-saved-tools
```

## 一次跑通检索和委派

```powershell
.\python\python.exe -m loopkite_web --demo --workers --plugin medical --document examples/public-notes.md
```

先停止已占用默认端口的预览，或给新命令加 `--port 8766`。在工作台输入以下第一条指令，运行后应看到 `KT-17` 和 `[public-notes.md#p1:0]`。再新建会话并运行第二条指令，两个子任务分别得到 24 和 36，右侧显示完成数和执行轨迹。

```text
/tool search_literature {"query":"筛选"}
/tool delegate_many {"tasks":["/tool calculate {\"left\":2,\"op\":\"*\",\"right\":12}","/tool calculate {\"left\":3,\"op\":\"*\",\"right\":12}"]}
```

可用「导出记录」下载当前任务的 JSONL 事件，再交给 `loopkite-eval`。

`--workers` 启用一层委派。真实模型运行时，可以在原输入框补充方向，选择「纠偏」或「排队追问」。离线任务通常很快，不需要人工干预。无医疗包时省略 `--plugin medical`，同一份文件仍能通过通用检索工具查询。

参阅[检索、任务协作与本地验收](docs/operations.md)，了解如何从 0.3 升级，以及哪些操作会发起外部请求。

## 上下文与记忆

LoopKite 在每次模型请求前重新计算输入预算。历史、会话摘要和长期笔记各自独立：**压缩不删除原始会话，摘要不会自动变成长期记忆**。

```powershell
.\python\python.exe examples/context_memory.py
.\python\python.exe -m loopkite_cli --demo --store .loopkite/context-demo.sqlite3 --context-tokens 8192 --reserve-tokens 1024
```

第一行用同一组模拟问答比较两种窗口设置，并检查重开会话后的摘要和笔记范围。第二行启动交互终端，可逐行输入：

```text
/remember --pin project LoopKite
/remember --local --ttl 3600 task 只在当前分支可见
第一条示例消息
第二条示例消息
/compact 1
/summary
/fork review
/memory
/switch main
/memory
/forget --local task
/quit
```

在新数据库中，`review` 会继承已保存的摘要，但 `/memory` 只能看到共享的 `project`。切回 `main` 后还可看到 `task`。`--demo` 只回显当前消息，不会根据笔记推理。复跑时请换一个未占用的分支名。

- `/compact [N]` 默认保留最近两次任务，较早的问答在本地摘录。`/compact --model [N]` 才使用已配置的模型生成摘要，可能产生外部请求和费用。
- `/memory [查询]` 列出可见笔记或进行关键词搜索；`/forget 标签` 仅移除共享笔记，`/forget --local 标签` 仅移除当前分支笔记。
- `--memory-limit 0` 关闭笔记注入。`--result-cache-chars 100000` 为当前任务开启超长工具结果的内存分页。
- Web 入口同样接受 `--context-tokens` 和 `--reserve-tokens`。右侧的预计输入不是模型服务的计费用量。

完整配置、事件和隐私边界见[上下文与记忆说明](docs/context-memory.md)。

## Agent Core

```powershell
.\python\python.exe examples/agent_core.py
```

这个示例先算出 `42`，再模拟「工具已经成功，生成回答时服务繁忙」。最后应看到 `Recovered: local-1 executions: 1`：恢复没有再次执行工具。示例在内存中生成虚构回执，不连接外部服务。

- `await agent.run(prompt)` 仍然返回文本。`await agent.run_detailed(prompt)` 另附轮数、重试次数、工具错误数和可用的 Token 统计。
- `agent.steer(text)` 修正下一轮方向；`agent.follow_up(text)` 等当前问题有了答案后再追问。
- `agent.stream(prompt)` 返回异步事件流。正文只出现在传给消费者的 `delta` 和 `answer` 帧中，普通运行事件不含正文。
- `--retries 2 --deadline 90` 为当前智能体指定两次模型繁忙重试和 90 秒运行时限。默认不重试繁忙响应。`/resume` 只在当前交互会话的内存恢复点存在时有效。

详见[运行控制与故障边界](docs/architecture.md#运行控制与故障边界)。

## 接入模型

Web 可在「模型设置」中填写服务地址、模型名称和可选的 API Key。测试连接只发送固定短消息，不会发送草稿或调用工具。更换模型后使用新会话。勾选记住设置后，仅在数据目录的 `web-model.json` 记录地址、名称及是否需要密钥；密钥仅保存在服务进程内，重启后需重新输入。用 `--demo` 启动的 Web 固定为离线演示。

CLI 从环境变量读取模型。Web 启动时也优先读取环境变量，不会把网页中输入的密钥共享给 CLI。使用真实模型时需要支持 Chat Completions、工具调用的服务；交互和 Web 还要求支持流式输出与用量选项。下面假设你已经在本机启动模型服务。替换模型名和端口，不会自动下载模型。

```powershell
$env:LOOPKITE_BASE_URL = 'http://127.0.0.1:8000/v1'
$env:LOOPKITE_MODEL = 'your-served-model'
# 如需鉴权，通过环境变量 LOOPKITE_API_KEY 提供密钥。
.\python\python.exe -m loopkite_cli --workers '用计算工具求 19 + 23'
```

默认允许一层子任务，`--no-workers` 可关闭，`--workers` 可显式启用。子任务共享模型、使用独立会话和预算，不继承 MCP 连接或需审批工具。是否委派由模型决定。

也可以直接嵌入 Python 程序：

```python
import asyncio
from loopkite_ai import DemoModel
from loopkite_core import Agent
from loopkite_tools import arithmetic


async def main():
    agent = Agent(DemoModel(), tools=[arithmetic()], observe=print)
    print(await agent.run('/tool calculate {"left":6,"op":"*","right":7}'))


asyncio.run(main())
```

## 文档检索

`--document` 可重复传入 UTF-8 Markdown、纯文本或可提取文字的 PDF。默认在内存中使用 BM25，不需要向量服务。引用 `public-notes.md#p1:0` 表示第一页中偏移为 0 的文本块。源文件名应唯一。

```powershell
.\python\python.exe -m loopkite_cli --demo --document examples/public-notes.md '/tool search_documents {"query":"筛选"}'
.\python\python.exe -m loopkite_web --demo --plugin medical --document examples/public-notes.md
```

第二行启用独立的 `loopkite-medical`。在工作台输入 `/tool search_literature {"query":"筛选"}` 可以定位模拟记录 KT-17。插件还提供 `literature_review` 技能；默认不连接外站。切换到真实模型前，先了解[外部工具和数据边界](docs/architecture.md#外部工具与数据边界)。

> [!WARNING]
> 仅用于公开文献调研或合成数据实验，不用于临床诊断和处方。真实模型会收到问题及所用工具返回的片段；本地存储是明文。切勿上传患者资料、密钥或其他敏感内容。Web 仅供单用户回环地址使用，不得直接暴露到公网。

使用 `--index` 保存到本地 SQLite 文件。第二次打开不需要再次传文档；要刷新同名来源，再传一次 `--document`。通用索引与医疗插件的命名空间分开。

```powershell
.\python\python.exe -m loopkite_cli --demo --index .loopkite/research.sqlite3 --document examples/public-notes.md '/tool search_documents {"query":"复核"}'
.\python\python.exe -m loopkite_cli --demo --index .loopkite/research.sqlite3 '/tool read_citation {"citation":"public-notes.md#p1:0"}'
```

## 评测

```powershell
.\python\python.exe examples/evaluate_local.py
.\python\python.exe -m loopkite_cli --demo --trace run.jsonl '/tool calculate {"left":6,"op":"*","right":7}'
.\python\python.exe -m loopkite_eval run.jsonl
```

第一个示例验证三条任务和三条检索标注。预期的未知工具拒绝算一次工具失败，但任务判定为通过。它验证指标流程，不代表模型准确率。`loopkite-eval` 汇总 JSONL 中所有运行；可通过 `--rates 输入单价 缓存单价 输出单价` 提供每百万 Token 的单价。无用量时不猜测 Token 数。

### 批量判分与回归检查

```powershell
.\python\python.exe -m loopkite_cli.bench examples/bench.jsonl --document examples/public-notes.md --workers --repeat 3 --concurrency 2 --min-pass 1
.\python\python.exe -m loopkite_cli.bench examples/medical_demo.jsonl --document examples/public-notes.md --plugin medical --min-pass 1
```

`loopkite-bench` 默认使用离线模型。只有指定 `--live` 才会向配置的模型发起真实请求。两个内置数据集只检查工具和管线，不能衡量医学正确性。基线和回归命令、指标含义见[评测指南](docs/evaluation.md)。

## 开发与验证

```powershell
.\python\python.exe dev.py test -v
.\python\python.exe -m ruff check .
.\python\python.exe -m ruff format --check .
$packages = (Get-ChildItem -Directory .\packages\loopkite-*).FullName
.\python\python.exe -m pip wheel --no-index --no-deps --no-build-isolation --wheel-dir dist @packages
.\python\python.exe scripts/verify_wheels.py dist
```

用 `.\scripts\build_windows.ps1` 生成并验证 Windows x64 便携包，详见[构建说明](docs/operations.md#工作台与发布检查)。

[架构与扩展示例](docs/architecture.md) 说明了会话树、Tool RAG、MCP、权限、评测口径和当前限制。所有内置示例默认不需要真实 API 凭据。
