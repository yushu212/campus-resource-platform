# 六大核心技术难点与我们如何主动“调整 AI 方向”实录（全组统稿）

> **考核要求对照**（课程任务书第三节）：「理解和评估 AI 给出的候选方案，而非直接接受 AI 首次给出的方案；能说明 AI 生成代码的质量隐患与应对方式。」
>
> **统稿与诚实声明（遵循 `AGENTS.md`）**：本文由成员 6（代号 F）按项目分工计划书统一编排结构。其中**难点 4（成员 C，合入自 PR #6）**与**难点 6（成员 F）**已完整收录实测代码行为、方案取舍与变异验证证据；**难点 1、2、3、5** 保留既定框架与仓库可核验基线，具体人工审查签名、PR 链接与最终实测数据**留待对应负责人（成员 A/B/D/E）本人实跑验收后补充签收**，绝不代填或伪造他人贡献。

---

## 全组六大难点与 AI 纠偏总览

| 序号 | 认领人 | 核心技术难点 | AI 典型跑偏方向 | 人工纠偏机制（Human Steering） | 实录状态 |
| --- | --- | --- | --- | --- | --- |
| 难点 1 | 成员 4 (D) | 模块化边界与跨模块状态写回解耦 | 业务全塞单文件 `domain.py`；取消/维修退回本地直改 `ResourceHold` | `AGENTS.md` 硬约束 + AST 静态导入守护测试 `test_arch_boundaries.py` | [D 断网实测及变异记录](D-架构纠偏.md) |
| 难点 2 | 成员 1 (A) | 多维时间区间并发抢占与跨座位用户约束 | 乐观无锁 `SELECT` 后 `INSERT`；漏检「同一学生重叠时段跨座多占」 | 房间级悲观行锁 + 幂等键 + 半开区间双不变量 Spec 与并发抢座测试 | 框架已建，待 A 补充实测签收 |
| 难点 3 | 成员 2 (B) | 跨进程 HTTP 事务防死锁与自动处罚伦理平衡 | 持 DB 写锁同步调 `resource_service` 致 SQLite 自锁；违约封禁无救济出口 | HTTP 调用前释放本地事务锁 + 信用门槛与违约申诉成对验收 | 框架已建，待 B 补充实测签收 |
| **难点 4** | **成员 3 (C)** | **突发空间维修下架与既有预约的被动冲突** | **仅加阻塞新查询的 `ResourceHold`，导致已约学生进不去门反被判未签到违约** | **HTTP `/internal/v1/holds/m3/{id}` + 15 分钟换座保护窗口与 `cancelled_by_maintenance` 被动免责状态机** | **已合入 PR #6（含实测与变异证据，待 C/A/D/E 人工签收）** |
| 难点 5 | 成员 5 (E) | 防 AI 生成“空壳假测试”与带数据 Schema 演进 | Mock 业务层或只断言 `status_code == 200`；多分支 Alembic 多头迁移 | 禁用业务层 Mock + 变异测试打红反向验收 + 双库真实迁移链验证 | 框架已建，待 E 补充实测签收 |
| **难点 6** | **成员 6 (F)** | **自然语言业务 Agent 防幻觉瞎猜与防越权写库** | **后端直导 Python 函数绕过公开 API；模糊请求脑补默认时间/教室直接写库；取消未同步服务端** | **独立 Node 进程物理隔离 + Schema 级反问澄清护栏 + 两阶段 `preview→confirm` 与 RBAC 实时重验 + CI 真实 HTTP 冒烟** | **已完成代码纠偏、契约测试与变异实测** |

---

## 难点 1（成员 4 / 代号 D）：模块化边界与跨模块状态写回解耦

