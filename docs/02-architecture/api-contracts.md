# D 公共接口与占用契约

## 公开 API

路径前缀为 `/api/v1`。主服务接受登录 Cookie 或个人 Bearer 凭据。屏幕凭据只能访问对应房间的签到屏。接口定义可在开发环境 `/api/docs` 查看。

| 请求 | 权限 | 结果 |
|---|---|---|
| GET /admin/resources | resource:manage | 返回房间和座位的编号、名称及启停状态，包含停用项，供重新启用 |
| PATCH /admin/rooms/{id}/active 或 /admin/seats/{id}/active | resource:manage | 请求体为 `{"active":false}` 或 `{"active":true}`。实际状态变化写一次审计 |
| GET /admin/overview | metrics:read | 汇总数量。有效预约只计未结束的 confirmed 和 checked_in |
| GET /admin/analytics?date=2026-12-25&room_id=C201 | metrics:read | 日期和空间可省略，默认校园当天、所有启用房间。返回 date、options、summary、rooms、hourly |
| GET /seats | 登录且满足空间可见范围 | blocked_by 给出 module、source_id 和 reason，无占用时为空 |
| POST /classroom-applications | classroom:create | 申请字段包括 `room_id`、起止时间、`purpose` 和 `attendee_count`；人数不能超过房间容量，违约次数达到 3 次时拒绝申请 |
| GET /violation-appeals | 本人或 classroom:appeal_review | 学生查看自己的申诉；审批人查看待复核申诉 |
| POST /reservations/{id}/violation-appeals | reservation:appeal_own | 为本人一条违约预约提交一次申诉 |
| POST /violation-appeals/{id}/decision | classroom:appeal_review | `decision` 为 `approve` 或 `reject`；通过后解除该预约的违约记录并写审计 |

**统计口径**　按校园本地日期计算，使用当前启用座位、房间开放时间和仍有效的占用。一个座位开放一小时为一个座时。每座按实际重叠秒数裁剪，先扣除 M3 维修区间的并集，再合并 M1 有效预约与 M2 整室占用，每座每秒至多统计一次。可用时长包含已约时长。利用率等于已约时长除以可用时长，跨房间按时长加权。可用时长为零时返回 null，页面显示横线。统计仅反映当前记录中的排期，不能还原历史目录、已释放的维修时间或实际到场人数。

例如 3 个座位每天开放 14 小时，整室约用 2 小时且无维修，返回以下汇总。小时明细有 24 条，均不含姓名、学生编号、申请号或工单内容。

```json
{"available_minutes":2520,"booked_minutes":360,"maintenance_minutes":0,"utilization_pct":14.29}
```

**并发约定**　PostgreSQL 先锁房间，再在锁内重新读取并锁定座位。SQLite 写请求先开始 IMMEDIATE 事务。普通停用遇到未结束的有效个人预约或已批准整室占用返回 409，须先协调改期或取消。紧急故障走 M3 维修免责。重新启用房间不改变单个座位的启停状态。

## 内部 HTTP

仅限独立资源进程。客户端位于 `backend/campus_app/contracts/holds_client.py`，路径和响应校验见同目录 `types.py`。主进程释放本地事务后转发原始用户凭据，资源端重新查验身份、权限、单据归属及状态，从单据读取目标。禁止调用者自定目标座位或冒充其他用户。

| 公开 POST 操作 | 内部请求 | 允许的调用与成功响应 |
|---|---|---|
| /classroom-applications/{id}/decision | PUT /internal/v1/holds/m2/{id} | 终审权限，提交 comment。返回 approved。同一审批人和同一意见可重试 |
| /classroom-applications/{id}/cancel | DELETE /internal/v1/holds/m2/{id} | 本人有取消权限或管理员。已批准时按来源释放，返回 cancelled。未批准申请可在主服务直接撤销 |
| /work-orders/{id}/start | PUT /internal/v1/holds/m3/{id} | 指派维修员或获授权管理员，返回 in_repair |
| /work-orders/{id}/accept | DELETE /internal/v1/holds/m3/{id} | 报修人或获授权管理员验收 resolved 工单，返回 accepted |

旧终审路径 `PUT /internal/v1/classroom-holds/{id}` 兼容保留。Agent 确认教室取消时 DELETE 附带 `{"action_id":"ACT-…"}`，资源端先锁确认单，核对本人、动作类型、目标、状态和时效，再锁申请，原子提交操作结果。资源服务返回完整申请或工单视图。客户端核对 200、来源 id 和预期 status。重复请求只在相应目标状态下幂等，不能跳过权限检查。

| 响应 | 调用方处理 |
|---|---|
| 401 / 403 | 重新登录或核对角色权限 |
| 404 / 422 | 核对可见范围、单号、参数与时段 |
| 409 | 刷新审批阶段、开放时间、冲突来源或待确认状态。已结束的时段不再允许终审 |
| 503 | 超时、网络中断或响应无法验证。远端可能已提交，先刷新再重试，禁止本地补写 |
