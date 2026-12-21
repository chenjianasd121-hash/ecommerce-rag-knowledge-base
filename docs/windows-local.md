# Windows PowerShell 启动与演示

在项目根目录执行下列命令。Docker Desktop 使用 Linux 容器。应用和数据库默认只监听本机。

## 用 Compose 启动

首次使用时复制配置模板，然后在编辑器中设置本地数据库密码和至少 10 字符的模拟账号密码。已有 `.env` 时沿用该文件。

~~~powershell
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
notepad.exe .env
~~~

保存配置后启动 Docker Desktop，等到 `docker version` 能显示 Server。

~~~powershell
docker desktop start --detach
docker version --format '{{.Server.Version}}'
~~~

在 Docker 引擎就绪后构建并启动。

~~~powershell
docker compose up -d --build --wait --wait-timeout 180
docker compose ps
Invoke-RestMethod http://127.0.0.1:8765/api/v1/health
~~~

`.env` 至少填写 `POSTGRES_PASSWORD` 与 `DEMO_ACCOUNT_PASSWORD`。默认 `RAG_MODE=mock`、`RAG_SEED_DEMO=true`。Compose 在容器内配置 PostgreSQL 连接，`DATABASE_URL` 用于下文手动启动。首次启动构建 Vue、安装锁定的 Python 依赖、执行数据库迁移、建立 pgvector，并发布两店和平台的基线模拟资料。

