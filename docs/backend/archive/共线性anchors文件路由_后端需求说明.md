# 共线性 anchors / bed 文件路由 · 后端需求说明

> **归档说明（2026-12-01）**：所提 `/synteny/<pair>/work/<file>` 文件路由已落地
> （`backend/CottonOGD/api/files/static_views.py`），需求不再待办。
> 当前部署与路由说明见 `docs/backend/nginx.md` 与 `docs/backend/topics/synteny_jbrowse.md`。


> 提出方：前端（共线性页面 `/genome/synteny`）
> 日期：2026-11-16
> 状态：前端已实现并上线代码，**唯一阻塞点是本文件所述文件路由尚未生效**
> 关联文档：《共线性JBrowse与表格_后端API清单.md》第 2、8 节；《共线性JBrowse与表格_功能交接与实现说明.md》第 7 节

---

## 1. 一句话结论

请后端把 jcvi 共线性结果目录按以下契约暴露为静态/文件下载路由：

```
GET /synteny/<source_id>_to_<target_id>/work/<filename>
```

返回**文件原文**（`text/plain` 或 `application/octet-stream`），不得回退到前端 `index.html`。

当前该路由在线上未生效：所有请求都返回 1674 字节的 SPA HTML，导致共线性 ribbon 图与 JBrowse SyntenyTrack 均无数据。

---

## 2. 现状实测（2026-11-16）

### 2.1 请求与响应

| 请求 | 实测结果 |
|---|---|
| `GET https://iCotton.henau.edu.cn/synteny/G.hirsutumAD1_TM-1_HAU_v1.1_to_G.hirsutumAD1_TM-1_ZJU_v1.1T2T/work/G_hirsutumAD1_TM-1_HAU_v1_1.G_hirsutumAD1_TM-1_ZJU_v1_1T2T.anchors.simple` | `200`，`text/html`，**1674 B**（SPA `index.html`） |
| 同上 pair 的 `.bed`、`synteny.json` | 同样返回 `index.html` |
| `/data/synteny/...`、`/assets/synteny/...`、`/static/synteny/...`、无 `/work/` 变体 | 均为 HTML 回退或 404 |
| 文档示例 pair（`..._to_G.hirsutumAD1_N206_CRI_v1`）的 `.anchors.simple` | 同样返回 `index.html` |
| **对照**：`GET https://iCotton.henau.edu.cn/jbrowse/large/G.hirsutumAD1_TM-1_HAU_v1.1/G.hirsutumAD1_TM-1_HAU_v1.1.genome.fa.gz.fai` | `200`，`text/plain`，**78630 B**，内容正确 |

### 2.2 结论

- 静态文件服务本身正常（`/jbrowse/large/*` 可正常返回大文件）；
- 缺的是 **`/synteny/*` 文件路由的注册/部署**，或该路由被 SPA catch-all 抢先匹配；
- 已部署的 JBrowse `config.json` 里**已经引用**该路径（证据见 2.3），说明这是契约已约定但未落地的缺项。

### 2.3 旁证：JBrowse config 已引用该 uri

`GET /assets/jbrowse/data/G.hirsutumAD1_TM-1_HAU_v1.1/config.json`（`200`，`application/json`）中：

```json
{
  "type": "SyntenyTrack",
  "adapter": {
    "type": "MCScanSimpleAnchorsAdapter",
    "uri": "/synteny/G.hirsutumAD1_TM-1_HAU_v1.1_to_G.hirsutumAD1_TM-1_ZJU_v1.1T2T/work/G_hirsutumAD1_TM-1_HAU_v1_1.G_hirsutumAD1_TM-1_ZJU_v1_1T2T.anchors.simple"
  }
}
```

---

## 3. 路由契约（请按此实现）

### 3.1 路径规则

```
GET /synteny/{source_id}_to_{target_id}/work/{filename}
```

- `{source_id}`、`{target_id}`：**原始基因组 id，点号保留**（如 `G.hirsutumAD1_TM-1_HAU_v1.1`）；
- pair 目录名：`{source_id}_to_{target_id}`（顺序 = 源在前、目标在后）；
- `{filename}`：jcvi 输出目录里的**原始文件名**，但**文件名内部的源/目标 id 中的点替换为下划线**，扩展名保留。

