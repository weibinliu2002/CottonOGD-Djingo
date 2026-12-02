# CottonOGD 后端项目

## 项目简介

CottonOGD（Cotton Orthologous Gene Database）是棉属直系同源基因数据库，提供基因搜索、注释、表达分析、序列比对、蛋白结构搜索、共线性分析、AI 对话等功能。

## 技术栈

| 组件 | 版本/说明 |
|------|-----------|
| Django | 5.2.3 |
| ASGI Server | Daphne 4.2.1 |
| 数据库 | MySQL (PyMySQL 1.1.1)，双配置：default(localhost) + server(远程) |
| 缓存/会话 | Redis (django-redis, cached_db session) |
| 搜索引擎 | Meilisearch 0.40.0（genemaster + family 索引） |
| REST API | Django REST Framework 3.16.1 |
| AI/LLM | OpenAI SDK 3.14.0（兼容接口，tool-calling 循环） |
| 生信工具 | biopython, pysam, pyfaidx, pyfastx, rcsb-api, gseapy, bcbio-gff |
| 可视化 | matplotlib, seaborn, Pillow, CairoSVG |

## 目录结构

```
backend/
├── mysite/                    # Django 项目配置（核心区）
│   ├── settings.py            # DB/Redis/Meilisearch/CORS/Middleware
│   ├── urls.py                # 顶层路由
│   └── asgi.py                # ASGI 入口
├── CottonOGD/                 # 主应用
│   ├── models.py              # 全部 ORM 模型（不拆分）
│   ├── common/                # 公共件：response/errors/auth/files/paths/storage/subprocess/tooling
│   ├── api/                   # v1 接口层：参数/认证/权限/统一信封，禁止直接 ORM
│   │   ├── urls.py            # /CottonOGD_api/api/v1/ 总路由
│   │   └── <domain>/          # meta/search/genes/annotations/expression/sequences/
│   │                          # blast/structure/primer/genome/synteny/variants/gwas/
│   │                          # conversion/orthofinder/ppi/files/auth/ai
│   ├── server/                # 纯工具/业务层：无 HTTP 依赖，可 import models
│   │   ├── auth/              # 账号服务 + JWT/会话
│   │   ├── files/             # 文件树/上传/下载/移动/删除
│   │   ├── synteny/           # jcvi 预计算结果读取
│   │   ├── ai/                # LLM 工具注册表 + chat
│   │   └── <domain>/          # 其余功能域 service
│   ├── config/
│   │   └── meilisearch_config.py  # Meilisearch 客户端工厂 + 索引注册
│   └── management/commands/   # 管理命令
├── docs/                      # 仅保留迁移指针，正式文档见仓库根 docs/backend/
│   └── api/README.md          # 指向 docs/backend/api/（v1 唯一契约来源）
│       ├── rebuild_index.py           # 重建 genemaster 索引
│       ├── rebuild_family_index.py    # 重建 family 索引
│       ├── sync_genes.py             # 增量同步 Meilisearch
│       ├── setup_meili_keys.py       # 创建前端 API Key
│       └── build_genesets.py         # 构建基因集缓存
├── scripts/
│   ├── import/                # 数据导入脚本
│   │   ├── unified_annotation_import.py   # 统一导入 uniprot/interproscan/eggnog → gene_annotation_v2 + annotation_entry
│   │   ├── import_functional_annotation.py # 按物种导入 eggNOG-mapper/InterProScan 结果（解析，不重跑）
│   │   ├── extract_full_annotation_ids.py  # 提取三来源去重条目 → temp/annotation_index_ids/*.json
│   │   ├── interproscan_member_names.py    # 成员库名称回填
│   │   ├── online_fill_gaps.py             # EBI API 补全字典缺口
│   │   ├── enrich_interpro_coords.py       # 存量 domain 行坐标/证据回填
│   │   └── import_gwas.py / import_syri.py / import_pan_variants.py 等变异/共线导入
│   ├── bulk_rna_seq_analysis.R  # 普通转录组差异分析（DESeq2，输入 count + 分组）
│   ├── single_cell_analysis.py  # 单细胞转录组分析（scanpy 流程）
│   ├── ppi_analysis.py          # PPI 网络（STRING API + trembl 序列映射）
│   ├── build_gokegg_tracks.py   # GO/KEGG JBrowse track 生成
│   └── verify_import.py       # MySQL/Meilisearch 一致性校验
├── data/                      # 数据目录（大文件，不纳入 git）
├── soft/                      # 外部生信工具（hmmer/mmseq2/blast+/primer3 等）
├── static/                    # 静态文件 + JBrowse
├── temp/                      # 临时任务目录
├── .env                       # 环境变量（不纳入 git）
└── requirements.txt           # Python 依赖
```

## 功能模块速查

所有业务接口统一前缀 `/CottonOGD_api/api/v1/`，契约见仓库根 `docs/backend/api/`。

