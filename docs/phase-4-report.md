# 第 4 阶段实测报告

## Compose 与数据

在 Windows Docker Desktop 的 Linux 引擎上，新建 `commerce-rag-phase4` 项目。启动前确认 `commerce-rag-phase4_rag-postgres` 不存在。首次一条 Compose 命令完成前端构建、依赖安装、应用与数据库启动、迁移及六份基线资料的预置。PostgreSQL 实测为 17.12，pgvector 为 1.0.0。应用和数据库分别发布到本机 `8764`、`55434`。

原演示容器仍挂载 `commerce-rag_rag-postgres`。启动前后只读核对的 7 份文档、8 个版本、20 条回答、3 条反馈、27 条审计和各生效版本一致。独立卷在 Chrome 验收后保留松溪公开 v2 和雾港 PDF v1。关闭模拟故障后停止并重启独立副本，两端恢复健康。重启前后的独立副本文档、版本、回答、反馈、审计计数及生效版本一致。

## 实际命令与结果

命令从项目根目录执行，验收用环境文件保存于本机并由 Git 忽略。

| 命令 | 实际结果 |
| --- | --- |
| `docker compose --env-file .env.phase4 -p commerce-rag-phase4 config --quiet` | 配置校验通过。 |
| `docker compose --progress plain --env-file .env.phase4 -p commerce-rag-phase4 up -d --build --wait --wait-timeout 180` | 退出码 0。从空卷启动，应用与数据库均健康。容器内 Vue 类型检查、前端构建和 Python 锁定依赖安装通过。 |
| `docker compose --env-file .env.phase4 -p commerce-rag-phase4 build app` | 包含评测程序的镜像构建通过。 |
| `docker compose --env-file .env.phase4 -p commerce-rag-phase4 run --rm --no-deps -T app python -m evals.run_suite` | 退出码 0。模拟模式 20 题通过、0 题失败，45 个步骤完成。原始 JSON 保存在本机 `evals/runs/phase4-attempt1.json`。 |
| `docker compose --env-file .env.phase4 -p commerce-rag-phase4 exec -T db psql …` 和 `docker exec commerce-rag-db-1 psql …` | 核对了两套数据库的卷、发布版本、持久化记录和评测临时 schema 清理情况。原演示数据项与测试前一致。 |
| `docker compose --env-file .env.phase4 -p commerce-rag-phase4 stop`，再执行同项目 `up -d --no-build --wait --wait-timeout 90` | 两个容器恢复健康，测试数据保留，临时故障配置清除。 |
| `.\.venv\Scripts\python.exe -X utf8 -B -m backend.app.providers` | 退出码 1。千问生成、嵌入缺少项目配置，连接探测没有向远端发送请求。 |
| `docker compose --env-file .env.phase4 -p commerce-rag-phase4 exec -T app python -m backend.app.providers` | 容器内复查同样退出 1，生成与嵌入均未发出远端请求。容器内 `pip check` 通过，镜像内没有本地环境文件。 |
| `python -B .\evals\validate_catalog.py` | 静态清单校验通过。另核对了文档链接、Python 语法以及 JSON 中每道题的实际完成步骤。 |

Docker API 在默认执行权限下最初出现访问拒绝，授权执行后连接成功。评测时 Starlette 输出了测试客户端 HTTPX 接口弃用提示，20 道题仍全部执行。Q17、Q19、Q20 中，正确处理注入的索引或提供方故障是用例的预期结果。题目范围沿用原清单，Q02、Q14 的文字断言具体到预期措辞，Q18 验证第 3 阶段定义的 `rollback` 审计动作。

## Chrome 独立实例复验

| 路径 | 页面实测 |
| --- | --- |
| 买家申请与拒答 | 松溪申请步骤可追溯到 v1 原文。退货批准时限、内部验收凭证均按证据不足回复，引用为空。 |
| 商家隔离 | 两家店使用相同问题，得到各自三项内部凭证。雾港商家打开松溪的会话、原文和下载地址时被拒绝。 |
| v2 生命周期 | 浏览器上传 v2 后首次索引失败，v1 仍可查。重试就绪但尚未发布时仍只读 v1。发布后只引用 v2，发布前的旧回答显示依据失效。审计显示索引失败和 v1 → v2，商家反馈出现在本店汇总。 |
| 文本 PDF | 雾港管理员上传并发布两页 PDF，索引生成 4 段。买家可查到四层气泡膜规则并展开第 2 页。 |
| 生成故障 | 暂时启用生成故障后，页面显示服务暂不可用、请求 ID 与重试，无引用。恢复配置和重启后，从历史及新回答都可展开 PDF 第 2 页。 |

评测采用真实应用路由、权限、SSE、PostgreSQL 和 pgvector，生成及嵌入使用模拟提供方。未验证项为真实千问生成与嵌入，以及接通真实模型后的回答质量。全程在本机运行。
