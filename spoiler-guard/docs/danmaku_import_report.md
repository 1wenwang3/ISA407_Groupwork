# Bilibili 弹幕 XML 导入实现报告

日期：2026-12-03  
范围：`unnatural_death_s1` 的弹幕 XML 解析、入库、查询 API、CLI、测试与实际导入。剧情事件、reveal time、标注、检测行为和浏览器扩展均未改动。

## 1. 交付内容

### 新增/修改文件

| 文件 | 作用 |
| --- | --- |
| `backend/app/models/danmaku.py` | 新增 `danmaku_samples` 表、唯一性约束与索引 |
| `backend/app/models/__init__.py` | 注册新 ORM 表 |
| `backend/app/services/danmaku_parser.py` | Bilibili `<d p="...">` XML 解析、逐条容错、安全字段裁剪 |
| `backend/app/repositories/danmaku_repository.py` | 幂等导入、分页过滤、统计查询 |
| `backend/app/schemas/danmaku.py` | 请求/响应模型 |
| `backend/app/services/danmaku_service.py` | 单文件/批量导入、源文件质量扫描、数据集统计 |
| `backend/app/api/v1/danmaku.py` | 6 个 token 保护的 `/api/v1/danmaku/*` 端点 |
| `backend/app/cli/import_danmaku.py` | `files` / `import` / `import-all` / `stats` CLI |
| `backend/app/core/config.py` | 新增 `danmaku_data_dir` 配置 |
| `backend/app/main.py` | 注册 danmaku router |
| `backend/app/tests/test_danmaku.py` | 20 个隔离临时数据库测试 |
| `docs/danmaku_import_report.md` | 本报告 |

### API

所有端点均使用现有 `X-Local-Token` 鉴权，并挂在 `/api/v1` 下：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `POST` | `/api/v1/danmaku/import` | 导入单个 XML（支持 `dry_run`） |
| `POST` | `/api/v1/danmaku/import-all` | 批量导入目录下 `ep*.danmaku.xml` |
| `GET` | `/api/v1/danmaku/episodes` | 各集样本数与未标注数 |
| `GET` | `/api/v1/danmaku/samples` | 分页/过滤样本 |
| `GET` | `/api/v1/danmaku/stats` | 数据集统计与源文件质量 |
| `GET` | `/api/v1/danmaku/unlabeled` | 未标注样本 |

### CLI

在仓库根目录执行：

```powershell
$env:PYTHONPATH='backend'
.\backend\.venv\Scripts\python.exe -m app.cli.import_danmaku files
.\backend\.venv\Scripts\python.exe -m app.cli.import_danmaku import-all --dry-run
.\backend\.venv\Scripts\python.exe -m app.cli.import_danmaku import-all
.\backend\.venv\Scripts\python.exe -m app.cli.import_danmaku stats
```

## 2. 数据与语义约束

- 支持 Bilibili 常见的 8 字段和当前数据集的 9 字段 `p` 属性。
- 视频时间使用 `Decimal` 转换为整数毫秒并采用 `ROUND_HALF_UP`，避免浮点误差。
- `p[6]` 的用户 hash 仅作为待解析字段跳过；不进入模型、数据库、日志或 API 响应。
- `raw_attributes` 仅保存安全字段：`field_count`、`extra_field_count`、`video_time_raw`、`mode`、`font_size`、`color`、`pool`、`danmaku_id`。未发现含 `uid` / `user` / `token` / `api_key` / `cookie` 的字段。
- 原文 `text` 完整保留；`normalized_text` 仅做 NFKC 与空白折叠，用于检索，不覆盖原文。
- 同一文本出现在不同时间、以及不同位置的相同内容均保留，不按文本去重。
- 单条空文本、负时间、非法时间、字段数错误会跳过并记录 `record_index` + 原因；文件级 XML 错误单独报告。
- `video_time_ms` 仅表示弹幕在视频中的出现时间，绝不写入剧情 reveal time。
- 导入不生成标签、不自动匹配事件：`label`、`spoiler_type`、`matched_event_id`、`annotation_source`、`annotation_evidence` 为 `NULL`，`annotation_status='unlabeled'`。
- `ep_id` 只从已验证的 `episode_mappings` 读取。当前表中没有验证映射，因此全部为 `NULL`，未从文件名推断。
- 幂等身份：`episode_no + source_file + source_record_index + content_hash`。同位置内容变化时报告 `changed_source_count`，不覆盖既有行。
- 文件名必须是单个 XML 文件名，拒绝路径穿越。

