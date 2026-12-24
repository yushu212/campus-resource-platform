# AI 协作与验证记录

[六个案例与复现命令](ai-steering-and-pitfalls.md) · [变异测试报告](mutation-testing-report.md) · [开发记录](ai-worklog.md) · [交付约定](ai-and-delivery.md)

| 模块 | 规格与实现 | 验证重点 |
|---|---|---|
| A 座位与签到 | [M1 规格](specs/m1-seat-module-spec.md) · [并发纠偏](cases/A-并发与签到.md) | 同座互斥、同人互斥、房间码和扫码 |
| B 教室申请 | [审批流程](../01-requirements/requirements-detailed.md) | 两级审批与整室占用 |
| C 维修 | [维修保护记录](cases/C-维修免责.md) | 维修导致的取消不记违约 |
| D 公共层 | [架构纠偏](cases/D-架构纠偏.md) · [验收](../04-delivery-and-ethics/D-验收.md) | 模块依赖、权限、资源服务断网与重试 |
| E 交付 | [验证脚本](../../scripts/README.md) · [部署](../04-delivery-and-ethics/deployment.md) | 旧数据升级、邮件去重、变异测试 |
| F 智能助手 | [Agent 规格](specs/agent-module-spec.md) · [确认流程复盘](cases/F-Agent确认.md) · [插件](../../optional-agent/dsh-campus-resource/) | 缺参澄清、预览、拒绝、确认时复核权限 |

自动化检查只记录可复现的结果。个人签收、伦理反思、真实 DSH 会话和环境发布另行记录。
