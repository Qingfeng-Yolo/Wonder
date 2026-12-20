# 自然发现花园后端 API 接口文档

版本：0.1  
基础地址：`http://<服务地址>/api/v1`  
范围：FastAPI 主应用的健康检查、账号鉴权、媒体上传、观察任务、识别结果、用户决策和花园记录

本文档面向**前端/客户端对接**，只描述怎么调用：数据流、请求参数、响应字段。

## 1. 通用约定

- 业务接口使用 JSON；媒体上传的请求体是原始二进制，不使用 `multipart/form-data`。
- 时间使用 ISO 8601，建议带时区，例如 `2026-12-19T09:30:00+08:00`。
- 观察任务使用 `observation_id` 关联，设备重试使用 `capture_id` 幂等。
- 图片文件存入 OSS，数据库 `media` 表只保存 `object_key`、`image_url` 等元数据。
- 用户接口使用 `POST /auth/login` 返回的 `access_token`；硬件设备接口使用独立的设备令牌，不能互换。

### JSON 响应格式

FastAPI 主应用的 `/api/v1` JSON 响应使用 `code`、`message`、`data` 三个顶层字段。成功时 `code` 为 `0`、`message` 为 `"OK"`，原业务响应整体放在 `data`；例如列表读 `data.items`。失败时 `code` 等于 HTTP 状态码，`message` 为可向调用方展示的错误消息，`data` 为 `null`。HTTP 状态码不变（例如成功创建仍可返回 `201`、任务入队仍返回 `202`、请求校验失败仍返回 `422`）。错误响应不再通过顶层 `detail` 提供信息，也不回显敏感请求内容。

不适用此格式：签名媒体地址的二进制 `PUT`/`GET`、`/health`、`/docs`、`/openapi.json`，以及独立 `auth_demo` 服务和 AtomHouse 云函数。`POST /api/v1/media/upload` 虽接收原始图片字节，但返回的是主应用的 JSON，因此适用此格式。

### 鉴权方式

| 调用方 | Header |
|---|---|
| 用户 API（观察、演示上传、花园） | `Authorization: Bearer <access_token>`（登录返回，1 小时过期） |
| 设备 API | `Authorization: Bearer <DEVICE_TOKEN>`，请求中 `device_id` 必须为 `DEVICE_ID` |

### 账号注册、登录和会话查询

`POST /auth/register` 和 `POST /auth/login` 均接收 JSON `email` 和 `password`。注册密码为 6 至 128 个字符；登录成功返回 `200 OK`，会话有效期为 3600 秒：

```json
{
  "code": 0,
  "message": "OK",
  "data": {
    "access_token": "<access_token>",
    "token_type": "bearer",
    "expires_in": 3600,
    "account_id": 42,
    "email": "observer@example.com"
  }
}
```

注册成功（`201 Created`）和携带会话 Token 请求 `GET /auth/me` 成功（`200 OK`）时均返回账号信息：

```json
{
  "code": 0,
  "message": "OK",
  "data": {
    "account_id": 42,
    "email": "observer@example.com"
  }
}
```

邮箱已注册返回 `409`；登录凭据错误、会话 Token 缺失或无效返回 `401`，并保留 `WWW-Authenticate: Bearer`。注册密码过短时返回 HTTP `422`：

```json
{
  "code": 422,
  "message": "密码至少需要 6 个字符",
  "data": null
}
```

## 2. 观察状态

| 状态 | 含义 | 后续操作 |
|---|---|---|
| `queued` | 任务已创建，等待后台处理 | 查询任务状态 |
| `analyzing` | LangGraph 工作流正在处理 | 查询任务状态 |
| `awaiting_user` | 已有候选和讲解，等待用户选择 | 入园、稍后或忽略 |
| `deferred` | 用户选择稍后处理 | 可再次确认入园或忽略 |
| `added_to_garden` | 用户已确认并加入花园 | 可查看花园记录 |
| `dismissed` | 用户忽略本次观察 | 结束 |
| `failed` | 后台任务失败或队列不可用 | 重新提交相同 `capture_id` 可尝试重新入队 |

## 3. 接口列表

