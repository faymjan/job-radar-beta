# job-radar-beta v4.1.3 · Windows 客户端同步包装脚本(验收 #六)。
#
# 安全纪律(验收 #六):
#   * 本脚本【绝不】内嵌 SYNC_SECRET。密钥从用户私有 keystore 读取。
#   * 默认 keystore 路径: %USERPROFILE%\.config\job-radar\sync.env
#     (可用环境变量 JOBRADAR_KEYSTORE 覆盖; 模板见 client_sync\config\keystore.example)。
#   * keystore 缺失/不可读 → 拒绝运行, 不回退到任何内嵌密钥。
#   * 建议用 icacls 把 keystore 限制为当前用户可读(见 keystore.example)。
#
# 由「任务计划程序」导入的 job-radar-client-sync.xml 调用; XML 不内嵌 SYNC_SECRET。

$ErrorActionPreference = "Stop"
$keystore = $env:JOBRADAR_KEYSTORE
if (-not $keystore) { $keystore = Join-Path $env:USERPROFILE ".config\job-radar\sync.env" }
if (-not (Test-Path $keystore)) {
  Write-Error "[fatal] keystore 不存在: $keystore (请参照 client_sync\config\keystore.example 创建)"
  exit 2
}
# 解析 KEY=VAL 行(不执行任意代码, 仅赋值环境变量)
Get-Content $keystore | ForEach-Object {
  if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
    Set-Item -Path ("Env:" + $matches[1]) -Value $matches[2]
  }
}
if (-not $env:SYNC_SECRET) {
  Write-Error "[fatal] keystore 未设置 SYNC_SECRET: $keystore"
  exit 2
}
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = if ($env:JOBRADAR_PYTHON) { $env:JOBRADAR_PYTHON } else { "python" }
$server = if ($env:JOBRADAR_SERVER) { $env:JOBRADAR_SERVER } else { "https://jobradar.rice.vin" }
& $py "$here\sync_client.py" run --server $server
exit $LASTEXITCODE
