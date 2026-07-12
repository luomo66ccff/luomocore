# LuomoCore

LuomoCore 是一份会自己更新的个人运维日志：一半是状态页，一半是事件记忆库。它采集主机与容器指标、归纳常见日志、记录部署和故障事件，并把每日变化整理成可阅读的 Markdown 报告。

与传统监控栈相比，它更关注“今天发生了什么、为什么值得记住”，而不是替代 Prometheus、Loki 或完整告警平台。

## Four views of the same system

- **Status**：组件健康、历史采样、事件与公开摘要。
- **Ops**：CPU、内存、磁盘、网络、Docker 和选定 systemd 服务。
- **Brain**：提交、部署、告警、人工笔记及外部 Agent 快照组成的事件流。
- **Reports**：按日期生成的 Markdown 日报，可在页面阅读或通过公共 JSON 获取当天摘要。

状态组件和事故可以从管理页维护；LuomoFile 与 AstrBot 等外部服务是可选集成，默认示例全部关闭。

## First journal entry

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

为 `ADMIN_PASSWORD` 设置强密码，为 `LOCAL_ADMIN_TOKEN` 与 `REMOTE_AGENT_TOKEN` 分别生成随机值。然后启动核心服务：

```bash
mkdir -p data reports backups
docker compose up -d --build luomocore
curl http://127.0.0.1:8787/health
```

应用只映射到 `127.0.0.1:8787`。`proxy` 与 `tunnel` 是显式 Compose profile，不会在普通 `docker compose up` 时意外占用 80/443 或启动空 token 的 Tunnel。

```bash
# 二选一，按你的入口架构启用
docker compose --profile proxy up -d
docker compose --profile tunnel up -d
```

## Event ingestion

受保护的事件接口接收来源、项目、类型、标题、严重度和标签：

```bash
curl -X POST http://127.0.0.1:8787/api/brain/event \
  -H 'Authorization: Bearer <LOCAL_ADMIN_TOKEN>' \
  -H 'Content-Type: application/json' \
  -d '{"source":"deploy","project":"demo","event_type":"release","title":"v1 shipped","severity":"info"}'
```

也可以在容器内运行 `scripts/add_brain_event.py`。事件设计与日报关系见 [docs/EVENTS.md](docs/EVENTS.md)。

## Useful operations

```bash
docker compose exec -T luomocore python scripts/run_status_checks.py
docker compose exec -T luomocore python scripts/generate_report_once.py
docker compose exec -T luomocore python scripts/backup_data.py
docker compose exec -T luomocore python scripts/smoke_test_public_ops.py
```

运行数据分别位于 `data/`、`reports/` 与 `backups/`，均被 Git 忽略。备份前先确认目标卷有足够空间，并单独保护 `.env`。

## Trust boundary

挂载 `/var/log` 会让应用看到宿主日志；挂载 Docker socket 即使标记为只读，仍可能授予高权限 Docker API 访问。公开部署前请阅读 [SECURITY.md](SECURITY.md)，并考虑使用 Docker Socket Proxy 只暴露所需查询。

## License

[MIT](LICENSE) © 2026 Luomo