| 方法 | 路径 | 鉴权 | 用途 |
|---|---|---|---|
| `GET` | `/health` | 无 | 服务健康检查，路径不带 `/api/v1` |
| `GET` | `/connectivity` | 无 | 检查服务和数据库连通性，成功时 `data.database` 为 `"ok"` |
| `POST` | `/auth/register` | 无 | 注册账号 |
| `POST` | `/auth/login` | 无 | 验证账号凭据并签发会话 Token |
| `GET` | `/auth/me` | 账号会话 | 查询当前账号 |
| `POST` | `/media/upload` | AtomHouse Token | 直传原始图片到私有对象存储，详见 [Python 上传接口](AtomHouse云函数接口.md) |
| `POST` | `/device/uploads` | 设备 | 申请设备媒体上传地址 |
| `POST` | `/demo/uploads` | 用户 | 申请小程序或 API 演示上传地址 |
| `PUT` | `/media/{media_id}/content` | 限时上传 token | 本地存储模式上传媒体原始二进制 |
| `POST` | `/device/observations` | 设备 | 上传完成后创建观察任务 |
| `POST` | `/demo/observations` | 用户 | 演示用户创建观察任务 |
| `GET` | `/observations` | 用户 | 获取自己的观察任务列表 |
| `GET` | `/observations/{observation_id}` | 用户 | 获取任务、Agent 结果和媒体读取地址 |
| `POST` | `/observations/{observation_id}/decision` | 用户 | 入园、稍后或忽略 |
| `GET` | `/garden` | 用户 | 获取花园对象列表 |
| `GET` | `/media/{media_id}/url` | 用户 | 获取媒体图片地址 |
| `GET` | `/media/{media_id}/content` | 限时读取 token | 本地存储模式读取媒体 |

### 前端对接流程（登录账户）

```text
登录 POST /auth/login → data.access_token（+ account_id、email）
   │
   ▼
申请上传 POST /demo/uploads（Bearer token）
   Body: capture_id、media_type、content_type、size_bytes、captured_at
   返回 media_id、upload_url、image_url
   │
   ▼
上传图片 PUT <upload_url>（Body=binary，不带 Authorization）
   返回 200 空体
   │
   ▼
创建观察 POST /demo/observations（Bearer token）
   Body: capture_id（同上）、media_ids=[media_id]、recognition_result
   返回 observation_id
   │
   ▼
查看结果 GET /observations/{observation_id}（Bearer token）
   返回 status、common_name、knowledge、media[0].url（长期图片地址）
   │
   ▼
确认 GET 之后的 POST /observations/{observation_id}/decision
   {"action":"add_to_garden"|"later"|"ignore"}
   │
   ▼
查收藏 GET /garden（Bearer token）
```

- `device_id` 由服务端按账户生成 `mobile_{account_id}`，前端可不传。
- `capture_id` 前端生成，申请上传和创建观察必须用同一个；`media_ids` 用申请上传返回的 `media_id`。
- `recognition_result` 填设备识别名称（如「白头鹎」）；`null` 表示无结果；不传会走旧 mock 固定白头鹎。
- `upload_url` 仅用于 PUT，10 分钟过期；长期图片地址用 `image_url` 或详情里的 `media[].url`。
- 用户接口带 `Authorization: Bearer <access_token>`（1 小时过期，过期重新登录）；只有 `PUT upload_url` 不带。

硬件设备走 `/device/uploads`、`/device/observations`，令牌 `demo-device-token`、`device_id=cam_demo_001`，流程同上。

完整 OpenAPI 页面可在服务运行后通过 `/docs` 查看。

### 硬件设备接口与用户接口的区别（重要）

**硬件设备**和**登录用户（小程序/网页）**走的是两套完全不同的接口，令牌、`device_id`、数据归属都不同，不能混用：

