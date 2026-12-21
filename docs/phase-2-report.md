# 第 2 阶段实测报告

## 环境与命令

| 实测命令 | 结果 |
| --- | --- |
| `docker desktop start --detach`、`docker version --format '{{.Server.Version}}'`、`docker compose up -d --wait db` | 起初 Linux 引擎不可连接。启动 Docker Desktop 后，Docker Server 29.6.2 可连接，数据库容器健康。 |
| `docker compose exec -T db psql -v ON_ERROR_STOP=1 -U rag -d rag -c ...` | PostgreSQL 17.12，pgvector 1.0.0 已启用。松溪公开 v1 的 3 个分段各有 384 维模拟向量。发布审计写入 1 条。 |
| `.\.venv\Scripts\python.exe -X utf8 -B -m backend.app.providers` | 退出码 1，生成和嵌入配置均缺失，两项远端请求均未发出。 |
| `npm.cmd install --no-audit --no-fund`、`npm.cmd run build`（在 `frontend`） | 依赖安装、Vue/TypeScript 类型检查与构建通过。首次从根目录尝试 `npm.cmd install --prefix frontend` 未找到根目录 package.json，切换工作目录后通过。 |
| `.\.venv\Scripts\python.exe -m pip check`、`python -B .\evals\validate_catalog.py` | Python 依赖检查通过，阶段 1 的 20 题静态校验通过。 |
| PowerShell 将 `httpx` 检查脚本通过管道交给 `python -X utf8 -B -` 执行 | 买家可预览本人引用，下载文件与上传文件逐字节一致。雾港商家读取同一引用或下载均与资源不存在一样返回 404。首次脚本在标准输入中自动定位 `.env` 失败，显式指定本地文件后复测通过。 |

## Google Chrome 实测

| 场景 | 页面结果 |
| --- | --- |
| 松溪管理员上传公开 Markdown | 选中 `songxi-returns-v1.md`，上传后显示 v1 索引就绪和 3 个分段。Chrome 扩展的文件自动化受限，使用系统文件选择器完成。 |
| 发布、买家提问和引用 | 管理页显示 v1 已发布并生效。买家在松溪店提问「从哪里申请退货？」得到订单详情、申请售后、退货退款、填写原因并提交等步骤。展开引用可见松溪公开 v1 对应原文。 |
| 跑题和审批时限缺失 | 两道问题均显示证据不足的固定文案，无引用。 |
| 切换到雾港 | 只上传松溪资料的条件下，雾港买家会话未得到松溪规则或引用。 |
| 生成服务故障 | 在本地第二实例启用模拟生成故障。页面显示「生成服务暂不可用」、请求 ID 和重试按钮，无引用。日志结果为 `generation_unavailable`。 |

真实数据库、实际文档处理和浏览器链路已验证。回答和向量均使用模拟实现。当前模拟证据判断覆盖有限的演示主题。真实千问生成、嵌入、完整两店商家同问对照、历史界面、文本 PDF、追加版本与切换、失败重试界面及反馈仍待对应阶段实测。
