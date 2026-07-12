# Event Vocabulary

LuomoCore 的 Brain 不是聊天记录仓库，而是可检索的运维事实流。每条事件应简短、自包含，并且不含秘密。

## Suggested sources

| Source | Use |
| --- | --- |
| `git` | 合并、发布、回滚和重要提交 |
| `deploy` | 环境部署及配置切换 |
| `monitor` | 自动健康检查与阈值事件 |
| `operator` | 人工排障、维护窗口和决定 |
| `agent` | 其他服务上报的规范化快照 |

## Severity

- `info`：正常变化或可追踪里程碑。
- `warning`：需要观察但尚未影响服务。
- `error`：已经出现用户影响或数据风险。
- `critical`：需要立即处理并建立事故记录。

标题应描述结果，例如“File Hub storage entered degraded state”，不要只写“checked storage”。详细说明可以引用内部工单编号，但不能粘贴 token、Cookie、完整环境变量或用户内容。

## Daily reports

日报从指标、状态和事件聚合而来。事件标签越稳定，跨日检索越可靠。建议使用小写、逗号分隔的有限词表，例如 `deploy`, `storage`, `network`, `security`。
