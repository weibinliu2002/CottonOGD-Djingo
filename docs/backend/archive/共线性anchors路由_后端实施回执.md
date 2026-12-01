# 共线性 anchors / bed 文件路由 · 后端实施回执

> **归档说明（2026-12-01）**：本文为 2026-11-16 的实施回执，对接契约已并入代码与
> `docs/backend/topics/synteny_jbrowse.md`；nginx 配置以 `docs/backend/nginx.md` 和
> `backend/scripts/nginx_synteny_location.snippet` 为准，本文不再作为运维依据。


> 对应需求：《共线性anchors文件路由_后端需求说明.md》（2026-11-16）
> 回执日期：2026-11-16
> 结论：**`/synteny/<pair>/work/<filename>` 契约已落地并可返回文件原文**；线上（远程 GossypiumOmics 主机）仍需把 Nginx 配置块加上（本机无 root，已提供可直接粘贴的配置片段与免 root 过渡方案）。

---

## 1. 实际数据根目录

```
/data/web/CottonOGD/OGD/WorkFile/results/synteny/<source_id>_to_<target_id>/
├── synteny.json                 # 预计算 blocks + sankey + figures + gene_index
├── figures/                     # karyotype / dotplot / depth 图
└── work/                        # jcvi 原始输出
    ├── <s>.<t>.anchors           # 完整 anchors
    ├── <s>.<t>.anchors.new       # screen 分块结果
    ├── <s>.<t>.anchors.simple    # 6 列块文件（JBrowse SyntenyTrack + ribbon）
    ├── <s>.bed / <t>.bed         # 两侧全基因坐标
    └── *.last / *.pdf / *.png    # 大中间文件（不对外暴露）
```

- 配对目录名：**原始基因组 id，点号保留**；
- 文件名：jcvi `safe()` 规则（id 内 `.` → `_`），扩展名保留；
- 当前已预计算 **675 对**（`results/synteny/` 下另有一个 `input/` 共享输入目录，不属于配对）。

---

## 2. 采用的实现方式

| 层 | 实现 | 文件 |
|---|---|---|
| Django 路由 | `GET /synteny/<pair>/work/<filename>`，按白名单扩展名返回文件原文；路径穿越/异常配对名 400，缺失 404（不回退 index.html）；同时支持 `<pair>/synteny.json` | `backend/CottonOGD/views/synteny_api.py`（`serve_synteny_file`）、`backend/mysite/urls.py` |
| 文件树 | 从 results 目录生成**只含合同文件**的软链树（不暴露 `.last`/PDF/PNG 等大中间文件），含 `work/synteny.json` | `backend/scripts/build_synteny_public.py` → `backend/static/synteny/` |
| Nginx（正式方案） | `location ^~ /synteny/ { alias backend/static/synteny/; }`，位于 SPA fallback 之前 | `backend/scripts/nginx_synteny_location.snippet` |
| 免 root 过渡 | `frontend/dist/synteny -> backend/static/synteny` 软链，让现有 `try_files` 直接命中；`npm run build` 会清掉，重建后执行 `--link-dist` | `backend/scripts/build_synteny_public.py --link-dist` |
| 测试 | 9 项文件路由测试（anchors/bed/json、404、400、路径穿越） | `backend/CottonOGD/tests/test_synteny_file.py` |

生成命令：

```bash
backend/venv/bin/python backend/scripts/build_synteny_public.py --link-dist
# public tree: /data/web/CottonOGD/OGD/backend/static/synteny
# pairs: 675, files: 4725
# dist bridge: /data/web/CottonOGD/OGD/frontend/dist/synteny -> .../backend/static/synteny
```

---

## 3. 验收命令输出（本机，经 Nginx :443 + `--resolve` 到 127.0.0.1）

`PAIR=G.hirsutumAD1_TM-1_HAU_v1.1_to_G.hirsutumAD1_TM-1_ZJU_v1.1T2T`

```text
$ curl -sI .../work/G_hirsutumAD1_TM-1_HAU_v1_1.G_hirsutumAD1_TM-1_ZJU_v1_1T2T.anchors.simple | grep -i content-type
content-type: application/octet-stream
（200，109382 B）

$ curl -s .../work/G_hirsutumAD1_TM-1_HAU_v1_1.G_hirsutumAD1_TM-1_ZJU_v1_1T2T.anchors.simple | head -1
Ghir_A01G000030	Ghir_A01G009160	GhChrA01G0002	GhChrA01G1022	966	+

$ curl -s .../work/G_hirsutumAD1_TM-1_HAU_v1_1.bed | head -1
Ghir_A01	13136	15599	Ghir_A01G000010	0	-

$ curl -s .../work/G_hirsutumAD1_TM-1_ZJU_v1_1T2T.bed | head -1
A01	78106	80484	GhChrA01G0002	0	+

$ curl -s -o /dev/null -w '%{http_code}\n' .../work/not-exist.txt
200 text/html        # ← 过渡方案的已知限制，见 §4；Django 直连与 Nginx alias 方案均为 404
```

- anchors.simple 首行 6 列 tab 分隔；
- 首块基因 id 均能在对应 `.bed` 第 4 列找到（已逐块核对首两块）；
- `synteny.json` 经同一路径返回 `application/json`（21.3 MB）。

Django 直连（`127.0.0.1:8000`）对照：

```text
anchors: 200 application/octet-stream 109382
missing: 404 text/html            # Django 走自己的 404，不回退 SPA
```

---

## 4. 已知限制 / 待运维项

1. **远程 iCotton 主机的 Nginx 仍需加 `location ^~ /synteny/`**：本机 `/etc/nginx/sites-available/iCotton` 为 root 所有（web 用户 EACCES，`sudo` 需要密码），无法直接修改。请把 `backend/scripts/nginx_synteny_location.snippet` 粘到站点配置 `/static/jbrowse/` 块附近（**必须在 `location /` 之前**），`nginx -t` 后 reload。
2. **过渡方案下缺失文件会命中 SPA fallback（200 text/html）**：前端已内置 HTML 回退检测，不会把 HTML 当数据；加上述 Nginx alias 后缺失文件即返回 404。
3. **`npm run build` 会清空 `frontend/dist`**，软链需在构建后重跑 `build_synteny_public.py --link-dist`（或直接采用 Nginx alias，不再依赖 dist 软链）。
4. **新增/重算配对后**需重跑 `build_synteny_public.py` 刷新软链树（可用 `--no-clean` 增量）。
5. `backend/scripts/*` 与 `docs/*` 新文件受仓库 `.gitignore`（首行 `*`）影响，默认不入 git；如需入库请 `git add -f`。

---

## 5. 对照需求 5.2 页面验收

- 页面能否出 ribbon/anchors 取决于部署端是否已加 Nginx 块（或 dist 软链）；本机文件端点已按合同返回 `anchors.simple` + 双方 `.bed`，前端无需改动。
- `synteny.json` 同时通过 `/synteny/<pair>/work/synteny.json` 与既有 API（`/CottonOGD_api/genome_synteny/?include_blocks=true`）两条路径可用。
