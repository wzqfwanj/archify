#!/usr/bin/env bash
# 本地（或 CI）执行：打包当前仓库 → 传到服务器 → 重启服务 → 健康检查。
# 服务器上不需要能访问 GitHub，部署走这里是 scp 而不是 git pull。
#
#   bash deploy/deploy.sh            # 默认目标 ssh 别名 dev
#   REMOTE=dev bash deploy/deploy.sh
set -euo pipefail

REMOTE="${REMOTE:-dev}"
TARGET="${TARGET:-/opt/archify}"
TMP="$(mktemp -t archify-deploy.XXXXXX).tgz"

echo "→ 打包"
tar czf "$TMP" \
  --exclude='.git' --exclude='node_modules' --exclude='.tmp' \
  --exclude='.env' --exclude='__pycache__' .

echo "→ 上传到 $REMOTE"
scp "$TMP" "$REMOTE:/tmp/archify-deploy.tgz"
rm -f "$TMP"

echo "→ 解包并重启"
ssh "$REMOTE" bash -s <<EOF
set -euo pipefail
rm -rf $TARGET.new
mkdir -p $TARGET.new
tar xzf /tmp/archify-deploy.tgz -C $TARGET.new
rm -f /tmp/archify-deploy.tgz
mkdir -p $TARGET
cp -a $TARGET.new/. $TARGET/
rm -rf $TARGET.new
systemctl restart archify
sleep 1
curl -fsS http://127.0.0.1:8770/archify/api/health
echo
EOF

echo "→ 完成：https://wkeeli.cn/archify/"
