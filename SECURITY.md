# Security Policy

## High-trust inputs

LuomoCore 可读取宿主日志、Git 工作区和 Docker API，并能接收远程事件。因此它应被视为高权限内部工具，而不是普通公开状态页。

生产基线：

- 管理页面置于 HTTPS 和第二层身份验证之后；
- 8787 只监听回环地址；
- `LOCAL_ADMIN_TOKEN` 与 `REMOTE_AGENT_TOKEN` 分离并定期轮换；
- 日志解析和事件上报在入库前执行敏感字段脱敏；
- Docker socket 优先替换成只读 Socket Proxy；
- `data/`、`reports/`、`backups/` 与 `.env` 不提交到 Git。

涉及认证绕过、任意文件读取、命令执行、事件伪造或日志秘密泄露的问题，请通过 GitHub 私密安全公告报告。
