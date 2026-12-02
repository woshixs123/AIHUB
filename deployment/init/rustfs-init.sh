#!/usr/bin/env bash
# 初始化 RustFS 桶：aihub-media / aihub-datasets / aihub-models
# 依赖：docker（aws-cli 容器）、RustFS 已启动
#
# 当前部署：RustFS 原生运行在 WSL Ubuntu（/home/woshixs/rustfs，systemd 用户服务，端口 9000）。
# 注意：aws-cli 在容器内运行，localhost 指向容器自身；默认自动探测 WSL 宿主 IP 作为端点，
#       也可用 RUSTFS_ENDPOINT 覆盖（如容器/Windows 环境下用 host.docker.internal:9000）。
set -euo pipefail

ENDPOINT="${RUSTFS_ENDPOINT:-}"
ACCESS_KEY="${RUSTFS_ACCESS_KEY:-admin}"
SECRET_KEY="${RUSTFS_SECRET_KEY:-575718}"
REGION="us-east-1"

BUCKETS=("aihub-media" "aihub-datasets" "aihub-models")

AWS_CLI_IMAGE="${AWS_CLI_IMAGE:-amazon/aws-cli:latest}"

if [[ -z "$ENDPOINT" ]]; then
  # 自动探测：RustFS 与脚本同机（WSL 宿主）时的可达端点
  HOST_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
  ENDPOINT="http://${HOST_IP:-localhost}:9000"
fi

aws_s3() {
  docker run --rm \
    --add-host=host.docker.internal:host-gateway \
    -e AWS_ACCESS_KEY_ID="$ACCESS_KEY" \
    -e AWS_SECRET_ACCESS_KEY="$SECRET_KEY" \
    -e AWS_EC2_METADATA_DISABLED=true \
    "$AWS_CLI_IMAGE" \
    --endpoint-url "$ENDPOINT" --region "$REGION" s3 "$@"
}

echo "==> 等待 RustFS 就绪: $ENDPOINT (账号: $ACCESS_KEY)"
for i in $(seq 1 30); do
  if aws_s3 ls >/dev/null 2>&1; then
    echo "    RustFS 已就绪"
    break
  fi
  if [ "$i" -eq 30 ]; then
    echo "    RustFS 30 秒内未就绪，请检查：systemctl --user status rustfs；或指定端点 RUSTFS_ENDPOINT=... bash rustfs-init.sh" >&2
    exit 1
  fi
  sleep 1
done

for bucket in "${BUCKETS[@]}"; do
  if aws_s3 ls "s3://$bucket/" >/dev/null 2>&1; then
    echo "==> 桶已存在: $bucket"
  else
    echo "==> 创建桶: $bucket"
    aws_s3 mb "s3://$bucket"
  fi
done

echo "==> 桶列表:"
aws_s3 ls
