# CottonOGD 项目文档索引

自 2026-12-01 起，仓库内文档统一收敛到根 `docs/` 下，按子系统分目录维护。
各子目录的 README 是唯一最新来源；修改代码时同步更新对应文档。

## 目录

| 目录 | 内容 |
|---|---|
| [backend/](backend/README.md) | 后端：v1 API 契约、认证、错误码、nginx、功能专题、运维手册、历史归档 |
| [workflow/](workflow/README.md) | 基因组处理流程（WorkFile，Snakemake）：输入规范、rule→script 映射、运行方式 |

## 约定

- **唯一来源**：同一主题只保留一份最新文档，旧稿移入 `backend/archive/` 并标注历史。
- **API 契约**：以 `backend/api/endpoints.md` + `backend/api/openapi.yaml` 为准；
  `backend/docs/api/README.md` 只是迁移指针。
- **代码同步**：任何接口、数据字段、流程产物或脚本增删，必须在同一改动中更新文档。
