# API 合约

统一前缀为 `/api/v1`。JSON 响应携带 `request_id`，HTTP 响应也包含 `X-Request-ID`。会话 Cookie 由服务端设置，修改类请求校验 CSRF。下文对象标识均为后端生成。

| 方法及路径 | 请求和响应 |
| --- | --- |
| `POST /auth/login`、`POST /auth/logout`、`GET /me` | 登录输入账号和密码，返回会话与可用角色。退出撤销会话。`/me` 返回受权角色、店铺和运行模式。 |
| `GET /shops` | 返回该角色可选的店铺。 |
| `GET /conversations`、`POST /conversations` | 列表传 `shop_id`，只返回该店及当前角色下的本人会话；创建时提交 `role`、`shop_id`。 |
| `GET /conversations/{id}/messages`、`POST /conversations/{id}/messages` | 读取重新校验后的本人历史；提问提交 `question`，授权后以 SSE 返回状态和答案。 |
| `GET /answers/{id}/citations/{cid}`、`GET /answers/{id}/citations/{cid}/download` | 引用预览返回文档标题、版本、章节或页码、原文；下载返回所引版本的源文件。 |
| `POST /answers/{id}/feedback` | 提交本人回答的评价和原因类别。 |
| `GET /admin/documents`、`POST /admin/documents` | 依管理权限筛选文档；首次上传使用 multipart，输入文件、显示标题、目标范围和店铺标识。 |
| `GET /admin/documents/{id}/versions`、`POST /admin/documents/{id}/versions` | 查看全部版本或追加待索引版本。 |
| `GET /admin/versions/{id}`、`GET /admin/versions/{id}/preview`、`GET /admin/versions/{id}/download` | 查看索引状态、可重试错误码、适用范围、已解析的原文与页码，下载版本源文件。 |
| `POST /admin/versions/{id}/retry`、`POST /admin/versions/{id}/publish`、`POST /admin/versions/{id}/unpublish` | 重试失败任务、发布目标版本或下架当前版本。切回旧版时发布目标旧版。 |
| `GET /admin/audit`、`GET /admin/feedback-summary` | 返回管理范围内的审计和脱敏汇总。 |

## SSE 事件

| 事件 | 内容 |
| --- | --- |
| `stage` | `request_id`、`mode`、检索或校验状态。 |
| `answer_delta` | 通过证据和权限检查的答案段落。 |
| `citations` | 后端构造的引用 ID、可显示标题和定位信息。仅在本轮校验通过时发出。 |
| `done` | 本轮终态 `answered`、`insufficient_evidence` 或 `rule_conflict`，以及可用的 `answer_id`。 |
| `error` | `request_id`、失败码、可重试标识。中途失败时用此事件结束流，客户端将已展示的内容标为未完成并收起引用。 |

服务层还需区分 `stale` 历史状态。流开始前的参数、身份和权限错误使用普通 HTTP 错误。典型状态为 `401` 未登录、`403` 无角色入口权限、`404` 对象不存在或在授权范围外、`409` 版本状态冲突。服务故障使用 `embedding_unavailable`、`retrieval_unavailable` 或 `generation_unavailable`。本轮授权或版本变化使用 `context_changed`。错误元数据只暴露用户所需的状态与请求 ID。