| | 硬件设备 | 登录用户（小程序/网页） |
|---|---|---|
| 申请上传 | `POST /api/v1/device/uploads` | `POST /api/v1/demo/uploads` |
| 创建观察 | `POST /api/v1/device/observations` | `POST /api/v1/demo/observations` |
| Authorization | `Bearer demo-device-token`（`.env` 的 `DEVICE_TOKEN`） | `Bearer <access_token>`（登录返回，1 小时过期） |
| `device_id` | 必须固定 `cam_demo_001`（`.env` 的 `DEVICE_ID`），写别的返回 403 | 可省略，服务端按账户生成 `mobile_{account_id}`；写了其他值返回 403 |
| 观察归属的用户 | 固定演示用户 `demo_user` | 当前登录账户（`account_id`） |
| 能否查看自己的观察/花园 | **不能凭设备令牌**；查看/确认识别结果用 `/observations`、`/garden`，那里要用户 token | 用登录 token |

说明：

- 硬件没有「登录用户」的概念：它只拿设备令牌上报图片和识别名称，创建的观察归属 `demo_user`。**硬件不能知道当前是哪个用户**，因为目前没有设备绑定账户的功能（只有一台演示设备）。
- 如果要用**登录账户**的 `access_token` 调 `/device/uploads`，会返回 `401 Invalid device credentials`。硬件接口只认设备令牌。
- 如果设备令牌调 `/demo/uploads`，同样不行（`401`）。
- 硬件识别出的名称同样放在请求体 `recognition_result` 里（如 `"白头鹎"`），`null` 表示无结果；不传字段会得到 mock 固定结果。
- 查看观察结果（`GET /observations`、`GET /observations/{id}`）、决策（`/decision`）、收藏（`/garden`）**没有设备专用版本**，都必须用登录用户 token。硬件只需要负责「申请上传 → PUT 图片 → 创建观察」三步；后续由用户在小程序/网页查看和确认。
- 硬件 `PUT upload_url` 的请求方式相同：Body 原始二进制、`Content-Type` 同申报值、不带 Authorization。

## 4. 申请上传地址

设备请求 `POST /device/uploads`。登录用户请求 `POST /demo/uploads`。

```http
POST /api/v1/device/uploads
Authorization: Bearer demo-device-token
Content-Type: application/json
```

```json
{
  "device_id": "cam_demo_001",
  "capture_id": "cap_20261219_001",
  "media_type": "image",
  "content_type": "image/jpeg",
  "size_bytes": 2840012,
  "captured_at": "2026-12-19T09:30:00+08:00"
}
```

成功返回 `201 Created`。

```json
{
  "code": 0,
  "message": "OK",
  "data": {
    "media_id": "med_19a74d263b314bbb",
    "upload_url": "https://bucket.oss-cn-beijing.aliyuncs.com/mobile_4/.../xxx.png?X-Amz-Signature=...",
    "image_url": "https://bucket.oss-cn-beijing.aliyuncs.com/mobile_4/.../xxx.png",
    "expires_in": 600,
    "method": "PUT"
  }
}
```

对 `data.upload_url` 执行 `PUT`，请求体为图片原始二进制（Body 选 binary），`Content-Type` 与申请时的 `content_type` 一致；上传成功返回 `200` 空响应体。

申请上传地址时允许申报的类型为 `image/jpeg`、`image/png`、`image/webp`、`audio/wav`、`audio/mpeg`、`audio/mp4`、`audio/aac`、`video/mp4` 和 `video/quicktime`。默认最大文件大小为 15 MiB。


## 5. 创建观察任务

媒体上传完成后提交 `POST /device/observations`。演示客户端提交 `POST /demo/observations`。

```http
POST /api/v1/device/observations
Authorization: Bearer demo-device-token
Content-Type: application/json
```

```json
{
  "device_id": "cam_demo_001",
  "capture_id": "cap_20261219_001",
  "media_ids": ["med_19a74d263b314bbb"],
  "captured_at": "2026-12-19T09:30:00+08:00",
  "location": {
    "latitude": 23.02,
    "longitude": 113.11,
    "accuracy_m": 18
  }
}
```

成功返回 `202 Accepted`。

```json
{
  "code": 0,
  "message": "OK",
  "data": {
    "observation_id": "obs_4a1f092d65d24b19",
    "status": "queued"
  }
}
```

`location` 可省略。设备重传同一个 `capture_id` 和同一组 `media_ids` 时，接口返回原 `observation_id`。相同 `capture_id` 关联不同媒体时返回 `409 Conflict`。


