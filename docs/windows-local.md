# Windows 本地启动（第 2 阶段）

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

Push-Location frontend
npm.cmd ci
npm.cmd run build
Pop-Location

.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8765
~~~

打开 [本地知识库](http://127.0.0.1:8765/)。后端启动执行迁移，启用 pgvector 并初始化两家店铺与演示账号。数据库由 Compose 持久化。启动完成后可在另一个 PowerShell 窗口查看 `Invoke-RestMethod http://127.0.0.1:8765/api/v1/health`。

## 浏览器演示

1. 用 `shop-admin.songxi` 登录，填写文档标题并选「店铺公开」，上传 `fixtures/rules/songxi-returns-v1.md`。
2. 等待文档显示「索引就绪」，点击「发布 v1」，确认出现「已生效」。
3. 退出并用 `buyer.demo` 登录，选松溪店，问「从哪里申请退货？」。展开答案引用，核对 v1 的章节和原文。
4. 问「软件安装审批多久」及「退货申请多久批准」，核对证据不足与空引用。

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