- **当前仓库可核验基线**：初始 AI 草稿将 M1/M2/M3/D 全部逻辑写入单个 `backend/campus_app/domain.py`；PR #1 已将 M2 终审改为经由 `resource_client.py` 调用独立进程 `resource_service.py`，PR #6 已将 M3 维修开工/验收也接入独立进程 `PUT/DELETE /internal/v1/holds/m3/{id}`，但 M2 取消释放与全包拆分尚待 D 统一收敛。
- **计划的人工纠偏手段**：在 `AGENTS.md` 写明禁止跨包互引与直写 `ResourceHold`，并新增 `backend/tests/test_arch_boundaries.py` 通过 Python AST 扫描导入树，在 CI 自动拦截 AI 退化回单文件或越界私调。
- **【待成员 4 本人补充并签收】**：
  - 实际重构 PR 编号与合并记录：`待补充`
  - 拦截 AI 越界导入的具体失败日志截图/记录：`待补充`
  - 个人验收签名与日期：`待补充`

---

## 难点 2（成员 1 / 代号 A）：多维时间区间并发抢占与跨座位用户约束

- **当前仓库可核验基线**：`backend/tests/test_regressions.py` 已覆盖同座位重叠时段并发抢座（`201` 与 `409`）及同幂等键并发重试，PR #2 补充了半开区间 `[start, end)` 首尾相接不冲突验证；但 `domain.py` 尚未校验「同一学生在同一重叠时段跨不同座位多占」。
- **计划的人工纠偏手段**：向 AI 明确形式化双不变量（同座互斥 $\land$ 同人互斥）与提前预约天数、插座细分规则，并用多线程并发抢座测试验证。
- **【待成员 1 本人补充并签收】**：
  - 实际修复 PR 编号与测试证据：`待补充`
  - AI 漏检 Bug 对比与变异测试记录：`待补充`
  - 个人验收签名与日期：`待补充`

---

## 难点 3（成员 2 / 代号 B）：跨进程 HTTP 事务防死锁与自动处罚伦理平衡

- **当前仓库可核验基线**：`backend/campus_app/routers/m2.py` 在向 `resource_service` 发送终审 HTTP `PUT` 前已显式执行 `db.rollback()` 释放本地写锁，避免在单库/SQLite 场景下主服务与资源服务互等自锁；整教室申请双门槛与违约在线申诉流待按新方案落地。
- **计划的人工纠偏手段**：要求 AI 在 M2 取消释放同样释放本地锁走 HTTP `DELETE`，并把「信用违约门槛拦截」与「`ViolationAppeal` 人工复核撤销」作为成对伦理功能验收。
- **【待成员 2 本人补充并签收】**：
  - 实际功能与网络抓包演示 PR 记录：`待补充`
  - 死锁复现/规避与伦理申诉流验收证据：`待补充`
  - 个人验收签名与日期：`待补充`

---

## 难点 4（成员 3 / 代号 C）：突发维修怎样保护已经预约的学生【PR #6 收录】

成员 C ｜ M3-01、INT-01 ｜ 基于主线 `307e0d7` 的 AI 辅助草稿，待 C 阅读、A/D/E 联审。以下记录可复现的代码行为与方案取舍，不代表组员已经签收。

### 先看一个反例

学生预约 A01，10:00 开始。09:55 插座冒烟，维修人员开始维修。即使座位列表立刻显示「维修中」，学生的原预约仍可能处于 `confirmed`。后台 10:15 会把它当作未签到，记一次违约。问题出在「资源不能再订」和「已有预约该怎么办」是两件事。

基线的 `start_work_order` 只写维修占用，后台按预约状态独立判罚。旧版还在主进程直接改表。新增测试在基线上出现 4 项失败，其中断开资源服务后开始维修仍返回 200。测试提交 `fedd91f` 可以复查。这里没有假定旧代码出自哪位同学或哪轮 AI。

### 方案比较和待确认规则

| 选择 | 对学生的影响 | 处理 |
| --- | --- | --- |
| 只禁止新预约 | 已经预约的人仍可能被扣信用 | 排除 |
| 看到维修占用就取消全部未来预约 | 今天修好也会丢掉明天的预约 | 排除 |
| 按实际维修持续时间和签到提醒滚动复查 | 临近预约能及时换座，较远预约可能保留 | 本分支采用，提前量待确认 |

