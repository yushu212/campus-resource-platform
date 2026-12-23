# 难点 2（成员 1 / 代号 A）：多维时间区间并发抢占、跨座用户互斥与双模二维码签到 —— AI 纠偏与变异测试实录

> **对应考核要求**（任务书第三节）：「理解和评估 AI 给出的候选方案，而非直接接受 AI 首次给出的方案；能说明 AI 生成代码的质量隐患与应对方式；故意破坏实现，观察测试是否失败。」  
> **关联模块与代码目录**：`backend/campus_app/modules/m1_seat/`、`demo/js/m1-seat.js`、`demo/js/screen-qr.js`、`backend/tests/test_m1_seat_and_qr.py`

---

## 一、发现的 AI 初版代码真实隐患

在审查仓库初始 AI 生成的 `backend/campus_app/domain.py`（841 行混写版本）及 `demo/` 时，定位到三处典型的 AI 生成代码隐患：

1. **业务约束漏检（一人可同时约满全馆）**：初版 `create_reservation` 仅调用 `find_seat_conflict` 检查了“目标座位在该时段是否被占用”，完全漏查了**“同一学生（`user_id`）在同一重叠时段是否已预约了其他座位”**。
2. **跨房间并发竞态漏洞（锁粒度不完备）**：初版代码仅在客户端主动携带 `Idempotency-Key` 请求头时才对 `User.id` 执行 `with_for_update()`，否则只对目标座位所属的 `Room.id` 加行锁。如果只简单让 AI 补一条“查该用户有无重叠预约”的 `SELECT` 语句，当同一用户在两个浏览器标签页**同时并发预约两间不同自习室（如 `LIB-1` 的 `A01` 与 `C201` 的 `C201-01`）的同一时段**时，PostgreSQL 下两个事务分别锁不同的 `Room` 行互不阻塞，会同时读到“该用户当前无重叠预约”并双双写入成功！
3. **附件 1 需求简化失真**：AI 初版把附件 1 第 7 条“靠近固定插座或者移动导轨插座的座位会有特殊标记”简化成了粗糙的布尔值 `has_power`，且门口屏幕 `/screen.html` 只渲染了纯文本编码，缺失附件 1 第 3 条要求的**动态二维码与扫码签到**。

---

## 二、候选方案评估与我们如何“调整 AI 的方向”

### 1. 预约并发与同人互斥的三套候选方案对比

| 候选方案 | 实现思路 | 评估结论与取舍依据 |
| --- | --- | --- |
| **方案 A（AI 首版直觉修补）** | 在 `find_seat_conflict` 后直接补一条普通 `SELECT` 查询同一 `user_id` 的重叠预约 | **人工否决**：无用户级串行锁保护，在 PostgreSQL `READ COMMITTED` 隔离级别下无法防御同一用户跨不同房间的并发双开抢座。 |
| **方案 B（数据库级区间排他索引）** | 使用 PostgreSQL `EXCLUDE USING gist (user_id WITH =, tsrange(start_at, end_at) WITH &&)` | **人工否决**：虽然在 PG 单库优雅，但本项目开发与 CI 需同时兼容 SQLite 空库迁移重放，SQLite 不支持 GiST 区间排他约束，跨数据库可移植性差。 |
| **方案 C（人工选定并约束 AI 实现）** | **固定层级悲观锁序 `User -> Room` + 半开区间双不变量（I1 同座互斥 $\land$ I2 同人互斥）+ 幂等键** | **最终采用**：在 `m1_seat/service.py:create_reservation` 入口无条件先锁 `User.id`（PG `FOR UPDATE` / SQLite `BEGIN IMMEDIATE`），再锁目标 `Room.id`。既严格串行化同一用户的跨房间并发请求，又因全系统严格遵循 `User -> Room` 单向加锁拓扑而彻底消除 AB-BA 死锁可能。 |