### 硬件已经提供识别名称

设备或演示客户端可以在上述创建请求中加上 `"recognition_result": "普通翠鸟"`。它接收的只是一次拍摄对应的名称（俗名或学名，最多 120 字符），不要求硬件传置信度；`null` 表示设备无结果。省略此字段继续使用旧的演示识别链路；新设备无结果请传 `null`，不要省略，否则在 mock 配置下会得到模拟结果。新设备链路不调用后端图片识别，也不使用 mock 作为回退。

后端把原始名称与媒体关联一并保存，再用名称查询 iNaturalist 的鸟类物种。不会把照片、坐标或令牌发给 iNaturalist。已经保存的 `capture_id` 和媒体重放时，提交不同名称会返回 `409`。

未匹配时仍可读取原图、稍后处理或忽略，不能入园。匹配仅表示名称与资料对应，不代表验证了照片里的物种；入园仍由用户确认。字段含义见第 13 节。

## 6. 查询观察任务

### 观察列表

```http
GET /api/v1/observations?status=awaiting_user&limit=30
Authorization: Bearer <access_token>
```

`status` 可省略，`limit` 范围为 1 至 100。

```json
{
  "code": 0,
  "message": "OK",
  "data": {
    "items": [
      {
        "observation_id": "obs_4a1f092d65d24b19",
        "status": "awaiting_user",
        "captured_at": "2026-12-19T01:30:00Z",
        "location": null,
        "species_id": "bird_001",
        "common_name": "白头鹎",
        "scientific_name": "Pycnonotus sinensis",
        "confidence": 0.92,
        "visible_evidence": ["演示候选：头部浅色区域"],
        "summary": "这是演示识别候选，不代表真实照片识别结果。白头鹎常在树枝间活动。",
        "prompt": {
          "text": "这次发现可能是白头鹎。你想把它带回花园吗？",
          "choices": ["add_to_garden", "later", "ignore"]
        },
        "recognizer_provider": "mock",
        "agent_state": {"step": "awaiting_user"},
        "error_message": null,
        "media": [
          {
            "media_id": "med_19a74d263b314bbb",
            "media_type": "image",
            "content_type": "image/jpeg",
            "url": "https://bucket.oss-cn-beijing.aliyuncs.com/mobile_4/.../xxx.png",
            "expires_in": 600
          }
        ]
      }
    ]
  }
}
```

### 观察详情

```http
GET /api/v1/observations/obs_4a1f092d65d24b19
Authorization: Bearer <access_token>
```

响应的 `data` 是单个观察对象，字段与列表 `data.items` 中的每一项一致。用户只能读取自己有权访问的任务，其他任务按 `404` 返回。

## 7. 用户决策与加入花园

```http
POST /api/v1/observations/obs_4a1f092d65d24b19/decision
Authorization: Bearer <access_token>
Content-Type: application/json
```

加入花园的请求体。

```json
{
  "action": "add_to_garden",
  "zone_id": "forest",
  "x": 0.63,
  "y": 0.42
}
```

成功返回。

```json
{
  "code": 0,
  "message": "OK",
  "data": {
    "observation_id": "obs_4a1f092d65d24b19",
    "garden_entry_id": "garden_4bd28180aa42",
    "status": "added_to_garden"
  }
}
```

其他选择的请求体分别为 `{"action":"later"}` 和 `{"action":"ignore"}`。`zone_id`、`x`、`y` 可省略，默认值为 `forest`、`0.5`、`0.5`。

识别结果在提交决策前就已写入 `observations`。只有 `add_to_garden` 才会写入或更新 `garden_entries`；`later` 和 `ignore` 不写花园记录。首次提交决策须处于 `awaiting_user` 或 `deferred` 状态。相同观察重复提交入园不会重复增加计数；同一用户后续再次观察同一物种会增加既有花园对象的观察次数。

## 8. 获取花园

```http
GET /api/v1/garden
Authorization: Bearer <access_token>
```