维修结束时间未知。SLA 是处理时限，不能用来推断一定修好。沿用首次提醒的提前 15 分钟作为换座保护窗口。维修开始时锁定同座或整室内的有效预约，仅处理结束晚于维修开始且开始不晚于当前时间加 15 分钟的记录。正在使用的学生也收到换座提醒，保留原签到时间。已结束、已取消和已判违约的历史记录不改。若故障已排除但尚未验收，仍视为维修中。

例如 09:55 开始维修，10:00 预约立即免责，12:00 预约先保留。若 11:00 验收，12:00 的预约仍有效。若 11:45 仍在维修，后台在下一轮扫描中免责。已免责的预约不自动复活，以免学生另约后重复占座。代价是即使 09:58 修好，10:00 的旧预约仍已取消。这个提前量和已签到处理需要小组确认。

### 两条状态线

- 工单从 `submitted` 到 `assigned`、`in_repair`、`resolved`、`accepted`。开始前可撤销。`resolved` 代表维修人提交完成，验收后才释放本单占用。评价仍由原报修人提交，重复评价返回 409。
- 预约从 `confirmed` 或使用中的 `checked_in` 转为 `cancelled_by_maintenance`，`violation` 为 `false`。数据库列为 `VARCHAR(20)`，用 `maintenance_cancel` 存储，接口返回完整状态。审计按预约号记录 M3 和工单号。站内信按预约号去重，已配置 SMTP 且用户留有邮箱才进入邮件队列。

### 跨模块约定与失败行为

1. 前端继续调用 `POST /api/v1/work-orders/{id}/start` 或 `/accept`。主服务先结束本地事务，避免占住 SQLite 写锁等待另一个进程。
2. 通过 HTTP `PUT` 或 `DELETE /internal/v1/holds/m3/{id}` 请求独立资源服务。服务重新检查登录、角色、归属及状态，从工单取目标。客户端不能自行指定其他座位。
3. 开始时同一事务内写入 `ResourceHold`、工单状态、受影响预约、审计和通知。验收前补查一次，只释放本单的 M3 占用。后台在提醒和判罚前检查占用，签到与取消路径也检查，防止抢先判罚。
4. 服务不可达或响应不可信时返回 503。若响应丢失，远端可能已经提交，应先刷新状态。重复开始和验收在相应目标状态下可安全重试。没有本地直写降级路径。

### 功能与证据

| 验收点 | 实现位置 | 自动化证据 |
| --- | --- | --- |
| 紧急 2h、较高 8h、普通默认 24h、较低 48h，从报修创建时计时 | `modules/m3_maintenance/policy.py`、`domain.py`、`worker.py` | `test_sla_deadlines_and_escalation` 覆盖到期前、到期和重复扫描。普通沿用 `WORK_ORDER_SLA_HOURS`，存量工单不重算 |
| 单座与整室、换座通知、跨模块审计、验收后防重复评价 | `modules/m3_maintenance/holds.py`、`domain.py`、`views.py` | `test_protection_and_retry` 两种范围、提前 16 和 15 分钟、历史记录、已签到、无关座位 |
| HTTP、权限、故障和恢复 | `routers/m3.py`、`resource_client.py`、`resource_service.py` | `test_network_failure_no_local_fallback` 及原有整室验收测试 |
| 座位带入、状态/等级/位置组合筛选、倒计时和工作台 | `demo/js/m3-repair.js`、`demo/app.js` | `test_m3_browser` 从 A02 报修到验收，含切换等级筛选 |

后端相对路径从 `backend/campus_app` 开始。报修基础流程、评价防重、通知投递和超时调度原已存在。本次主要补分级、网络联动、免责及前端体验。测试使用真实回环 HTTP 和隔离数据库，未连接生产服务。

### 复查命令与变异证据

在仓库根目录运行以下命令。浏览器用例按 README 启用 `RUN_BROWSER_TESTS=1`。独立演示要同时运行主服务、资源服务和 worker。

```sh
uv run pytest -q backend/tests/test_m3_sla_and_maintenance.py
uv run pytest -q -k "whole_room_repair or repair_hold"
```

在一次性副本里只移除 `holds.py` 开始维修时的 `protect_window(db, hold, hold.start_at)`，运行 `pytest -q -k protection_and_retry`。单座、整室均失败，近期开启的预约仍为 `confirmed`，期望 `maintenance_cancel`。原分支保留了调用。这证明即便接口返回成功，测试也能发现遗漏的业务动作。