### 2. 双模动态二维码的依赖治理、跨数据库方言陷阱与隐私护栏纠偏
- **拦截 SQLite 本地绿灯、PostgreSQL 线上崩溃的 `FOR UPDATE + OUTER JOIN` 方言陷阱**：在二次审查 `check_in_via_room_qr` 时发现，AI 习惯把 `.options(joinedload(Reservation.seat).joinedload(Seat.room))` 与 `.with_for_update()` 连写。由于本地 SQLite 会静默忽略 `FOR UPDATE` 子句，单元测试在 SQLite 上全部通过；但在 PostgreSQL 17 中，`joinedload` 生成的 `LEFT OUTER JOIN` 会直接触发 `FeatureNotSupported: FOR UPDATE cannot be applied to the nullable side of an outer join`（500 崩溃）。人工将其纠偏为 `selectinload`，并专门在 `test_m1_seat_and_qr.py` 中增加了基于 `postgresql.dialect()` 的实时 SQL 编译断言，在无本地 PG 实例时也能静态+动态拦截任何 `FOR UPDATE` 混用 `OUTER JOIN` 的回归。
- **拒绝引入额外第三方重依赖破坏锁文件**：CI 流水线执行 `uv sync --locked`。为避免因新增外部二维码库与在途其他模块 PR 产生 `uv.lock` 冲突，指导 AI 在 `modules/m1_seat/qr.py` 中基于 ISO/IEC 18004 标准（GF(256) Reed-Solomon 纠错、8 种掩模惩罚评分择优）实现了零外部依赖的纯 Python SVG 二维码生成器（对超长反向代理域名自动降级为站内相对路径防溢出），并使用标准光学解码器 `jsQR` 对生成的矩阵做了端到端解码校验（100% 还原目标签到 URL）。
- **扫码签到 URL 动态码防泄露（工程伦理隐私与防代签细节）**：AI 初版前端直接在地址栏保留 `/?checkin_room=LIB-1&code=XXXXXXXX`。人工审查指出这会导致当日房间动态码残留在浏览器历史记录中或被旁人窥屏转发；因此纠偏 `demo/js/m1-seat.js`，在页面加载瞬间提取参数暂存至当前会话后，立即调用 `window.history.replaceState` 抹除地址栏中的 `checkin_room` 与 `code` 参数。

---

## 三、变异测试（Mutation Testing）实跑打红证据

为证明 `backend/tests/test_m1_seat_and_qr.py` 中的 7 条测试均验证了真实业务行为而非“空壳假测试”，对 `backend/campus_app/modules/m1_seat/service.py` 进行了两组真实故障注入实验：

### 实验 M1-Mut-01：注释“同用户重叠时段跨座互斥”不变量 I2
- **故障注入位置**：`backend/campus_app/modules/m1_seat/service.py`（`create_reservation`）
- **注入变更**：将 `user_overlap = find_user_overlapping_reservation(db, user.id, start_at, end_at)` 突变为 `user_overlap = None`
- **执行命令**：`uv run pytest backend/tests/test_m1_seat_and_qr.py -q --tb=short`
- **实测拦截结果（Exit Code = 1，精准打红 2 条用例）**：
  ```text
  FAILED backend/tests/test_m1_seat_and_qr.py::test_m1_blocks_same_user_overlapping_seats_but_allows_adjacent_and_cancelled
    assert overlap_same_room.status_code == 409
    E   assert 201 == 409
  FAILED backend/tests/test_m1_seat_and_qr.py::test_m1_concurrent_same_user_cross_room_race_allows_only_one_booking
    assert statuses == [201, 409]
    E   assert [201, 201] == [201, 409]
  2 failed, 5 passed in 5.04s
  ```

### 实验 M1-Mut-02：绕过大屏扫码签到的当日房间 HMAC 动态码核验
- **故障注入位置**：`backend/campus_app/modules/m1_seat/service.py`（`check_in_via_room_qr`）
- **注入变更**：将 `if not verify_daily_room_code(data.code, room.id, now.date()):` 突变为 `if False:`
- **执行命令**：`uv run pytest backend/tests/test_m1_seat_and_qr.py -q --tb=short`
- **实测拦截结果（Exit Code = 1，伪造签到码立即被测试捕获）**：
  ```text
  FAILED backend/tests/test_m1_seat_and_qr.py::test_m1_screen_dynamic_qr_svg_and_quick_qr_checkin_lifecycle
    assert forged.status_code == 403
    E   assert 200 == 403
  1 failed, 6 passed in 5.12s
  ```
- **还原后复测结果**：恢复 `service.py` 后重新执行 `uv run pytest backend/tests/test_m1_seat_and_qr.py -q`，`7 passed in 4.92s`。
