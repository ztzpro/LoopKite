# 检索、任务协作与本地验收

## 安装与升级

在 Windows x64 的 PowerShell 7.4+ 中，从仓库根目录运行 `.\scripts\setup_python.ps1`。首次运行需要联网和系统自带的 `tar.exe`。脚本从 `build\downloads` 复用经 SHA-256 校验的便携 CPython 压缩包，把解释器和 pip 安装的依赖放在项目 `python\` 下，不修改系统 PATH。可在 IDE 中选择 `python\python.exe`。如果此目录已有其他 Python，请先手动移走，脚本不会覆盖它。

`requirements.txt` 锁定 Windows x64、CPython 3.13 的运行依赖（含 MCP 客户端）；`requirements-dev.txt` 和 `requirements-build.txt` 分别增加开发和打包工具。升级依赖时同步检查包内 `pyproject.toml` 的版本范围和对应 requirements 的版本、wheel 哈希。可用 `.\python\python.exe -m pip hash <wheel路径>` 计算已核对来源的 wheel 哈希。其他平台按各包的 `pyproject.toml` 安装，不复用 Windows 专用锁定文件。

开发环境会以可编辑方式安装八个本地包，不会安装或启动 ToolUniverse。用 `.\python\python.exe -m loopkite_cli --version` 核对安装元数据。下列命令行入口位于 `python\Scripts\`，也可以像示例一样按模块启动。

| 入口 | 能力 | 什么时候需要外部服务 |
|---|---|---|
| `loopkite` | 单次任务、交互终端、分支、笔记、MCP | 发送消息或请求模型摘要时使用已配置的模型；显式配置 MCP 时连接工具服务 |
| `loopkite-web` | 本地对话和执行轨迹 | 应用真实模型后发送消息，或点击「测试连接」时 |
| `loopkite-eval` | 汇总现有 JSONL 事件 | 无 |
| `loopkite-bench` | 按案例运行和回归检查 | 指定 `--live` 时调用模型 |

离线模式不限制你主动安装的插件。插件代码在同一进程执行，务必只加载可信代码。旧版 `--store` 继续作为会话库；不要拿它当 `--index`。首次使用真实数据前应自行备份。索引、会话和评测输出可能包含敏感信息，建议存入已忽略的 `.loopkite/`。

## 从文档到证据

```python
from loopkite_rag import KnowledgeBase, phrase_rerank

kb = KnowledgeBase(path=".loopkite/manual.sqlite3", namespace="manual", rerank=phrase_rerank)
kb.add_document("examples/public-notes.md")
for hit in kb.search("筛选", k=3, per_source=1):
    print(hit.chunk.heading, hit.chunk.citation, hit.score)
    assert kb.resolve(hit.chunk.citation).text == hit.chunk.text
```

- Markdown 按常见 ATX 标题分段，保留父级标题；围栏代码中的 `#` 不创建章节。长段在换行或字符边界切分。PDF 只取可抽取文字，页码从 1 开始，偏移是该页抽取文本中的字符序号，而非字节位置。
- SQLite 记录来源、页、偏移、原文片段、章节路径和可选向量。首次搜索建立内存倒排表，重复查询复用；更新来源或更换来源筛选集合会重建。基于同一旧快照写入时，过期写入抛 `IndexConflict`，此时请重开对象。多个文件逐来源提交，不保证整批原子性。
- 默认以文件名为来源 ID。同一批中重名文件会被拒绝。再次导入同名文件会替换其旧块，略过未变化的文本向量；不会按目录快照推断应删除哪些文件。`remove_source(name)` 只移除指定索引来源，不删除原文。旧引用不是内容哈希；原文更新后要重新核对引用。
- `KnowledgeBase(path=..., embed=..., embedding_id="模型名及修订号")` 才启用持久化向量。改变模型、块长或重叠量请使用新命名空间并重新导入。只在你允许发送文档内容时才接入远端向量服务。向量按精确余弦计算，适合小型语料。
- 自动模式有向量时使用混合检索，否则使用 BM25。`per_source` 在重排前约束每来源候选数。`phrase_rerank` 是离线规则，不是训练后的交叉编码器。医疗插件的 `verify_quote` 只查逐字匹配，不判断陈述可信度、疗效或诊疗建议。

## 两种并行方式

`.\python\python.exe examples/parallel_research.py` 演示宿主直接控制两项并行查询。另一种做法是通过 `--workers --worker-concurrency 3` 让主模型自主使用 `delegate` 或 `delegate_many`。两个入口使用同一套受限子任务组。

```python
from loopkite_ai import DemoModel
from loopkite_core import Team


async def run_jobs():
    async with Team(DemoModel(), concurrency=2, max_jobs=4, timeout=20) as team:
        job = team.submit("first")
        outcomes = await team.gather(["second", "third"])
        return [await job.wait(), *outcomes]
```

`job.status` 区分排队、运行、完成、错误、超时与取消。`job.steer()` 仅在运行中接受指令，`job.cancel()` 单独取消，等待者超时不会隐式取消子任务。`gather` 按提交顺序返回；检查 `outcome.status` 再读取 `result.text`。整个批次被取消或退出上下文时，框架会取消并等待未完成的任务。计时包含等待并发槽的时间，不能撤回已经完成的外部操作。没有跨进程任务恢复或分布式队列。

自动组装仅传递 `delegable=True` 且不需要审批的工具。SDK 显式传给 Team 的工具由宿主负责审核，禁止审批工具和内置递归委派；工具描述与标记不能替代沙箱。子任务继承主任务的执行前拦截策略，但不继承主会话、笔记或用户审批通道。默认每个父运行最多委派 8 个任务，单个子任务独立计算轮数、工具次数和 Token 预算。父预算不是整棵任务树的总费用上限。

## 工作台与发布检查

工作台只绑定 `127.0.0.1`，面向单个可信用户，没有多租户认证。`POST /api/run` 返回 SSE，`POST /api/control` 需要当前 `session`、`run_id` 及 `steer`、`follow_up` 或 `cancel` 动作。两个接口都需要请求头 `X-LoopKite: 1`。会话过期或请求结束后不能复用旧控制指令。网页「导出记录」只导出本次任务的带序号事件，不含正文；工具名、ID 与耗时依然可能敏感。

```powershell
.\python\python.exe dev.py test
.\python\python.exe -m ruff check .
.\python\python.exe -m ruff format --check .
.\python\python.exe -m pip check
$packages = (Get-ChildItem -Directory .\packages\loopkite-*).FullName
.\python\python.exe -m pip wheel --no-index --no-deps --no-build-isolation --wheel-dir dist @packages
.\python\python.exe scripts/verify_wheels.py dist
```

校验脚本读取根目录的项目版本，校验八个 wheel 的 ZIP 完整性、元数据、内部依赖、入口点和静态资源。它不会执行发布。单独安装通用部分时，不安装 `loopkite-medical`，不声明 `loopkite-core[mcp]`；相关测试会跳过。使用真实服务之前还需要在授权环境核对模型兼容性、数据出境规则、MCP 工具名称和费用。

要生成 Windows x64 便携包，运行 `.\scripts\build_windows.ps1`。脚本在 `build\` 下单独解压一份 Python，安装锁定的构建依赖和已校验的本地 wheel，运行单元测试，再用 PyInstaller 打包 CLI 和 Web。脚本会解压 ZIP 并离线验证两个入口、文档检索、插件和 Web 流式响应。验证通过后，`dist\` 下会生成 `LoopKite\`、版本化 ZIP 及 `.sha256`。分发时使用 ZIP，不要单独复制 EXE。此过程不依赖开发用的 `python\`，也不会发布到远程。