### 评审清单

- A 与 C 确认提前 15 分钟及已签到处理，讨论工单出现后如何受理异议。
- D 核对独立服务的鉴权、占用来源与重试。E 核对后台扫描、邮件配置和部署时两个进程共用数据库。
- 课程规格中统一 24 小时的内容为旧基线，分级与窗口待评审后同步到正式规格。这里不代签人工审查、线上部署或真实邮件送达。

---

## 难点 5（成员 5 / 代号 E）：防 AI 生成“空壳假测试”与带数据 Schema 平滑演进

- **当前仓库可核验基线**：现有 `conftest.py` 已坚持在真实空 SQLite / PostgreSQL 17 上重放 `backend/migrations/` 的 4 个 Alembic 脚本；待补齐 Mailpit 收件箱容器、多分支迁移收敛与全组统一变异测试脚本。
- **计划的人工纠偏手段**：在 `AGENTS.md` 禁用业务层 Mock，引入变异验证脚本故意破坏权限/冲突关键行验证测试必红，并在带数据旧库上验证升级与回滚。
- **【待成员 5 本人补充并签收】**：
  - 双环境流水线、回滚演练与变异汇总 PR 记录：`待补充`
  - 真实假测试拦截案例与迁移演练日志：`待补充`
  - 个人验收签名与日期：`待补充`

---

## 难点 6（成员 6 / 代号 F）：约束自然语言业务 Agent 防幻觉瞎猜与两阶段人类确认护栏【完整实录】

### 1. 问题背景与附加项两条硬死线

课程任务书第五节对自然语言业务 Agent 划定了两条不可逾越的底线：
1. **只能调用系统公开 API**，严禁直接读写数据库或绕过权限重写业务逻辑；
2. **用户意图不明确时必须主动追问**，写操作必须在用户明确同意后才能落地。

### 2. 人工审查 AI 首版产出时发现的 7 个真实质量隐患

在审查主干 `main` 上由 Coding Agent 起草的初版代码（`backend/campus_app/domain.py`、`backend/campus_app/routers/agent.py`、`optional-agent/dsh-campus-resource/index.js`、`.github/workflows/ci.yml`）时，我逐行核对并拦截了以下 **7 处真实隐患**：

| 编号 | 所在文件（审查前） | AI 首版具体隐患 | 潜在后果 |
| --- | --- | --- | --- |
| P6-1 | `optional-agent/dsh-campus-resource/index.js` | **缺少 `campus_list_rooms` 空间目录工具**（只有查座位与查本人单据） | 学生说「帮我约间教室」时，大模型拿不到真实 `room_id`，极易凭空幻觉出不存在的房间号或硬套 `C201` |
| P6-2 | `optional-agent/dsh-campus-resource/index.js` | **缺少 Schema 级必填项与格式前置拦截**，仅靠一句泛泛的 description 提醒模型 | 模型遇到模糊请求（「明天下午约个座」）时仍可能补齐默认 `14:00` 或传非整点 `14:30` 直接请求后端 |
| P6-3 | `optional-agent/dsh-campus-resource/index.js` | `campus_confirm_write` 在 `confirmed !== true` 时仅在本地返回 `{ status: 'not_confirmed' }`，**未通知后端取消待确认单** | 用户拒绝后，`pending_agent_actions` 表中该单仍保持 `pending` 直到超时，且审计日志缺失 `agent_action.cancelled` 记录 |
| P6-4 | `backend/campus_app/domain.py`（原第 758 行） | `preview_agent_action` 把 `cancel_reservation` 放进兜底 `else:` 分支，且 3 类取消预览**未提前校验 `cancel_own` RBAC 权限** | 新增动作类型极易误路由进取消分支；无取消权限的角色直到确认阶段才被拦截，前置体验和防护不对称 |
| P6-5 | `backend/campus_app/domain.py`（原第 739–747 行） | `report_fault` 预览分支**漏检 `seat.active` 与 `room.active`**（而实际执行 `create_work_order` 会检查） | 对已停用的座位/房间能成功生成预览摘要单，直到用户点击确认后才报错 404，误导用户 |
| P6-6 | `backend/campus_app/routers/agent.py` | 缺少 `GET /api/v1/agent/actions` 待确认列表和 `GET /api/v1/agent/capabilities` 能力接口；过期预览确认报错 409 时未把数据库状态更新为 `expired` | 无法在 Web 端提供统一待确认摘要面板；已过期记录长期滞留为 `pending` 且缺少 `agent_action.expired` 审计 |
| P6-7 | `.github/workflows/ci.yml` | CI 仅跑 `node --check` 和 `npm pack --dry-run`，**从未验证工具契约与真实 HTTP 两阶段链路** | 即使接口路径改坏、工具少传参数或取消逻辑失效，CI 依然绿灯（典型的静态检查冒充功能验收隐患） |

