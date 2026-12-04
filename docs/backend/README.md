# 后端文档索引（docs/backend）

本目录是后端（`backend/CottonOGD/`）开发与运维文档的唯一维护位置。
2026-12-01 起，原 `backend/docs/` 与仓库根 `docs/` 下的后端相关文档已统一归并到此处；
`backend/docs/api/README.md` 仅保留迁移指针。

## 目录树

```
docs/backend/
├── README.md                       # 本索引
├── ANNOTATION_INDEX_HANDOFF.md     # 注释描述索引（四本 SQLite 字典）
├── nginx.md                        # nginx 部署与文件分流
├── api/                            # v1 API 契约（唯一契约来源）
│   ├── README.md
│   ├── endpoints.md
│   ├── migration-map.md
│   ├── auth.md
│   ├── files.md
│   ├── errors.md
│   └── openapi.yaml
├── topics/                         # 功能/数据专题（仍有效）
│   ├── genome_sv.md                # 基因组结构变异数据存储设计（已落地）
│   ├── synteny_jcvi.md             # jcvi 共线性管线与数据契约
│   └── synteny_jbrowse.md          # JBrowse2 联动与表格实现交接
├── ops/                            # 运维手册
│   └── meilisearch.md              # Meilisearch 运维（key/同步/重建）
├── handoffs/                       # 仍有效的接口交接
│   └── ID_CONVERSION_API_HANDOFF.md
└── archive/                        # 历史稿（不作为对接依据）
    ├── backend_refactor_report.md
    ├── COMPARATIVE_ANALYSIS_API_HANDOFF.md
    ├── Orthogroup升级_现状审查报告.md
    ├── 共线性anchors文件路由_后端需求说明.md
    ├── 共线性anchors路由_后端实施回执.md
    ├── 共线性JBrowse与表格_后端API清单.md
    ├── 变异数据API前端对接文档.md
    ├── 坐标与基因ID转换_前端对接文档.md
    ├── 登录注册与第三方登录_API文档.md
    ├── 登录注册前后端联调交接.md
    └── 登录注册前端联调问题说明.md
```

## 1. API v1 契约（必读）

| 文档 | 内容 |
|---|---|
| [api/README.md](api/README.md) | 统一信封、版本约定、OpenAPI 重新生成方式 |
| [api/endpoints.md](api/endpoints.md) | 全量端点：方法、认证、参数、返回 |
| [api/migration-map.md](api/migration-map.md) | 旧路径 → v1 路径、字段/认证变化 |
| [api/auth.md](api/auth.md) | JWT / 匿名会话 / 第三方登录 |
| [api/files.md](api/files.md) | 文件树、上传下载、X-Accel 与 nginx 分流 |
| [api/errors.md](api/errors.md) | 错误码与 HTTP 映射 |
| [api/openapi.yaml](api/openapi.yaml) | 机器可读契约（`manage.py spectacular` 生成） |

在线查看（需后端运行）：`/CottonOGD_api/api/v1/docs/`、`/CottonOGD_api/api/v1/schema/`。

## 2. 专题与运维

| 文档 | 内容 |
|---|---|
| [topics/genome_sv.md](topics/genome_sv.md) | SyRI 成对 SV / 群体变异 / GWAS 数据模型与建表现状 |
| [topics/synteny_jcvi.md](topics/synteny_jcvi.md) | 共线性预计算管线、`synteny.json` 契约、v1 接口 |
| [topics/synteny_jbrowse.md](topics/synteny_jbrowse.md) | 共线性页面 JBrowse2 联动与块/基因表格 |
| [ops/meilisearch.md](ops/meilisearch.md) | Meilisearch key 分发、增量同步、全量重建、排障 |
| [nginx.md](nginx.md) | nginx 部署与文件分流 snippet 说明 |
| [ANNOTATION_INDEX_HANDOFF.md](ANNOTATION_INDEX_HANDOFF.md) | 注释描述索引（四本 SQLite 字典 + 发布/安装流程） |
| [handoffs/ID_CONVERSION_API_HANDOFF.md](handoffs/ID_CONVERSION_API_HANDOFF.md) | 基因 ID 三源证据转换（接口语义仍有效，路由已同步 v1） |

