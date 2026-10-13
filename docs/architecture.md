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

`Agent` 一次只允许一个任务。`steer()` 在下一轮插入用户消息；`cancel()` 取消当前协程。取消或失败的回合不会写入会话，但先前已经完成的外部操作不能回滚。工具只有在整批均为可并行且不需审批时才并行执行。插件应自行保证标注正确，线程中的同步调用不一定能随协程一起停止。

`Limits` 限制轮数、工具调用总数、并行度、工具结果长度、历史长度以及请求和执行超时。Token 预算按服务返回的 usage 记账，不能预先阻止已经发送的请求产生费用。没有 usage 的端点只能依赖其他硬限制。历史按完整回合保留，挤出部分可以保留短摘录；这不是基于模型的摘要，也不是完整上下文的精确分词预算。

`Store(path, scope)` 将回合保存为指向父节点的不可变记录，分支只保留头指针。两个进程基于相同旧分支写入时，后一次写入会报错而非覆盖。显式笔记按 scope 共享并以关键词召回，不会自动提取私密内容。不同用户、插件信任域应使用独立 scope 和文件权限。

## 扩展而不修改核心

`Plugin` 组合可信 Python 工具、技能和指令，`compose()` 返回可传给 `Agent` 的参数。`Skill.read` 仅在模型调用 `load_skill` 时执行。外部分发包可在 `pyproject.toml` 声明入口：

```toml
[project.entry-points."loopkite.plugins"]
my_domain = "my_package:plugin"
```

工厂 `plugin(*, documents=())` 返回 `Plugin`；命令行用 `--plugin my_domain` 启用。它和普通 Python 代码具有相同权限，不能加载不可信插件。`loopkite_tools.workspace(root, writable=False)` 仅为显式添加的文件能力，不是操作系统沙箱。默认客户端不开启 shell 和写文件工具。

## 外部工具与数据边界

需要 `loopkite-core[mcp]`。使用已配置的可信 Streamable HTTP 服务，并按服务实际公开的名称列出白名单。以下命令中的地址是示例；LoopKite 不安装或启动 ToolUniverse。

```powershell
uv run --no-sync loopkite --plugin medical --mcp-url http://127.0.0.1:8001/mcp --allow-tool PubMed_search_articles --defer-tools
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

- `KnowledgeBase()` 适合小型语料。按字符分块并保留页码与偏移；重建同名来源覆盖旧索引。没有 OCR、向量数据库或后台增量任务。
- 配置 `KnowledgeBase(embed=Embeddings(model, base_url, api_key))` 后会向该服务发送整段文本和查询。`mode="dense"` 使用余弦相似度；`mode="hybrid"` 在两路候选上做 RRF。可注入 `rerank(query, texts)` 和 `rewrite(query)`，不内置大型模型。
- `loopkite_tools.library.tool_ranker(index, tools)` 给延迟加载工具单独建索引。在 Python 中通过 `Agent(..., rank_tools=...)` 传入，可替换为混合检索；不要复用文档索引。
- `loopkite_eval.report` 只计算顶层任务的耗时分位数，累计父子请求的工具调用和 Token。传 `Rates(input, cached, output)` 时按每百万 Token 单价计算；缓存部分不重复计费。`evaluate` 由调用方提供判分规则；`benchmark` 比较按来源 ID 标注的 Recall@K、MRR 和 NDCG。
- `loopkite_core.tasks.schedule` 仅提供进程内延迟和周期运行，退出异步上下文会取消任务，不提供跨进程故障恢复。Web 历史只保留在服务进程中，最多保留 32 个会话。
