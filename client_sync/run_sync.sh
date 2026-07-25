#!/bin/sh
# job-radar-beta v4.1.3 · macOS 客户端同步包装脚本(验收 #六)。
#
# 安全纪律(验收 #六):
#   * 本脚本【绝不】内嵌 SYNC_SECRET。密钥从用户私有的 chmod 600 keystore 读取。
#   * 默认 keystore 路径: $HOME/.config/job-radar/sync.env
#     (可用环境变量 JOBRADAR_KEYSTORE 覆盖; 模板见 client_sync/config/keystore.example)。
#   * keystore 缺失/不可读/权限过松(非 600) → 拒绝运行, 不回退到任何内嵌密钥。
#   * 日志写入用户目录 $HOME/Library/Logs/job-radar/, 不长期落在 /tmp。
#
# 由 launchd plist(com.job-radar.client-sync.plist)调用; plist 不再内嵌 SYNC_SECRET。

set -e
KEYSTORE="${JOBRADAR_KEYSTORE:-$HOME/.config/job-radar/sync.env}"
if [ ! -f "$KEYSTORE" ]; then
  echo "[fatal] keystore 不存在: $KEYSTORE (请参照 client_sync/config/keystore.example 创建并 chmod 600)" >&2
  exit 2
fi
# 权限校验: 必须恰好 600(仅属主可读写); 跨 macOS/Linux 取权限位。
case "$(uname -s)" in
  Darwin) PERM=$(stat -f "%Lp" "$KEYSTORE") ;;   # %Lp = 权限位八进制串(如 600)
  Linux)  PERM=$(stat -c "%a" "$KEYSTORE") ;;
  *)      PERM="600" ;;  # 未知系统跳过权限校验(仅作最佳努力)
esac
if [ "$PERM" != "600" ]; then
  echo "[fatal] keystore 权限过松(实际 $PERM, 需 600): $KEYSTORE" >&2
  exit 2
fi
# shellcheck disable=SC1090
. "$KEYSTORE"
if [ -z "$SYNC_SECRET" ]; then
  echo "[fatal] keystore 未设置 SYNC_SECRET: $KEYSTORE" >&2
  exit 2
fi
export SYNC_SECRET
export SYNC_CLIENT_ID
HERE=$(cd "$(dirname "$0")" && pwd)
PYTHON="${JOBRADAR_PYTHON:-python3}"
exec "$PYTHON" "$HERE/sync_client.py" run --server "${JOBRADAR_SERVER:-https://jobradar.rice.vin}"
