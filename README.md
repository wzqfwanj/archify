# Archify 架构图

把源码压缩包变成一张可交互的模块依赖架构图。

线上地址：**https://wkeeli.cn/archify/**（需要登录，账号密码由部署方设置）

![架构图预览](docs/preview.png)

## 它是怎么工作的

1. 在浏览器里选一个源码压缩包（zip / tar.gz，≤ 50 MB）；
2. 后端用 Python 标准库解包，按语言抽取 `import` / `require` / `from` 关系，
   解析相对路径，聚合到「模块」，顺带找出循环依赖；
3. 前端把模块画成分组泳道图：线越粗依赖越密，虚线框是循环依赖，点模块看详情（文件、代码量、谁依赖谁）；
4. 滚轮缩放、拖动平移、点「适应」回到全局视图。

**整个过程不联网、不调用大模型**，同一份源码每次得到同一张图。

## 目录

```text
backend/
  analyzer.py           解包 + 静态解析 + 聚合（纯标准库）
  archify_server.py     HTTP 服务：静态托管 + /api/analyze + Basic 认证
  tests/                单元测试（python -m unittest）
frontend/
  src/App.vue           页面骨架：上传 → 统计 → 图 → 详情
  src/components/       UploadCard / GraphView / NodeDetail
  src/style.css         灰色单主题的设计变量与基础排版
  dist/                 构建产物（随仓库提交，服务器直接托管）
deploy/
  archify.service       systemd 单元
  nginx-archify.conf    nginx 反向代理片段（挂在域名子路径下）
  deploy.sh             服务器侧更新脚本
```

## 本地开发

```bash
# 后端（默认 127.0.0.1:8770）
python backend/archify_server.py --port 8770 --no-auth --dist frontend/dist

# 前端（默认 127.0.0.1:5173，/api 会代理到 8770）
cd frontend && npm install && npm run dev
```

跑测试：

```bash
python -m unittest discover -s backend/tests -t backend -v
```

构建前端（产物在 `frontend/dist`，需要提交进仓库才能让服务器直接托管）：

```bash
cd frontend && npm run build
```

## 接口

`POST /api/analyze`

- 请求：`multipart/form-data`，字段名随意，携带 `zip` / `tar.gz`；
  也接受 `Content-Type: application/zip` 的裸请求体。
- 响应：`{ "ok": true, "graph": { meta, groups, nodes, edges, findings } }`
- 失败：`{ "ok": false, "error": "可以直接展示给用户的中文原因" }`

`GET /api/health` → `{ "ok": true }`（不校验登录，给部署探活用）

`GET /` → 前端页面（`frontend/dist`）

## 部署

线上这一份的运行方式（都在 `deploy/` 里留了副本）：

```text
浏览器 → Caddy（跳板机，wkeeli.cn）
        └─ wkeeli-sso 登录校验（/login，未登录 303 到登录页）
        └─ /archify/* → https://180.76.180.249（dev 机 nginx）
                        └─ /archify/ → 172.17.0.1:8770（本应用，systemd）→ frontend/dist
```

服务器上（dev 机）：

```bash
git clone <repo> /opt/archify      # 或者直接 scp 上去
cp deploy/archify.service /etc/systemd/system/ && systemctl enable --now archify

# 可选：Basic 认证兜底（不填则只依赖站点 SSO）
printf 'ARCHIFY_USER=你的用户名\nARCHIFY_PASSWORD=你的密码\n' > /opt/archify/.env
chmod 600 /opt/archify/.env
systemctl restart archify
```

nginx（dev 机已有的 443 站点里加，见 `deploy/nginx-archify.conf`）：

```nginx
location = /archify { return 302 /archify/; }
location /archify/ {
    proxy_pass http://172.17.0.1:8770;
    proxy_set_header Host $host;
    proxy_read_timeout 300s;
    client_max_body_size 60m;
}
```

Caddy（跳板机 `/etc/caddy/Caddyfile`，已加进 `wkeeli.cn` 站点块）：

```caddyfile
redir /archify /archify/ 308
handle /archify/* {
    reverse_proxy https://180.76.180.249 {
        transport http { tls_insecure_skip_verify }
    }
}
```

登录有两层，但浏览器只会弹一次：

- 站点 SSO 放行的请求会带 `X-Auth-User`，应用看到它就跳过 Basic；
- 直接访问 8770（不经过 SSO）时，仍然要求 `.env` 里的 Basic 账号密码。

之后更新：

```bash
bash deploy/deploy.sh      # 打包 → scp → 重启 → 健康检查（不依赖服务器访问 GitHub）
```

## 已知限制

- 只做静态解析：动态拼接的 import、TS 路径别名、包管理器重导出（`export * from` 的部分情况）会解析不到，计入 `unresolved`。
- 图只画核心模块（最多 24 个模块、每组最多 10 个、最多 5 组），其余并进「其余」节点，点开可以看到被合并的模块名。
- 同一个文件里的循环依赖不会报出来（只在模块之间检测）。
- 不解析 `.vue` 的 `<template>` 与 CJS 语法细节之外的东西。

## 约束

- 前端：Vue 3 + Vite，灰色单主题（`--bg / --fg / --muted / --line / --hover`），无 UI 组件库、无外链资源。
- 后端：Python 3 标准库，零第三方依赖。
- 只实现最小功能：上传 → 图；不做账号体系、不做数据库、不做历史记录。
