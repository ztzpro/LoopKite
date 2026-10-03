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
