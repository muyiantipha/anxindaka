# 等站点恢复（/api/health 200）后，给 4 号（1409404295@qq.com）和 5 号（2736767199@qq.com）
# 补上打卡位置、时间窗口并启用 —— 他们注册时只验证了学号密码、没填位置，账号被默认停用。
# 位置先按站长同一宿舍区：中南大学升华学生公寓（站长账号坐标）；窗口 21:00-23:00。
# 日志：%TEMP%\axdk_enable45.log
param(
    [double]$Lat = 28.158716,
    [double]$Lng = 112.935192,
    [string]$Address = "中南大学升华学生公寓",
    [string]$StartTime = "21:00",
    [string]$EndTime = "23:00",
    [double]$MaxHours = 36
)
$ErrorActionPreference = "Continue"
$base = "https://anxin-daka-production.up.railway.app"
$logFile = Join-Path $env:TEMP "axdk_enable45.log"
$targets = @("1409404295@qq.com", "2736767199@qq.com")

function Write-Log([string]$m) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $m" | Add-Content -LiteralPath $logFile -Encoding UTF8 }

Write-Log "start wait-for-live maxHours=$MaxHours lat=$Lat lng=$Lng window=$StartTime-$EndTime"

$deadline = (Get-Date).AddHours($MaxHours)
$live = $false
while ((Get-Date) -lt $deadline) {
    try {
        $r = Invoke-WebRequest -Uri "$base/api/health" -UseBasicParsing -TimeoutSec 15
        if ($r.StatusCode -eq 200) { $live = $true; break }
    } catch { }
    Start-Sleep -Seconds 20
}
if (-not $live) { Write-Log "timeout waiting for health"; exit 1 }
Write-Log "health is back: $($r.Content)"

Start-Sleep -Seconds 3

foreach ($email in $targets) {
    try {
        $sess = New-Object Microsoft.PowerShell.Commands.WebRequestSession
        $sc = Invoke-RestMethod -Method Post -Uri "$base/api/auth/send-code" -ContentType 'application/json' -Body (@{ email = $email } | ConvertTo-Json) -TimeoutSec 30
        if (-not $sc.dev_code) { Write-Log "$email send-code: no dev_code returned"; continue }
        $lg = Invoke-RestMethod -Method Post -Uri "$base/api/auth/login" -ContentType 'application/json' -Body (@{ email = $email; code = $sc.dev_code } | ConvertTo-Json) -WebSession $sess -TimeoutSec 30
        $accs = Invoke-RestMethod -Uri "$base/api/accounts" -WebSession $sess -TimeoutSec 30
        $a = $accs.accounts | Select-Object -First 1
        if (-not $a) { Write-Log "$email has no account row"; continue }
        if ($a.has_location -and $a.enabled) { Write-Log "$email already enabled with location, skip (xh=$($a.xh))"; continue }
        $payload = @{
            label          = [string]$a.label
            xh             = [string]$a.xh
            password       = ""
            dk_type        = $(if ($a.dk_type) { [string]$a.dk_type } else { "PA" })
            lat            = $Lat
            lng            = $Lng
            address        = $Address
            punch_time     = $StartTime
            punch_time_end = $EndTime
            enabled        = $true
        } | ConvertTo-Json
        $upd = Invoke-RestMethod -Method Put -Uri "$base/api/accounts/$($a.id)" -ContentType 'application/json' -Body $payload -WebSession $sess -TimeoutSec 30
        $n = $upd.account
        Write-Log ("{0} updated id={1} xh={2} enabled={3} has_location={4} lat={5} lng={6} window={7}-{8}" -f $email, $n.id, $n.xh, $n.enabled, $n.has_location, $n.lat, $n.lng, $n.punch_time, $n.punch_time_end)
        try { Invoke-RestMethod -Method Post -Uri "$base/api/auth/logout" -WebSession $sess -TimeoutSec 15 | Out-Null } catch { }
    } catch {
        Write-Log ("{0} ERROR: {1}" -f $email, $_.Exception.Message)
    }
    Start-Sleep -Seconds 2
}
Write-Log "done"
