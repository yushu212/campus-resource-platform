# D 交付与演示记录

2026-12-24 · 基线 `5148956`，测试先行 `9f041ff`，后端 `c994a84`，看板与浏览器测试 `ba10604`。由 AI 辅助实现，组长同意 D 方案。以下为实际自动化验证结果，未代签其他成员的人工检查。

## 本地验证

使用 Python 3.12 和锁定依赖。SQLite 从临时空文件执行全部迁移。PostgreSQL 16.2 使用本机临时实例及每个测试独立的 schema。两次均启用 Chromium，分别 **52 项通过**。这两组测试都包含 8 项架构检查和 8 项 D 行为测试。CI 的 PostgreSQL 版本与结果以各次 GitHub Actions 记录为准。

| 需求 | 可观察结果 | 测试文件 |
|---|---|---|
| D-01 | 学生读取运营统计、管理目录或启停资源返回 403。未登录不能访问内部契约 | test_d_rbac_locks_analytics.py |
| D-02 | 维修优先，整室与单座维修交叠只扣一次。零容量显示横线。摘要无姓名和来源单号 | test_d_rbac_locks_analytics.py |
| M1-04 | 停用和预约竞争时只允许一方成功。取消后可停用、重启。已有整室占用同样受保护 | test_d_rbac_locks_analytics.py |
| INT-01 | 两种入口遇资源服务离线均不释放已批申请，重试返回原结果且只有一次审计。已结束的时段不能终审 | test_d_rbac_locks_analytics.py |
| INT-01 | M2 终审回包丢失、M3 开工与验收离线、维修免责、其他来源保留 | test_course_acceptance.py、test_m3_sla_and_maintenance.py |
| 难点 1 | 临时注入跨包导入，守护测试失败并给出文件与行号 | [实验记录](../03-ai-collaboration/cases/D-架构纠偏.md) |

## 三分钟演示

1. 按 [README](../../README.md) 启动主服务、资源服务与 worker。在新建的演示库登录 admin，打开「系统管理」，选择明天。切换「公共教学楼 201」观察 9 至 12 点的整室占用。对比图书馆的单座预约和维修时长。
2. 展开「空间与座位启停」。选择有预约的 A07 尝试停用，观察拒绝提示。选择空闲座位停用并重新启用。用学生账号核对可见性。管理操作保留审计记录。
3. 学生另选无冲突的时段申请教室。分别登录两级审批账号处理。资源服务日志应出现 PUT。原申请人取消后出现同一申请号的 DELETE。查询座位，确认原占用消失。
4. 报修、派单、开工、提交完工、验收。开工和验收分别对应 M3 的 PUT 和 DELETE，提交完工时仍保持占用。演示网络日志时不展示请求凭据。

## 复跑

```sh
uv sync --frozen
uv run ruff check backend
uv run ruff format --check backend
uv run playwright install chromium
RUN_BROWSER_TESTS=1 uv run pytest -q
RUN_BROWSER_TESTS=1 uv run pytest -q backend/tests/test_arch_boundaries.py backend/tests/test_d_rbac_locks_analytics.py
```

PostgreSQL 复跑前将 TEST_POSTGRES_URL 指向专用测试数据库。未使用生产数据，未执行生产发布。看板按当前目录和有效占用重算，不能据此推断学生出勤或追溯已经释放的维修时长。
