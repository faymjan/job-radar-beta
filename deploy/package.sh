#!/usr/bin/env bash
# ============================================================
# job-radar-beta v4.2.1-mvp · 打包脚本(严格失败)。
# 任一检查 FAIL(路径穿越 / 秘密扫描 / 静态验收 / 本地功能验收 / 浏览器 E2E) → 立即退出非 0, 不生成发布包。
# Docker 镜像构建与容器运行验收见 verify.sh(需在装有 Docker 的主机执行)。
# 产物: ../job-radar-beta-v4.2.1-mvp.tar.gz + .sha256
# 纪律(验收 #30): 必须运行本地功能验收, 任一测试失败则退出非 0 且不生成 tar。
# 纪律(验收 #27): .sha256 仅含一行 `<sha256>  job-radar-beta-v4.2.1-mvp.tar.gz`(无 Mac/绝对路径)。
# 纪律(验收 #28): 顶层包含 data/backups/logs/uploads/reports 占位目录; 排除真实 DB/日志/密钥。
# 纪律(验收 #七): 浏览器 E2E 缺 Playwright/Chromium(rc=3) 同样视为 FAIL, 不再 SKIP(正式包不得跳过)。
# ============================================================
set -euo pipefail

PKG_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT_NAME="job-radar-beta-v4.2.1-mvp.tar.gz"
OUT_DIR="$PKG_ROOT"
OUT="$OUT_DIR/$OUT_NAME"
SHA="$OUT.sha256"

echo "== 0) 路径穿越检查 =="
viol=0
while IFS= read -r f; do
  case "$f" in
    *".."*) echo "  [FAIL] 路径穿越: $f"; viol=1;;
  esac
  if [ -L "$PKG_ROOT/$f" ]; then echo "  [FAIL] 符号链接: $f"; viol=1; fi
done < <(cd "$PKG_ROOT" && find . -type f -not -path './.git/*' | sed 's|^\./||')
[ "$viol" -eq 0 ] && echo "  [OK] 无路径穿越/符号链接" || { echo "路径穿越检查失败"; exit 1; }

echo "== 1) 秘密扫描 =="
MACPAT='/Users/'"faymeg"
HITS_FILE="$(mktemp)"
# 排除: 数据文件(岗位池/夹具, 非代码)、env.template、README/CHANGELOG/VERSION、清单/哈希。
(cd "$PKG_ROOT" && grep -rInE \
  -e "sk-[A-Za-z0-9]{20,}" \
  -e "-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----" \
  -e "$MACPAT" \
  -e "(api_key|secret|password|token)[[:space:]]*[:=][[:space:]]*[\"']?[A-Za-z0-9/+=]{12,}[\"']?" \
  --include="*.py" --include="*.yml" --include="*.conf" --include="*.json" --include="*.template" --include="*.sh" --include="*.md" \
  . 2>/dev/null | grep -vE "^\./(deploy/env\.template|README|CHANGELOG|VERSION)" \
    | grep -viE "#|\\$\{[A-Z_]+\}|your-|^[[:space:]]*#|chmod|rand -hex|openssl|getenv|os\.environ|REQUIRED_SECRETS|DEMO_SECRET_VALUES|require_secrets|app/baseline_jobs\.json|tests/real_fixture\.json|reports/nondemo_snapshot_evidence\.json" \
    > "$HITS_FILE" ) || true
if [ -s "$HITS_FILE" ]; then
  echo "  [FAIL] 发现疑似秘密:"
  sed 's/^/    /' "$HITS_FILE"
  rm -f "$HITS_FILE"
  exit 1
fi
rm -f "$HITS_FILE"
echo "  [OK] 无真实密钥 / Mac 路径泄露"

echo "== 2) 静态验收 =="
bash "$PKG_ROOT/deploy/static-accept.sh"

echo "== 3) 本地功能验收(验收 #30: 失败则退出, 不生成 tar) =="
# 解释器选择: 优先环境变量 JOBRADAR_PYBIN(便于指向带 Playwright 的隔离 venv);
# 否则退回 PATH 中的 python3/python。
# 注意: 禁止在此硬编码任何本地绝对路径(如各用户 HOME 下的解释器路径), 否则会触发秘密扫描
# 并泄露进发布包(违反验收 #27)。
PYBIN="${JOBRADAR_PYBIN:-}"
if [ -z "$PYBIN" ]; then
  PYBIN="$(command -v python3 || command -v python || true)"
fi
if [ -z "$PYBIN" ]; then
  echo "  [FAIL] 未找到 python 解释器, 无法运行验收"; exit 1
fi
echo "  使用解释器: $PYBIN"
(cd "$PKG_ROOT" && "$PYBIN" tests/test_accept.py)
if [ $? -ne 0 ]; then
  echo "  [FAIL] 本地功能验收未通过, 停止打包"; exit 1
fi
echo "  [OK] 本地功能验收全部通过"