### 注释域代码归并（2026-12-01）

后台注释曾存在三套并行实现，现统一为唯一入口 `server/annotations/`：

| 文件 | 职责 |
|---|---|
| `annotations/go.py` | GO 注释 + 富集（查 MySQL `gene_go` / `go_term`） |
| `annotations/kegg.py` | KEGG 注释 + 富集（查 MySQL `gene_kegg` / `ko_term`） |
| `annotations/functional.py` | eggNOG / InterProScan v2 注释（三级 L1/L2/L3，成员库 source + level） |
| `annotations/interproscan/` | InterProScan 三级流水线：`config.py` 成员库↔level 映射（真源）、`parser.py`、`pipeline.py` |
| `annotations/dictionary.py` | SQLite 字典查询与描述补全 |
| `annotations/gene.py` | 单基因全来源注释（原 `server/annotation_search.py`） |

已删除：旧路由文件 `CottonOGD/urls.py`（指向已不存在的 `views/`）、
`server/annotation_search.py`、`server/Go_kegg_search.py`、
`server/annotations/gene/`（文件链重复实现）、`server/serializers.py`、
`server/ai/tools.py`。基因详情/摘要的 GO/KEGG 现由
`server/genes/service.py` 直接查 ORM（`_go_rows_by_db_ids` /
`_kegg_rows_by_db_ids`），返回字段与前端约定保持一致。
GO/KEGG **尚未**并入 SQLite 字典，仍以 MySQL 为准。

## 3. 归档（历史记录，不作为对接依据）

| 文档 | 原因 |
|---|---|
| [archive/backend_refactor_report.md](archive/backend_refactor_report.md) | v1 前架构报告；`views/`、`gene_seq` 均已失效 |
| [archive/COMPARATIVE_ANALYSIS_API_HANDOFF.md](archive/COMPARATIVE_ANALYSIS_API_HANDOFF.md) | 旧 Orthogroup 端点；仅保留领域语义与性能记录 |
| [archive/Orthogroup升级_现状审查报告.md](archive/Orthogroup升级_现状审查报告.md) | v1 前现状审查与数据事实 |
| [archive/共线性anchors文件路由_后端需求说明.md](archive/共线性anchors文件路由_后端需求说明.md) | 需求已落地 |
| [archive/共线性anchors路由_后端实施回执.md](archive/共线性anchors路由_后端实施回执.md) | 实施回执；nginx 以 `nginx.md` 为准 |
| [archive/共线性JBrowse与表格_后端API清单.md](archive/共线性JBrowse与表格_后端API清单.md) | 旧端点为 v1 `synteny/*` |
| [archive/变异数据API前端对接文档.md](archive/变异数据API前端对接文档.md) | 旧前缀/旧接口名；以 `api/endpoints.md` 为准 |
| [archive/坐标与基因ID转换_前端对接文档.md](archive/坐标与基因ID转换_前端对接文档.md) | `/conversion/geneid/` 已更名 v1 `gene-ids/` |
| [archive/登录注册与第三方登录_API文档.md](archive/登录注册与第三方登录_API文档.md) | `/api/auth/*` 已迁移为 v1 `auth/*` |
| [archive/登录注册前后端联调交接.md](archive/登录注册前后端联调交接.md) | 旧前缀联调记录 |
| [archive/登录注册前端联调问题说明.md](archive/登录注册前端联调问题说明.md) | 旧前缀问题说明 |

## 4. 校验命令

```bash
cd /data/web/CottonOGD/OGD/backend
DJANGO_SETTINGS_MODULE=mysite.test_settings venv/bin/python manage.py test CottonOGD.tests -v 1
venv/bin/python -m compileall CottonOGD
```

接口契约变更时：先改 `docs/backend/api/endpoints.md`，再执行
`venv/bin/python manage.py spectacular --file ../docs/backend/api/openapi.yaml --validate`
重新生成 `openapi.yaml`。
