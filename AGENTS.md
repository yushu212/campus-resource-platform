# 项目协作规则

## 需求来源

- 课程范围以项目根目录外用户提供的课程任务书为准；仓库 `docs/01-requirements/requirements.md` 是便于追踪的整理稿。
- 自然语言业务 Agent 是附加项。不得把 DSH 写成核心平台依赖，也不得声称 DSH 插件已安装或运行，除非有实际记录。
- 需求、参数和职责未获小组确认前，标为“待讨论”；不要伪造组员姓名、会议决议、审查签名、个人贡献或伦理反思。

## 编码和业务边界

- M1、M2、M3、D 使用同一套 FastAPI 代码交付，M2 终审必须通过 HTTP 调用独立的 D 资源进程；浏览器页面在 `demo/`，API 在 `backend/campus_app/`。
- M1/M2/M3 的跨模块资源占用必须通过 `ResourceHold` 留下模块和来源单号；状态变更应记录审计并保持通知幂等。
- 权限必须在服务端检查。不能仅靠前端隐藏按钮；敏感凭证不得返回给普通用户或写入日志。
- 预约起止、默认上限、签到和违约必须符合已确认需求；政策未确认前，不添加自动加重处罚。
- 数据库表结构只通过 `backend/migrations/` 变更。种子数据只使用虚构资料，且必须可重复运行。
- 外部邮件只能在配置 SMTP、用户留下通知邮箱后发送；不得把密码、令牌或真实学生信息提交进 Git。
- 新需求优先添加或更新行为测试；不能用检查常量/函数文本替代真实 API 行为验证。

## 修改前和验收

1. 说明需求编号、要改的模块、验收步骤和可能影响的其他模块。
2. coding agent 生成的代码、测试、迁移和文档都由对应组员阅读、修改并验收；AI 或自动测试不能替组员签收。
3. 运行 `uv run ruff check backend`、`uv run ruff format --check backend`、`uv run pytest -q`，并在临时空数据库执行 Alembic 升级。
4. 涉及公共 API、权限或数据结构时，需 D 与受影响的业务 owner 审查；最终审查责任由小组实际确定。
5. 失败时保留失败证据并修正；不得先改掉失败场景再声称测试通过。

## Git 和发布

- 每个需求使用短分支并发起 PR；提交信息说明需求或缺陷编号。
- PR 作者不能作为唯一审查者。公共接口/迁移需要至少一名受影响模块负责人参与。
- GitHub 远程仓库已公开。初始 AI 草稿提交必须清楚标注为 AI 生成并供组内审查；不得伪造组员提交、PR 或人工验收。后续需求提交、合并和发布仍按组员审查流程执行。
- CI 绿灯后才可部署测试环境；生产发布必须由小组人工批准，备份数据库并记录版本和回退办法。
- 发布说明必须区分“文件已经写好”“CI 已运行”“测试环境已部署”和“生产已发布”。

## 常用命令

```sh
uv sync --frozen
uv run ruff check backend
uv run ruff format --check backend
uv run pytest -q
DATABASE_URL=sqlite:////tmp/campus-migration-check.db uv run alembic -c backend/alembic.ini upgrade head
```

## D 公共层与跨模块依赖（INT-01）

- M1、M2、M3 和 Agent 分包维护。业务包不得通过绝对导入、相对导入或别名调用其他业务包的内部服务。公共操作经 contracts 或 D 提供的公共函数复用。
- 路由不得直接写 ResourceHold。M2 终审及已批准取消、M3 开工及验收须释放本地事务后经 contracts/holds_client.py 调独立资源服务。调用失败须提示刷新，禁止本地补写。新增内部契约要同时更新 API 手册、鉴权和断网重试测试。
- PostgreSQL 对需要同时锁房间与座位的操作先锁房间再锁座位，锁后复核启用状态。SQLite 写请求保留 BEGIN IMMEDIATE。停用不能使未结束的有效预约失去可用资源。
- 修改模块边界时运行 uv run pytest -q backend/tests/test_arch_boundaries.py 和真实 HTTP 行为用例。AST 检查只验证静态依赖，不能代替功能验收。
