# 知栖校园资源服务平台

复旦大学 · 软件过程管理与工程伦理 · 第 29 组

![系统架构、跨模块契约与六人分工](docs/02-architecture/platform.svg)

学生可以查座、申请整间教室、报修并接收通知。管理端提供角色权限、空间启停、预约利用率和审计记录。主服务、资源服务和 worker 共用数据库，核心业务无需安装 DSH。

| 入口 | 内容 |
|---|---|
| [01 需求](docs/01-requirements/requirements.md) | [详细需求](docs/01-requirements/requirements-detailed.md) · [产品规格](docs/01-requirements/校园资源平台需求规格说明书.md) |
| [02 架构与分工](docs/02-architecture/architecture.md) | [ADR-001](docs/02-architecture/ADR-001.md) · [接口契约](docs/02-architecture/api-contracts.md) · [仓库目录](docs/02-architecture/仓库目录说明.md) |
| [03 AI 协作](docs/03-ai-collaboration/README.md) | [跨包依赖与断网反例](docs/03-ai-collaboration/D-架构纠偏.md) · [开发记录](docs/03-ai-collaboration/ai-worklog.md) |
| [04 交付与伦理](docs/04-delivery-and-ethics/D-验收.md) | [部署](docs/04-delivery-and-ethics/deployment.md) · [伦理](docs/04-delivery-and-ethics/ethics.md) · [早期验收报告](docs/04-delivery-and-ethics/archive/课程项目变更与验收报告.md) |

## 现在能演示什么

- 学生按固定插座、移动导轨插座等条件查座，预约后可用房间动态码或扫码签到。系统拦截同座冲突及同一学生的重叠预约。
- 管理员可按日期、空间查看分时预约利用率，管理资源启停、角色权限和最长预约时长。最长时长默认 4 小时，可由管理员调整。
- 教室申请经过两级审批；最终通过后才锁定全室座位。
- 报修可派单、维修、验收和评价；维修开始时占用相关资源，验收后释放。
- 屏幕使用仅绑定一个房间的专用令牌展示每日签到码。
- worker 处理预约提醒、未签到释放、申请超时、维修超时升级；配置 SMTP 后可投递邮件。
- 可选 Agent 的写操作接口要求先预览，再由用户明确确认。

## 本地运行

需要 Python 3.12 和 uv。首次运行：

```sh
uv sync --frozen
uv run alembic -c backend/alembic.ini upgrade head
uv run uvicorn campus_app.main:app --app-dir backend --reload
```

浏览器打开 <http://127.0.0.1:8000>。开发环境默认使用 `data/campus.db`，并在完成数据库迁移后写入虚构演示数据。演示账号密码均为 `demo2026`：`student`、`approver1`、`approver2`、`repair`、`admin`。接口说明见 `/api/docs`。

M2 终审与已批准申请的取消、M3 开始维修与验收需要 D 资源服务。另开一个终端，使用与主服务相同的数据库，在本机回环地址启动：

```sh
uv run uvicorn campus_app.resource_service:app --app-dir backend --host 127.0.0.1 --port 8001
```

运行 `docker compose up --build --wait` 可同时启动主服务、资源服务、worker、PostgreSQL 和 Mailpit。浏览器打开 <http://127.0.0.1:8025> 查看测试邮件。本机单独启动时，将 SMTP 和数据库配置导出为进程环境变量。

异步业务任务需单独启动：

```sh
PYTHONPATH=backend uv run python -m campus_app.worker
```

邮件提醒还需要在启动 API 和 worker 前设置 SMTP 环境变量（Compose 会读取 `.env`）。没有邮件服务时，站内通知仍可用。屏幕签到页为 `/screen.html?room_id=LIB-1`，需由管理员先在系统管理页签发房间屏幕令牌并配置到该屏幕浏览器。

## 检查

```sh
uv run ruff check backend scripts
uv run ruff format --check backend scripts
uv run pytest -q
uv run python scripts/check_migrations.py
uv run python scripts/mutation_check.py
node --test optional-agent/dsh-campus-resource/contract.test.mjs
```

默认的业务测试使用独立 SQLite 文件。设置 `TEST_POSTGRES_URL` 为专用 PostgreSQL 测试库的 SQLAlchemy 连接串（使用 `postgresql+psycopg` 驱动）后，运行同一条 `uv run pytest -q` 即可复测。每个用例在新建的独立 schema 内从空库执行 Alembic 迁移，用毕移除该 schema；测试账号需要建 schema 权限。

浏览器验收需先运行 `uv run playwright install chromium`，然后设置 `RUN_BROWSER_TESTS=1` 再执行 pytest。已有 Chrome 时可通过 `CHROMIUM_PATH` 指定可执行文件。验收套件会在回环地址启动真实 HTTP 资源服务和临时 SMTP 收件箱，使用虚构账号测试，不需要外部邮箱。

容器配置见 [Compose](compose.yaml)。[GitHub Actions](https://github.com/yushu212/campus-resource-platform/actions) 运行风格检查、浏览器、迁移、双数据库及临时环境冒烟测试。组内测试环境和生产发布以各自工作流记录为准。

## 代码导航

[完整目录](docs/02-architecture/仓库目录说明.md) · [验证与运维脚本](scripts/README.md) · [可选 DSH 插件](optional-agent/dsh-campus-resource/) · [启动阶段存档](docs/04-delivery-and-ethics/archive/)

- `backend/campus_app/modules/` 按 M1、M2、M3、D、Agent 划分业务包。`routers/` 对接公开路由，`contracts/` 定义占用接口与客户端。
- `demo/js/` 分离公共请求、预约历史、教室申请、工单与运营看板。`demo/app.js` 负责应用入口和页面事件。
- `backend/tests/` 包含架构边界、模块行为和跨进程回归。迁移位于 `backend/migrations/`。
- 项目使用 AI 辅助开发。自动检查、个人审查、真实 DSH 会话与生产发布分别记录。分工和技术决策以 [ADR-001](docs/02-architecture/ADR-001.md) 为准。
