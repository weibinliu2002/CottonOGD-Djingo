# nginx 部署说明（API v1 + 文件分流）

> 本文档只描述**需要人工合并**的配置，不包含自动修改服务器脚本。
> 仓库产物：`scripts/nginx_api_v1.snippet`。

## 1. 为什么需要改 nginx

后端批 8 已删除旧路径双挂载，业务接口只剩
`/CottonOGD_api/api/v1/`；同时大文件改为「nginx 直出 / X-Accel」。
若 nginx 未同步：

| 现象 | 原因 |
|---|---|
| 文件下载 200 但内容为空 / 404 | 缺少 `/internal-files/` 或 `/internal-genome/` internal location |
| 基因组下载仍走 Django、速度慢 | 未配置 X-Accel internal alias 或 `USE_X_ACCEL=False` |
| SyntenyTrack 报 404 | 缺少 `/synteny/` alias，请求被 SPA fallback 成 `index.html` |
| TF 树 404 | 缺少 `/CottonOGD_api/tf_tree/` alias |
| JBrowse BAM/CRAM 卡顿 | `/jbrowse/large/` 仍反代 Django |
| 上传 413 | `client_max_body_size` 太小 |
| AI / BLAST 504 | `proxy_read_timeout` 太短 |
| BLAST 点“运行”后跳到**站点首页**（而不是结果页） | `/blast/` 缺 `proxy_redirect` 补 `/blast` 前缀，上游 Location 是 `https://<host>/<jid>` |
| 旧接口返回 HTML | 旧路径已删除，命中 SPA fallback；这是预期行为 |

## 2. 占位符

| 占位符 | 含义 | 示例 |
|---|---|---|
| `__BACKEND_DIR__` | backend 绝对路径 | `/data/web/CottonOGD/OGD/backend` |
| `__FILE_STORAGE_ROOT__` | 运行时实际文件存储根（`.env` 值不可写时会回退，见下） | `/data/files` |
| `__DJANGO_UPSTREAM__` | Daphne/gunicorn 地址 | `http://127.0.0.1:8000` |

解析当前值：

```bash
cd /data/web/CottonOGD/OGD/backend
grep -E '^(FILE_STORAGE_ROOT|USE_X_ACCEL)=' .env
source venv/bin/activate && python -c \
  'from CottonOGD.common.storage import resolve_storage_root; print(resolve_storage_root())'
grep -n 'proxy_pass' /etc/nginx/sites-available/iCotton
```

> `alias` 必须指向**运行时实际**目录，而不是只看 `.env`。本机 `.env` 写
> `/data/files`（不存在且 `web` 无权创建），进程实际回退到
> `/data/web/CottonOGD/OGD/temp/files`；`/internal-files/` 已按实际目录配置。
> 若后续由 root 创建 `/data/files` 并重启 Daphne，需同步改回 alias。

## 2.1 `/synteny/` 指向公共软链树

`/synteny/` 必须 alias 到 `__BACKEND_DIR__/static/synteny/`，该目录由

```bash
cd /data/web/CottonOGD/OGD/backend
source venv/bin/activate
python scripts/build_synteny_public.py
```

从 `backend/data/synteny/`（通常是 `WorkFile/results/synteny/` 的软链）生成：
只包含白名单扩展名（`.anchors*`、`.bed*`、
`.gff*`、`.json`）的软链，并额外提供 `work/synteny.json`。**不要**直接 alias
`backend/data/synteny/`，否则 `*.last`（~120 MB）、`*.pdf` 等中间文件会被公开。
workflow 产出新 pair 后需要重跑该脚本。

## 2.2 SequenceServer 子路径 `/blast/`

SequenceServer（3.1.3，跑在 `127.0.0.1:4567`）以子路径 `/blast/` 挂在站点下，
前端 `frontend/src/views/sequence/sequence-server.vue` 用 iframe 加载 `/blast/`。

上游 Sinatra 的 `redirect to("/#{job.id}")` 会按请求 `Host` 拼出**绝对** Location：

```
Location: https://<站点域名>/<job_id>     # 注意：没有 /blast 前缀
```

若 nginx 不改写，浏览器会跳到站点根路径 `/<job_id>` → 命中 SPA fallback →
iframe 里显示的是**前端首页**，而不是 BLAST 结果页（症状：点“运行”后一直转，
或直接跳到主页）。因此 `/blast/` location 必须带：

```nginx
proxy_redirect ~^(?:https?://[^/]+)?(/.*)$ /blast$1;
```

完整片段见 `scripts/nginx_sequenceserver.snippet`（替换站点配置里原有的
`location ^~ /blast/` 块，**不要**再保留按上游 host 写的 `proxy_redirect`，
否则会二次加前缀）。dev 端（vite dev server）的对应逻辑在
`frontend/vite.config.js` 的 `/blast` 代理里，同样把上游 Location 改写成
根相对路径 `/blast/...`，不要写死 `localhost:5713`——用局域网 IP 访问 dev
server 时会跳到浏览器所在机器的 localhost，导致提交后卡住不跳转。

## 3. 合并步骤（人工）

1. 备份站点配置（回滚用）：
   ```bash
   sudo cp /etc/nginx/sites-available/iCotton /etc/nginx/sites-available/iCotton.bak.$(date +%F-%H%M)
   ```
