# 知栖校园资源服务平台

复旦大学 · 软件过程管理与工程伦理 · 第 29 组

**同一间教室，谁能用、为什么不能用、什么时候重新开放？** 知栖把个人订座、整室审批和物业维修放在同一张资源目录上。学生查座时可以看到占用来自哪张单，管理人员能追溯每次变更。

**[课程汇报｜当 AI 能写代码，开发者还要做哪些判断？](deliverables/AI协作开发与工程伦理实践汇报.md)**

从一名按时到达却因维修无法签到的学生说起，用六张图讲清需求、分工、权限、AI 纠偏、测试和工程责任。

[仓库目录](docs/02-architecture/仓库目录说明.md)　·　[数据库变更记录](backend/migrations/README.md)　·　[全部文档](docs/README.md)　·　[六个实现难点与 AI 纠偏](docs/03-ai-collaboration/ai-steering-and-pitfalls.md)　·　[答辩提纲](deliverables/答辩提纲.md)　·　[运行项目](#本地运行)

[![知栖架构与六人分工，点击查看大图](docs/02-architecture/platform.svg)](docs/02-architecture/platform.svg)

[高清 PNG](deliverables/架构与六人分工.png) · [架构详解](docs/02-architecture/architecture.md) · [设计取舍](docs/02-architecture/ADR-001.md) · [HTTP 契约](docs/02-architecture/api-contracts.md)

## 六人分工与代码入口

| 主责 | 负责的问题 | 代码入口 |
|---|---|---|
| A · 座位预约 | 防止同座抢占和同人重复预约，支持动态码与扫码签到 | [M1](backend/campus_app/modules/m1_seat/) · [签到屏](demo/screen.html) |
| B · 教室申请 | 两级审批、驳回、超时和撤销，终审后才占用全室 | [M2](backend/campus_app/modules/m2_classroom/) · [审批入口](backend/campus_app/routers/m2.py) |
| C · 物业报修 | 从派单到验收，保护因维修无法入座的学生 | [M3](backend/campus_app/modules/m3_maintenance/) |
| D · 公共架构 | 权限、空间目录、占用与释放、利用率和接口边界 | [公共层](backend/campus_app/modules/d_shared/) · [资源服务](backend/campus_app/resource_service.py) · [契约](backend/campus_app/contracts/) |
| E · 测试与交付 | 定时任务、通知投递、审计检索、数据迁移和持续集成 | [后台](backend/campus_app/worker.py) · [迁移](backend/migrations/) · [工作流](.github/workflows/) |
| F · 智能助手 | 缺参追问、预览、拒绝、确认与权限复核 | [网关](backend/campus_app/modules/agent_gateway/) · [可选插件](optional-agent/dsh-campus-resource/) |

表中列出责任范围。个人交付以各自的 PR 和验收记录为准。核心功能可直接通过网页使用。

## 实现难点与 AI 纠偏

- **停掉资源服务，为什么还能取消教室？** 最初只检查取消后能否订座，主进程直接改库也能通过。补上断网、恢复和重复取消后，网页与 Agent 都必须走同一个资源服务。[失败记录](docs/03-ai-collaboration/cases/D-架构纠偏.md)
- **9 点 55 分开始维修，10 点预约的学生会被记违约吗？** 仅阻止新预约会漏掉旧预约。我们要求 AI 分别处理临近、正在使用和较远的预约，并检查学生的违约记录。[维修案例](docs/03-ai-collaboration/cases/C-维修免责.md)
- **测试报错就算发现了缺陷吗？** 先跑正常基线，再故意破坏四条规则，要求指定用例失败。环境加载失败单独报告。[变异实验](docs/03-ai-collaboration/mutation-testing-report.md)

[其余案例与复现命令](docs/03-ai-collaboration/ai-steering-and-pitfalls.md) · [需求与待确认政策](docs/01-requirements/requirements.md) · [工程伦理](docs/04-delivery-and-ethics/ethics.md)

## 本地运行

### 一次启动全部服务

安装 Docker Compose 后，在仓库根目录运行下列命令。默认启动主服务、资源服务、后台任务、PostgreSQL 和 Mailpit。

```sh
docker compose up --build --wait
```

打开 [平台](http://127.0.0.1:8000) 或 [测试收件箱](http://127.0.0.1:8025)。学生演示账号为 `student`，密码为 `demo2026`。停止服务用 `docker compose down`。演示凭据仅用于本地环境。

### 使用 Python 3.12 和 uv 分进程运行

先在第一个终端启动主服务。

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

在第三个终端启动定时任务。自定义数据库和 SMTP 配置时，三个进程应使用相同的环境变量。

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

本地启动使用根目录的 [compose.yaml](compose.yaml)。镜像、环境变量示例和测试、生产配置集中在 [deploy/](deploy/)。[GitHub Actions](https://github.com/yushu212/campus-resource-platform/actions) 运行风格检查、浏览器、迁移、双数据库及临时环境冒烟测试。组内测试环境和生产发布以各自工作流记录为准。

[验证脚本](scripts/README.md) · [部署和回退](docs/04-delivery-and-ethics/deployment.md) · [组内协作规则](AGENTS.md)