```json
{
  "code": 0,
  "message": "OK",
  "data": {
    "items": [
      {
        "garden_entry_id": "garden_4bd28180aa42",
        "species_id": "bird_001",
        "common_name": "白头鹎",
        "scientific_name": "Pycnonotus sinensis",
        "zone_id": "forest",
        "x": 0.63,
        "y": 0.42,
        "observation_count": 1,
        "first_observation_id": "obs_4a1f092d65d24b19",
        "added_at": "2026-12-19T01:31:00Z",
        "last_observed_at": "2026-12-19T01:31:00Z"
      }
    ]
  }
}
```

## 9. 媒体图片地址

观察详情的 `data.media[].url` 已包含图片地址，也可单独请求。

```http
GET /api/v1/media/med_19a74d263b314bbb/url
Authorization: Bearer <access_token>
```

```json
{
  "code": 0,
  "message": "OK",
  "data": {
    "media_id": "med_19a74d263b314bbb",
    "media_type": "image",
    "content_type": "image/jpeg",
    "url": "https://bucket.oss-cn-beijing.aliyuncs.com/mobile_4/.../xxx.png",
    "expires_in": 600
  }
}
```

OSS 模式下 `data.url` 是长期可访问的图片地址（`https://Bucket.Endpoint/ObjectKey`），浏览器打开即可查看。

## 10. 常见错误

JSON 接口按下列 HTTP 状态返回错误，`code` 与该状态相同，`data` 固定为 `null`。客户端读取 `message` 展示错误，不应按消息文本分支。

| HTTP 状态 | 含义 |
|---|---|
| `400` | 请求无效，例如准备创建观察时媒体对象尚未上传或大小不符 |
| `401` | Bearer Token 缺失或无效，或账号登录凭据错误 |
| `403` | 设备或媒体不属于当前调用方 |
| `404` | 任务、媒体或资源不存在或无权访问 |
| `409` | 邮箱已注册、幂等键冲突或状态不允许 |
| `413` | 媒体超过大小限制 |
| `415` | 媒体类型不支持 |
| `422` | 请求字段校验失败，例如注册密码过短 |
| `500` | 服务内部错误 |
| `502` | AtomHouse 上传上游失败 |
| `503` | 对象存储或任务队列不可用 |

## 11. 当前实现边界

- `RECOGNIZER_PROVIDER=mock` 仅在旧客户端不传 `recognition_result` 时使用，固定返回白头鹎演示候选，不能视作真实识别结果。
- 当前任务状态由 FastAPI、Celery worker 和 PostgreSQL 管理。LangGraph checkpoint 暂未启用，任务最终结果保存在 PostgreSQL。
- 观察和收藏直接按 `user_id` 归属，不依赖孩子档案；已匹配的观察和已确认的收藏引用共享物种表。
- 空库在 API 启动时创建表；旧 FastAPI PostgreSQL 库请按 [数据库升级说明](FastAPI数据库结构与迁移.md) 手动迁移，启动不会升级旧表。

## 12. 本地页面体验

在仓库根目录，用已安装 `backend/requirements.txt` 依赖的 Python 运行：

```bash
python demo/run_hardware_preview.py
```

