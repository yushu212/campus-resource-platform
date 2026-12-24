# 防“空壳假测试”：变异测试验证报告（全组汇总）

> **课程考核目标**（任务书与分工计划书难点 5）：通过**故意破坏核心业务实现，观察自动化测试是否必败（变红）**，淘汰只断言常量或 Mock 掉被测逻辑的“空壳假测试”。
>
> **诚实声明**：本报告由成员 6（代号 F）建立全组统稿模板并填入本人实际执行的 **3 组 `agent_gateway` 变异验证实测证据**；成员 1–5 的变异实验行留白待对应负责人在本人分支实跑后补充签收。

---

## 一、成员 6（代号 F）实测变异验证记录（`agent_gateway`）

- **被测代码**：`backend/campus_app/modules/agent_gateway/service.py`
- **测试套件**：`backend/tests/test_agent_gateway_contracts.py`（真实 Alembic 迁移空库 + 零业务层 Mock）
- **验证方法**：每次仅修改 1 处核心防线逻辑 → 运行 `pytest backend/tests/test_agent_gateway_contracts.py -q` 观察精准打红 → 立即还原代码并复跑全量测试确认全绿。

| 变异编号 | 故意注入的业务缺陷（Mutant） | 破坏位置 | 预期拦截的安全/业务护栏 | 实际运行结果与失败用例 | 判定 |
| --- | --- | --- | --- | --- | --- |
| `MUT-F1` | 注释掉 `_check_required_fields(action, payload)` 缺参澄清检查 | `agent_gateway/service.py` `preview_agent_action` | 防止不完整请求绕过缺参结构化澄清提示（`needs_clarification: true`） | `exit_code=1`，**7 failed / 7 passed**：`test_agent_preview_rejects_incomplete_payload_for_clarification` 全部 7 组缺参用例立即转红 | **已击杀（测试有效）** |
| `MUT-F2` | 令 `_mark_expired_if_needed` 条件失效（`if False and ...` 绕过 5 分钟过期保护） | `agent_gateway/service.py` `_mark_expired_if_needed` | 防止已过期的待确认摘要单仍能被确认落库 | `exit_code=1`，**1 failed / 13 passed**：`test_agent_expired_preview_cannot_be_confirmed_and_is_marked_expired` 立即转红 | **已击杀（测试有效）** |
| `MUT-F3` | 移除 `report_fault` 预览分支中的 `not seat.active` 停用资源拦截 | `agent_gateway/service.py` `preview_agent_action` | 防止已停用座位仍可生成报修预览摘要单 | `exit_code=1`，**1 failed / 13 passed**：`test_agent_preview_blocks_inactive_targets_and_department_rooms` 立即转红 | **已击杀（测试有效）** |

**还原后复测结论**：恢复 `backend/campus_app/modules/agent_gateway/service.py` 后，重新执行全量测试（含 Chrome 浏览器端到端验收）全部转绿（详见下方复跑命令）：

- `ruff check backend`：`All checks passed!`
- `ruff format --check backend`：`40 files already formatted`
- `pytest -q`（启用 `RUN_BROWSER_TESTS=1`）：**46/46 全量通过**（含新增 15 条 `test_agent_gateway_contracts.py` 与 2 条真实 Chromium 浏览器用例）
- `node --test optional-agent/dsh-campus-resource/contract.test.mjs`：**5/5 通过**
- `node optional-agent/dsh-campus-resource/smoke-check.mjs`（针对本地真实运行 FastAPI 服务）：全流程通过（发令牌 → 查空间 → 缺参拦截 → 预览/拒绝/确认/两阶段取消 → 撤令牌 `HTTP 401`）

---

## 二、全组其余模块变异验证汇总表

| 模块与负责人 | 建议注入的变异点 | 对应测试文件 | 实测打红结果与日期 | 负责人签收 |
| --- | --- | --- | --- | --- |
| M1 · A | 绕过同座冲突保护 | `test_regressions.py` | 两人抢同座的并发断言失败 | 待签收 |
| M2 · 成员 2 (B) | 注释掉两级审批权限检查或信用违约门槛拦截 | `test_m2_threshold_and_appeals.py` | 待成员 2 实跑补充 | 待签收 |
| M3 · 成员 3 (C) | 移除 `holds.py` 开始维修时的 `protect_window(db, hold, hold.start_at)` | `test_m3_sla_and_maintenance.py` | PR #6 已记录：单座与整室 `protection_and_retry` 均转红（原预约仍为 `confirmed` 而非 `maintenance_cancel`） | 待 C/A/D/E 联审签收 |
| D 架构 · 成员 4 (D) | 在 `m1_seat` 中临时写一句跨包导入 `m2_classroom` 内部函数 | `test_arch_boundaries.py` | [越界导入实验](cases/D-架构纠偏.md) 中架构检查失败 | 待签收 |
| 交付 · E | 移除审计鉴权、漏记未签到违约、漏写发信时间 | `test_d_worker_mail_migrations.py` | 3 项变异分别使目标用例失败 | 待签收 |

## 三、集成复测

从项目根目录执行 `uv run python scripts/mutation_check.py`。脚本在临时副本内运行，先验证未修改的基线，再对每个变异点单独运行指定用例。集成复测共检出 4/4 项，覆盖同座冲突、审计权限、未签到违约和邮件去重。第一节记录的 Agent 手工实验独立计数。
