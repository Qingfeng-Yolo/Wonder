# 后端 API 测试场景与用例

## 测试目标与环境

- 被测接口：[后端 API 文档](后端API接口文档.md)。业务路径在表中省略 `/api/v1` 前缀；`/health`、`/docs` 和 `/openapi.json` 不带此前缀。
- 自动化回归：[test_observation_api.py](../backend/tests/test_observation_api.py)。通过 FastAPI `TestClient` 调用主应用 `app.main:app` 的真实路由和现有 ORM，不导入独立 `app.auth_demo:app`。测试夹具先设置隔离配置，再导入 `app.db.session.engine`、`app.main.app` 和 `app.workers.celery_app.celery_app`；从 `backend/` 运行时用 `python -m pytest`，让 Python 能找到 `app` 包。Docker PostgreSQL 每次使用随机命名的 `api_smoke_*` schema，只在该 schema 内建表；媒体写入临时目录。默认跳过，必须显式启用。正常退出时清理专用 schema。
- 识别用现有 Mock provider（固定演示候选白头鹎），Celery 用 eager 模式和内存传输。识别失败和队列不可用分别注入模拟异常。观察、花园和设备接口使用演示凭据，不使用注册登录生成的 Token。
- 另有 `8010` 实例的历史只读检查；实际运行环境和隔离回归的结果不可互换。

## 当前响应契约的检查项

| 场景 | 预期结果 |
|---|---|
| 成功的主应用 JSON 请求 | HTTP 状态保持原值，例如申请上传 `201`、创建观察 `202`、查询 `200`；响应为 `code: 0`、`message: "OK"`，业务字段位于 `data`，例如 `data.upload_url`、`data.media_id`、`data.observation_id`、`data.items` 和 `data.database`。 |
| 注册、登录和会话查询 | `POST /auth/register` 返回 `201`，`GET /auth/me` 返回 `200`，两者账号字段均为 `data.account_id` 和 `data.email`。`POST /auth/login` 返回 `200`，从 `data.access_token` 取 Bearer 会话 Token 请求 `/auth/me`，同时可读取 `data.token_type` 和 `data.expires_in`。 |
| 主应用 JSON 错误 | HTTP 状态不变，`code` 等于 HTTP 状态码，`data` 为 `null`；`message` 可向调用方展示，不回显请求内容或上游错误原文。注册密码过短返回 HTTP `422`，响应为 `{"code":422,"message":"密码至少需要 6 个字符","data":null}`。账号鉴权的 `401` 保留 `WWW-Authenticate: Bearer`。 |
| 不适用 JSON 包装的接口 | 签名 `PUT` 成功返回空体 `204`，签名 `GET` 成功返回原始媒体字节及 MIME 类型；`/health`、`/docs` 和 `/openapi.json` 保持原有响应格式。AtomHouse 云函数和独立 `auth_demo` 不纳入此契约。 |
| 页面串联 | 观察预览从 JSON 响应的 `data` 取上传地址、媒体 ID 和观察详情；后端 API 测试页保留完整响应体供检查，从业务 `data` 复用上传地址和媒体 ID，创建成功后自动填入观察 ID。 |

## 历史自动化用例

统一响应格式变更前实测：Docker PostgreSQL 16.16 上 **13 项通过**（83.13 秒），下表每一项均通过。回归结束后确认没有遗留 `api_smoke_*` schema，也没有创建 `public.observations` 或 `public.garden_entries`。未设启用变量再次运行，13 项均跳过。此记录不代表已对新版响应格式重新实测。

| 编号 | 模块 / 场景 | 前置条件与请求步骤 | 预期结果 |
|---|---|---|---|
| SYS-01 | 健康、数据库、演示鉴权 | 请求 `GET /health`、`GET /connectivity`；不带凭据请求观察列表、花园列表和申请设备上传 | 健康和真实查库均 `200`；三个需要凭据的请求都 `401` |
| OBS-01 | 手机 Demo 完整链路 | 用户申请 `POST /demo/uploads`，按返回 URL `PUT` 测试图片，提交 `POST /demo/observations`，再查询详情 | `201 → 204 → 202 → 200`；详情最终为 `awaiting_user`，包含 Mock 白头鹎、说明、操作选项和媒体 ID |
| OBS-02 | 硬件完整链路 | 设备使用自己的凭据和标识，走 `/device/uploads`、签名 `PUT`、`/device/observations`；用户查询详情 | `201 → 204 → 202 → 200`；同样进入 `awaiting_user` 并带 Mock 结果 |
| UP-01 | 不支持的媒体类型 | 图片上传凭据申请用 `text/plain` | `415` |
| UP-02 | 超过媒体上限 | 测试阈值设为 1024 字节，申请上传 1025 字节 | `413` |
| UP-03 | 无效的申报大小 | 申请上传 0 字节 | `422` |
| UP-04 | 上传重试及大小校验 | 同采集 ID 同元数据申请两次；改大小再申请；上传短于申报的内容，再上传正确图片；上传完成后再次申请 | 重试复用媒体 ID；元数据冲突 `409`；实际大小不符 `400`；正确上传 `204`；已完成的媒体重新申请 `409` |
| OBS-03 | 创建观察前检查媒体 | 分别提交不存在的媒体和已申请但未上传的媒体 | 分别 `404`、`400` |
| OBS-04 | 幂等、列表、详情 | 同采集 ID 同媒体再提交；改媒体集再提交；筛选状态、检查 `limit`；查不存在的观察 | 复用原观察 ID，仅一条匹配记录；媒体集冲突 `409`；列表 `200` 且符合筛选，越界 `422`；不存在 `404` |
| MEDIA-01 | 获取媒体、回读内容 | 查询 `/media/{id}/url`，按签名地址下载；查询不存在的媒体 | 下载 `200`，字节和 MIME 与上传一致；不存在 `404` |
| TASK-01 | 队列不可用后重试 | 第一次提交模拟任务投递失败；恢复后原样提交 | 首次 `503` 并保留 `failed` 记录；重试 `202`，复用 ID 并进入 `awaiting_user` |
| TASK-02 | Mock 识别失败后重试 | 模拟识别异常；查询失败状态，尝试入园；恢复后重新提交 | 查询显示 `failed` 和错误信息；失败观察入园 `409`；原样重试复用 ID 并恢复到 `awaiting_user` |
| GARDEN-01 | 决策和同物种去重 | 先稍后再确认；测试坐标越界；重复确认同一条、确认同物种第二条；忽略第三条后尝试入园 | `deferred → added_to_garden`；越界 `422`；重复确认不增加计数，第二次独立观察增加计数；忽略得到 `dismissed`，再次确认 `409`；花园只有一个物种条目且保留首次位置 |

