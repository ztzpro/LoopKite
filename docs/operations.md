# 检索、任务协作与本地验收

## 安装与升级

在 Windows x64 的 PowerShell 7.4+ 中，从仓库根目录运行 `.\scripts\setup_python.ps1`。首次运行需要联网和系统自带的 `tar.exe`。脚本从 `build\downloads` 复用经 SHA-256 校验的便携 CPython 压缩包，把解释器和 pip 安装的依赖放在项目 `python\` 下，不修改系统 PATH。可在 IDE 中选择 `python\python.exe`。如果此目录已有其他 Python，请先手动移走，脚本不会覆盖它。

`requirements.txt` 锁定 Windows x64、CPython 3.13 的运行依赖（含 MCP 客户端）；`requirements-dev.txt` 和 `requirements-build.txt` 分别增加开发和打包工具。升级依赖时同步检查包内 `pyproject.toml` 的版本范围和对应 requirements 的版本、wheel 哈希。可用 `.\python\python.exe -m pip hash <wheel路径>` 计算已核对来源的 wheel 哈希。其他平台按各包的 `pyproject.toml` 安装，不复用 Windows 专用锁定文件。

开发环境会以可编辑方式安装九个本地包，不会安装或启动 ToolUniverse。用 `.\python\python.exe -m loopkite_cli --version` 核对安装元数据。下列命令行入口位于 `python\Scripts\`，也可以像示例一样按模块启动。

| 入口 | 能力 | 什么时候需要外部服务 |
|---|---|---|
| `loopkite` | 单次任务、交互终端、分支、笔记、MCP | 发送消息或请求模型摘要时使用已配置的模型；显式配置 MCP 时连接工具服务 |
| `loopkite-web` | 本地对话和执行轨迹 | 真实模型请求、测试连接、启用的 MCP 服务发现与调用 |
| `loopkite-eval` | 汇总现有 JSONL 事件 | 无 |
| `loopkite-bench` | 按案例运行和回归检查 | 指定 `--live` 时调用模型 |

离线模式不限制你主动安装的插件。插件代码在同一进程执行，务必只加载可信代码。旧版 `--store` 继续作为会话库；不要拿它当 `--index`。首次使用真实数据前应自行备份。索引、会话和评测输出可能包含敏感信息，建议存入已忽略的 `.loopkite/`。

## 工具配置与权限

Web 与 CLI 在安装版中读取用户目录的 `.loopkite/tools.json`，在便携版中读取 `Data/tools.json`，可用 `--tools-config 路径` 指定独立配置。文件含本机路径和 MCP 地址，请勿共享或放入密钥。未选中「保存到本机」时，已有文件保持不变。`--no-saved-tools` 忽略已保存配置。显式传入文档、索引或插件会整体替换本次运行的知识来源和领域选择；显式 MCP 参数替换已保存的服务列表。命令行覆盖默认不写回。

```powershell
# 独立试验配置，不改变默认配置。写入前会校验工具和文档。
.\python\python.exe -m loopkite_cli --tools-config .loopkite/demo-tools.json --no-saved-tools --document examples/public-notes.md --worker-concurrency 2 --save-tools
.\python\python.exe -m loopkite_web --demo --tools-config .loopkite/demo-tools.json
.\python\python.exe -m loopkite_cli --tools-config .loopkite/demo-tools.json --list-tools
```

- CLI 的 `/tools` 列出实际工具，`/tools 名称` 显示说明和 JSON 参数，`/tools reload` 重新读取配置并重建代理。重载不保留纯内存对话；使用 `--store` 时从原分支读取记录，切换领域需重启。`--no-calculate` 与 `--no-workers` 分别关闭计算器和委派。
- `--workspace 目录` 允许读取该目录下的 `.md`、`.txt`、`.csv`；加 `--writable` 才可申请新建文件。工作目录不是系统沙箱；授权读取意味着内容可能发送给模型。不要使用系统目录或放有隐私数据的目录。
- Web 的文件选择器在**运行服务的电脑**上打开，也可粘贴本地绝对路径。应用时重建内存索引，只保存路径；原文件移动后需重新指定。通过 `--index` 挂载的 SQLite 索引由启动参数管理，网页不改写其来源清单，也不把索引持久化为共享配置。
- MCP 支持多个服务，每个服务使用独立名称和白名单。仅限 HTTPS 或本机回环 HTTP，不接受带凭据、查询串或片段的地址。启用服务后，启动、重载和应用时会重新发现；停用或移除后不再调用。按需工具先通过 `search_tools` 检索。`--demo` 也会执行实际工具；完全离线测试请配合 `--no-saved-tools`，不要启用外部服务。
- Web 运行中拒绝切换工具。文件新建和 MCP 调用显示一次性审批框，拒绝、断开或 25 秒未确认不会放行；参数不进入导出的执行轨迹。非交互 CLI 默认拒绝。变更工具只影响当前进程；其他进程请重载或重启。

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

## 发布版更新

服务只读取 `https://github.com/ztzpro/LoopKite/releases/latest/download/release-manifest.json`，不需 GitHub Token。仅识别 `vX.Y.Z` 稳定版。缓存仅供展示，应用更新前重新读取并比对，不接受网页传入的 URL、文件路径或摘要。检查失败时仍可离线使用，首次正式发布前可能返回 404。

