#!/usr/bin/env bash
# 服务器侧更新：拉代码 → 重启服务 → 健康检查
set -euo pipefail

cd /opt/archify
git pull --ff-only

systemctl restart archify
sleep 1

curl -fsS http://127.0.0.1:8770/archify/api/health && echo
echo "已更新：https://wkeeli.cn/archify/"
