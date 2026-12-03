#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${PORT:-7681}"
HOST_ADDR="${HOST_ADDR:-0.0.0.0}"
USERNAME="${RP_USER:-admin}"
PASSWORD="${RP_PASS:-}"
WORKSPACE="${1:-$SCRIPT_DIR/example-workspace}"

mkdir -p "$WORKSPACE"

if [[ -z "$PASSWORD" ]]; then
  read -r -p "请设置访问密码（回车自动生成 6 位随机密码，输入 none 表示仅本机无密码）: " INPUT_PWD
  if [[ "$INPUT_PWD" == "none" ]]; then
    PASSWORD=""
    HOST_ADDR="127.0.0.1"
  elif [[ -z "$INPUT_PWD" ]]; then
    PASSWORD="$(python3 -c 'import random; print("".join(str(random.randint(0,9)) for _ in range(6)))')"
  else
    PASSWORD="$INPUT_PWD"
  fi
fi

echo ""
echo "=============================================="
echo "  Antigravity RP Studio 已准备就绪"
echo "=============================================="
echo "  本机访问 : http://127.0.0.1:${PORT}"
if [[ -n "$PASSWORD" ]]; then
  echo "  登录账号 : ${USERNAME} / ${PASSWORD}"
else
  echo "  访问鉴权 : 已关闭（仅 127.0.0.1）"
fi
echo "  工作区   : ${WORKSPACE}"
echo "=============================================="
echo ""

CRED=""
if [[ -n "$PASSWORD" ]]; then
  CRED="${USERNAME}:${PASSWORD}"
fi

exec python3 "$SCRIPT_DIR/server.py" --host "$HOST_ADDR" --port "$PORT" --credential "$CRED" --workspace "$WORKSPACE"