2. 打开站点配置，确认 `server { ... }` 块；把 `scripts/nginx_api_v1.snippet`
   的内容粘贴进去（位置任意，nginx 按前缀长度选择 location）。
3. 替换四个占位符；**保留**站点已有的 `/CottonOGD_api/`、`/download_genome/`
   location，或直接用 snippet 中的版本替换（不要重复定义同一前缀）。
4. 确认 `location ^~ /static/jbrowse/` 已存在且 alias 到
   `__BACKEND_DIR__/static/jbrowse/`；若没有，启用 snippet 中被注释的
   `/static/jbrowse/data/` 段。
5. 校验并平滑重载：
   ```bash
   sudo nginx -t
   sudo systemctl reload nginx
   ```
   失败时恢复备份并 `nginx -t` 定位行号。

## 4. 后端配合项

```bash
cd /data/web/CottonOGD/OGD/backend
grep -E '^(FILE_STORAGE_ROOT|USE_X_ACCEL|DEBUG)=' .env
```

- `FILE_STORAGE_ROOT` 必须与 `/internal-files/` 的 alias 完全一致（含结尾无斜杠
  的目录语义；snippet 已写 `alias .../;`）。
- `USE_X_ACCEL`：不设置时 `DEBUG=False` 自动开启；若显式设置，
  生产应为 `USE_X_ACCEL=1`。
- nginx worker 用户需要读权限：
  ```bash
  namei -l __FILE_STORAGE_ROOT__
  sudo -u www-data test -r __FILE_STORAGE_ROOT__/ && echo readable
  ```
- 修改 `.env` 后重启 Daphne/gunicorn（`FILE_STORAGE_ROOT` 在进程启动时读取）。

## 5. 验收

### 5.1 X-Accel 生效

```bash
# 公开文件（替换真实 UUID）
curl -sI https://<host>/CottonOGD_api/api/v1/files/public/<uuid>/download/ | grep -i x-accel
# 期望：X-Accel-Redirect: /internal-files/public/<stored_name>

# 基因组下载
curl -sI https://<host>/download_genome/<genome_id>/genome | grep -i x-accel
# 期望：X-Accel-Redirect: /internal-genome/<genome_id>/<genome_id>.genome.fa.gz
```

### 5.2 internal 不可外泄

```bash
curl -sI https://<host>/internal-files/public/x   # 期望 404
curl -sI https://<host>/internal-genome/x/y        # 期望 404
```

### 5.3 静态直出

```bash
# 共线性文件（替换真实 pair 和文件名）
curl -sI https://<host>/synteny/<source>_to_<target>/work/synteny.json
# 期望 200 + Content-Length，且不是 text/html

curl -sI https://<host>/CottonOGD_api/tf_tree/tree/genome/<genome>/TF/<name>.treefile
# 期望 200 + text/plain

curl -sI -H 'Range: bytes=0-1023' https://<host>/jbrowse/large/<genome>/<file>.bam
# 期望 206 + Content-Range
```

### 5.4 API 与超时

```bash
curl -s https://<host>/CottonOGD_api/api/v1/health/
# {"code":0,"message":"ok","data":{"status":"ok"}}

curl -s https://<host>/CottonOGD_api/api/v1/meta/species/ | head -c 200
```

上传大小与超时按业务压测确认；`client_max_body_size` 与后端上传限制需一致。

### 5.5 SequenceServer 跳转前缀

```bash
# 取 CSRF 与会话 cookie，提交一个任务，检查 Location 是否带 /blast 前缀
curl -sk -c /tmp/ss.jar https://<host>/blast/ -o /tmp/ss.html
CSRF=$(grep -o 'name="_csrf" content="[^"]*"' /tmp/ss.html | sed 's/.*content="//;s/"//')
curl -sk -i -b /tmp/ss.jar -X POST https://<host>/blast/ \
  --data-urlencode "_csrf=$CSRF" --data-urlencode "method=blastp" \
  --data-urlencode "sequence=MSTESTPEPTIDEKLM" \
  --data-urlencode "databases[]=<database_id>" | grep -i '^location'
# 期望：location: https://<host>/blast/<job_id>
```

## 6. 回滚

```bash
sudo cp /etc/nginx/sites-available/iCotton.bak.<timestamp> /etc/nginx/sites-available/iCotton
sudo nginx -t && sudo systemctl reload nginx
```

后端回滚通过 git 回退到切换前版本并重启进程；本次重构**无数据库结构变更**，
不需要回滚迁移。前端 dist 建议使用版本化软链，便于与后端同窗口回滚。

## 7. 已知注意点

- `location ~ /\.(?!well-known).* { deny all; }` 是正则 location，会匹配
  `/internal-genome/G1/G1.genome.fa.gz` 这类带点文件名并覆盖普通前缀 location。
  本片段所有文件类 location 都使用 `^~` 前缀以跳过正则检查；若自行改写，
  **不要去掉 `^~`**，否则下载会被 403。
- `/synteny/` 若同时被 SPA 的 `try_files` 覆盖，以本片段的前缀 location 为准。
- `X-Accel-Redirect` 的 URI 由后端生成，修改存储根时两边必须同步，否则会
  “响应 200 但空文件/404”。
- `alias` 路径结尾斜杠不可省略；否则会拼错一级目录。
- 本片段假设 HTTPS server 块；80 跳转块无需修改。