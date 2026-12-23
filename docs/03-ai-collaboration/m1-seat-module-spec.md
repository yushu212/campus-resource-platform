# M1 自习座位预约模块任务委派规格书（Module Spec）

> **模块归属**：M1 模块组（成员 1 / 代号 A）  
> **遵循原则**：对应《课程实践项目任务书》第三节「交给 AI 的任务有明确范围、约束与验收标准；先出方案再实现」。在编写任何实现代码前，先通过本规格书界定模块物理边界、形式化业务不变量与可量化验收标准。

---

## 1. 模块物理边界与目录约束

1. **代码包隔离**：M1 全部路由、领域服务、请求校验与二维码生成器必须收敛在 `backend/campus_app/modules/m1_seat/` 下（`router.py`、`service.py`、`schemas.py`、`qr.py`）。
2. **禁止跨业务包私调**：`m1_seat` **严禁** `import` `m2_classroom`、`m3_maintenance` 或 `agent_gateway` 的内部服务实现；跨模块占用状态统一通过共享只读模型 `ResourceHold` 溯源查询（返回 `module`、`source_id`、`reason`）。
3. **向后兼容导出**：原 `backend/campus_app/routers/m1.py` 仅保留轻量兼容层与 `now_local` 时间注入钩子，确保既有验收测试套件零破坏。
4. **前端模块独立**：M1 专属筛选与扫码快捷签到交互独立于 `demo/js/m1-seat.js`，自习室门口双模签到屏独立于 `demo/js/screen-qr.js` 与 `demo/screen.html`。

---

## 2. 核心需求与形式化业务不变量

### 2.1 预约区间与双互斥不变量（修复 AI 初版漏检 Bug）
所有个人预约时间窗采用**半开区间** $[t_{\text{start}}, t_{\text{end}})$（整点起止、同日、$1 \le \text{duration} \le H_{\max}$）：
- **不变量 I1（同座位跨模块互斥）**：同一座位在重叠区间 $(A_{\text{start}} < B_{\text{end}}) \land (A_{\text{end}} > B_{\text{start}})$ 内，不得存在任何有效个人预约（`confirmed` / `checked_in`）或活跃的 `M2` / `M3` `ResourceHold`。首尾相接（如 `10:00–12:00` 与 `12:00–14:00`）不算冲突。
- **不变量 I2（同用户重叠时段跨座互斥）**：同一用户 `user_id` 在任意重叠时间窗内，**最多只能持有一条有效个人预约（`confirmed` / `checked_in`）**。即使目标座位空闲，若该学生在同一重叠时段已预约其他座位，服务端必须返回 `HTTP 409` 并指出冲突预约单号。
- **并发加锁策略**：在创建预约事务中，先按 `User.id`（`SELECT ... FOR UPDATE`，SQLite 下配合 `BEGIN IMMEDIATE`）与目标 `Room.id` 顺序加悲观锁，再执行 I1 与 I2 双重冲突重验，彻底杜绝并发线程穿透“一人多占”或“双人抢同座”。

### 2.2 预约提前天数与时长可调参数
- `max_booking_hours`：单次最长预约小时数，默认 `4` 小时，管理员可在 `1–24` 小时内动态调整并记录审计。
- `max_advance_days`：最多可提前预约天数，默认 `7` 天（即预约日期不得超过 `today + max_advance_days`），管理员可在 `1–30` 天内动态调整并记录审计，`/api/v1/public-settings` 同步向前端下发该边界。

### 2.3 座位电源特殊标记细分（任务书附件 1 第 7 条）
- 升级 `Seat.power_type` 字段，取值集合为 `{"fixed", "track", "none"}`（分别代表**固定插座**、**移动导轨插座**、**无电源**），并与布尔字段 `has_power`（`power_type != "none"`）保持双向自动同步。
- 数据库迁移脚本须单头线性继承既有 Alembic head，并将历史存量 `has_power = true` 的记录平滑回填为 `"fixed"`，保证空库重放与带数据升级均零数据丢失。
- `GET /api/v1/seats` 同时支持 `power_type=fixed|track|none` 精确筛选与 `has_power=true|false` 兼容筛选。

### 2.4 自习室大屏每日动态编码 + 动态二维码双模签到（任务书附件 1 第 3 条）
- **最小权限屏幕凭证**：门口大屏通过单房间绑定的 `screen` 专用令牌调用 `GET /api/v1/rooms/{room_id}/screen-code`，响应头强制 `Cache-Control: no-store`；普通用户预约详情接口绝不返回当日动态码。
- **双模同屏渲染**：接口同时下发 8 位 HMAC 当日动态码 `code`、扫码签到路径 `checkin_path` 以及标准 ISO/IEC 18004 可扫 SVG 二维码 `qr_svg`。
- **双通道核验**：
  1. Web 手动输码：`POST /api/v1/reservations/{id}/check-in`；
  2. 移动端/浏览器扫码直达：`POST /api/v1/reservations/qr-check-in`（校验当前登录学生身份、对应房间当日 HMAC 动态码、定位该学生在该房间当前可签到窗口 `[start_at, start_at + 15min)` 内的待签到预约并完成核验；签到后前端自动抹除 URL 中的 `code` 参数防历史泄露）。

---

## 3. 验收标准与防“假测试”要求

1. `backend/tests/test_m1_seat_and_qr.py` 必须在真实迁移后的空数据库上验证 HTTP API 行为，**严禁 Mock 业务服务层或数据库查询**。
2. 覆盖场景：同人重叠时段跨座多占 `409` 拦截、同人多线程并发抢不同座位仅 1 单成功、首尾相接 `201` 放行、`power_type`（`fixed`/`track`/`none`）精确筛选、`max_advance_days` 动态配置与越界 `422` 拦截、屏幕二维码 SVG 生成与扫码快捷签到成功/跨房失败/超时转违约、跨月历史原座复约。
3. **变异测试反向验收**：故意注释 I2（同人互斥检查）与 HMAC 动态码比对逻辑，运行 `pytest` 必须立即失败变红。
