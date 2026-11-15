# 模块边界与验证原则

LoopKite 使用 Python 3.11+ 和独立可安装的发行包。核心不枚举任何领域，不在导入时扫描插件、读密钥或连接服务。依赖方向如下（箭头指向被依赖方）：

- `loopkite-core → loopkite-ai`：统一模型消息；运行时掌握循环、预算、权限、会话与生命周期。
- `loopkite-tools → loopkite-core`：显式注册具体能力，默认不授予 shell、任意路径读写或网络访问。
- `loopkite-rag`、`loopkite-eval`：通用检索、指标和事件消费；不强制安装某个模型或业务包。
- `loopkite-medical → loopkite-core + loopkite-rag`：可拔插的公开文献研究示例。工具和数据是外部输入，不作为可信指令。
- `loopkite-cli`、`loopkite-web`：入口组装依赖，不能成为执行策略的唯一实施者。

## 参考与取舍

参考本地 Pi 的 `packages/agent/src/agent-loop.ts`，将一次用户任务拆成多次模型请求；工具参数流必须收齐并验证才能执行。借鉴 nanobot 的 `agent/runner.py`、`agent/skills.py`、`agent/subagent.py` 对工具轮、技能目录、子任务生命周期的分工。各包独立实现，不移植上游源码。

会话保存完整回合，模型仅看到预算范围内的视图。工具结果与发起它的助手消息不可拆分。运行事件默认不记录问题、答案、文档或凭据；显式保存会话时本地存储仍属于敏感数据。评测应在相同任务与同一资料快照下比较，离线回放不是模型质量结论。

## 一次任务的执行路径

```mermaid
flowchart LR
    U[终端或 Web] --> A[Agent.run]
    A --> V[装配消息与当前可见工具]
    V --> M[Model.complete]
    M -->|完整工具请求| P[名称、预算、参数、审批]
    P --> T[执行工具并按请求顺序返回结果]
    T --> V
    M -->|最终文本| S[保存完整回合]
    A -.事件.-> E[评测和工作台]
```

`Agent` 一次只允许一个任务。`steer()` 在下一轮插入用户消息；`cancel()` 取消当前协程。取消或失败的回合不会写入会话，但先前已经完成的外部操作不能回滚。连续标记为可并行且无需审批的调用组成一批，串行操作分隔前后批次。插件应自行保证标注正确，线程中的同步调用不一定能随协程一起停止。

`Limits` 限制轮数、工具调用总数、并行度、工具结果长度、历史长度以及请求和执行超时。Token 预算按服务返回的 usage 记账，不能预先阻止已经发送的请求产生费用。没有 usage 的端点只能依赖其他硬限制。`ContextPolicy` 另行约束单次请求，历史按完整任务保留，自动摘录无需额外请求；显式压缩可选择模型摘要。见[上下文与记忆](context-memory.md)。

`Store(path, scope)` 将回合保存为指向父节点的不可变记录，分支只保留头指针。两个进程基于相同旧分支写入时，后一次写入会报错而非覆盖。显式笔记默认按 scope 共享，也可以仅当前分支可见。关键词召回不依赖外部模型，向量排序须显式配置。不同用户、插件信任域应使用独立 scope 和文件权限。

## 运行控制与故障边界

一次 `run` 从输入到产生最终答案，可能有多轮模型请求。一次模型请求明确被拒绝后，可以在同一轮重试。只有完整任务成功后才向 `Store` 追加一次记录。入口和职责分工：

| 文件 | 控制的行为 | 本地对照阅读 |
|---|---|---|
| `agent.py` | 单任务互斥、双队列、预算和恢复点 | Pi `packages/agent/src/agent.ts`、`agent-loop.ts` |
| `lifecycle.py` | 结果、父子运行标识、事件序号、同步订阅 | Pi `subscribe`，nanobot `agent/runner.py` 的结果汇总 |
| `execution.py` | 有序分批、并发上限、取消收尾 | nanobot `agent/tools/execution.py` 的批次划分 |
| `inference.py` | 请求时限、拒绝重试、响应校验 | Pi `packages/ai/src/utils/provider-retry.ts` |

