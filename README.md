# 自然发现花园

自然发现花园是一个面向儿童自然观察的硬件与微信小程序原型。用户拍摄照片后，系统创建观察任务，经过识别和小蜗牛讲解，再由用户确认是否加入花园。

当前仓库包含 MVP 后端 API 和本地容器配置。小程序目录保留为前端开发骨架。鸟类识别 provider 目前为 mock，API 返回中会标明 provider。

## 功能

- 设备 HTTPS 上传凭证与上传完成接口。
- `observation_id` 关联的观察任务、状态查询和 `capture_id` 幂等。
- LangGraph 识别、知识查询与讲解流程，由 Celery/Redis 异步执行。
- 用户确认、稍后处理、忽略和花园入园。
- 重复发现同一物种时更新观察次数，不重复创建花园角色。
- 本地文件媒体存储和 S3 兼容对象存储适配器。

## 目录

```text
backend/       FastAPI、SQLAlchemy、LangGraph、Celery
miniprogram/   微信原生小程序
deploy/        Docker Compose 本地依赖服务
doc/           PRD、技术方案、开发计划和架构图
rules/         项目交付与资源说明
```

## 本地启动

需要 Docker Desktop 和 Git。

1. 在 `backend` 目录复制 `.env.example` 为 `.env`。
2. 从仓库根目录启动后端、PostgreSQL 和 Redis。

```powershell
Copy-Item backend/.env.example backend/.env
docker compose -f deploy/docker-compose.yml up --build
```

3. 打开 `http://localhost:8000/docs` 查看 API 文档，健康检查地址为 `http://localhost:8000/health`。
4. 通过 `http://localhost:8000/docs` 或 [后端 API 文档](doc/后端API接口文档.md) 调用上传、查询和入园接口。

设备直连本地后端时，将 `PUBLIC_API_BASE_URL` 配成设备可访问的电脑局域网地址。前端正式接入时需要配置 HTTPS 业务域名，并将演示 Bearer Token 替换成真实登录与设备绑定鉴权。

服务器复用现有 PostgreSQL、Redis 和 HTTPS 域名的部署步骤见[后端服务器部署说明](doc/后端服务器部署.md)。

## 设备上传接口

设备先请求 `POST /api/v1/device/uploads`，按返回的上传地址上传媒体，再请求 `POST /api/v1/device/observations`。演示设备认证从 `DEVICE_ID` 和 `DEVICE_TOKEN` 环境变量读取。接口说明见 [后端 API 文档](doc/后端API接口文档.md)，状态和架构见 [开发计划](doc/开发计划-观察任务闭环.md) 与 [架构图](doc/目标目录结构与架构图.md)。

## 配置与外部服务

- `STORAGE_BACKEND=local` 使用 API 容器共享的本地媒体卷。
- `STORAGE_BACKEND=s3` 使用 S3 兼容对象存储，需要设置 endpoint、bucket、region 和访问凭证。
- `RECOGNIZER_PROVIDER=mock` 返回固定白头鹎演示候选。真实识别服务尚未接入。
- Redis/Celery 处理后台观察工作流。worker 不可用时任务会返回明确失败状态。
- 数据表由 MVP 启动代码自动创建。进入多人或线上环境前需改为 Alembic 管理数据库迁移。

## 当前限制

- 演示用户与设备认证使用单一环境变量 Bearer Token，不适用于生产。
- LangGraph 工作流步骤和结果保存在 PostgreSQL 的观察记录中，当前尚未启用 LangGraph 持久化 checkpointer。
- 识别和鸟类知识是演示数据，不能用于真实物种判断或教学事实依据。
- 小程序花园使用固定示例点位，场景资产和动画仍待实现。

## 许可与来源

项目代码以仓库根目录 `LICENSE` 为准。FastAPI、LangGraph、SQLAlchemy、Celery 等第三方依赖按各自上游许可证使用。鸟类资料、识别模型和插画需在正式接入时逐项记录来源及授权。