示例（可直接用于联调）：

```
/synteny/G.hirsutumAD1_TM-1_HAU_v1.1_to_G.hirsutumAD1_TM-1_ZJU_v1.1T2T/work/G_hirsutumAD1_TM-1_HAU_v1_1.G_hirsutumAD1_TM-1_ZJU_v1_1T2T.anchors.simple
```

> 注意：目录名用**原始 id（带点）**，文件名用**下划线替换后的 id**。两者规则不同，文档与前端均按此实现，请勿统一成一种。

### 3.2 必须提供的文件（每个 pair）

| 文件 | 是否必需 | 用途 |
|---|---|---|
| `{s}.{t}.anchors.simple` | **必需** | 共线性块（每行一块：两侧首尾基因、得分、方向）；JBrowse SyntenyTrack 与前端 ribbon 图共用 |
| `{s}.bed` | **必需** | 源基因组全基因坐标（ribbon 图取块两端真实 bp） |
| `{t}.bed` | **必需** | 目标基因组全基因坐标 |
| `synteny.json` | 可选 | 预计算块/sankey，当前前端表格已改用 API，不强制 |
| `*.anchors` / `*.gff` | 可选 | 其他 JBrowse 适配器备用 |

> 说明：JBrowse 画共线性只需要 `anchors.simple`；前端 ribbon 图还需要双方 `.bed`。缺 `.bed` 时 JBrowse 仍可用，但 ribbon 图无法定位真实坐标。

### 3.3 文件格式要求

**`*.anchors.simple`**（JCVI 标准，制表符分隔，6 列，每行一个共线块）：

```
s1<TAB>s2<TAB>t1<TAB>t2<TAB>score<TAB>ori
```

- `s1/s2`：源侧首/尾基因 id；`t1/t2`：目标侧首/尾基因 id；
- `score`：数值；`ori`：`+` 或 `-`（方向相反用 `-`）；
- 基因 id 必须与两侧 `.bed` 第四列**完全一致**（含大小写、下划线）。

**`*.bed`**（制表符分隔，至少 4 列）：

```
chr<TAB>start<TAB>end<TAB>geneId<TAB>...（score/strand 可有可无）
```

- 坐标 0-based 或 1-based 均可（前端只做区间跨度，不做碱基级换算），但**同一文件内保持统一**；
- `geneId` 为基因级 id，与 `anchors.simple` 对应；
- 编码 UTF-8、无 BOM、`\n` 换行。

### 3.4 HTTP 响应要求

| 项 | 要求 |
|---|---|
| 成功状态 | `200` |
| `Content-Type` | `text/plain; charset=utf-8` 或 `application/octet-stream`。**禁止 `text/html`** |
| 不存在 | 返回 `404`（JSON 错误体也可以），**不要回退到 `index.html`** |
| 方法 | 支持 `GET`；建议同时支持 `HEAD` |
| Range | 建议支持 `Range: bytes=...`（JBrowse 读取静态大文件时可能使用），返回 `206`；不支持也不阻塞 ribbon |
| 缓存 | 建议 `Cache-Control: public, max-age=3600` 或交给 Nginx `expires` |
| 压缩 | 若 Nginx 开启 `gzip`，请确保 `.bed` / `.anchors.simple` 仍可按文本正常解压；不建议对这两个后缀做 `gzip_static` 误配 |
| 鉴权 | 与 `/jbrowse/large/*` 保持一致（当前站点静态资源可匿名读取）；若必须鉴权，请提前告知，前端需改走带 token 的下载通道 |

### 3.5 部署实现建议（任选其一）

1. **Django 路由**：在 `urls.py` 中把 `^synteny/` 显式指向静态文件服务（`django.views.static.serve` 或 WhiteNoise），并**确保该规则位于 SPA catch-all 之前**；
2. **Nginx location**：`location /synteny/ { alias /path/to/results/synteny/; }`，并确认不会被 `try_files ... /index.html` 兜底；
3. 若实际数据根目录不是 `results/synteny/`，请以实际路径配置 alias，但**对外 URL 必须保持第 3.1 节的契约**，否则 JBrowse config 与前端均需同步改动。

---

## 4. 前端如何使用（供理解，不需后端实现）

