# 数据库变更记录

[首页](../../README.md) · [迁移脚本目录](versions/) · [数据模型](../campus_app/models.py) · [双库回归](../tests/test_d_database_evolution.py) · [Git 变更记录](https://github.com/yushu212/campus-resource-platform/commits/main/backend/migrations/versions/)

每一行对应一个 Alembic 版本。点击版本号看 `upgrade()` 和 `downgrade()`，点击提交看同一批修改的代码与测试。前四个版本随初始项目一起提交，此后每次迁移都沿用上一版本作为父节点。

| 顺序 | 版本 | 解决的问题 | 提交 |
|---|---|---|---|
| 01 | [24d3005ea3f6](versions/24d3005ea3f6_initial_schema.py) | 建立用户、空间、座位、预约、审批、维修、通知与审计等基础表 | [bb8977b](https://github.com/yushu212/campus-resource-platform/commit/bb8977beec603a6a431c5cd9cd592cb2a0c39f28) |
| 02 | [bde575f280e9](versions/bde575f280e9_reservation_idempotency.py) | 为同一用户的同一预约请求设置唯一键，避免重试多建订单 | [bb8977b](https://github.com/yushu212/campus-resource-platform/commit/bb8977beec603a6a431c5cd9cd592cb2a0c39f28) |
| 03 | [09bfcfef59c9](versions/09bfcfef59c9_rbac_room_scope_screen_tokens_and_.py) | 增加角色权限、系统设置、院系范围和签到屏凭据绑定 | [bb8977b](https://github.com/yushu212/campus-resource-platform/commit/bb8977beec603a6a431c5cd9cd592cb2a0c39f28) |
| 04 | [6cb13fe2a19d](versions/6cb13fe2a19d_email_delivery_and_booking_limit.py) | 记录发信尝试与错误，调整数据库层预约时长约束 | [bb8977b](https://github.com/yushu212/campus-resource-platform/commit/bb8977beec603a6a431c5cd9cd592cb2a0c39f28) |
| 05 | [a1f7c3d9e201](versions/a1f7c3d9e201_m1_seat_power_type_and_advance_days.py) | 增加插座类型，将原有带电源的座位回填为固定插座 | [93e2b4d](https://github.com/yushu212/campus-resource-platform/commit/93e2b4df6b490f6da7fcfe3883929bddb8b2f048) |
| 06 | [a11579eeaa53](versions/a11579eeaa53_active_hold_identity.py) | 对同一来源和目标的有效占用建立局部唯一索引 | [4ca65f6](https://github.com/yushu212/campus-resource-platform/commit/4ca65f6c2edc671d53742845be1e067f93e2a22c) |
| 07 | [892e45b5fb65](versions/892e45b5fb65_hold_released_at.py) | 新增 `released_at`，独立保留第一次成功释放占用的时间 | [3616d2d](https://github.com/yushu212/campus-resource-platform/commit/3616d2d7a936e55f85c4cf0ef47fec20c9e25984) |
| 08 | [91f3db2c896a](versions/91f3db2c896a_audit_entity_timeline.py) | 按对象类型、编号、时间与事件主键建立审计联合索引 | [36129e5](https://github.com/yushu212/campus-resource-platform/commit/36129e52f800571f0d92da786da34a596f86b3f3) |

## D 负责的三项变化

**占用去重。** 旧库允许同一工单对同一座位产生两条有效记录。新索引只约束 `active` 为真的记录。不同来源可以同时生效，一张工单也可拥有不同目标。已释放的多条历史仍可保留。升级前可用以下只读查询找出冲突。

```sql
SELECT module, source_id, resource_type, resource_id, COUNT(*) AS copies
FROM resource_holds
WHERE active
GROUP BY module, source_id, resource_type, resource_id
HAVING COUNT(*) > 1
```

若查到重复，在线迁移会停止。应逐单核对审批、维修和审计记录，确认真实状态后再处理，禁止直接删掉其中一条。该索引只保护来源与目标的唯一性，跨来源的时间冲突仍由业务层加锁检查。

**释放时间。** 原有 `end_at` 表示计划上界。维修尚未验收时，上界可能远在未来。取消获批申请或验收工单时，资源服务在原事务中记录 `released_at`。重试保留第一次成功的时间。旧记录不推测释放时刻，保留空值。判断是否有效仍以 `active` 和时间区间为准。已有时间值时，迁移会阻止删除该列。应优先向前修复，确需恢复时先评估备份与数据损失。

**审计检索。** 取同一业务对象最新 20 条记录时，按 `created_at DESC, id DESC` 排序。主键消除同一时间的排序歧义。用 100 个虚构座位、每个 100 条事件，比较第 07 和 08 版的查询计划。SQLite 旧计划按编号查找后临时排序，PostgreSQL 旧计划按时间逆扫再过滤。新连接中两者均选择 `ix_audit_entity_timeline`。这是查询计划对比，实际耗时随数据分布变化。

## 怎样复验

从仓库根目录执行。默认迁移脚本使用临时 SQLite 文件。若设置了 `TEST_POSTGRES_URL`，pytest 会使用专用测试库里的临时 schema。

```sh
git log --oneline --no-merges -- backend/migrations/versions
uv run alembic -c backend/alembic.ini history
uv run alembic -c backend/alembic.ini heads
uv run python scripts/check_migrations.py
uv run pytest -q backend/tests/test_d_database_evolution.py
```

- [带数据升降级测试](https://github.com/yushu212/campus-resource-platform/commit/04be6195b6b0f405d3f1925085035aec59e15ecf) 将第 05 版的有效占用、已释放记录和审计行带到第 08 版，再回退至第 05 版并重放。另有用例验证遇到冲突行和已有释放时间时的保护。
- [模型比对检查](https://github.com/yushu212/campus-resource-platform/commit/9c64e8e3b26a8dd35cc9493879e1e292b1a43d9d) 对空库重放、旧数据升级和 CI 容器中的 PostgreSQL 执行 Alembic 比对。曾在临时副本移除审计联合索引，检查准确报告缺少 `ix_audit_entity_timeline`。模型比对不能验证行数据、授权或业务语义，这些仍由行为测试覆盖。