打开 [本地观察预览](http://127.0.0.1:8019/demo)，用户令牌填登录返回的 `access_token`，选一张测试图片，名称填「普通翠鸟」并提交。页面会从后端读回原图，显示查到的物种、摘要和来源。可以试「翠花鸟」验证未匹配行为，留空则只保存照片。启动器默认使用 `backend/.env` 或环境变量配置的 PostgreSQL `DATABASE_URL`，不再回退到 SQLite；媒体仍写入临时目录，Celery 同步执行。它跳过启动建表，不会自动迁移或修改数据库结构；预览产生的观察记录会写入所连数据库。

默认不调用大模型。如需体验习性卡片，在本机环境变量或未跟踪的 `backend/.env` 中配置 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`，再用 `python demo/run_hardware_preview.py --with-habits` 启动。不要把 API Key 填到页面或提交到 Git。常规部署使用 `HABIT_SUMMARY_ENABLED=true` 在 worker 中开启；使用现有 FastAPI 服务开启页面时需设置 `DEMO_PREVIEW_ENABLED=true`，并让本地存储的 `PUBLIC_API_BASE_URL` 与页面同源。

## 13. 字段说明

### 观察对象字段（列表 `data.items[]` / 详情 `data`）

| 字段 | 类型 | 含义 |
|---|---|---|
| `observation_id` | string | 观察任务 ID，如 `obs_xxx`。 |
| `status` | string | 任务状态：`queued`、`analyzing`、`awaiting_user`、`deferred`、`added_to_garden`、`dismissed`、`failed`，见第 2 节。 |
| `captured_at` | string(ISO 8601) | 设备上报的拍摄时间。 |
| `location` | object / null | 拍摄位置 `{latitude, longitude, accuracy_m}`，可省略。 |
| `species_id` | string / null | 匹配到的标准物种 ID，如 `inat_14621`、`bird_001`；未匹配时为 `null`。 |
| `common_name` | string / null | 物种中文俗名，未匹配时为 `null`。 |
| `scientific_name` | string / null | 物种学名，未匹配时为 `null`。 |
| `confidence` | number / null | 识别置信度；硬件上报名称的流程不产生置信度，为 `null`。 |
| `visible_evidence` | array | 识别依据列表；硬件流程为空数组。 |
| `summary` | string | 给用户看的简短引导语（如「设备名称匹配到白头鹎的资料，请对照原图确认。」）。 |
| `prompt` | object | 引导与可选操作：`text` 引导文案，`choices` 允许的决策值，未匹配时不含 `add_to_garden`。 |
| `recognizer_provider` | string | 识别来源：`hardware`（设备上报名称）、`mock`（旧演示）。 |
| `reported_name` | string / null | 设备上报的原始名称（正式字段），不等于已确认物种。 |
| `recognition_status` | string | 名称匹配结果：`pending`、`matched`、`ambiguous`、`unmatched`、`unavailable`、`no_result`；旧演示记录为 `mock`。 |
| `knowledge` | object / null | 给前端展示的物种资料（`summary` 已转简体）：`status`、`id`（iNaturalist ID）、`common_name`、`scientific_name`、`summary`、`source_url`、`taxon_url`、`habit_status`、`habits`（启用后含 `habitat`/`diet`/`behavior`）；有歧义时含 `candidates`。 |
| `agent_state` | object / null | 工作流内部状态快照，用于排查：`step`、`steps`、`attempt`、`completed_at`、`recognition_input`、`recognition_status`，以及与展示层对应但保留原文（繁体）的 `knowledge`。 |
| `error_message` | string / null | 处理失败时的错误提示，正常为 `null`。 |
| `created_at` / `updated_at` | string(ISO 8601) | 记录创建和最后更新时间。 |
| `media` | array | 关联的媒体列表，每项含 `media_id`、`media_type`（`image`/`audio`/`video`）、`content_type`、`url`、`expires_in`。 |
| `media[].url` | string | 图片访问地址。OSS 模式下是长期可访问的 `https://Bucket.Endpoint/ObjectKey` 地址（`image_url`）。 |
| `media[].expires_in` | number | 历史字段：本地临时签名地址的过期秒数；OSS 永久地址不使用，可忽略。 |

> `agent_state.knowledge` 与顶层 `knowledge` 内容基本相同，前者是工作流原文快照（原文可能为繁体），后者是转简体后的展示版本。

### 上传相关字段

| 字段 | 说明 |
|---|---|
| `upload_url` | 申请上传返回的 OSS 预签名 **PUT** 地址，只在响应里返回，不存数据库，10 分钟过期；只用于上传，不可当图片地址。 |
| `image_url` | 申请上传返回的永久图片地址，规则 `https://Bucket.Endpoint/ObjectKey`，已存入数据库 `media.image_url`；`media[].url` 即返回它。 |
| `media_id` | 媒体记录 ID，用于创建观察的 `media_ids`。 |
| `size_bytes` | 文件真实字节数，PUT 时必须与实际上传字节一致，最高 15 MiB。 |

### 登录响应字段

`data.access_token` 会话令牌（1 小时），`token_type` 固定 `bearer`，`expires_in` 过期秒数，`account_id` 当前账号 ID，`email` 当前邮箱。用户接口 `Authorization: Bearer <access_token>`。
