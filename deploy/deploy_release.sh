#!/usr/bin/env bash
# 问问有文化受控版本包生产发布与自动回滚脚本（取代裸 scp）
#
# 目录拓扑（/opt/wenwen-core-mcp）：
#   releases/<release_id>/   不可变源码版本目录
#   current -> releases/...  原子切换软链（systemd WorkingDirectory 指向此处）
#   shared/.env              持久环境配置（不入包）
#   shared/data/             持久 quota.db / quote_trigram*.db / wenwen_mart_a.db
#   .venv/                   独立 Python 虚拟环境
#
# 用法：
#   bash deploy/deploy_release.sh /tmp/wenwen-20261212_120000-abc1234.tar.gz /tmp/wenwen-20261212_120000-abc1234.tar.gz.sha256

set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "用法: $0 <release.tar.gz> <release.tar.gz.sha256>" >&2
  exit 2
fi

TARBALL="$1"
SHAFILE="$2"
BASE_DIR="${WENWEN_BASE_DIR:-/opt/wenwen-core-mcp}"
RELEASES_DIR="${BASE_DIR}/releases"
SHARED_DIR="${BASE_DIR}/shared"
CURRENT_LINK="${BASE_DIR}/current"
VENV_PY="${BASE_DIR}/.venv/bin/python"
SERVICE_NAME="${WENWEN_SERVICE:-wenwen}"
HEALTH_BASE="${WENWEN_HEALTH_BASE:-http://127.0.0.1:8000}"
KEEP_RELEASES="${WENWEN_KEEP_RELEASES:-5}"

[[ -f "$TARBALL" ]] || { echo "FAIL: 发布包不存在: $TARBALL" >&2; exit 1; }
[[ -f "$SHAFILE" ]] || { echo "FAIL: 校验文件不存在: $SHAFILE" >&2; exit 1; }

echo "[1/7] 校验 SHA-256..."
(cd "$(dirname "$TARBALL")" && sha256sum -c "$(basename "$SHAFILE")")

RELEASE_ID="$(basename "$TARBALL" .tar.gz)"
TARGET_DIR="${RELEASES_DIR}/${RELEASE_ID}"
mkdir -p "$RELEASES_DIR" "${SHARED_DIR}/data"

if [[ -e "$TARGET_DIR" ]]; then
  echo "FAIL: 目标版本目录已存在: $TARGET_DIR" >&2
  exit 1
fi

echo "[2/7] 部署前热备份 quota.db..."
if [[ -f "${CURRENT_LINK}/scripts/backup_quota.py" ]]; then
  "$VENV_PY" "${CURRENT_LINK}/scripts/backup_quota.py"
elif [[ -f "${BASE_DIR}/scripts/backup_quota.py" ]]; then
  "$VENV_PY" "${BASE_DIR}/scripts/backup_quota.py"
fi

echo "[3/7] 解压版本包、首次迁库防呆并挂载 shared 配置/数据..."
# 防呆：首次从裸 scp 目录迁移到 shared/data/ 时，使用 SQLite backup API 一致性迁移既有 quota.db
if [[ ! -f "${SHARED_DIR}/data/quota.db" && -f "${BASE_DIR}/data/quota.db" ]]; then
  echo "MIGRATE: 检测到旧库 ${BASE_DIR}/data/quota.db，正在一致性迁移至 ${SHARED_DIR}/data/quota.db..."
  "$VENV_PY" - "${BASE_DIR}/data/quota.db" "${SHARED_DIR}/data/quota.db" <<'PY'
import sqlite3, sys
from contextlib import closing

src_path, dst_path = sys.argv[1], sys.argv[2]
with closing(sqlite3.connect(src_path, timeout=10.0)) as s, closing(sqlite3.connect(dst_path, timeout=10.0)) as d:
    s.backup(d)
with closing(sqlite3.connect(dst_path, timeout=10.0)) as c:
    r = c.execute("PRAGMA integrity_check;").fetchone()
    assert r and r[0] == "ok", f"integrity failed: {r}"
PY
fi
if [[ ! -f "${SHARED_DIR}/data/quote_trigram_poetry.db" && ! -f "${SHARED_DIR}/data/quote_trigram.db" && -f "${BASE_DIR}/data/quote_trigram.db" ]]; then
  echo "MIGRATE: 软链旧加速索引 ${BASE_DIR}/data/quote_trigram.db -> ${SHARED_DIR}/data/quote_trigram.db"
  ln -sfn "${BASE_DIR}/data/quote_trigram.db" "${SHARED_DIR}/data/quote_trigram.db"
