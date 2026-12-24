# 模块任务 Spec：自然语言业务 Agent 网关、DSH 插件与 Web 确认台（成员 F）

- **模块归属**：D 与平台组（智能代理） · 成员 6（代号 F）
- **专属代码目录**：
  - 后端安全网关：`backend/campus_app/modules/agent_gateway/`（兼容导出 `backend/campus_app/routers/agent.py`）
  - 后端契约测试：`backend/tests/test_agent_gateway_contracts.py`
  - 可选 DSH 插件：`optional-agent/dsh-campus-resource/`
  - Web 确认抽屉：`demo/js/agent-assistant.js`
  - CI 门禁扩展：`.github/workflows/ci.yml`
- **课程定位**：课程任务书第五节**附加项**；核心平台（M1/M2/M3/D）不依赖 DSH，撤掉 `optional-agent/` 后核心业务 100% 独立可用。

---

## 1. 架构与物理隔离边界

```mermaid
flowchart LR
  User["学生 / 师生用户"] -->|自然语言会话| DSH["DSH 独立 Node 进程\noptional-agent/dsh-campus-resource"]
  User -->|浏览器核对摘要| WebUI["Web 确认台抽屉\ndemo/js/agent-assistant.js"]
  DSH -->|"HTTPS / 回环 HTTP + 普通学生 Bearer Token\n仅调公开 /api/v1/*"| API["FastAPI 主服务\n/api/v1/*"]
  WebUI -->|"Same-Origin Session Cookie\n仅调公开 /api/v1/agent/*"| API
  API --> GW["modules/agent_gateway/\n两阶段安全网关"]
  GW -->|"1. preview 写摘要表\n2. confirm 重验 RBAC 后调领域操作"| Domain["既有 M1/M2/M3/D 领域服务"]
  Domain --> DB[("SQLite / PostgreSQL 17\npending_agent_actions + 业务表 + 审计表")]
```

### 三条硬边界（严禁突破）

1. **零查库、零后端直调**：`optional-agent/dsh-campus-resource/` 为纯 Node.js ESM 包，禁止出现 `sqlite3`、`psycopg`、`sqlalchemy`、`campus_app` 导入或任何 `/internal/v1/*` 内部接口调用（由 `test_dsh_plugin_static_isolation_uses_public_http_api_only` 与 `contract.test.mjs` 双重守护）。
2. **最小权限原则**：DSH 插件运行只允许注入普通业务账号（如学生账号）在「账号与通知」页签发的个人 API 令牌（`CAMPUS_API_TOKEN`），禁止注入管理员令牌；服务端对每次调用实时校验 RBAC 权限，令牌撤销后立即 `401`。
3. **两阶段人类在环（Human-in-the-Loop）**：所有写操作严禁一步落库，必须先调用 `preview` 生成 5 分钟有效的待确认摘要单 `ACT-...`，向用户原样展示摘要并获明确同意后，才可调用 `confirm(confirmed=true)` 落库。

---

## 2. 需求追踪矩阵（需求 → 代码 → 测试）

| 需求编号 | 需求要点 | 实现位置 | 自动化验证入口 |
| --- | --- | --- | --- |
| `AGENT-01` | 公开 API 只读工具补齐（含 `campus_list_rooms` 空间目录、`campus_get_capabilities` 规则契约、座位/预约/教室申请/报修/通知/待确认单查询） | `optional-agent/dsh-campus-resource/tools.js`、`index.js` | `contract.test.mjs`、`smoke-check.mjs` |
| `AGENT-02` | 模糊请求与缺失参数强制追问，禁止脑补日期、整点时间、教室或用途 | `tools.js`（`validateSeatSearchArgs`、`validatePreviewPayload`）+ `agent_gateway/service.py`（`_check_required_fields`） | `contract.test.mjs`、`test_agent_preview_rejects_incomplete_payload_for_clarification` |
| `AGENT-03` | 两阶段写操作安全网关（`preview` 不改业务表、`confirm(true)` 幂等落库、`confirm(false)`/`cancel` 记审计取消、5 分钟过期拦截） | `backend/campus_app/modules/agent_gateway/router.py`、`service.py` | `test_agent_gateway_contracts.py`、`test_business_flows.py` |
| `AGENT-04` | 服务端 RBAC 实时重验、跨账号隔离、院系空间隔离、停用资源拦截与令牌撤销即时生效 | `agent_gateway/service.py` | `test_agent_capabilities_reflect_live_rbac_permissions`、`test_agent_action_isolation_and_personal_bearer_token_flow`、`test_regressions.py` |
| `AGENT-05` | Web 端「智能助手确认台」待确认摘要单与模糊意图联调抽屉 | `demo/js/agent-assistant.js`、`demo/index.html`、`demo/styles.css` | `node --check demo/js/agent-assistant.js` + Playwright 浏览器回归 |
| `AGENT-06` | DSH 插件打包、安装配置自检与端到端 HTTP 契约冒烟纳入 CI 流水线 | `optional-agent/dsh-campus-resource/install-dsh-plugin.sh`、`smoke-check.mjs`、`.github/workflows/ci.yml` | GitHub Actions `quality-and-test-environment` 流水线 |