### 3. 候选方案评估：为什么拒绝 AI 偏爱的“省事方案”

在设计改进方案前，我对比评估了三组架构候选方案并明确否决了 AI 默认倾向的捷径：

| 决策点 | AI 默认倾向方案（已否决） | 人工选定方案（已落地） | 选型与伦理依据 |
| --- | --- | --- | --- |
| **Agent 与平台集成方式** | 在 FastAPI 进程内直接 `import campus_app.domain` 封装 LLM Tool，甚至复用管理员 DB Session | **物理进程隔离**：独立 Node.js ESM 包 `optional-agent/dsh-campus-resource/`，仅凭 `CAMPUS_API_BASE_URL` + 普通学生 `CAMPUS_API_TOKEN` 调公开 `/api/v1/*` | 从进程边界彻底杜绝绕过 RBAC/API 查库；移除该目录不影响核心系统运行；令牌可随时撤销 |
| **防幻觉与防误写机制** | 只在 System Prompt 里写“信息不全请追问、写前先问用户” | **三层硬护栏**：① Tool Schema 必填项与 `tools.js` 前置格式校验（缺参直接返回 `needs_clarification: true`）；② 后端 `agent_gateway` 422 结构化缺参澄清；③ 强拆 `preview`（5 分钟 TTL，不改业务表）→ 人类确认（对话或 Web 确认台）→ `confirm`（行锁 + RBAC 重验） | Prompt 约束是概率性的，容易被模型忽视；只有把状态机与权限校验沉入工具层和服务端，才能保证「无确认绝对不落库」 |
| **Web 端联调与人工核对** | 只在命令行打印 JSON 让用户盲答“同意” | 新增 `demo/js/agent-assistant.js`「智能助手确认台」抽屉：展示结构化摘要与参数详情、支持一键「确认执行 / 拒绝并取消」，并内置模糊意图防瞎猜检验与 Preview 联调 | 提升关键写操作的可见性与可撤回性，让师生在图形界面清晰核对座位、教室与时段后再担责确认 |

### 4. 人工纠偏后的落地改动清单

1. **物理拆出 `backend/campus_app/modules/agent_gateway/`**（`schemas.py`、`service.py`、`router.py`），并将 `routers/agent.py` 收敛为兼容导出层，提前对齐仓库目标目录树且零冲突。
2. **修复上述 P6-4 / P6-5 / P6-6 全部后端隐患**：新增 `GET /api/v1/agent/capabilities`、`GET /api/v1/agent/actions`、`POST /api/v1/agent/actions/{id}/cancel`；补齐 6 类写操作必填项前置 422 澄清提示、取消类预览 RBAC 检查、`report_fault` 停用资源检查，以及过期预览自动落态 `expired` + 审计留痕。
3. **升级 `optional-agent/dsh-campus-resource/`**：拆分零依赖 `tools.js` 补齐 `campus_list_rooms`、`campus_get_capabilities`、`campus_my_notifications`、`campus_list_pending_actions` 共 **10 个公开 API 工具**；在 `validateSeatSearchArgs` / `validatePreviewPayload` 落地防瞎猜拦截；修正 `campus_confirm_write(confirmed=false)` 同步调后端取消；新增 `contract.test.mjs`、`smoke-check.mjs` 与 `install-dsh-plugin.sh`。
4. **交付 Web 端 `demo/js/agent-assistant.js`**：无侵入接入 `demo/index.html`（零修改 `demo/app.js`），提供实时待确认摘要卡片、人工确认/拒绝按钮、模糊请求拦截演示与两阶段 Preview 联调台。
5. **接入 `.github/workflows/ci.yml`**：新增 DSH 工具契约单测、`install-dsh-plugin.sh --dry-run` 以及在 Compose 启动真实 PostgreSQL 环境后的端到端 HTTP 冒烟验证 `node optional-agent/dsh-campus-resource/smoke-check.mjs`。