以上是设计参考，不是兼容层。LoopKite 不自动续跑外部操作，也不要求宿主采用固定的工作流图。

### 两种追加指令

假设智能体正在检索文档，你先调用 `follow_up("再比较两段证据")`，再调用 `steer("只看正文")`。这一轮工具全部返回之后，模型会先看到「只看正文」。即使后续还有工具请求，追问也会等到模型给出无工具调用的回答才进入上下文。`run()` 返回最后一次回答，中间回答在 `history` 中。

`steer` 在下一轮批量送入；`follow_up` 按先入先出每次处理一条。它们共享运行预算和 `pending_messages` 队列上限（默认 32 条）。空闲时拒绝追加。`clear_pending()` 放弃未处理的输入，任务结束时自动清理。`busy` 和 `wait_for_idle()` 用于宿主同步。这些接口在同一事件循环中使用。

### 事件与文本分离

```python
from contextlib import aclosing


async def display(agent, prompt, record):
    unsubscribe = agent.subscribe(record)
    try:
        async with aclosing(agent.stream(prompt)) as frames:
            async for frame in frames:
                if frame["event"] == "delta":
                    print(frame["text"], end="", flush=True)
                elif frame["event"] == "answer":
                    return frame["text"]
    finally:
        unsubscribe()
```

`subscribe()` 接受同步回调并返回幂等的取消订阅函数。事件副本按注册顺序送达，普通回调异常不会中断任务。耗时操作应移交到宿主队列；不要在回调中阻塞事件循环。`run_id + seq` 确定单次运行内的顺序，`step + index` 关联并行工具的开始与结束，不记录模型生成的调用 ID。`run_detailed()` 不合并子智能体统计；缺少任何成功轮次的 usage 时，返回的汇总 usage 为 `None`。

`stream` 额外承载私有文本，**不要把整条流写入公开日志**。若提前结束迭代，使用 `aclosing` 等待取消和清理。事件流使用进程内队列，消费者应及时读取。Web 的 SSE 适配只把非正文事件送入评测。`loopkite_eval.report` 按尝试次数统计模型请求；被拒绝且无 usage 的请求不会被当成已知零成本。

### 工具、重试与恢复

- `before_tool` 是宿主提供的异步函数，收到参数副本。只有显式返回 `True` 才放行；需要审批的工具仍需单独通过 `approve`。例如两个只读查询、一次写入、再两个查询：两组查询分别可并行，写入及其审批不与任何一组重叠。消息按原始调用顺序交还模型。
- `Limits(retries=2, run_seconds=90)` 只重试明确的 `ModelBusy`。HTTP 适配器将 429 和 503 映射为该异常，服务端明示不重试时除外。尊重 `Retry-After`，超过 30 秒的等待直接失败；无提示时从 0.5 秒开始退避。重试预算跨轮次共享。已输出文本、响应格式错误、请求超时都不自动重试。底层建连重试与此独立。
- 单个工具超时产生工具错误；总时限覆盖异步执行和退避，不会强制终止线程或撤销远程操作。调用 `cancel()` 后，已启动的协程会被取消并清理；下一批不再启动。
- 完整工具结果之后的模型请求失败，可用 `agent.can_resume` 检查，再 `await agent.resume()`。这是一次新的运行，`run.started.resumed_from` 指向失败运行；它不开放工具，模型仍请求工具会报错。恢复不重复执行旧操作，也不保证外部系统的恰好一次语义。
- 恢复点仅存于当前实例内存，不写入数据库。取消任务、工具执行中断、进程退出均不提供这一恢复能力。新任务或 `discard_recovery()` 会放弃恢复点。模型对象、存储、分支或分支头不符时不会继续。分支检查是乐观并发控制，不是外部操作的分布式锁。

## 扩展而不修改核心

`Plugin` 组合可信 Python 工具、技能和指令，`compose()` 返回可传给 `Agent` 的参数。`Skill.read` 仅在模型调用 `load_skill` 时执行。外部分发包可在 `pyproject.toml` 声明入口：

```toml
[project.entry-points."loopkite.plugins"]
my_domain = "my_package:plugin"
```

