# 等 Railway 的临时部署暂停（500 Limited Access）结束后，自动重推 GitHub 触发部署「宿舍楼下拉」改动。
# 每轮：GET /api/dorms 看是否已上线（200 且含 dorms）→ 没上线就重跑 push_github.ps1 → 45 秒后再看 → 仍没上线则等 IntervalSec 秒进入下一轮。
# 用法：pwsh -NoProfile -File tools\retry_deploy.ps1 [-IntervalSec 480] [-MaxTimes 24]
# 日志：%TEMP%\axdk_retry_deploy.log
param([int]$IntervalSec = 480, [int]$MaxTimes = 24)
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$url = "https://anxin-daka-production.up.railway.app/api/dorms"
$logFile = Join-Path $env:TEMP "axdk_retry_deploy.log"

function Write-Log([string]$m) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $m" | Add-Content -LiteralPath $logFile -Encoding UTF8
}

function Test-Live {
    try {
        $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 20
        if ($r.StatusCode -eq 200 -and $r.Content -match '"dorms"') { return $true }
    } catch { }
    return $false
}

Write-Log "start interval=${IntervalSec}s max=$MaxTimes"
for ($i = 1; $i -le $MaxTimes; $i++) {
    if (Test-Live) { Write-Log "already live, exit"; exit 0 }
    try {
        $out = & (Join-Path $root "tools\push_github.ps1") -Message "重试触发 Railway 部署：宿舍楼下拉（GCJ-02 坐标）" 2>&1
        Write-Log ("round $i push: " + (($out | Select-Object -Last 1) -join " "))
    } catch {
        Write-Log ("round $i push error: " + $_.Exception.Message)
    }
    Start-Sleep -Seconds 45
    if (Test-Live) { Write-Log "LIVE after round $i"; exit 0 }
    Write-Log "round $i still not live"
    if ($i -lt $MaxTimes) { Start-Sleep -Seconds $IntervalSec }
}
Write-Log "gave up after $MaxTimes rounds"