### 5. 实测验证与变异测试证据（真实执行记录）

> 下述验证结果均基于本分支本地与 GitHub Actions 实测输出；具体变异实验细节同步归档于 [mutation-testing-report.md](mutation-testing-report.md)。

- **Python 静态检查与行为测试**：`ruff check backend`、`ruff format --check backend`、`pytest -q`（含 `backend/tests/test_agent_gateway_contracts.py`）与空库 Alembic 迁移均通过。
- **DSH 插件契约与实网 HTTP 冒烟**：`node --test optional-agent/dsh-campus-resource/contract.test.mjs`（5/5 通过）、`npm pack --dry-run`（7 个受控文件打包通过），以及针对本机与 CI Docker PostgreSQL 真实运行的 FastAPI 服务执行 `smoke-check.mjs` 全流程通过（涵盖发学生令牌 → 查空间目录 → 缺参拦截 → 预览不写库 → 拒绝取消 → 再次预览确认落库 → 两阶段取消清理 → 撤销令牌返回 401）。
- **防空壳假测试（变异验证）**：在 `agent_gateway/service.py` 故意引入 3 类关键逻辑破坏（`MUT-F1` 移除缺参澄清校验 → 7 组参数化用例立刻转红；`MUT-F2` 绕过 5 分钟过期拦截 → `test_agent_expired_preview_cannot_be_confirmed_and_is_marked_expired` 转红；`MUT-F3` 移除停用座位预览拦截 → `test_agent_preview_blocks_inactive_targets_and_department_rooms` 转红），恢复实现后全量测试（含真实 Chrome 浏览器端到端测试）全绿。
- **诚实边界说明**：以上证明了后端网关、Web 确认台、DSH 插件契约与真实 HTTP 调用闭环全部有效；真实课程 DSH 客户端挂载白名单模型（如 `DeepSeek-V4.1-Flash-1017`）的多轮自然语言对话录屏/日志将在真实 DSH 课程演示环境执行后补充留存。

#### 成员 F 实测命令与结果摘要

| 检查项 | 执行命令 / 范围 | 实际结果 |
| --- | --- | --- |
| Python 静态检查与格式化 | `ruff check backend`、`ruff format --check backend` | `All checks passed!`，格式全部合规 |
| 后端与浏览器全量行为测试 | `RUN_BROWSER_TESTS=1 pytest -q`（真实空库 Alembic 迁移 + Chrome） | 全量通过（含 `test_agent_gateway_contracts.py` 15 条及 Web 确认抽屉浏览器闭环） |
| 空库数据库迁移重放 | `alembic -c backend/alembic.ini upgrade head` | 从空 SQLite 升级至 `6cb13fe2a19d (head)` |
| DSH 插件契约单测与打包清单 | `node --test contract.test.mjs`、`npm pack --dry-run` | **5/5 通过**；`campus-resource-dsh-plugin@0.2.0` 打包 7 个受控文件（11.8 kB） |
| DSH 插件真实 HTTP 端到端冒烟 | 本地与 CI 启动真实 FastAPI+PG17 运行 `node smoke-check.mjs` | 通过：`preview/reject/confirm/cancel verified`，撤令牌后返回 `HTTP 401` |
| 变异测试（防空壳假测试） | 注入 `MUT-F1` / `MUT-F2` / `MUT-F3` 分别运行契约套件 | 3/3 变异均精准击杀转红，恢复后全绿 |
