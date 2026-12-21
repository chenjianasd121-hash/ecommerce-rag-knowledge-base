# 模拟资料与种子契约

所有账号、店铺和业务规则均为虚构。`catalog.json` 清单列出启用店铺、角色账号、资料归属、来源文件、生效版本和额外场景。当前阶段可直接审阅原文，后续种子导入器按清单装载。

| 店铺 | 买家公开资料 | 商家内部资料 |
| --- | --- | --- |
| 松溪 `songxi` | [退换货申请与包装 v1](rules/songxi-returns-v1.md)、[包装改动草稿 v2](rules/songxi-returns-v2.md) | [退回验收流程](rules/songxi-merchant-v1.md) |
| 雾港 `wugang` | [退换货申请与包装](rules/wugang-returns-v1.md) | [退回验收流程](rules/wugang-merchant-v1.md) |

跨店适用的资料有[平台公开指引](rules/platform-returns-v1.md)和[平台商家手册](rules/platform-merchant-v1.txt)。两家店铺的内部验收凭证特意采用不同字段，便于核对隔离。松溪 v1、v2 使用同一文档标识，气泡膜层数是版本切换的验证点。

`scenarios/` 中的冲突和含指令文字资料只在指定病例准备阶段启用，普通演示种子跳过。版本故障由测试环境控制任务状态。线上用户接口不开放故障注入能力。

[两页雾港文本 PDF](scenarios/wugang-packing.pdf)用于上传与页码验收。第 2 页有易碎品的四层气泡膜规则，单独上传并发布后使用。

运行时由 `DEMO_ACCOUNT_PASSWORD` 在本机向种子加载器提供演示密码，数据库只保存库生成的密码哈希。模型凭据和真实账号均通过本地环境提供。
