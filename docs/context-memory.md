# 上下文与记忆 · 0.3.0

一次请求的输入视图不是完整会话。它会随工具集合、执行结果和用户追加的指令变化。同一份历史可以使用不同的窗口策略，无需重写数据库中的回合。

## 四种不同的状态

| 内容 | 何时写入 | 生命周期和共享范围 |
|---|---|---|
| 请求视图 | 每次 `Model.complete()` 前重新装配，繁忙重试沿用原视图 | 只供当前请求使用，窗口裁剪不回写历史 |
| 原始会话 | `run` 成功后原子追加 | `Store` 可跨进程重载。分支共享祖先，历史中的工具文本已受单条结果上限约束 |
| 摘要检查点 | 显式 `compact()` 成功后 | 按 scope 和分支保存，fork 时复制；后续互不覆盖 |
| 长期笔记 | 宿主 `remember()` 或 CLI 命令 | 共享范围为同一 scope，或指定单个分支。不会从模型、工具或摘要自动提炼 |

运行时设计参考了 Pi `packages/coding-agent/src/core/compaction/compaction.ts` 的输出预留和切分边界，以及 nanobot 的 `agent/context_governance.py`、`agent/memory.py` 对请求预算和归档进度的区分。LoopKite 没有后台自动改写用户笔记的任务。

## 如何构造请求

```python
from loopkite_ai import DemoModel
from loopkite_core import Agent, ContextPolicy, Limits, Store

policy = ContextPolicy(
    window_tokens=32768,
    reserve_tokens=4096,
    summary_chars=1600,
    memory_chars=2000,
    memory_limit=3,
    result_cache_chars=0,
)
store = Store(".loopkite/research.sqlite3", scope="research")
agent = Agent(DemoModel(), store=store, branch="main", context=policy, limits=Limits())
```

1. 单次输入上限是 `window_tokens - reserve_tokens`。内置计数器按序列化后的 UTF-8 字节数除以 3 向上取整，每条消息另加固定开销。可传入 `count=lambda text: len(tokenizer.encode(text))` 替换文本计数。消息包装和服务端模板可能不同，仍需预留余量。该参数不修改服务端最大输出长度。
2. 优先保留系统指令、当前任务和可见工具定义。超限时从较旧的工具正文开始缩短，保留调用 ID、参数和对应的结果消息。必要内容仍超限时抛出 `ContextOverflow`。在执行工具前还会为每个结果预检一个占位符；这不能承诺随后新增指令或动态发现的工具定义一定放得下。
3. 在剩余空间内按排名放入完整笔记，再从近到远选择连续完整的历史任务。`Limits.history_chars` 是单独的历史字符上限。若仍有空间，用检查点和近期被移出的问答生成有长度限制的补充摘录。窗口过小时可能没有空间展示摘要，保存的摘要仍在。
4. `Limits.tokens` 是运行期间的累计用量上限，依据服务端返回的 usage 计算，不能拿上下文估算值替代。`context.prepared` 记录输入估算、工具开销、笔记数和摘要长度，不记录文本。`loopkite-eval` 中 `context` 和 `usage` 分开统计。`compacted_requests` 统计受压缩影响的请求视图次数，并非永久删除的回合数。

## 摘要策略

`await agent.compact(keep_recent=2)` 用本地问答摘录表示更早的任务，默认不会请求模型。再次压缩只处理前次检查点之后新增的范围。`agent.summary.covered` 是已覆盖的任务数，不是保留的消息数；`summary_chars=0` 关闭摘要注入。摘录会省略内容，不是完整事实记录。

`await agent.compact(keep_recent=2, summarize="model")` 将上次摘要、新的用户输入及最终回答分批发给当前模型，不提供工具，也不直接发送中间调用参数、工具原文和笔记表。用户输入和最终回答仍可能包含敏感信息。单个问答无法放入窗口、响应超长、模型请求了工具、任务取消或数据冲突时，不更新持久化检查点。已经发送的请求仍可能计费。按批次记录模型事件，不重复计为用户任务。

也可把 `async def merge(previous, exchanges)` 传给 `summarize=`。它接收上次摘要和 `Exchange` 序列，返回非空字符串。宿主负责自定义服务的分批和费用。压缩不与运行、未处理的恢复点并发；同一分支被其他进程更新后，应重建 `Agent` 读取最新状态。

## 长期笔记与召回

```python
store.remember("语言", "中文", pinned=True)
store.remember("临时目标", "只比较检索延迟", branch="main", ttl=3600)
visible = store.memory.list_notes(branch="main")
matched = store.recall("检索", branch="main")
```

`ttl` 的单位是秒。过期笔记不参与列表或检索，并不意味着数据库已物理擦除。分支同名笔记会遮蔽共享版本；分支项过期或移除后，共享版本重新可见。`forget()` 不删除以前的历史回答、摘要、备份及已发送的数据。SQLite 明文存储，scope 是逻辑隔离，不是用户认证。每个信任域应使用独立数据库与文件权限。打开旧版会话只增建表，不重写原 `notes`。

默认仅关键词召回。若确实允许将查询和可见笔记交给向量服务，可以显式配置：

```python
from loopkite_rag import Embeddings, SemanticRanker

# 替换为自己的本地服务；0.75 仅为示例，需用标注样本校准。
embed = Embeddings("your-embedding-model", "http://127.0.0.1:8000/v1")
ranker = SemanticRanker(embed, min_similarity=0.75)
agent = Agent(DemoModel(), store=store, rank_notes=ranker)
```

`rank_notes` 只接收当前可见且不超长的非置顶候选，返回候选下标。它可能看到**比最终进入模型的笔记更多**的候选。两路结果按倒数排名融合，置顶优先但不突破条数和字符预算。排名结果仅在本次任务中复用；查询变化、到期、覆盖或遗忘会使快照失效。异常或超时时回退到本地检索，取消会向上传播。向量服务成本不计入聊天模型的 usage。CLI `/memory 查询` 仅执行本地关键词检索。

## 工具结果分页

默认仍按 `Limits.result_chars` 截断。`result_cache_chars` 大于零时，工具输出超过单条限制但能放入剩余缓存，就返回预览和随机引用。`read_result(ref, offset, length)` 以 Unicode 字符为单位，偏移从零开始；仍受工具调用预算、权限和模型窗口约束。容量不足时回退到截断。缓存只在本次运行中可读，不是文件系统，也不支持跨会话或 `/resume` 取回。预览和实际读取的片段可能进入会话数据库。
