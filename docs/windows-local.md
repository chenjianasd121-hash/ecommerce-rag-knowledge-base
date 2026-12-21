# Windows 本地启动

已有的项目 `.env`、虚拟环境和数据库卷可复用。以下从 PowerShell 的项目根目录开始。

## 第一次配置

~~~powershell
Copy-Item -LiteralPath .env.example -Destination .env
notepad.exe .env
~~~

在本地 `.env` 设置 `POSTGRES_PASSWORD`，用同一个 URL 安全密码替换 `DATABASE_URL` 中的 `PASSWORD`。设置至少 10 字符的 `DEMO_ACCOUNT_PASSWORD`，首次启动会用它初始化模拟账号。`.env` 的数据库段如下。

~~~dotenv
RAG_MODE=mock
POSTGRES_PORT=55432
POSTGRES_PASSWORD=PASSWORD
DATABASE_URL=postgresql://rag:PASSWORD@127.0.0.1:55432/rag
DEMO_ACCOUNT_PASSWORD=替换为本地演示密码
~~~

## 启动

~~~powershell
docker desktop start --detach
docker version --format '{{.Server.Version}}'
docker compose up -d --wait db

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.lock.txt
.\.venv\Scripts\python.exe -X utf8 -m backend.app.seed_demo

Push-Location frontend
npm.cmd ci
npm.cmd run build
Pop-Location

.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8765
~~~

打开 [本地知识库](http://127.0.0.1:8765/)。后端启动执行迁移，启用 pgvector 并初始化两家店铺与演示账号。数据库由 Compose 持久化。启动完成后可在另一个 PowerShell 窗口查看 `Invoke-RestMethod http://127.0.0.1:8765/api/v1/health`。

## 浏览器演示

1. 用 `buyer.demo` 登录，分别选择两家店，问「从哪里申请退货？」。展开引用核对各店的步骤。
2. 分别用 `merchant.songxi` 和 `merchant.wugang` 登录，问「退回验收要登记哪些凭证？」。展开本店原文，提交反馈，再从问答历史打开本人会话。
3. 用 `shop-admin.songxi` 登录，查看松溪公开资料的生效版本。如当前仅有 v1，可点「上传新版本」并选择 `fixtures/rules/songxi-returns-v2.md`。索引就绪后先用买家检查 v1，再发布 v2，重新提问并核对「两层」切为「三层」。已发布过的版本可切回。阶段验收库已保留发布后的 v2。
4. 用 `shop-admin.wugang` 登录，可在资料库查看本次实测的 PDF。干净数据库可上传 `fixtures/scenarios/wugang-packing.pdf`，设为店铺公开并发布。买家选雾港店问「退回易碎品需要几层气泡膜？」并展开第 2 页原文。
5. 在两店的管理端分别打开「审计」与「反馈」；用 `platform-admin.demo` 登录核对平台资料范围。

逢首次运行，预置命令只发布各文档的基线版本，并保留既有发布状态、会话和审计。可选的 v2 草稿、冲突资料与 PDF 由管理员上传。模拟失败复现时，在启动后端前用 `$env:RAG_MOCK_INDEX_FAIL_ONCE_DOCUMENT` 指定预置命令输出的松溪公开文档 ID，再首次追加 v2。该配置只在模拟模式下生效，重试可完成索引。

## 模型连接探测

在 `.env` 填入生成端和嵌入端各自的服务地址、模型名、凭据与嵌入实际维度。兼容 OpenAI 风格 API 的 provider 取 `dashscope` 或 `openai_compatible`，地址填兼容 API 的根路径。以下命令分别探测生成与嵌入。缺参数时只报告参数名。

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -m backend.app.providers
~~~

探测通过后，设置 `RAG_MODE=real` 并重启。已有模拟向量属于独立嵌入配置；真实模式下用真实嵌入重新上传和发布测试资料，再实测答案。模拟故障复现可在仅用于测试的 PowerShell 实例中设置 `$env:RAG_MOCK_GENERATION_FAILURE='true'`，以不同本地端口启动服务并重复买家提问。检查结束后停止该实例并清除该环境变量。

## 常见故障

- Docker 提示 Linux 引擎管道不存在时，先启动 Docker Desktop，等 `docker version` 显示 Server 后再启动数据库。
- 端口 `55432` 已占用时，同时更新 `POSTGRES_PORT` 和 `DATABASE_URL` 中的端口。数据库密码修改只适用于卷首次初始化；保留已有卷时使用该卷初始化时的密码。
- 网页返回 `frontend_build_required` 时，在 `frontend` 重新执行构建后刷新页面。
- 登录失败时检查本地 `.env` 和已有演示账号的初始化密码。启动时补齐缺失账号并保留已存在账号的密码。