---

## 3. `/api/v1/agent/*` 网关公开 API 契约

| 方法与路径 | 功能说明 | 状态码与关键语义 |
| --- | --- | --- |
| `GET /api/v1/agent/capabilities` | 返回网关版本、两阶段确认策略、只读端点清单，以及按当前登录者实时 RBAC 过滤的 `allowed_actions` 与必填字段契约 | `200` / 未登录 `401` |
| `GET /api/v1/agent/actions` | 列出当前用户本人的待确认/历史操作摘要单（支持 `?status=pending\|executed\|cancelled\|expired&limit=20`），动态计算 `expired` 与 `effective_status` | `200` / 严格隔离他人记录 |
| `POST /api/v1/agent/actions/preview` | 校验必填字段、RBAC、空间范围、开放时段与冲突；创建 5 分钟有效的 `PendingAgentAction`（`ACT-...`），**不修改任何业务表** | `201` / 缺参返回 `422`（含 `needs_clarification: true`、`missing_fields`）/ 越权 `403` / 冲突 `409` |
| `POST /api/v1/agent/actions/{id}/confirm` | 加行锁校验归属与时效：`confirmed=true` 时重验 RBAC 与业务规则后幂等执行；`confirmed=false` 时标记 `cancelled` 并写审计 | `200` / 他人单号 `404` / 撤权 `403` / 过期或已取消 `409` |
| `POST /api/v1/agent/actions/{id}/cancel` | 显式拒绝并取消未执行的待确认摘要单 | `200` / 已执行返回 `409` / 他人单号 `404` |
| `GET /api/v1/agent/actions/{id}` | 查询本人单条待确认操作的状态、摘要、过期标记与执行结果 | `200` / 他人单号 `404` |

---

## 4. 工程伦理融入设计（支撑个人课程论文）

1. **人类最终决策权（防 AI 越权误操作）**：任何预约、整教室申请、报修或取消单据都可能影响本人信用记录或他人公共空间资源，绝不允许 LLM 单轮静默写入；强制预览摘要 + 5 分钟过期窗口 + 显式人工同意。
2. **隐私最小化与令牌治理**：DSH 工具集只读取当前令牌对应用户自身有权访问的数据，不提供查询全校用户或他人预约的接口；令牌创建时仅明文展示一次，支持随时一键撤销且即时失效。
3. **诚实沟通与能力边界透明**：当自然语言输入含糊时，拒绝用「看似贴心的默认猜测」掩盖不确定性；在仓库文档与答辩陈述中严格区分自动化契约冒烟与真实 DSH 模型会话，不夸大交付状态。

---

## 5. 验收标准清单

- [x] `backend/campus_app/modules/agent_gateway/` 物理分包独立，通过 `ruff check` 与 `ruff format --check`。
- [x] `backend/tests/test_agent_gateway_contracts.py` 全量在真实 Alembic 迁移库通过（无业务层 Mock），并通过变异测试验证测试非空壳。
- [x] `optional-agent/dsh-campus-resource/` 补齐 `campus_list_rooms` 等 10 个公开 API 工具，`node --test contract.test.mjs`、`npm pack --dry-run` 与对真实运行服务的 `smoke-check.mjs` 全绿。
- [x] `demo/js/agent-assistant.js` 集成至 Web 端，支持待确认摘要展示、人工确认/拒绝及模糊意图防瞎猜演示，且不破坏既有浏览器验收测试。
- [x] `.github/workflows/ci.yml` 纳入 DSH 契约单测、安装脚本 `--dry-run` 与针对 Compose 真实环境的 HTTP 冒烟验证。
- [ ] **待现场执行**：在课程提供的真实 DSH 运行环境中挂载本插件并配置白名单模型（如 `DeepSeek-V4.1-Flash-1017`），录存 4 组自然语言对话验收实录（供期末第 6 项真机演示）。
