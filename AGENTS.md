# AGENTS.md · 源码架构图

本仓库是「上传源码压缩包 → 输出模块依赖架构图」的小工具。给智能体的规范与验收标准都在这里。

## 技术栈

- 前端：Vue 3（`<script setup>`）+ Vite，灰色单主题，无 UI 组件库、无 CDN、无网络字体
- 后端：Python 3 标准库（`http.server` / `zipfile` / `ast`），无第三方依赖
- 部署：systemd + nginx 子路径反代 + HTTP Basic 认证

## 文件与改动边界

| 文件 | 动它吗 |
| --- | --- |
| `backend/analyzer.py` | ✅ 解析规则、聚合策略改这里 |
| `backend/archify_server.py` | ⚠️ 只在接口或认证需要变时改 |
| `backend/tests/` | ✅ 改解析逻辑必须补测试 |
| `frontend/src/App.vue` | ✅ 页面骨架、状态编排 |
| `frontend/src/components/GraphView.vue` | ⚠️ 布局/交互细节多，改完要跑截图验收 |
| `frontend/src/style.css` | ⚠️ 颜色只能引用五个变量 |
| `frontend/dist/` | ❌ 构建产物，用 `npm run build` 生成后提交 |
| `deploy/` | ⚠️ 改 nginx/systemd 要同步改 README |

## 常用命令

```bash
python backend/archify_server.py --port 8770 --no-auth --dist frontend/dist   # 本地后端
cd frontend && npm install && npm run dev                                     # 本地前端
cd frontend && npm run build                                                  # 产物进 dist/
python -m unittest discover -s backend/tests -t backend -v                     # 后端测试
```

## 硬性约束

1. **只有一套灰色主题**：颜色只引用 `--bg / --fg / --muted / --line / --hover`，不出现彩色（包括状态色）。
2. **不联网分析**：后端不请求任何外部服务，不调用大模型，结果必须可复现。
3. **只在内存里解包**：不把压缩包写盘；必须挡住 `../` 越界路径（`_safe_name`）与超大文件。
4. **模块数量有上限**：`MAX_NODES / MAX_GROUPS / MAX_PER_GROUP` 控制可读性，聚合出来的「其余」节点不参与循环依赖结论。
5. **接口契约**：`POST /api/analyze` 返回 `{ ok, graph }`，错误返回 `{ ok:false, error:<中文> }`；不要改字段名而不改前端。
6. **认证在服务端**：Basic 认证由 `archify_server.py` 校验，凭据放服务器 `.env`，**不能进仓库**；站点 SSO 放行的请求（来自可信网段且带 `X-Auth-User`）跳过 Basic，避免二次登录。
7. **`<title>` 与 `<h1>` 都是「Archify 架构图」**，副标题一句话说明用途。

## 验收清单（交付前逐条自测）

- [ ] `python -m unittest discover -s backend/tests -t backend` 全绿
- [ ] `cd frontend && npm run build` 通过，无报错
- [ ] 上传 archify 自己的源码包，能出图：模块数 ≤ 29、图可缩放/拖动、点模块出详情
- [ ] 375px 宽下无横向滚动
- [ ] 页面上没有彩色元素、没有外部网络请求（除本站接口）
- [ ] 鉴权开启时未登录返回 401，`/api/health` 仍可访问
- [ ] 上线后 `https://wkeeli.cn/archify/` 可打开并完成一次真实分析

## 变更记录

- 2026-11-30：首版。Python 静态解析 + Vue 泳道图 + systemd/nginx 部署。