fi

mkdir -p "$TARGET_DIR"
tar -xzf "$TARBALL" -C "$TARGET_DIR"

mkdir -p "${TARGET_DIR}/config"
if [[ -f "${SHARED_DIR}/.env" ]]; then
  ln -sfn "${SHARED_DIR}/.env" "${TARGET_DIR}/config/.env"
elif [[ -f "${BASE_DIR}/config/.env" ]]; then
  cp "${BASE_DIR}/config/.env" "${SHARED_DIR}/.env"
  ln -sfn "${SHARED_DIR}/.env" "${TARGET_DIR}/config/.env"
fi
ln -sfn "${SHARED_DIR}/data" "${TARGET_DIR}/data"

echo "[4/7] 编译自检 (py_compile)..."
"$VENV_PY" -m py_compile \
  "${TARGET_DIR}/src/core/db.py" \
  "${TARGET_DIR}/src/core/quotes.py" \
  "${TARGET_DIR}/src/core/tools.py" \
  "${TARGET_DIR}/src/mcp_server/server.py" \
  "${TARGET_DIR}/src/verify_api/quota.py" \
  "${TARGET_DIR}/src/verify_api/app.py"

PREV_TARGET=""
if [[ -L "$CURRENT_LINK" ]]; then
  PREV_TARGET="$(readlink -f "$CURRENT_LINK")"
fi

rollback() {
  echo "ROLLBACK: 启动或冒烟失败，正在自动回滚..." >&2
  if [[ -n "$PREV_TARGET" && -d "$PREV_TARGET" ]]; then
    ln -sfn "$PREV_TARGET" "$CURRENT_LINK"
    sudo systemctl restart "$SERVICE_NAME" || true
    echo "ROLLBACK_DONE: 已恢复至 $PREV_TARGET" >&2
  else
    echo "ROLLBACK_WARN: 未找到上一版本软链，请人工介入！" >&2
  fi
}

echo "[5/7] 原子切换 current 并重启服务..."
ln -sfn "$TARGET_DIR" "$CURRENT_LINK"
if ! sudo systemctl daemon-reload || ! sudo systemctl restart "$SERVICE_NAME"; then
  echo "FAIL: systemctl restart ${SERVICE_NAME} 失败" >&2
  rollback
  exit 1
fi
sleep 2

echo "[6/7] 自动冒烟验收..."
HEALTH_JSON="$(curl -fsS "${HEALTH_BASE}/healthz" || true)"
if ! grep -q '"main_db_ready":true' <<< "$HEALTH_JSON" \
  || ! grep -q '"trigram_ready":true' <<< "$HEALTH_JSON" \
  || ! grep -q '"quota_db_ready":true' <<< "$HEALTH_JSON"; then
  echo "FAIL: /healthz 三库未全部就绪: ${HEALTH_JSON}" >&2
  rollback
  exit 1
fi

CONFIG_JSON="$(curl -fsS "${HEALTH_BASE}/api/config" || true)"
if ! grep -q '"buy_url"' <<< "$CONFIG_JSON"; then
  echo "FAIL: /api/config 异常: ${CONFIG_JSON}" >&2
  rollback
  exit 1
fi

MCP_CODE="$(curl -s -o /dev/null -w '%{http_code}' -X POST "${HEALTH_BASE}/mcp" \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' || echo "000")"
if [[ "$MCP_CODE" != "401" ]]; then
  echo "FAIL: /mcp 无密钥预期 401，实际 ${MCP_CODE}" >&2
  rollback
  exit 1
fi

echo "[7/7] 清理旧版本目录（仅保留最近 ${KEEP_RELEASES} 份）..."
mapfile -t ALL_RELS < <(ls -1dt "${RELEASES_DIR}"/wenwen-* 2>/dev/null || true)
if (( ${#ALL_RELS[@]} > KEEP_RELEASES )); then
  for old in "${ALL_RELS[@]:KEEP_RELEASES}"; do
    if [[ "$old" != "$TARGET_DIR" && "$old" != "$PREV_TARGET" ]]; then
      rm -rf "$old"
    fi
  done
fi

echo "DEPLOY_OK: ${RELEASE_ID} -> ${CURRENT_LINK}"