- 请求 `anchors.simple` + 双方 `.bed` 三个文件（浏览器 `fetch`，同源经 vite/Nginx 代理到后端）；
- 解析后按块在两侧染色体上的真实起止 bp 绘制 ribbon 色带，染色体条长取自 `/jbrowse/large/<genome>/*.fai`；
- 已内置 HTML 回退检测：若响应是 `text/html`，前端提示“共线性坐标文件暂不可用”，不会把 HTML 当数据解析；
- **路由就绪后前端无需任何改动**，刷新页面即生效。

---

## 5. 验收标准（请后端自测后回执）

### 5.1 命令行验收

```bash
BASE=https://iCotton.henau.edu.cn
PAIR=G.hirsutumAD1_TM-1_HAU_v1.1_to_G.hirsutumAD1_TM-1_ZJU_v1.1T2T
S=G_hirsutumAD1_TM-1_HAU_v1_1
T=G_hirsutumAD1_TM-1_ZJU_v1_1T2T

# 1) anchors.simple：必须是纯文本，首行是 6 列 tab 分隔
curl -sI "$BASE/synteny/$PAIR/work/$S.$T.anchors.simple" | grep -i content-type
curl -s  "$BASE/synteny/$PAIR/work/$S.$T.anchors.simple" | head -3

# 2) 两个 bed：首行应为 chr start end geneId ...
curl -s "$BASE/synteny/$PAIR/work/$S.bed" | head -3
curl -s "$BASE/synteny/$PAIR/work/$T.bed" | head -3

# 3) 不存在的文件必须是 404，不能是 HTML 200
curl -s -o /dev/null -w '%{http_code}\n' "$BASE/synteny/$PAIR/work/not-exist.txt"
```

**通过标准**：

- `Content-Type` 为 `text/plain` 或 `application/octet-stream`；
- `anchors.simple` 首行可被 6 列 tab 切分，且基因 id 能在对应 `.bed` 第 4 列找到；
- 不存在的文件返回 `404`，响应体不是 `index.html`（可 grep `<!DOCTYPE` 验证不存在）。

### 5.2 页面验收

1. 打开 `https://iCotton.henau.edu.cn/genome/synteny`，等待默认 pair 加载；
2. 染色体级卡片应出现 **上下两条染色体带 + 中间彩色共线色带**（不再是“No synteny blocks retrieved”）；
3. 浏览器 Network 面板中 3 个 `/synteny/...` 请求均 `200` 且 `Content-Type` 非 HTML；
4. 点击任一条色带，应跳回本页基因级模式并展示该块微共线性。

### 5.3 回执内容

请后端回复：

- 实际数据根目录路径；
- 采用的实现方式（Django 路由 / Nginx alias / 其他）；
- 5.1 三条命令的输出（`Content-Type` + 首行 + 404 状态码）；
- 5.2 页面截图或“色带数量 > 0”的确认。

---

## 6. 边界与常见坑

- **不要让 SPA 兜底吞掉 404**：Django 的 `re_path(r'^.*$', index)` 或 Nginx `try_files $uri /index.html` 必须放在 `/synteny/` 规则之后，且静态目录命中时不要落到兜底；
- **目录名与文件名规则不同**（见 3.1），不要统一做点号替换；
- **`anchors.simple` 与 `.bed` 的基因 id 必须同源**：若两侧 bed 是旧版本注释、anchors 是新跑结果，会出现大量块因找不到坐标被丢弃（前端不会报错，只会少画）；
- **大文件**：`.bed` 可能数 MB，请确认反代 `client_max_body_size`/超时/缓冲区不会截断；建议直接 `sendfile`；
- **大小写敏感**：Linux 文件系统区分大小写，文件名必须与磁盘一致。

---

## 7. 前端已完成的对应改动（供对照）

- `frontend/src/components/genome/syntenyRibbon.ts`：解析 `anchors.simple` + `.bed`，构建真实坐标布局；含 HTML 回退检测（`SYNTENY_FILE_UNAVAILABLE`）；
- `frontend/src/components/genome/SyntenyRibbonChart.vue`：SVG ribbon 渲染与点击交互；
- `frontend/src/views/genome/GenomeSyntenyView.vue`：三种检索模式接入、区域/基因高亮、`?mode=gene&gene_id=...` 深链；
- 构建验证：`npm run build-only` 通过。