## 运行

在项目的 `backend/` 目录，用 PowerShell 执行。首先打开 SSH 隧道并确认是可用于测试的目标；默认读 `backend/.env` 的 `DATABASE_URL`，也可用 `WONDER_TEST_DATABASE_URL` 覆盖。数据库账号需能创建 schema。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
$env:WONDER_RUN_PG_SMOKE = '1'
.\.venv\Scripts\python.exe -m pytest -q --tb=short tests/test_observation_api.py
Remove-Item Env:WONDER_RUN_PG_SMOKE
```

## 查看日志与定位接口不通

在仓库根目录运行：

```bash
docker compose -f deploy/docker-compose.yml logs --tail=100 -f api worker
```

`api` 看 HTTP 请求，`worker` 看 Celery 后台任务。若容器在启动阶段就报错，可把 `postgres redis` 加到命令末尾。直接启动 `demo/run_hardware_preview.py` 则看启动它的终端（默认 `8015`，也可能通过 `--port 8017` 指定）；预览的 Celery 任务在同一进程执行，没有独立 worker 日志。若手动用 Uvicorn 启动，请加 `--no-access-log`，避免它的原始访问日志把签名参数打印出来。

新版 FastAPI 的业务请求日志使用 `method`、`route`（路由模板）、`status`、`duration_ms` 和 `request_id`。浏览器开发者工具的「网络 → 响应标头」可复制 `X-Request-ID`，在日志里查找相同 ID。日志不记录完整 URL、请求头、请求体或错误原文；也不要分享包含签名链接、令牌或 Cookie 的旧日志和 HAR 文件。已经启动的旧进程不会自动获得新版日志。

1. **没有 HTTP 响应**：先打开目标端口的 `/health`，例如 [Compose 健康检查](http://127.0.0.1:8000/health) 或 [预览健康检查](http://127.0.0.1:8017/health)。连不上先确认进程、端口和调用设备能否到达该地址。
2. **`/health` 成功，业务接口 `404/405`**：打开同端口的 `/docs` 核对请求方法和 API 版本；业务路由一般带 `/api/v1` 前缀，`/health` 不带。
3. **`401/403`**：核对当前实例用的鉴权方式、令牌类型或媒体签名是否过期。**`500/503`**：用请求 ID 查 API 日志；若是任务处理故障，再查 worker。`/api/v1/connectivity` 只验证数据库连接，不验证业务表结构和任务队列。出现 `Unsupported observation schema` 时查[数据库结构与迁移](FastAPI数据库结构与迁移.md)，不要用旧 SQL 覆盖当前表。
4. **只有传图或读图失败**：接口生成的媒体 URL 必须是浏览器或硬件能访问的地址，核对 `PUBLIC_API_BASE_URL`；硬件上的 `127.0.0.1` 指向硬件本身，不是电脑。

## 既有部署的历史只读检查

| 项目 | 地址 | 实测 |
|---|---|---|
| OpenAPI | `GET :8010/openapi.json` | `200`，15 条路径 |
| 进程健康 | `GET :8010/health` | `200` |
| 真实数据库连接 | `GET :8010/api/v1/connectivity` | `200`，`database: ok` |
| 观察列表 | `GET :8010/api/v1/observations`，带演示凭据 | `500` |
| 花园列表 | `GET :8010/api/v1/garden`，带演示凭据 | `500` |

历史检查时，业务 ORM 仍按旧列和默认 schema 查 `observations`、`media`、`agent_messages`、`garden_entries`，没有映射到新 `wonder` 业务表。新表不仅 schema 不同，列、ID、状态和摆放关系也不同，不能靠修改 `search_path` 接通。观察和花园需完成映射后再次用运行地址验收；当时没有向新业务表插入或清除数据。

## 未覆盖

本轮不是识别准确率测试，也未覆盖真实 Redis 投递和独立 worker、S3、微信认证或用实际账户 Token 访问观察和花园。登录注册之前已单独回归，不计入这一轮。