echo "== 3.5) 浏览器 E2E 验收(register→login→profile→save→recommend / A-change-B-unchanged / A-apply-B-blind / CSP / 水印) =="
# 退出码约定: 0=通过; 3=缺 Playwright/Chromium; 其它非 0=真实失败。
# 验收 #七: 正式包构建【不得】跳过浏览器 E2E。缺 Playwright/Chromium(rc=3)同样视为 FAIL,
# 必须先安装(playwright install chromium)再打包, 否则不生成 tar。
set +e
(cd "$PKG_ROOT" && "$PYBIN" tests/test_browser_e2e.py)
E2E_RC=$?
set -e
if [ "$E2E_RC" -eq 0 ]; then
  echo "  [OK] 浏览器 E2E 验收全部通过"
elif [ "$E2E_RC" -eq 3 ]; then
  echo "  [FAIL] 缺 Playwright/Chromium(rc=3): 正式包不得跳过浏览器 E2E; 请先 'playwright install chromium' 后重打包"; exit 1
else
  echo "  [FAIL] 浏览器 E2E 验收失败(rc=$E2E_RC), 停止打包"; exit 1
fi

echo "== 3.6) 真实 HTTP 安全回归(限流429/robots/缓存头/XFF/health最小化) =="
set +e
(cd "$PKG_ROOT" && "$PYBIN" tests/test_security_regression.py)
SEC_RC=$?
set -e
if [ "$SEC_RC" -eq 0 ]; then
  echo "  [OK] 真实 HTTP 安全回归全部通过"
else
  echo "  [FAIL] 真实 HTTP 安全回归失败(rc=$SEC_RC), 停止打包"; exit 1
fi

echo "== 4) 生成文件清单 =="
MANIFEST="$PKG_ROOT/MANIFEST.txt"
{
  echo "# job-radar-beta v4.2.1-mvp 发布包文件清单"
  echo "generated: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "top_dir: job-radar-beta/"
  echo "---"
  (cd "$PKG_ROOT" && find . -type f -not -path './.git/*' | sed 's|^\./||' | sort)
} > "$MANIFEST"

echo "== 5) 打包(顶层 job-radar-beta/, 含数据占位目录) =="
rm -f "$OUT" "$SHA"
# 排除真实数据/日志/密钥; 保留 data/backups/logs/uploads/reports 占位(.gitkeep)
EXCLUDE=(--exclude='.git' --exclude='__pycache__' --exclude='*.pyc' --exclude='*.sqlite3' \
         --exclude='*.log' --exclude='.env' --exclude='job-radar-beta-v4.2.1-mvp.tar.gz' \
         --exclude='job-radar-beta-v4.2.1-mvp.tar.gz.sha256' --exclude='MANIFEST.txt' \
         --exclude='job-radar-beta-v4.2.0-mvp.tar.gz' \
         --exclude='job-radar-beta-v4.2.0-mvp.tar.gz.sha256' \
         --exclude='job-radar-beta-v4.1.3-bootstrap.tar.gz' \
         --exclude='job-radar-beta-v4.1.3-bootstrap.tar.gz.sha256' \
         --exclude='job-radar-beta-v4-bootstrap.tar.gz' --exclude='job-radar-beta-v4-bootstrap.tar.gz.sha256' \
         --exclude='job-radar-beta-v4.1-bootstrap.tar.gz' --exclude='job-radar-beta-v4.1-bootstrap.tar.gz.sha256' \
         --exclude='job-radar-beta-v4.1.1-bootstrap.tar.gz' --exclude='job-radar-beta-v4.1.1-bootstrap.tar.gz.sha256' \
         --exclude='job-radar-beta-v4.1.2-bootstrap.tar.gz' --exclude='job-radar-beta-v4.1.2-bootstrap.tar.gz.sha256' \
         --exclude='validation_report.txt' --exclude='validation_report-v4.1.1.txt' --exclude='validation_report-v4.1.2.txt' \
         --exclude='validation_report-v4.1.3.txt' \
         --exclude='reports/nondemo_snapshot_evidence.json' \
         --exclude='四来源能力矩阵-v4.1.1.html' --exclude='数据质量报告-v4.1.1.html' --exclude='浏览器E2E报告-v4.1.1.html')
( cd "$PKG_ROOT/.." && tar -czf "$OUT" "${EXCLUDE[@]}" "job-radar-beta" )
echo "  [OK] $OUT ($(du -h "$OUT" | cut -f1))"

echo '== 6) SHA-256(验收 #27: 仅 <sha>  job-radar-beta-v4.2.1-mvp.tar.gz) =='
# 仅写入文件名(无路径), 确保不含 Mac/绝对路径
( cd "$(dirname "$OUT")" && sha256sum "$(basename "$OUT")" > "$SHA" )
echo "  $(cat "$SHA")"

echo "== 7) 校验 tar 内顶层目录 =="
if tar -tzf "$OUT" | head -1 | grep -q "^job-radar-beta/"; then
  echo "  [OK] 压缩包顶层为 job-radar-beta/"
else
  echo "  [FAIL] 顶层目录错误"; exit 1
fi

echo "== 打包完成(发布包已生成) =="
echo "   下一步: 在装有 Docker 的主机执行 deploy/compose.sh 完成镜像构建与容器运行验收。"
exit 0