更新器只在确认后下载到应用目录的 `.loopkite-update-<随机 ID>`。下载目标包括同一标签的 `updater-x64.exe` 与便携 ZIP。分别校验大小和 SHA-256；未签名的摘要不能独立证明发布者身份。此功能只适用于可信、可写的目录，不能由 Agent 调用。不要以管理员身份运行更新器。

Web 任务运行期间请等待任务完成再更新。CLI 非交互安装须显式传 `--yes`。更新器等旧进程退出后获取独占锁，替换两个程序、`_internal`、版本文件、官方说明和示例；其余文件（包括 Data、便携标记、卸载信息和自有文档）不在替换清单内。成功后在后续启动时回收备份。更新不会迁移数据库或保留内存会话；重启会恢复原 Web 端口及启动时的演示模式，其他临时参数请自行重新指定。

若新进程在就绪前退出，更新器尝试回滚；若新进程仍在运行但没有在限时内确认，不冒险覆盖，保留 `backup`、`failure.log` 等诊断文件。发生断电或恢复失败时，请先关闭全部实例，备份用户数据和该目录，再从可信发行包修复，勿直接清空目录。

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

校验脚本读取根目录的项目版本，校验九个 wheel 的 ZIP 完整性、元数据、内部依赖、入口点和静态资源。它不会执行发布。单独安装通用部分时，不安装 `loopkite-medical`，不声明 `loopkite-core[mcp]`；相关测试会跳过。使用真实服务之前还需要在授权环境核对模型兼容性、数据出境规则、MCP 工具名称和费用。

要生成 Windows x64 便携包，运行 `.\scripts\build_windows.ps1`。脚本在 `build\` 下单独解压一份 Python，安装锁定的构建依赖和已校验的本地 wheel，运行单元测试，再用 PyInstaller 打包 CLI 和 Web。脚本会解压 ZIP 并离线验证两个入口、文档检索、插件和 Web 流式响应。验证通过后，`dist\` 下会生成 `LoopKite\`、版本化 ZIP 及 `.sha256`。分发时使用 ZIP，不要单独复制 EXE。此过程不依赖开发用的 `python\`，也不会发布到远程。

## 构建与发布 Windows 正式版

使用 PowerShell 7.4+，在 Windows x64 上安装 CMake 3.25+、Ninja、带 clang-cl 与 lld-link 的 LLVM，以及 Visual Studio C++ Build Tools 和 Windows SDK。开发者命令行环境只提供头文件、静态运行库和 Windows SDK；不生成 Visual Studio 工程。安装器可指定 `-Compiler <ISCC.exe 路径>` 或使用 `-Bootstrap` 下载并核验项目内的便携编译器。

```powershell
.\scripts\build_windows.ps1
.\scripts\build_updater.ps1
.\scripts\build_installer.ps1 -Bootstrap
.\python\python.exe -I -X utf8 scripts\release.py
```

最后一步只在 `dist` 生成供本地核对的 `release-manifest.json`，不上传。可在 GitHub Actions 的 **Windows release** 工作流中手动运行同一构建，手动触发只产生 Actions artifact。首次发布前应在干净 Windows 环境人工验证安装、卸载和版本升级；在仓库设置中限制谁可以推送正式标签。

正式发布时，根项目和九个包的版本、内部依赖约束、待发布标签 `vX.Y.Z` 必须一致。仅 `ztzpro/LoopKite` 的正式版标签推送触发有写权限的发布任务，使用短期 `GITHUB_TOKEN`。上传 Setup、Portable ZIP 和 `updater-x64.exe` 后，工作流逐项核对 GitHub 的 `digest`、文件名、大小和状态，再生成带发行说明的正式清单，上传并复核全部四件资产。只有通过后才发布为 Latest。不生成额外的 Update ZIP、独立签名或更新分支。

校验失败不覆盖已有 Release；如已有同名草稿，需人工核实后再处理。不要把本地预览清单当作 GitHub 校验过的发行清单。发布后建议重新下载四个附件，核对清单并在隔离环境执行一次从上一版本升级的验收。
