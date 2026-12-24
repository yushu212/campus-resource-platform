# 验证与运维脚本

从仓库根目录运行。安装依赖用 `uv sync --frozen`。

| 验证命令 | 检查内容 | 数据范围 |
|---|---|---|
| `uv run python scripts/check_migrations.py` | 单一迁移头、空库建表、初始版本带数据升级及模型比对 | 临时 SQLite 文件。可追加 `--database-url` 指向专用空测试库 |
| `uv run python scripts/mutation_check.py` | 同座冲突、越权审计、未签到违约和邮件去重 | 临时代码副本和 SQLite。追加 `--report 路径` 可输出报告 |
| `python3 scripts/smoke_check.py` | 登录、预约幂等、冲突、教室审批与整室占用 | 会向 `SMOKE_BASE_URL` 指定的演示环境写入测试业务数据。可选 `MAILPIT_URL` 检查收件箱服务 |
| `node optional-agent/dsh-campus-resource/smoke-check.mjs` | 插件通过 HTTP 预览、拒绝、确认和取消 | 仅对临时演示环境运行。脚本使用演示账号 |

CI 使用一次性 Compose 项目，API 和 Mailpit 默认分别监听本机 8000、8025 端口。请勿在真实业务环境运行冒烟脚本。

## 生产维护

[部署和回退步骤](../docs/04-delivery-and-ethics/deployment.md) 说明了人工审批和备份要求。`restore_postgres_backup.sh` 会替换数据库，`rollback_production.sh` 还会切换到指定发布标签。两者都不在自动测试中执行。