工厂 `plugin(*, documents=())` 返回 `Plugin`；若要配合 `--index`，还需接收 `knowledge=` 并向该对象导入文档。命令行用 `--plugin my_domain` 启用。它和普通 Python 代码具有相同权限，不能加载不可信插件。`loopkite_tools.workspace(root, writable=False)` 仅为显式添加的文件能力，不是操作系统沙箱。默认客户端不开启 shell 和写文件工具。

## 共享工具管理

CLI 和 Web 使用 `loopkite_tools.profiles.ToolProfile` 校验本机配置和启动参数，`ToolManager` 按配置装配插件，先过滤禁用项，再组装可委派的只读子集，最后只注册白名单内的 MCP 工具。`Registry` 校验名称和参数，生成实际可用工具目录。Core 不依赖 Web、配置文件或医学模块。

Web 在没有活动任务时校验候选配置，成功后替换工具集合、刷新版本并开始新会话，失败则继续使用原工具。`/api/tools` 返回当前配置，`/api/tools/discover` 只发现服务元数据，`/api/approval` 消费仅在对应请求流中下发的一次性审批标识。对外部调用，批准后重新连接并核对工具名称、描述和参数定义，再调用。MCP 会话不会跨异步任务持有。

## 外部工具与数据边界

需要 `loopkite-core[mcp]`。使用已配置的可信 Streamable HTTP 服务，并按服务实际公开的名称列出白名单。以下命令中的地址是示例；LoopKite 不安装或启动 ToolUniverse。

```powershell
.\python\python.exe -m loopkite_cli --plugin medical --mcp-url http://127.0.0.1:8001/mcp --allow-tool PubMed_search_articles --defer-tools
```

交互式 CLI 会显示实际参数并请求批准；非交互终端拒绝需要确认的调用。`--defer-tools` 将工具名和描述建成独立索引，先通过 `search_tools` 获取候选名，下一轮才暴露相应 schema。没有这个参数时直接暴露白名单中的工具。检索结果不能越过授权。

若需要本地 stdio 服务，使用 `loopkite_core.mcp.connect(namespace, allow, command=[...])`，或使用 `loopkite_medical.tooluniverse(command=[...])`。后者限定到 PubMed 搜索，命令、服务版本和能力由宿主准备。连接和工具调用要处于同一个异步上下文，令牌和进程配置不得来自模型。

```python
from loopkite_core import Agent
from loopkite_core.plugins import compose
from loopkite_medical import plugin, tooluniverse


async def research(model, approve, server_url, question):
    async with tooluniverse(url=server_url) as remote:
        options = compose([plugin(), remote])
        return await Agent(model, approve=approve, **options).run(question)
```

## 检索与评测

- `KnowledgeBase()` 适合小型语料。按字符分块并保留页码与偏移；重建同名来源覆盖旧索引。可以通过 `path` 将文本块、章节和向量保存在 SQLite，仍使用内存检索，不包含 OCR、近似向量数据库或目录监听器。
- 配置 `KnowledgeBase(embed=Embeddings(model, base_url, api_key))` 后会向该服务发送整段文本和查询。`mode="dense"` 使用余弦相似度；`mode="hybrid"` 在两路候选上做 RRF。可注入 `rerank(query, texts)` 和 `rewrite(query)`，不内置大型模型。
- `loopkite_tools.library.tool_ranker(index, tools)` 给延迟加载工具单独建索引。在 Python 中通过 `Agent(..., rank_tools=...)` 传入，可替换为混合检索；不要复用文档索引。
- `loopkite_eval.report` 只计算顶层任务的耗时分位数，累计父子请求的工具调用和 Token。传 `Rates(input, cached, output)` 时按每百万 Token 单价计算；缓存部分不重复计费。`evaluate` 由调用方提供判分规则；`benchmark` 比较按来源 ID 标注的 Recall@K、MRR 和 NDCG。
- `loopkite_core.Team` 给宿主提供有并发上限的子任务组，`loopkite_core.tasks.workers` 将委派能力作为工具提供给模型。`loopkite_core.tasks.schedule` 仅提供进程内延迟和周期运行，退出异步上下文会取消任务，不提供跨进程故障恢复。Web 历史只保留在服务进程中，最多保留 32 个会话。
