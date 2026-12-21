# 电商双端 RAG 知识库问答

面向松溪、雾港两家虚构店铺的退换货知识库。买家查公开售后规则，商家查平台商家手册和本店内部流程，管理员按授权维护资料。回答中的引用可核对原文和版本。

可用 Docker Compose 构建和启动本地前端、后端及 pgvector 数据库。松溪与雾港演示覆盖买家、商家和管理工作台，以及问答引用、历史隔离、资料版本、审计与反馈。模型模式通过环境变量选择。

在 Windows 启动或重新演示，参阅[本地启动说明](docs/windows-local.md)、[自动化评测](evals/README.md)与[第 4 阶段实测报告](docs/phase-4-report.md)。

## 从这里开始

| 内容 | 文件 |
| --- | --- |
| 工程约定、阶段边界和验收 | [工程与验收](docs/delivery.md) |
| 权限矩阵、登录上下文和历史规则 | [数据权限](docs/access-control.md) |
| 数据模型、索引、证据判断和版本发布 | [技术设计](docs/architecture.md) |
| API 与流式事件约定 | [API 合约](docs/api.md) |
| 买家、商家、管理端页面草图 | [页面方案](docs/pages.md) |
| 松溪、雾港及平台模拟规则 | [模拟资料](fixtures/README.md) |
| 20 道评测题与 Windows 静态校验 | [评测说明](evals/README.md) |

在 PowerShell 中切换到项目根目录，运行 `python -B .\evals\validate_catalog.py` 校验静态资料、角色、引用和用例清单。
