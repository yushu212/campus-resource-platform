# 可选 DSH 校园资源插件（成员 F 领地）

本目录实现课程任务书第五节的**附加项：自然语言业务 Agent 插件**。核心平台（M1/M2/M3/D）不依赖 DSH 即可独立运行；本插件作为独立 Node.js 包物理隔离运行，仅通过公开 HTTP 接口 `/api/v1/*` 与普通用户个人 API 令牌交互，**零直接查库、零 Python 业务代码导入、零内部接口调用**。

## 安全护栏与防幻觉设计（难点 6）

1. **物理进程隔离**：独立 Node ESM 插件包，仅注入 `CAMPUS_API_BASE_URL` 与普通学生角色签发的 `CAMPUS_API_TOKEN`（禁止使用管理员令牌，严禁把令牌写入 Git、日志或幻灯片）。除本机回环地址外强制 HTTPS。
2. **Schema 级反问澄清（防瞎猜）**：`tools.js` 在发请求前强校验日期（`YYYY-MM-DD`）、整点时间（`HH:00`）、时长、空间编号、申请用途或报修目标。缺失任一必填项时直接返回 `needs_clarification: true` 与 `missing_fields`，要求大模型向用户反问补齐，严禁脑补默认时间或默认教室。
3. **两阶段人类确认落库**：所有写操作（预约座位、申请教室、提交报修、取消单据）强制拆为：
   - 第一阶段 `campus_preview_write` → `POST /api/v1/agent/actions/preview`（生成 5 分钟有效待确认摘要单 `ACT-...`，**不写入任何业务表**）；
   - 第二阶段：把摘要单原样展示给用户（或在 Web 端「智能助手确认台」核对）→ 收到明确同意后调用 `campus_confirm_write(confirmed=true)` → `POST /api/v1/agent/actions/{id}/confirm`（服务端加行锁重新校验权限、过期状态与业务冲突后落库）；用户拒绝则调用 `confirmed=false` 标记取消并写入审计。

## 工具清单（10 个公开 API 工具）

| 工具名 | 公开 HTTP 接口 | 性质 | 防护说明 |
| --- | --- | --- | --- |
| `campus_list_rooms` | `GET /api/v1/rooms` | 只读 | 获取真实开放空间/教室目录，杜绝模型瞎猜房间号 |
| `campus_get_capabilities` | `GET /api/v1/public-settings` + `/api/v1/agent/capabilities` | 只读 | 动态获取最长预约小时数与当前账号 RBAC 允许的写操作 |
| `campus_search_seats` | `GET /api/v1/seats` | 只读 | `date`/`start_time`/`duration_hours` 缺失即返回追问提示 |
| `campus_my_reservations` | `GET /api/v1/reservations` | 只读 | 仅查看本人有权访问的座位预约 |
| `campus_my_classroom_applications` | `GET /api/v1/classroom-applications` | 只读 | 仅查看本人有权访问的整教室申请与审批进度 |
| `campus_my_work_orders` | `GET /api/v1/work-orders` | 只读 | 仅查看本人有权访问的物业报修工单 |
| `campus_my_notifications` | `GET /api/v1/notifications` | 只读 | 查看本人站内提醒与通知 |
| `campus_list_pending_actions` | `GET /api/v1/agent/actions` | 只读 | 查看本人待确认/已执行/已取消/已过期的操作摘要单 |
| `campus_preview_write` | `POST /api/v1/agent/actions/preview` | 预览（不改业务表） | 校验 6 类写操作全部必填字段并生成 5 分钟待确认单 |
| `campus_confirm_write` | `POST /api/v1/agent/actions/{id}/confirm` | 确认/取消 | 仅用户明确表态后调用；`true` 落库、`false` 记审计取消 |

## 目录结构

- `index.js`：DSH 插件入口，通过 `@deepseek-ai/dsh-tools` 的 `defineTool` 注册全部工具。
- `tools.js`：纯 Node ESM 工具定义、公开 API HTTP 客户端与防幻觉参数护栏。
- `cordis.patch.yml`：将插件挂载到指定 DSH profile 的补丁配置。
- `contract.test.mjs`：无外部依赖的 `node --test` 契约与护栏单元测试（已纳入 CI）。
- `smoke-check.mjs`：针对真实运行平台的端到端 HTTP 冒烟脚本（已纳入 CI）。
- `install-dsh-plugin.sh`：可复现的插件打包/契约自检与 DSH profile 安装脚本（支持 `--dry-run`）。

## 本地校验与 CI 集成

```sh
# 1. 语法、契约单测与打包清单检查（不依赖真实 DSH 进程）
./optional-agent/dsh-campus-resource/install-dsh-plugin.sh --dry-run

# 2. 对本地运行中的校园平台执行完整两阶段 HTTP 冒烟校验
SMOKE_BASE_URL=http://127.0.0.1:8000 node ./optional-agent/dsh-campus-resource/smoke-check.mjs
```

## 真实 DSH 运行环境安装与会话验收（遵循课程白名单模型规范）

在安装有课程 DSH 运行时（兼容 `@deepseek-ai/dsh-tools` `0.2.0-rc.2`，并按课程要求配置白名单模型如 `DeepSeek-V4.1-Flash-1017`）的主机上执行：

```sh
# 1. 启动校园资源平台测试环境，用普通学生账号在 Web「账号与通知」页签发个人 API 令牌
# 2. 安装本地插件包到独立 profile
./optional-agent/dsh-campus-resource/install-dsh-plugin.sh --profile campus-demo

# 3. 通过环境变量注入地址与学生令牌后启动 DSH 会话（切勿写入 Git 或使用管理员令牌）
CAMPUS_API_BASE_URL=http://127.0.0.1:8000 \
CAMPUS_API_TOKEN='<专用学生测试令牌>' \
dsh --profile campus-demo
```

**期末真机对话验收脚本（4 组必测场景）：**

1. **模糊请求必反问**：输入「帮我约间教室」→ 观察 Agent 先调 `campus_list_rooms` 或直接追问日期、整点时段、教室和用途，不猜测写库。
2. **预览后拒绝不落库**：补齐信息触发 `campus_preview_write` 生成 `ACT-...` 摘要单 → 回复「先算了，取消吧」→ 观察 Agent 调用 `campus_confirm_write(confirmed=false)`，数据库无新增申请且审计留痕 `agent_action.cancelled`。
3. **预览后明确同意再落库**：发起预约座位预览 → 核对 Web「智能助手确认台」或对话框摘要后回复「确认执行」→ 调用 `campus_confirm_write(confirmed=true)`，平台生成 `RSV-...` 且 M1 页面立即可见。
4. **越权与过期保护**：验证过期 5 分钟后确认返回 409、撤权或撤销令牌后返回 403/401。

> **状态说明（诚实原则）**：本插件的语法检查、契约单测、打包清单验证与对真实 FastAPI+数据库服务的 HTTP 端到端冒烟已通过自动化校验并接入 CI；真实 DSH 客户端加载与白名单模型交互会话记录需在课程提供的 DSH 环境中执行并留存现场演示日志后更新，不得将自动化契约冒烟冒充为真实 DSH 模型会话。