## 3. 验证结果

- `pytest -q`：**89 passed, 1 warning**；其中新增 danmaku 测试 20 个。唯一 warning 是已存在的 Starlette `TestClient` 弃用提示。
- 本次改动文件的 `ruff check`：**All checks passed**。
- 全项目 `ruff check app`：仍有 7 个既有问题，全部位于未改动文件（`app/core/security.py`、`app/schemas/detection.py`、`app/tests/test_auth.py`、`app/tests/test_detection.py`）。
- `compileall -q app`：通过。
- `pip check`：`No broken requirements found`。
- 仅发现一个数据库文件：`data/spoiler_guard.db`；导入未创建第二个 DB。

## 4. 实际导入结果

### 4.1 数据库与备份

- 目标数据库：`data/spoiler_guard.db`
- 执行方式：仓库根目录 + `PYTHONPATH=backend`，确保相对 URL 指向根目录数据库
- 导入前备份：`data/spoiler_guard.db.bak_20261203_142053`
- 备份 SHA-256：`0611a4e23d8b773811646ded9611f563ec1269de1c4565bc2f3324d2107079ad`

### 4.2 导入计数

| EP | 源文件记录数 | 入库数 | 结果 |
| --- | ---: | ---: | --- |
| 1 | 7200 | 7200 | 成功 |
| 2 | 7200 | 7200 | 成功 |
| 3 | 7200 | 7200 | 成功，含 2 条重复内容但保留 |
| 4 | 18 | 18 | 成功；文件异常偏小，按原样导入 |
| 5 | 0 | 0 | 跳过：XML 容器内无 `<d>` 记录 |
| 6 | 7200 | 7200 | 成功 |
| 7 | 0 | 0 | 跳过：XML 容器内无 `<d>` 记录 |
| 8 | 7200 | 7200 | 成功 |
| 9 | 7200 | 7200 | 成功 |
| 10 | 7200 | 7200 | 成功 |

- 发现文件：10；成功导入文件：8；跳过文件：2。
- 原始/有效记录总数：50,418。
- 实际入库：50,418；空文本：0；非法单条记录：0；源文件变更：0。
- `danmaku_samples`：50,418 行；`ep_id` 为 NULL：50,418；`label` / `spoiler_type` / `matched_event_id` 为 NULL：各 50,418；`annotation_status='unlabeled'`：50,418。
- 全局 mode 分布：`1=44,685`、`4=13`、`5=5,720`；pool 全为 `0`。
- 相同归一化文本出现在不同视频时间的样本组：1,872；重复内容组：2，额外重复行 2 条，均保留。

### 4.3 幂等复跑

再次执行 `import-all`：

- `imported_count=0`
- `skipped_existing_count=50,418`
- `changed_source_count=0`
- `duplicate_import_detected=true`

确认重复运行不会新增或覆盖数据。

### 4.4 未改动数据

导入后计数保持不变：

- `series=1`
- `story_sources=1`
- `story_episodes=10`
- `episode_mappings=0`
- `story_events=0`
- `story_event_time_candidates=0`
- `subtitle_cues=0`

未生成剧情事件、未自动标注、未修改 `/api/v1/detect/batch`、未调用真实 AI。

## 5. 已知问题与后续项

1. EP 5 与 EP 7 的 XML 是空容器（分别 198 / 197 字节，0 条记录）；需要重新获取有效源文件后才能导入。
2. EP 4 仅 18 条记录（2,169 字节），与其他集 7,200 条差异明显；已按原样入库并在统计中报告异常，未补造数据。
3. EP 3 有 2 条重复内容；按需求保留，未去重。
4. 当前没有已验证的 `episode_mappings`，所以 `ep_id` 全为 NULL；补充可信映射后再导入即可填入，未做猜测。
5. 后续标注流程应显式写入 `label` / `spoiler_type` / `matched_event_id` / 标注来源与证据；导入链路不会自动填充。

本次未执行 `git add`、`git commit`，未删除任何原始 XML，未输出令牌、API Key 或用户标识。
