/*
EggNOG v2 清理 SQL：每个基因只保留 max_annot_lvl 对应的唯一 OG 行。
- 旧导入把 eggNOG_OGs 里所有层级 OG 都写成 v2 行（多行/基因）。
- 新规则：max_annot_lvl 如 "35493|Streptophyta"，只保留 eggNOG_OGs 中 @35493| 的那个 OG。
- extra 仅保留 query/seed_ortholog/eggNOG_OGs；evalue/score/hit_rank 置 NULL。
- 可分两步跑：
  1. 先跑统计查询（不改数据），确认影响行数
  2. 再跑清理语句（事务包裹）
- 用法：
    mysql -u cottonogd -p cottonogd-ortho < cleanup_eggnog_v2_best_og.sql
*/

USE cottonogd-ortho;

-- ============================================================
-- 1. 统计：将要删除/更新/插入多少行（先跑这部分确认）
-- ============================================================
SET @egg_source_id = (SELECT id FROM annotation_source WHERE name = 'eggnog');

-- 统计每个 gene_id 现有 eggnog 行数
SELECT 
  '现有 eggnog 行总数' AS metric, COUNT(*) AS cnt
FROM gene_annotation_v2 g JOIN annotation_entry e ON g.annotation_entry_id = e.id
WHERE g.source_id = @egg_source_id
UNION ALL
SELECT '涉及基因数', COUNT(DISTINCT g.gene_id)
FROM gene_annotation_v2 g JOIN annotation_entry e ON g.annotation_entry_id = e.id
WHERE g.source_id = @egg_source_id;

-- ============================================================
-- 2. 清理主逻辑（建议包在事务里跑）：
-- ============================================================
-- 创建临时表：从 emapper 推导每个 query 的 best_og
-- 注意：实际跑前请先把 /tmp/query_best_og.json 导入临时表（见下方 LOAD DATA 或用 Python 导入）
-- 这里演示结构，真实执行请替换为已导入的临时表 query_best_og(query, best_og, seed_ortholog, eggNOG_OGs)

-- 清理步骤（建议先测试在测试库）：
-- A. 标记每个 gene_id 应保留的最佳 OG（先入临时表 gene_best_og）
-- B. 对已有行：若 accession != best_og -> DELETE；若 == best_og -> UPDATE extra, NULL 证据列
-- C. 缺失 best_og 的 gene -> INSERT 新行

-- 完整的可执行 SQL 需结合映射数据；建议用 Python 生成最终 SQL 后用 mysql 管道跑
-- 见配套 Python 脚本：scripts/import/gen_cleanup_sql_from_mapping.py

SELECT '请用配套 Python 脚本生成最终 SQL 再执行' AS note;
