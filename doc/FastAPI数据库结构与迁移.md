# FastAPI 首版数据库结构与迁移

## 首版归属与数据关系

首版一个账户直接拥有观察和收藏，不经过 `children`，不做家长或孩子档案切换。FastAPI 以服务端提供的 `user_id` 记录归属：登录用户接口记录 `account_id`，设备接口（`demo-device-token`）仍归属 `demo_user`。

| 表 | 职责 |
|---|---|
| `observations` | 每次拍摄一条，保留设备上报的 `reported_name`、`recognition_status`、拍摄时间等。`species_id` 可为空；没匹配也保留观察。 |
| `media` | 保存与观察关联的文件元数据和 `object_key`，`image_url` 存 OSS 长期图片地址。原图文件在 OSS，不存进数据库。 |
| `species` | 跨账户共用的物种资料。`species_id` 是稳定内部键，`(source, external_id)` 用于防止同一来源物种重复入库。保存俗名、学名、类别、简介和来源链接。历史演示与真实 iNaturalist 记录分开。 |
| `garden_entries` | 现有收藏表，只在用户确认后写入；按 `(user_id, species_id)` 去重。已有的 `observation_count` 只累加已确认入园的观察次数，不是总拍摄次数。 |
| `agent_messages` | 保留现有观察消息，不作为收藏或物种资料。 |

同一物种拍三次但只确认一次，会得到三条观察、一条物种资料和一条收藏。名称精确匹配不代表照片已经核验；未匹配的观察不能入园。

## 不同 SQL 的作用

- [当前 FastAPI ORM](../backend/app/db/models/entities.py) 是观察、媒体和收藏 API 使用的结构。空库由应用启动时建表。
- [db/fastapi_schema.sql](../db/fastapi_schema.sql) 是当前权威建表脚本：FastAPI 业务 5 张表（public）+ 账号登录 3 张表（wonder）。全新的空库可直接执行它建表。

历史设计稿（`observation_mvp_postgresql.sql`、`wonder_auth_postgresql.sql`、`atomhouse_schema.sql`）已删除，不再维护。
- [001_fastapi_species_catalog.sql](../db/migrations/001_fastapi_species_catalog.sql) 只用于升级已有的 **FastAPI ORM PostgreSQL 16+ 表**。它从历史 JSON 回填名称和状态、为原有物种引用补目录记录和外键，不重新请求资料或猜测无法证实的历史物种，不更改既有观察、媒体和收藏 ID。

## 已有 FastAPI PostgreSQL 库怎么升级

1. 用隔离备份先演练，确认目标 schema 包含旧 FastAPI 的 `observations`、`media`、`garden_entries` 和 `agent_messages`，而不是历史 `wonder` 业务表。
2. 做可恢复备份，停掉对应 API、Celery worker 和其他写入进程。运行完整迁移文件一次，再启动新版 API 和 worker。不要先启动新版 worker 去读旧表。
3. 使用原生 PostgreSQL DSN（不带 `+psycopg`）和有权修改这些表的账户。示例的 `public` 要替换成实际 ORM schema，不要依赖默认路径：

```bash
psql "$FASTAPI_DATABASE_DSN" -X -v ON_ERROR_STOP=1 \
  -c 'SET search_path TO "public", pg_catalog' \
  -f db/migrations/001_fastapi_species_catalog.sql
```

脚本自带事务，不要再套外部事务。成功后不要重跑；失败会回滚，应先核对报错和目标库。迁移会锁定观察和收藏表。本地观察预览现在连接 `DATABASE_URL` 配置的 PostgreSQL 并跳过启动建表，不执行这份迁移，升级旧表仍需显式运行本脚本；旧 SQLite 文件不在本脚本升级范围。
