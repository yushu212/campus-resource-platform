# 项目资料

[返回首页](../README.md) · [图文课程汇报](../deliverables/AI协作开发与工程伦理实践汇报.md) · [完整目录和代码入口](02-architecture/仓库目录说明.md) · [答辩提纲](../deliverables/答辩提纲.md)

| 要回答的问题 | 从这里开始 | 继续核对 |
|---|---|---|
| 01 要实现哪些功能？ | [需求基线与待确认项](01-requirements/requirements.md) | [详细需求](01-requirements/requirements-detailed.md) · [产品规格](01-requirements/校园资源平台需求规格说明书.md) |
| 02 谁负责，数据怎样流动？ | [系统架构](02-architecture/architecture.md) · [职责与决策](02-architecture/ADR-001.md) | [API 契约](02-architecture/api-contracts.md) · [数据库演进与提交](../backend/migrations/README.md) · [共享数据治理](02-architecture/shared-data-governance.md) · [代码实现](02-architecture/共享信息约束实现说明.md) |
| 03 怎样识别和纠正 AI 的错误？ | [六个难点](03-ai-collaboration/ai-steering-and-pitfalls.md) · [分模块记录](03-ai-collaboration/README.md) | [规格](03-ai-collaboration/specs/) · [变异实验](03-ai-collaboration/mutation-testing-report.md) · [工作日志](03-ai-collaboration/ai-worklog.md) |
| 04 怎样验收和交付？ | [部署与回退](04-delivery-and-ethics/deployment.md) · [伦理风险](04-delivery-and-ethics/ethics.md) | [D 验收](04-delivery-and-ethics/D-验收.md) · [验证脚本](../scripts/README.md) · [持续集成](../.github/workflows/ci.yml) |

## 材料的时间范围

[启动阶段存档](04-delivery-and-ethics/archive/) 保留分工建议、启动评审和早期测试结果。[启动评审幻灯片](../deliverables/项目启动评审.pptx) 也属于这一阶段。当前职责查 [ADR-001](02-architecture/ADR-001.md)，最新测试以 [main 工作流](https://github.com/yushu212/campus-resource-platform/actions/workflows/ci.yml?query=branch%3Amain) 为准。
