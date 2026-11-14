# 离线基准与回归门槛

## 运行同一组案例

先在仓库根目录运行 `.\scripts\setup_python.ps1`，再在同一目录执行以下命令。报告文件必须是新路径，不覆盖已有报告。

```powershell
New-Item -ItemType Directory -Force .loopkite | Out-Null
.\python\python.exe -m loopkite_cli.bench examples/bench.jsonl --document examples/public-notes.md --workers --repeat 3 --concurrency 2 --out .loopkite/base.json --min-pass 1
.\python\python.exe -m loopkite_cli.bench examples/bench.jsonl --document examples/public-notes.md --workers --repeat 3 --concurrency 2 --baseline .loopkite/base.json --min-pass 1
```

去掉第二条命令里的 `--workers` 可以验证回归门槛：`parallel` 案例将无法调用 `delegate_many`。返回码 0 表示满足指定门槛，1 表示未达标或有新增失败，2 表示参数、数据集或报告不合法。默认最低通过率为 0，自动验收应显式给 `--min-pass`。基线要求案例、文档内容指纹和重复次数一致；按 `(id, attempt)` 配对，而非只比较平均分。并发度、模型、插件和环境仍需自行控制。

## 案例格式

每行一个 UTF-8 JSON 对象。`id` 唯一，`prompt` 非空，以下检查至少一项，所有指定项都通过才算成功：

```json
{"id":"doc","prompt":"/tool search_documents {\"query\":\"筛选\"}","contains":["KT-17"],"citations":["public-notes.md#p1:0"],"tools":["search_documents"]}
```

| 字段 | 判断方式 |
|---|---|
| `answer` | 去除两端空白后全文相等 |
| `contains` | 必须全部出现在回答中 |
| `citations` | 检查 `[标识]` 标记存在，不证明引文正确或支持结论 |
| `tools` | 所有已结束调用的名称和次数，包括子任务、拒绝及失败；不比较并发完成顺序 |

`examples/bench.jsonl` 检查通用管线，`examples/medical_demo.jsonl` 检查文献插件。它们为离线指令设计，不能直接代表真实模型正确率。`--live` 会把自定义问题和工具结果发送到配置的服务，可能计费，请使用有授权的资料。每次试验创建新 Agent，工具、索引和模型实例可以共享，第三方插件必须适合并发。输出含案例 ID、文件名和模型名，请勿在这些字段放入机密内容。

## 指标与实验边界

`pass_rate` 是任务达标率，`performance.completed` 是正常结束的顶层任务数；未知工具被正确拒绝时，任务可以达标，但仍是一次工具失败。父任务延迟包括子任务等待时间，不能再加总子任务延迟。`tool_seconds` 是各工具时间之和，可能大于墙钟时间。`--rates 输入 缓存输入 输出` 使用同币种每百万 Token 价格；缺少任一模型尝试用量时不计算完整费用。工具服务、模型缓存写入或向量服务的额外费用不在这里估算。

```powershell
.\python\python.exe examples/retrieval_comparison.py
.\python\python.exe examples/tool_comparison.py
.\python\python.exe examples/profile_retrieval.py
.\python\python.exe examples/context_memory.py
```

- 检索比较使用明确列出的双语概念词表模拟向量，只演示 BM25、向量、RRF 和规则重排的差别。不能替代独立标注的大样本盲测。
- 工具实验固定 100 个模拟工具，分别记录调用轮数和累计 schema 估算量。延迟加载多一次搜索；这里不估算真实网络耗时。
- 本地性能实验在 2,000 条短记录上顺序查询 100 个唯一编号，分开报告首次建表与热查询。高频词、长文档、频繁改变来源范围以及向量检索都可能得到不同结果。
- 上下文实验使用同一份模拟历史对比窗口视图，不把估算 Token 当作真实用量。外部调用之前先看 [上下文与记忆](context-memory.md) 的数据边界。