访问 [本地问答](http://127.0.0.1:8765/)。健康接口应显示 `mode` 为 `mock`，并返回实际启用的 `pgvector` 版本。

## 保留已有演示，另开独立副本

同时使用不同项目名和不同宿主机端口。下方环境文件只用于独立副本，首次创建后继续复用。编辑时为该测试卷设置独立数据库密码。

~~~powershell
if (-not (Test-Path -LiteralPath .env.phase4)) {
    Copy-Item -LiteralPath .env.example -Destination .env.phase4
}
notepad.exe .env.phase4
~~~

在 `.env.phase4` 将 `RAG_PORT` 设为 `8764`、`POSTGRES_PORT` 设为 `55434`，填写密码。保存后运行下列命令。

~~~powershell
docker compose --env-file .env.phase4 -p commerce-rag-phase4 up -d --build --wait --wait-timeout 180
docker compose --env-file .env.phase4 -p commerce-rag-phase4 ps
Invoke-RestMethod http://localhost:8764/api/v1/health
~~~

独立副本使用 [验收入口](http://localhost:8764/) 和 `commerce-rag-phase4_rag-postgres` 卷。地址使用 `localhost`，与原 `127.0.0.1` 的浏览器会话分开。测试结束可用 `docker compose --env-file .env.phase4 -p commerce-rag-phase4 stop` 暂停两个容器，此后用同一项目名重新启动即可读取原数据。

## 可复现的 Chrome 演示

下列账号均使用同一环境文件中的 `DEMO_ACCOUNT_PASSWORD`。每次切换角色前退出当前账号。

1. 买家 `buyer.demo` 先选松溪、再选雾港，两次问「从哪里申请退货？」。展开 v1 引用，核对各店的入口与提交步骤。
2. 松溪商家 `merchant.songxi` 和雾港商家 `merchant.wugang` 分别问「退回验收要登记哪些凭证？」。松溪返回运单号、外包装六面照片和开箱连续录像；雾港返回售后申请编号、面单与封口同框照片和商品序列号特写。展开各自原文。用另一店账号访问该会话地址或引用，应提示无法访问。
3. 买家问「软件安装审批多久」「退货申请多久批准」「我的这笔退货什么时候能到账？」。三题均应出现证据不足，引用区为空。
4. 松溪管理员 `shop-admin.songxi` 在「松溪退换货申请与包装」点「上传新版本」，上传 `fixtures/rules/songxi-returns-v2.md`。索引就绪后先保持草稿，用买家问「退回易碎品需要几层气泡膜？」核对 v1 的两层规则。发布 v2 后重问，应答三层且引用 v2。重新打开发布前的历史，检查依据失效。管理页可切回或下架当前版本。
5. 雾港管理员 `shop-admin.wugang` 上传 [雾港包装文本 PDF](../fixtures/scenarios/wugang-packing.pdf)为店铺公开资料，发布后用买家选雾港并问同一个包装问题。预期四层气泡膜，引用定位到第 2 页。可下载源文件比对。
6. 商家点击「有帮助」或「需改进」。在店铺管理员的「审计」和「反馈」查看范围内的记录与汇总。平台管理员 `platform-admin.demo` 的资料库只显示平台资料。

要演示索引失败，在尚未上传 v2 的副本中，先运行 `docker compose --env-file .env.phase4 -p commerce-rag-phase4 exec -T app python -m backend.app.seed_demo`，取 `songxi-returns` 行的文档 ID 填到 `.env.phase4` 的 `RAG_MOCK_INDEX_FAIL_ONCE_DOCUMENT`。重启应用后上传 v2。第一次索引失败时 v1 继续可查；重试就绪后仍待发布。演示结束把故障配置留空并再次应用 Compose 配置。第 4 阶段完成时的验收库已保留发布后的 v2 和 PDF；如需重走全流程，可另起项目名和端口，从独立空卷开始。

## 自动化评测和模型探测

~~~powershell
docker compose --env-file .env.phase4 -p commerce-rag-phase4 run --rm --no-deps -T app python -m evals.run_suite
docker compose --env-file .env.phase4 -p commerce-rag-phase4 exec -T app python -m backend.app.providers
~~~

评测脚本在 PostgreSQL 中为每题建立独立临时 schema，使用真实应用路由、会话、SSE 和 pgvector。输出 JSON，命令以非零退出码报告失败。详见[评测说明](../evals/README.md)。

模型探测分别检查生成与嵌入。使用千问时，给选中的环境文件填写两套 API 根路径、模型名、凭据和实际嵌入维度，服务提供方为 `dashscope` 或 `openai_compatible`。探测通过后使用 `RAG_MODE=real` 重启应用。现有模拟向量属于独立嵌入配置，在真实模式下重新上传、索引并发布演示资料。

## 手动开发启动

如果使用本机 FastAPI 与前端构建，Compose 只启动数据库。`.env` 的 `DATABASE_URL` 形如 `postgresql://rag:本地URL安全密码@127.0.0.1:55432/rag`，端口和密码对应数据库服务。

~~~powershell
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

## 故障排查

| 现象 | 看哪里 |
| --- | --- |
| 找不到 Docker Linux 引擎 | 打开 Docker Desktop，等待 `docker version` 出现 Server，确认 `docker context show` 指向 Linux 引擎。 |
| 端口被占用 | 调整所选环境文件中的 `RAG_PORT` 或 `POSTGRES_PORT`，再用同一项目名启动。手动开发时同步调整 `DATABASE_URL`。 |
| 镜像构建或依赖拉取失败 | 检查 Docker Desktop 对 Docker Hub、npm 与 PyPI 的连通性，然后重新运行启动命令。 |
| 应用容器未就绪 | 在同一 `--env-file`、`-p` 下执行 `docker compose ps` 和 `docker compose logs --tail 80 app db`。检查数据库初始化密码、模拟账户密码和模型配置。已有卷使用初始化时的数据库密码。 |
| 登录失败 | 检查当前访问的地址、配置文件和账号。种子复跑会补齐缺失账号，保留已有账号的密码。 |
| PDF 索引失败 | 查看版本的失败提示。使用可选中文本的 PDF，检查加密、页数上限和 1 MB 上传限制。 |
| 生成或嵌入不可用 | 用探测命令确认缺失项或服务错误。排查时记录页面请求 ID，并在应用日志中找到同一条运行记录。需要继续演示时显式切换到 `mock`。 |
| 本地开发入口提示 `frontend_build_required` | 在 `frontend` 执行 `npm.cmd ci` 和 `npm.cmd run build`，再刷新。 |