| 模块 | API | 入口 |
|------|-----|------|
| F1 搜索 | `v1/search/genes/`, `v1/search/indexes/` | `api/search`, `server/search` |
| F2 基因详情 | `v1/genes/lookup/` | `api/genes`, `server/genes` |
| F3 GO/KEGG | `v1/annotations/{go,kegg}/{annotation,enrichment}/` | `api/annotations` |
| F4 表达 | `v1/expression/{heatmap,efp,tissues,genomes}/` | `api/expression` |
| F5 序列 | `v1/sequences/{genes,region}/` | `api/sequences` |
| F6 BLAST | `v1/blast/search/` | `api/blast` |
| F7 蛋白3D | `v1/structure/{search,methods}/` | `api/structure`, `server/*_search.py` |
| F8 基因组 | `v1/genome/{location,distribution}/`, `v1/synteny/*` | `api/genome`, `api/synteny` |
| F9 JBrowse | `/jbrowse/large/`（非信封） | `api/files/static_views.py` |
| F10 下载 | `v1/files/genome/<id>/<type>/` | `api/files`, `server/files` |
| F11 AI对话 | `v1/ai/chat/`, `v1/ai/tools/` | `api/ai`, `server/ai`, `server/ai_chat.py` |
| F12 引物 | `v1/primer/design/` | `api/primer` |
| 账号 | `v1/auth/*` | `api/auth`, `server/auth` |
| 文件管理 | `v1/files/*` | `api/files`, `server/files` |
| 变异/GWAS | `v1/variants/*`, `v1/gwas/*` | `api/variants`, `api/gwas` |
| OrthoFinder | `v1/orthofinder/*` | `api/orthofinder`, `server/orthofinder*` |

## 常用命令

```bash
# 激活虚拟环境
source /data/web/CottonOGD/OGD/backend/venv/bin/activate

# 开发服务器
python manage.py runserver 0.0.0.0:8000

# 数据库迁移
python manage.py migrate

# Meilisearch 索引管理
python manage.py rebuild_index --confirm          # 重建 genemaster 索引
python manage.py rebuild_family_index --confirm   # 重建 family 索引
python manage.py sync_genes                       # 增量同步
python manage.py setup_meili_keys                 # 创建前端 API Key
python manage.py build_genesets                   # 构建基因集缓存

# 数据导入（统一写 gene_annotation_v2 + annotation_entry，描述由 SQLite 注释字典提供）
python scripts/import/unified_annotation_import.py [--genome <物种名>]
python scripts/import/import_functional_annotation.py --species <物种名> [--source eggnog|interproscan|all]

# 一致性校验
python scripts/verify_import.py --samples 200

# 生成 JBrowse GO/KEGG 注释 track（全部物种，幂等）
python scripts/build_gokegg_tracks.py
python scripts/build_gokegg_tracks.py --genome <物种名>   # 单物种

# 普通转录组差异分析（R/DESeq2：输入 count 矩阵 + 分组文件）
Rscript scripts/bulk_rna_seq_analysis.R --counts counts.csv --group group.tsv --outdir results/bulk

# 单细胞转录组分析（scanpy：输入 count 矩阵 + 可选细胞分组）
# 依赖：pip install scanpy leidenalg igraph
python scripts/single_cell_analysis.py --counts counts.csv --group cells.tsv --outdir results/sc

# PPI 网络（STRING REST API；基因→UniProt 走 data/genome/function 的 trembl BLAST 表）
python scripts/ppi_analysis.py --genes results/bulk/deg_genes_A_vs_B.txt \
    --genome <物种名> --outdir results/ppi
```

## 环境变量

参见 `.env.example`，关键配置：
- `DJANGO_SECRET_KEY` / `DEBUG`
- `MYSQL_DB_*` — MySQL 连接
- `REDIS_*` — Redis 连接
- `MEILISEARCH_URL` / `MEILISEARCH_MASTER_KEY` / `MEILISEARCH_FRONTEND_API_KEY` — Meilisearch
- `AI_CHAT_API_KEY` / `AI_CHAT_BASE_URL` / `AI_CHAT_MODEL` — AI 对话

## 开发注意事项

- 分层硬约束：`api/**` 只做参数/认证/信封，禁止直接 ORM；`server/**` 纯工具层，
  禁止 `django.http` / `JsonResponse` / `@api_view` / import `CottonOGD.views`。
- 所有成功/错误响应走 `CottonOGD/common/response.py` 的 `ok()/paginated()` 与
  `common/errors.py` 的 `ServiceError` 子类；视图装饰器顺序固定为
  `@api_view` → `@v1_api` → `@require_user`/`@require_session`。
- 认证：JWT（`v1/auth/login/`）+ 匿名会话（`v1/auth/session/`）双通道，
  解析入口在 `common/auth.py`；旧 UUID header 强校验已取消。
- Meilisearch 实时同步通过 Django signal（`CottonOGD/server/infra/signals.py`）
  post_save/post_delete 触发。
- 基因集缓存（富集分析用）存储在 Redis，由 `server/cache_models.py` 管理。
- 文件下载生产走 `X-Accel-Redirect`（`/internal-files/`、`/internal-genome/`），
  nginx 配置见 `scripts/nginx_api_v1.snippet`；开发自动回退 Django 流式。
- 旧路径（`/CottonOGD_api/<view>/`、`/api/*`）已删除，不要新增双挂载。
- `data/` 和 `soft/` 目录含大文件，不纳入 git
